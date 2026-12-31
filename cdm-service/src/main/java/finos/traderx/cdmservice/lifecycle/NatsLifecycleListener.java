package finos.traderx.cdmservice.lifecycle;

import com.fasterxml.jackson.databind.JsonNode;
import finos.traderx.cdmservice.master.CdmMaster;
import io.nats.client.Connection;
import io.nats.client.ConnectionListener;
import io.nats.client.Dispatcher;
import io.nats.client.Nats;
import io.nats.client.Options;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.SmartLifecycle;
import org.springframework.stereotype.Component;

/**
 * Connects the {@link LifecycleAdapter} to NATS (jnats, as 009's services do): consumes
 * {@code /orders}, {@code /orders/rejected} and {@code /trades/booked}, whose messages are
 * 009's {@code NatsEnvelope} JSON ({@code topic, payload, date, from, type}), and publishes
 * the adapter's stored CDM objects on {@code cdm.*} subjects over the same connection.
 *
 * <p>Started only when {@code cdm.lifecycle.nats.enabled=true} (the default at runtime, off in
 * tests). It subscribes only once every CDM master is ready; the connection is made in the
 * background and retried forever, before and after the first connect, so cdm-service starts
 * whether or not the broker is up and survives broker restarts. It also runs the adapter's
 * {@link LifecycleAdapter#sweep} of parked events every {@value #SWEEP_SECONDS}s.
 *
 * <p><b>Recovery after a disconnect (Ruling R79).</b> 009's subjects are core NATS: a message
 * published while this connection is down is never delivered to it. So after the first subscribe
 * and after every reconnect, once the subscriptions are confirmed active on the server (a
 * {@code flush} round-trip after they are sent; on a reconnect, after jnats reports
 * {@code RESUBSCRIBED}, which it fires only once it has re-sent and flushed them, whereas
 * {@code RECONNECTED} fires before), it asks the {@link LifecycleReconciler} to run
 * its idempotent passes, which rebuild the missed trades, fills, orders and cancels from the
 * {@code trades} table and the matcher. Subscribing before reconciling means an event published
 * during a pass is either delivered live or found by the pass. This work runs on this class's
 * own thread, never on the jnats callback thread. A client PING every
 * {@code cdm.lifecycle.nats.ping-interval} (default 10s) notices a dead connection promptly. One
 * dispatcher thread handles every message in arrival order, so the events of
 * one order are processed one at a time. Nothing a message does can escape
 * {@link #handle}: undecodable messages and adapter errors are recorded as failures.
 */
@Component
@ConditionalOnProperty(name = "cdm.lifecycle.nats.enabled", havingValue = "true")
public class NatsLifecycleListener implements CdmPublisher, SmartLifecycle {

  public static final String ORDERS = "/orders";
  public static final String REJECTED_ORDERS = "/orders/rejected";
  public static final String BOOKED_TRADES = "/trades/booked";

  static final int SWEEP_SECONDS = 30;

  private static final Logger log = LoggerFactory.getLogger(NatsLifecycleListener.class);

  static final Duration CONFIRM_TIMEOUT = Duration.ofSeconds(5);
  static final Duration CONFIRM_RETRY = Duration.ofSeconds(2);

  private final LifecycleAdapter adapter;
  private final LifecycleFailures failures;
  private final List<CdmMaster> masters;
  private final LifecycleReconciler reconciler;
  private final String address;
  private final Duration pingInterval;
  private volatile ScheduledExecutorService scheduler;
  private volatile boolean waitingLogged;
  private volatile Connection connection;
  private volatile Dispatcher dispatcher;
  private volatile boolean running;

  public NatsLifecycleListener(LifecycleAdapter adapter, LifecycleFailures failures,
      List<CdmMaster> masters, LifecycleReconciler reconciler,
      @Value("${cdm.lifecycle.nats.address:nats://nats-broker:4222}") String address,
      @Value("${cdm.lifecycle.nats.ping-interval:10s}") Duration pingInterval) {
    this.adapter = adapter;
    this.failures = failures;
    this.masters = List.copyOf(masters);
    this.reconciler = reconciler;
    this.address = address;
    this.pingInterval = pingInterval;
  }

  // --- consuming -----------------------------------------------------------------------------

  /** Decodes one message and hands it to the adapter. Never throws. */
  public void handle(String subject, byte[] data) {
    if (!ORDERS.equals(subject) && !REJECTED_ORDERS.equals(subject)
        && !BOOKED_TRADES.equals(subject)) {
      log.warn("Ignoring message on unexpected subject {}", subject);
      return;
    }
    JsonNode payload;
    Object event;
    try {
      payload = LifecycleMessages.envelopePayload(data);
      event = switch (subject) {
        case ORDERS -> LifecycleMessages.orderEvent(payload);
        case REJECTED_ORDERS -> LifecycleMessages.rejectedOrder(payload);
        default -> LifecycleMessages.bookedTrade(payload);
      };
    } catch (RuntimeException e) {
      failures.record(null, "decode", subject + ": " + LifecycleFailures.describe(e),
          raw(data));
      return;
    }
    try {
      switch (event) {
        case OrderEvent order -> adapter.onOrder(order);
        case RejectedOrder rejected -> adapter.onRejected(rejected);
        case BookedTrade trade -> adapter.onBookedTrade(trade);
        default -> throw new IllegalStateException("unexpected event " + event);
      }
    } catch (RuntimeException e) {
      // The adapter never throws; this is a last line of defence for the dispatcher thread.
      failures.record(null, "dispatch", subject + ": " + LifecycleFailures.describe(e),
          raw(data));
    }
  }

  private static String raw(byte[] data) {
    return data == null ? null : new String(data, StandardCharsets.UTF_8);
  }

  // --- publishing ----------------------------------------------------------------------------

  @Override
  public void publish(String subject, byte[] payload) {
    Connection current = connection;
    if (current == null || current.getStatus() == Connection.Status.CLOSED) {
      throw new IllegalStateException("NATS connection to " + address + " is not open");
    }
    // While reconnecting, jnats buffers the message and sends it on reconnect.
    current.publish(subject, payload);
  }

  // --- connection lifecycle ------------------------------------------------------------------

  /**
   * Starts in the background: waits until every CDM master is ready (Ruling R26: no event is
   * mapped against a half-seeded master), then connects. The connect is retried forever, and
   * the subscriptions are made on the first {@code CONNECTED} or {@code RECONNECTED} event
   * (with reconnect-on-connect, jnats reports a first connect that needed retries as
   * {@code RECONNECTED}). Once subscribed, {@link LifecycleAdapter#sweep} runs every
   * {@value #SWEEP_SECONDS}s, and each confirmed (re)subscription requests a reconciliation run.
   */
  @Override
  public synchronized void start() {
    if (running) {
      return;
    }
    running = true;
    ScheduledExecutorService scheduler = Executors.newSingleThreadScheduledExecutor(r -> {
      Thread t = new Thread(r, "cdm-lifecycle");
      t.setDaemon(true);
      return t;
    });
    this.scheduler = scheduler;
    scheduler.execute(this::connectWhenMastersReady);
  }

  private void connectWhenMastersReady() {
    if (!running) {
      return;
    }
    if (!masters.stream().allMatch(CdmMaster::isReady)) {
      if (!waitingLogged) {
        log.info("CDM lifecycle waits for the CDM masters before subscribing to NATS");
        waitingLogged = true;
      }
      scheduler.schedule(this::connectWhenMastersReady, 1, TimeUnit.SECONDS);
      return;
    }
    Options options = new Options.Builder()
        .server(address)
        .connectionName("cdm-service")
        .maxReconnects(-1)
        .reconnectWait(Duration.ofSeconds(2))
        .connectionTimeout(Duration.ofSeconds(5))
        .pingInterval(pingInterval)
        .connectionListener(this::connectionEvent)
        .build();
    try {
      // Returns at once; connects (and keeps retrying) in the background.
      Nats.connectAsynchronously(options, true);
      log.info("Connecting to NATS at {} for the CDM lifecycle", address);
    } catch (InterruptedException e) {
      Thread.currentThread().interrupt();
    }
  }

  /** jnats callback: hands (re)connects to this class's thread and returns at once. */
  void connectionEvent(Connection conn, ConnectionListener.Events event) {
    log.info("NATS {} ({})", event, address);
    Runnable task;
    if (event == ConnectionListener.Events.CONNECTED
        || event == ConnectionListener.Events.RECONNECTED) {
      task = () -> onConnected(conn);
    } else if (event == ConnectionListener.Events.RESUBSCRIBED) {
      task = () -> onResubscribed(conn);
    } else {
      return;
    }
    ScheduledExecutorService current = scheduler;
    if (current == null) {
      closeQuietly(conn); // stopped before the background connect completed
      return;
    }
    try {
      current.execute(task);
    } catch (RejectedExecutionException e) {
      closeQuietly(conn); // stopped meanwhile
    }
  }

  /**
   * On this class's thread after a connect: the first time, subscribes, confirms the server has
   * the subscriptions with a {@code flush} round-trip, then requests the first reconciliation run.
   * After a reconnect jnats restores the subscriptions itself and reports {@code RESUBSCRIBED}
   * ({@link #onResubscribed}). If the confirmation fails and the connection is still up, it is
   * retried; if the connection dropped meanwhile, the next connect starts over.
   */
  void onConnected(Connection conn) {
    synchronized (this) {
      if (!running) {
        closeQuietly(conn);
        return;
      }
      boolean first = dispatcher == null;
      subscribe(conn);
      if (!first) {
        return; // a reconnect: reconciled once jnats has resubscribed
      }
    }
    confirmThenReconcile(conn, "subscribed");
  }

  /**
   * On this class's thread once jnats has re-sent (and flushed) the subscriptions after a
   * reconnect: confirms them, then requests reconciliation of anything missed while disconnected.
   */
  void onResubscribed(Connection conn) {
    synchronized (this) {
      if (!running || dispatcher == null) {
        return; // nothing was subscribed before: the connect path reconciles
      }
      connection = conn;
    }
    confirmThenReconcile(conn, "reconnected");
  }

  private void confirmThenReconcile(Connection conn, String trigger) {
    try {
      conn.flush(CONFIRM_TIMEOUT);
    } catch (Exception e) {
      if (e instanceof InterruptedException) {
        Thread.currentThread().interrupt();
        return;
      }
      log.warn("NATS subscriptions not confirmed ({}); retrying", e.toString());
      ScheduledExecutorService current = scheduler;
      if (current != null && conn.getStatus() == Connection.Status.CONNECTED) {
        current.schedule(() -> confirmThenReconcile(conn, trigger), CONFIRM_RETRY.toMillis(),
            TimeUnit.MILLISECONDS);
      }
      return;
    }
    reconciler.request(trigger);
  }

  private void subscribe(Connection conn) {
    connection = conn;
    if (dispatcher != null) {
      return; // subscriptions are restored by jnats on reconnect
    }
    Dispatcher d = conn.createDispatcher(msg -> handle(msg.getSubject(), msg.getData()));
    d.subscribe(ORDERS);
    d.subscribe(REJECTED_ORDERS);
    d.subscribe(BOOKED_TRADES);
    dispatcher = d;
    log.info("CDM lifecycle subscribed to {}, {}, {}", ORDERS, REJECTED_ORDERS, BOOKED_TRADES);
    ScheduledExecutorService current = scheduler;
    if (current != null) {
      current.scheduleWithFixedDelay(this::sweep, SWEEP_SECONDS, SWEEP_SECONDS,
          TimeUnit.SECONDS);
    }
  }

  private void sweep() {
    try {
      adapter.sweep();
    } catch (RuntimeException e) {
      log.error("CDM lifecycle sweep failed", e); // the adapter never throws; defensive only
    }
  }

  /**
   * The NATS client's connection status ({@code CONNECTED}, {@code RECONNECTING},
   * {@code DISCONNECTED}, ...), or {@code NOT_CONNECTED} before the first connect.
   */
  public String connectionStatus() {
    Connection current = connection;
    return current == null ? "NOT_CONNECTED" : current.getStatus().name();
  }

  /** True once subscribed to the TraderX subjects. */
  public boolean isSubscribed() {
    return dispatcher != null;
  }

  @Override
  public synchronized void stop() {
    running = false;
    ScheduledExecutorService current = scheduler;
    scheduler = null;
    if (current != null) {
      current.shutdownNow();
    }
    Connection conn = connection;
    connection = null;
    dispatcher = null;
    if (conn != null) {
      closeQuietly(conn);
    }
  }

  private static void closeQuietly(Connection conn) {
    try {
      conn.close();
    } catch (InterruptedException e) {
      Thread.currentThread().interrupt();
    }
  }

  @Override
  public boolean isRunning() {
    return running;
  }
}
