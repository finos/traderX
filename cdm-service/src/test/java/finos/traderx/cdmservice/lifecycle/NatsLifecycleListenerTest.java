package finos.traderx.cdmservice.lifecycle;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.timeout;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.when;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

import io.nats.client.Connection;
import io.nats.client.ConnectionListener;
import io.nats.client.Dispatcher;
import io.nats.client.MessageHandler;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.mockito.InOrder;

/**
 * Decoding of the 009 {@code NatsEnvelope} messages ({@code topic, payload, date, from, type}),
 * as the order matcher and trade processor publish them with their Jackson 3 publisher
 * (non-null fields only, dates as ISO-8601 text, {@code Trade.orderId} always present).
 */
class NatsLifecycleListenerTest {

  private LifecycleAdapter adapter;
  private LifecycleFailures failures;
  private LifecycleReconciler reconciler;
  private NatsLifecycleListener listener;

  @BeforeEach
  void setUp() {
    adapter = mock(LifecycleAdapter.class);
    failures = mock(LifecycleFailures.class);
    reconciler = mock(LifecycleReconciler.class);
    listener = listener(List.of(() -> true), "nats://nats-broker:4222");
  }

  private NatsLifecycleListener listener(List<finos.traderx.cdmservice.master.CdmMaster> masters,
      String address) {
    return new NatsLifecycleListener(adapter, failures, masters, reconciler, address,
        Duration.ofSeconds(10));
  }

  /** A listener that is running but never connects by itself (its masters are never ready). */
  private NatsLifecycleListener gated() {
    return listener(List.of(() -> false), "nats://nowhere:4222");
  }

  private static Connection connection(Dispatcher dispatcher) {
    Connection connection = mock(Connection.class);
    when(connection.createDispatcher(any(MessageHandler.class))).thenReturn(dispatcher);
    when(connection.getStatus()).thenReturn(Connection.Status.CONNECTED);
    return connection;
  }

  private void deliver(String subject, String json) {
    listener.handle(subject, json.getBytes(StandardCharsets.UTF_8));
  }

  @Test
  void decodesOrderEnvelope() {
    deliver("/orders", """
        {"topic":"/orders","payload":{"orderId":"ord-013-0101","accountId":22214,\
        "security":"IBM","side":"Buy","quantity":1500,"remainingQuantity":750,\
        "limitPrice":180.000,"status":"PARTIALLY_FILLED","createdAt":"2026-10-29T14:30:00Z",\
        "updatedAt":"2026-10-29T14:30:05.123456Z","lastExecutionPrice":179.500,\
        "lastFillQuantity":750,"marketPrice":179.42,"cdmRef":"cdm:order:ord-013-0101"},\
        "date":"2026-10-29T14:30:05.130+00:00","from":"order-matcher","type":"OrderResponse"}""");

    ArgumentCaptor<OrderEvent> order = ArgumentCaptor.forClass(OrderEvent.class);
    verify(adapter).onOrder(order.capture());
    assertThat(order.getValue()).isEqualTo(new OrderEvent("ord-013-0101", 22214, "IBM", "Buy",
        1500, 750, new BigDecimal("180.000"), "PARTIALLY_FILLED",
        Instant.parse("2026-10-29T14:30:05.123456Z"), new BigDecimal("179.500"), 750));
  }

  @Test
  void decodesRejectedOrderEnvelope() {
    deliver("/orders/rejected", """
        {"topic":"/orders/rejected","payload":{"rejectionId":"rej-6f1c","accountId":22214,\
        "security":"IBM","side":"Buy","quantity":null,"limitPrice":null,\
        "reason":"quantity must be positive","rejectedAt":"2026-10-29T14:29:00Z"},\
        "date":"2026-10-29T14:29:00.010+00:00","from":"order-matcher","type":"RejectedOrder"}""");

    ArgumentCaptor<RejectedOrder> rejected = ArgumentCaptor.forClass(RejectedOrder.class);
    verify(adapter).onRejected(rejected.capture());
    assertThat(rejected.getValue()).isEqualTo(new RejectedOrder("rej-6f1c", 22214, "IBM", "Buy",
        null, null, "quantity must be positive", Instant.parse("2026-10-29T14:29:00Z")));
  }

  @Test
  void decodesBookedTradeEnvelope() {
    deliver("/trades/booked", """
        {"topic":"/trades/booked","payload":{"id":"trd-017-0001","accountId":22214,\
        "security":"IBM","side":"Buy","state":"Settled","quantity":750,"price":179.5,\
        "updated":"2026-10-29T14:30:05.000+00:00","created":"2026-10-29T14:30:05.000+00:00",\
        "orderId":"ord-013-0101","cdmRef":"cdm:trade:trd-017-0001"},\
        "date":"2026-10-29T14:30:05.200+00:00","from":"trade-processor","type":"Trade"}""");
    deliver("/trades/booked", """
        {"topic":"/trades/booked","payload":{"id":"trd-017-0100","accountId":22214,\
        "security":"IBM","side":"Sell","state":"Settled","quantity":200,"price":181.25,\
        "updated":1793458800000,"created":1793458800000,"orderId":null},\
        "date":1793458800000,"from":"trade-processor","type":"Trade"}""");

    ArgumentCaptor<BookedTrade> trade = ArgumentCaptor.forClass(BookedTrade.class);
    verify(adapter, org.mockito.Mockito.times(2)).onBookedTrade(trade.capture());
    assertThat(trade.getAllValues().get(0)).isEqualTo(new BookedTrade("trd-017-0001",
        "ord-013-0101", 22214, "IBM", "Buy", 750, new BigDecimal("179.5"),
        Instant.parse("2026-10-29T14:30:05Z"), "Settled"));
    assertThat(trade.getAllValues().get(1)).isEqualTo(new BookedTrade("trd-017-0100", null,
        22214, "IBM", "Sell", 200, new BigDecimal("181.25"), Instant.ofEpochMilli(1793458800000L),
        "Settled"));
  }

  @Test
  void undecodableMessageIsRecordedNotThrown() {
    assertThatCode(() -> deliver("/trades/booked", "{not json")).doesNotThrowAnyException();
    assertThatCode(() -> deliver("/orders", """
        {"topic":"/orders","payload":{"orderId":"ord-1"},"type":"OrderResponse"}"""))
        .doesNotThrowAnyException();
    assertThatCode(() -> deliver("/orders", """
        {"topic":"/orders","type":"OrderResponse"}""")).doesNotThrowAnyException();

    verify(failures, org.mockito.Mockito.times(3))
        .record(any(), eq("decode"), anyString(), anyString());
    verify(adapter, never()).onOrder(any());
    verify(adapter, never()).onBookedTrade(any());
  }

  @Test
  void adapterExceptionNeverEscapesTheHandler() {
    org.mockito.Mockito.doThrow(new IllegalStateException("boom")).when(adapter)
        .onRejected(any());
    assertThatCode(() -> deliver("/orders/rejected", """
        {"payload":{"rejectionId":"rej-1","reason":"x","rejectedAt":"2026-10-29T14:29:00Z"},\
        "type":"RejectedOrder"}""")).doesNotThrowAnyException();
    verify(failures).record(any(), eq("dispatch"), anyString(), anyString());
  }

  @Test
  void otherSubjectsAreIgnored() {
    deliver("/accounts/22214/orders", "{}");
    verifyNoInteractions(adapter);
  }

  /**
   * With reconnect-on-connect, a first connect that needed retries (cdm-service up before the
   * broker) is reported as RECONNECTED, never CONNECTED: the listener must subscribe on it.
   */
  @Test
  void subscribesOnReconnectedWhenTheFirstConnectNeededRetries() {
    NatsLifecycleListener gated = gated();
    Dispatcher dispatcher = mock(Dispatcher.class);
    Connection connection = connection(dispatcher);
    gated.start();
    try {
      gated.connectionEvent(connection, ConnectionListener.Events.RECONNECTED);
      verify(reconciler, timeout(5000)).request("subscribed");
      assertThat(gated.isSubscribed()).isTrue();

      // Later reconnects (and a stray CONNECTED) reuse the dispatcher: jnats resubscribes.
      gated.connectionEvent(connection, ConnectionListener.Events.RECONNECTED);
      gated.connectionEvent(connection, ConnectionListener.Events.CONNECTED);
      gated.connectionEvent(connection, ConnectionListener.Events.RESUBSCRIBED);
      verify(reconciler, timeout(5000)).request("reconnected");
      verify(connection, times(1)).createDispatcher(any(MessageHandler.class));
      verify(dispatcher).subscribe("/orders");
      verify(dispatcher).subscribe("/orders/rejected");
      verify(dispatcher).subscribe("/trades/booked");
    } finally {
      gated.stop();
    }
  }

  @Test
  void doesNotConnectUntilEveryMasterIsReady() throws Exception {
    AtomicInteger readinessChecks = new AtomicInteger();
    NatsLifecycleListener gated = listener(
        List.of(() -> true, () -> readinessChecks.incrementAndGet() < 0), "nats://nowhere:4222");
    gated.start();
    try {
      Thread.sleep(1500);
      assertThat(readinessChecks.get()).isGreaterThanOrEqualTo(2); // polled, never ready
      assertThat(gated.isSubscribed()).isFalse();
      assertThat(gated.isRunning()).isTrue();
    } finally {
      gated.stop();
    }
    assertThat(gated.isRunning()).isFalse();
  }

  // --- recovery after a (re)connect (Ruling R79) --------------------------------------------

  /** Subscribe first, confirm the server has the subscriptions, and only then reconcile. */
  @Test
  void reconcilesOnlyAfterTheSubscriptionsAreConfirmed() throws Exception {
    NatsLifecycleListener gated = gated();
    Dispatcher dispatcher = mock(Dispatcher.class);
    Connection connection = connection(dispatcher);
    gated.start();
    try {
      gated.connectionEvent(connection, ConnectionListener.Events.CONNECTED);
      verify(reconciler, timeout(5000)).request("subscribed");
      assertThat(gated.connectionStatus()).isEqualTo("CONNECTED");
      InOrder order = inOrder(dispatcher, connection, reconciler);
      order.verify(dispatcher).subscribe("/orders");
      order.verify(dispatcher).subscribe("/orders/rejected");
      order.verify(dispatcher).subscribe("/trades/booked");
      order.verify(connection).flush(NatsLifecycleListener.CONFIRM_TIMEOUT);
      order.verify(reconciler).request("subscribed");

      // A reconnect: RECONNECTED fires before jnats re-sends the subscriptions, so nothing is
      // reconciled until RESUBSCRIBED; then confirm them again, then reconcile.
      gated.connectionEvent(connection, ConnectionListener.Events.RECONNECTED);
      Thread.sleep(300);
      verify(reconciler, never()).request("reconnected");
      verify(connection, times(1)).flush(NatsLifecycleListener.CONFIRM_TIMEOUT);
      gated.connectionEvent(connection, ConnectionListener.Events.RESUBSCRIBED);
      verify(reconciler, timeout(5000)).request("reconnected");
      verify(connection, times(2)).flush(NatsLifecycleListener.CONFIRM_TIMEOUT);
      verify(dispatcher, times(1)).subscribe("/orders");
    } finally {
      gated.stop();
    }
  }

  @Test
  void connectionStatusIsNotConnectedBeforeTheFirstConnect() {
    assertThat(listener.connectionStatus()).isEqualTo("NOT_CONNECTED");
  }

  @Test
  void anUnconfirmedSubscriptionIsRetriedBeforeReconciling() throws Exception {
    NatsLifecycleListener gated = gated();
    Connection connection = connection(mock(Dispatcher.class));
    doThrow(new TimeoutException("no PONG")).doNothing().when(connection)
        .flush(NatsLifecycleListener.CONFIRM_TIMEOUT);
    gated.start();
    try {
      gated.connectionEvent(connection, ConnectionListener.Events.RECONNECTED);
      verify(connection, timeout(1000)).flush(NatsLifecycleListener.CONFIRM_TIMEOUT);
      verify(reconciler, never()).request(anyString());
      verify(reconciler, timeout(5000)).request("subscribed");
      verify(connection, times(2)).flush(NatsLifecycleListener.CONFIRM_TIMEOUT);
    } finally {
      gated.stop();
    }
  }

  @Test
  void aConnectionLostBeforeConfirmationWaitsForTheNextReconnect() throws Exception {
    NatsLifecycleListener gated = gated();
    Connection connection = connection(mock(Dispatcher.class));
    when(connection.getStatus()).thenReturn(Connection.Status.RECONNECTING);
    doThrow(new IllegalStateException("Connection is Closed")).when(connection)
        .flush(NatsLifecycleListener.CONFIRM_TIMEOUT);
    gated.start();
    try {
      gated.connectionEvent(connection, ConnectionListener.Events.CONNECTED);
      verify(connection, timeout(1000)).flush(NatsLifecycleListener.CONFIRM_TIMEOUT);
      Thread.sleep(NatsLifecycleListener.CONFIRM_RETRY.toMillis() + 500);
      verify(connection, times(1)).flush(NatsLifecycleListener.CONFIRM_TIMEOUT);
      verifyNoInteractions(reconciler);
    } finally {
      gated.stop();
    }
  }

  /** The jnats callback thread is never blocked by subscribing, confirming or reconciling. */
  @Test
  void theConnectionCallbackReturnsAtOnce() throws Exception {
    NatsLifecycleListener gated = gated();
    Connection connection = connection(mock(Dispatcher.class));
    CountDownLatch release = new CountDownLatch(1);
    doAnswer(inv -> {
      release.await(5, TimeUnit.SECONDS);
      return null;
    }).when(connection).flush(NatsLifecycleListener.CONFIRM_TIMEOUT);
    gated.start();
    try {
      long started = System.nanoTime();
      gated.connectionEvent(connection, ConnectionListener.Events.CONNECTED);
      assertThat(Duration.ofNanos(System.nanoTime() - started)).isLessThan(Duration.ofSeconds(1));
      verifyNoInteractions(reconciler);
      release.countDown();
      verify(reconciler, timeout(5000)).request("subscribed");
    } finally {
      gated.stop();
    }
  }

  @Test
  void resubscribedBeforeAnySubscriptionDoesNotReconcile() throws Exception {
    NatsLifecycleListener gated = gated();
    Connection connection = connection(mock(Dispatcher.class));
    gated.start();
    try {
      // A first connect that needed retries: jnats also reports RESUBSCRIBED (of nothing yet).
      gated.connectionEvent(connection, ConnectionListener.Events.RESUBSCRIBED);
      Thread.sleep(300);
      verifyNoInteractions(reconciler);
      gated.connectionEvent(connection, ConnectionListener.Events.RECONNECTED);
      verify(reconciler, timeout(5000)).request("subscribed");
    } finally {
      gated.stop();
    }
  }

  @Test
  void aStoppedListenerClosesALateConnectionAndDoesNotReconcile() throws Exception {
    NatsLifecycleListener gated = gated();
    Connection connection = connection(mock(Dispatcher.class));
    gated.start();
    gated.stop();
    gated.connectionEvent(connection, ConnectionListener.Events.CONNECTED);
    verify(connection, timeout(1000)).close();
    verifyNoInteractions(reconciler);
  }
}
