package finos.traderx.cdmservice.lifecycle;

import finos.traderx.cdmservice.master.CdmMaster;
import jakarta.annotation.PreDestroy;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

/**
 * Runs the idempotent reconciliation passes of {@link SeedTradeBackfill} (direct trades, open
 * matcher orders, order fills, canceled orders) whenever cdm-service may have missed lifecycle
 * events (Ruling R79, gap G9): once its NATS subscriptions are confirmed active after the first
 * connect, and again after every reconnect. 009's subjects are core NATS (no replay), so an event
 * published while cdm-service's connection is down is never delivered; these passes rebuild what
 * it described from the authoritative sources (the {@code trades} table and the matcher).
 *
 * <ul>
 *   <li><b>Off the trading and NATS paths.</b> {@link #request} only records the trigger and
 *       schedules a run on this class's own daemon thread; it never blocks the caller.</li>
 *   <li><b>Coalesced and serialised.</b> One run at a time. Triggers received before a run
 *       starts are merged into it; any trigger received while a run is active causes exactly one
 *       more run after it, so no trigger is lost.</li>
 *   <li><b>Retried.</b> A pass whose source cannot be read (the matcher restarting, the database
 *       unreachable) is retried with doubling backoff up to a cap, from the pass that failed;
 *       a new trigger during the backoff restarts the run from the first pass.</li>
 *   <li><b>Idempotent with live delivery.</b> Every pass goes through the adapter's live paths
 *       and its per-ref lock, and skips what is already in CDM, so a run overlapping live events
 *       for the same trade or order stores each document once.</li>
 *   <li><b>Waits for the masters</b> (Ruling R26), like the listener.</li>
 * </ul>
 *
 * <p>Without the NATS listener ({@code cdm.lifecycle.nats.enabled=false}) nothing would trigger
 * a run, so one run is requested at startup instead. Rejected order requests ({@code
 * /orders/rejected}) have no durable source and are not recovered: a rejection published during a
 * disconnect is missing from CDM (a stated limitation).
 */
@Component
public class LifecycleReconciler {

  /** One named, idempotent pass; throws if its source cannot be read. */
  public record Pass(String name, Runnable body) {
  }

  /**
   * Reconciliation progress, separate from reference-data (master) readiness: {@code state} is
   * {@code disabled}, {@code idle}, {@code scheduled}, {@code waiting} (for the masters),
   * {@code running} or {@code retrying}; {@code requested} counts triggers and
   * {@code completedRuns} runs in which every pass completed.
   */
  public record Status(String state, long requested, long completedRuns, String lastTrigger,
      String lastCompletedAt, String lastFailure, int consecutiveFailures) {
  }

  private static final Logger log = LoggerFactory.getLogger(LifecycleReconciler.class);
  private static final Duration MASTER_POLL = Duration.ofSeconds(1);

  private final List<Pass> passes;
  private final List<CdmMaster> masters;
  private final boolean enabled;
  private final Duration initialDelay;
  private final Duration maxDelay;
  private final ScheduledExecutorService executor;
  private final boolean runAtStartup;

  /** A trigger not yet consumed by a run. */
  private final AtomicBoolean dirty = new AtomicBoolean();
  /** A run is scheduled, waiting, running or in backoff: only one drain loop exists at a time. */
  private final AtomicBoolean active = new AtomicBoolean();
  private final AtomicLong requested = new AtomicLong();
  private final AtomicLong completedRuns = new AtomicLong();
  private final Set<String> passesEverCompleted = ConcurrentHashMap.newKeySet();
  private volatile String state;
  private volatile String lastTrigger;
  private volatile Instant lastCompletedAt;
  private volatile String lastFailure;
  private volatile int consecutiveFailures;
  private volatile boolean stopped;
  // Touched only on the executor thread.
  private int resumeAt;
  private Duration nextDelay;

  @Autowired
  public LifecycleReconciler(SeedTradeBackfill backfill, List<CdmMaster> masters,
      @Value("${cdm.lifecycle.backfill.enabled:true}") boolean enabled,
      @Value("${cdm.lifecycle.nats.enabled:false}") boolean natsEnabled) {
    this(List.of(
        new Pass("directTrades", backfill::backfill),
        new Pass("openOrders", backfill::backfillOpenOrders),
        new Pass("orderFills", backfill::backfillOrderFills),
        new Pass("canceledOrders", backfill::backfillCanceledOrders)),
        masters, enabled, Duration.ofSeconds(1), Duration.ofSeconds(30), !natsEnabled);
  }

  LifecycleReconciler(List<Pass> passes, List<CdmMaster> masters, boolean enabled,
      Duration initialDelay, Duration maxDelay) {
    this(passes, masters, enabled, initialDelay, maxDelay, false);
  }

  private LifecycleReconciler(List<Pass> passes, List<CdmMaster> masters, boolean enabled,
      Duration initialDelay, Duration maxDelay, boolean runAtStartup) {
    this.passes = List.copyOf(passes);
    this.masters = List.copyOf(masters);
    this.enabled = enabled;
    this.initialDelay = initialDelay;
    this.maxDelay = maxDelay;
    this.nextDelay = initialDelay;
    this.runAtStartup = runAtStartup;
    this.state = enabled ? "idle" : "disabled";
    this.executor = Executors.newSingleThreadScheduledExecutor(r -> {
      Thread thread = new Thread(r, "cdm-reconcile");
      thread.setDaemon(true);
      return thread;
    });
  }

  /** Without the NATS listener, nothing else triggers a run: run once at startup. */
  @EventListener(ApplicationReadyEvent.class)
  public void onApplicationReady() {
    if (runAtStartup) {
      request("startup");
    }
  }

  /**
   * Asks for a reconciliation run because events may have been missed ({@code trigger} names
   * why, e.g. {@code subscribed} or {@code reconnected}). Returns at once; never throws.
   */
  public void request(String trigger) {
    requested.incrementAndGet();
    lastTrigger = trigger;
    if (!enabled || stopped) {
      return;
    }
    dirty.set(true);
    kick();
  }

  private void kick() {
    if (active.compareAndSet(false, true)) {
      if ("idle".equals(state)) {
        state = "scheduled";
      }
      submit(this::drain, Duration.ZERO);
    }
  }

  private void submit(Runnable task, Duration delay) {
    try {
      executor.schedule(task, delay.toMillis(), TimeUnit.MILLISECONDS);
    } catch (RejectedExecutionException e) {
      active.set(false); // stopped
    }
  }

  /** The one drain loop: runs every pass, retries failures, and repeats while triggers arrive. */
  private void drain() {
    if (stopped) {
      return;
    }
    if (!masters.stream().allMatch(CdmMaster::isReady)) {
      state = "waiting";
      submit(this::drain, MASTER_POLL.compareTo(maxDelay) < 0 ? MASTER_POLL : maxDelay);
      return;
    }
    boolean fresh = dirty.getAndSet(false);
    int start = fresh ? 0 : resumeAt;
    state = "running";
    for (int i = start; i < passes.size(); i++) {
      Pass pass = passes.get(i);
      try {
        pass.body().run();
        passesEverCompleted.add(pass.name());
      } catch (RuntimeException e) {
        resumeAt = i;
        consecutiveFailures++;
        lastFailure = pass.name() + ": " + e;
        state = "retrying";
        Duration delay = nextDelay;
        Duration doubled = nextDelay.multipliedBy(2);
        nextDelay = doubled.compareTo(maxDelay) > 0 ? maxDelay : doubled;
        // Expected while the matcher starts: one line at WARN, the stack at DEBUG.
        log.warn("CDM reconciliation pass {} failed ({}); retrying in {} ms", pass.name(),
            e.toString(), delay.toMillis());
        log.debug("CDM reconciliation pass {} failure", pass.name(), e);
        submit(this::drain, delay);
        return;
      }
    }
    resumeAt = 0;
    nextDelay = initialDelay;
    consecutiveFailures = 0;
    lastCompletedAt = Instant.now();
    boolean again = dirty.get(); // a trigger arrived during the run
    state = again ? "scheduled" : "idle"; // before the count, so a reader never sees it stale
    long runs = completedRuns.incrementAndGet();
    log.info("CDM reconciliation run {} complete (last trigger: {})", runs, lastTrigger);
    if (again) {
      submit(this::drain, Duration.ZERO);
      return;
    }
    active.set(false);
    // A trigger that set dirty after the check above but saw active=true must not be lost.
    if (dirty.get() && !stopped) {
      kick();
    }
  }

  /** Reconciliation progress (for {@code /cdm/validation-summary}). */
  public Status status() {
    Instant completed = lastCompletedAt;
    return new Status(stopped && enabled ? "stopped" : state, requested.get(),
        completedRuns.get(), lastTrigger, completed == null ? null : completed.toString(),
        lastFailure, consecutiveFailures);
  }

  /**
   * The startup progress of each pass, {@code done} once it has completed at least once
   * (callers wait for {@link SeedTradeBackfill.Status#complete()} before taking a baseline).
   */
  public SeedTradeBackfill.Status startupStatus() {
    if (!enabled) {
      return SeedTradeBackfill.Status.DISABLED;
    }
    return new SeedTradeBackfill.Status(progress("directTrades"), progress("openOrders"),
        progress("orderFills"), progress("canceledOrders"));
  }

  private String progress(String pass) {
    boolean known = passes.stream().anyMatch(p -> p.name().equals(pass));
    boolean done = known ? passesEverCompleted.contains(pass) : completedRuns.get() > 0;
    return done ? "done" : "running";
  }

  @PreDestroy
  public void stop() {
    stopped = true;
    executor.shutdownNow();
  }
}
