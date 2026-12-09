package finos.traderx.cdmservice.lifecycle;

import static org.assertj.core.api.Assertions.assertThat;

import finos.traderx.cdmservice.master.CdmMaster;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.BooleanSupplier;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

/**
 * Scheduling of the reconciliation passes (Ruling R79): triggers are coalesced, passes are
 * serialised, a trigger received during a run causes exactly one more run, a failed pass is
 * retried with bounded backoff from where it failed, and nothing runs before the masters are
 * ready. The passes themselves (idempotency, documents stored) are tested in
 * {@link SeedTradeBackfillTest}.
 */
class LifecycleReconcilerTest {

  private static final Duration FAST = Duration.ofMillis(20);
  private static final Duration CAP = Duration.ofMillis(80);

  private final List<String> calls = new CopyOnWriteArrayList<>();
  private LifecycleReconciler reconciler;

  @AfterEach
  void stop() {
    if (reconciler != null) {
      reconciler.stop();
    }
  }

  private LifecycleReconciler reconciler(List<LifecycleReconciler.Pass> passes,
      List<CdmMaster> masters) {
    reconciler = new LifecycleReconciler(passes, masters, true, FAST, CAP);
    return reconciler;
  }

  private LifecycleReconciler.Pass recording(String name) {
    return new LifecycleReconciler.Pass(name, () -> calls.add(name));
  }

  private static void await(BooleanSupplier condition) throws InterruptedException {
    Instant deadline = Instant.now().plusSeconds(10);
    while (!condition.getAsBoolean() && Instant.now().isBefore(deadline)) {
      Thread.sleep(10);
    }
    assertThat(condition.getAsBoolean()).as("condition within 10s").isTrue();
  }

  @Test
  void aTriggerRunsEveryPassOnceInOrder() throws Exception {
    LifecycleReconciler r = reconciler(List.of(recording("a"), recording("b"), recording("c")),
        List.of(() -> true));
    r.request("subscribed");
    await(() -> r.status().completedRuns() == 1);
    assertThat(calls).containsExactly("a", "b", "c");
    LifecycleReconciler.Status status = r.status();
    assertThat(status.state()).isEqualTo("idle");
    assertThat(status.lastTrigger()).isEqualTo("subscribed");
    assertThat(status.lastCompletedAt()).isNotNull();
    assertThat(status.lastFailure()).isNull();
    assertThat(status.consecutiveFailures()).isZero();
    assertThat(r.startupStatus().complete()).isTrue();
  }

  @Test
  void nothingRunsBeforeTheMastersAreReady() throws Exception {
    AtomicBoolean ready = new AtomicBoolean(false);
    LifecycleReconciler r = reconciler(List.of(recording("a")), List.of(ready::get));
    r.request("subscribed");
    Thread.sleep(300);
    assertThat(calls).isEmpty();
    assertThat(r.status().state()).isEqualTo("waiting");
    assertThat(r.startupStatus().complete()).isFalse();
    ready.set(true);
    await(() -> r.status().completedRuns() == 1);
    assertThat(calls).containsExactly("a");
  }

  @Test
  void triggersDuringARunAreCoalescedIntoOneMoreRun() throws Exception {
    CountDownLatch entered = new CountDownLatch(1);
    CountDownLatch release = new CountDownLatch(1);
    AtomicInteger runs = new AtomicInteger();
    AtomicInteger concurrent = new AtomicInteger();
    AtomicInteger maxConcurrent = new AtomicInteger();
    LifecycleReconciler.Pass blocking = new LifecycleReconciler.Pass("blocking", () -> {
      int now = concurrent.incrementAndGet();
      maxConcurrent.accumulateAndGet(now, Math::max);
      try {
        if (runs.incrementAndGet() == 1) {
          entered.countDown();
          release.await(5, TimeUnit.SECONDS);
        }
      } catch (InterruptedException e) {
        Thread.currentThread().interrupt();
      } finally {
        concurrent.decrementAndGet();
      }
    });
    LifecycleReconciler r = reconciler(List.of(blocking), List.of(() -> true));
    r.request("subscribed");
    assertThat(entered.await(5, TimeUnit.SECONDS)).isTrue();
    assertThat(r.status().state()).isEqualTo("running");
    for (int i = 0; i < 5; i++) {
      r.request("reconnected"); // received while the first run is active: none may be lost
    }
    release.countDown();
    await(() -> r.status().completedRuns() == 2);
    Thread.sleep(200);
    assertThat(runs.get()).as("one run, then exactly one coalesced run").isEqualTo(2);
    assertThat(maxConcurrent.get()).as("passes never overlap").isEqualTo(1);
    assertThat(r.status().requested()).isEqualTo(6);
    assertThat(r.status().lastTrigger()).isEqualTo("reconnected");
  }

  @Test
  void triggersWhileIdleBeforeTheRunStartsAreCoalesced() throws Exception {
    AtomicBoolean ready = new AtomicBoolean(false);
    LifecycleReconciler r = reconciler(List.of(recording("a")), List.of(ready::get));
    r.request("subscribed");
    r.request("reconnected");
    r.request("reconnected");
    ready.set(true);
    await(() -> r.status().completedRuns() >= 1);
    Thread.sleep(200);
    assertThat(calls).containsExactly("a");
    assertThat(r.status().completedRuns()).isEqualTo(1);
  }

  @Test
  void aFailedPassIsRetriedWithBackoffFromWhereItFailed() throws Exception {
    AtomicInteger flakyCalls = new AtomicInteger();
    LifecycleReconciler.Pass flaky = new LifecycleReconciler.Pass("flaky", () -> {
      calls.add("flaky");
      if (flakyCalls.incrementAndGet() <= 3) {
        throw new IllegalStateException("order matcher unreachable");
      }
    });
    LifecycleReconciler r = reconciler(List.of(recording("a"), flaky, recording("c")),
        List.of(() -> true));
    r.request("subscribed");
    // The worker publishes the counter and failure detail separately.
    await(() -> r.status().consecutiveFailures() >= 1 && r.status().lastFailure() != null);
    LifecycleReconciler.Status failing = r.status();
    assertThat(failing.lastFailure()).contains("flaky").contains("order matcher unreachable");
    assertThat(r.startupStatus().directTrades()).isEqualTo("running");
    await(() -> r.status().completedRuns() == 1);
    assertThat(calls).as("the completed pass is not repeated on retry")
        .containsExactly("a", "flaky", "flaky", "flaky", "flaky", "c");
    LifecycleReconciler.Status done = r.status();
    assertThat(done.consecutiveFailures()).isZero();
    assertThat(done.lastFailure()).as("the last failure stays visible")
        .contains("order matcher unreachable");
    assertThat(done.state()).isEqualTo("idle");
  }

  @Test
  void aTriggerDuringBackoffRestartsFromTheFirstPass() throws Exception {
    AtomicInteger flakyCalls = new AtomicInteger();
    CountDownLatch failedOnce = new CountDownLatch(1);
    LifecycleReconciler.Pass flaky = new LifecycleReconciler.Pass("flaky", () -> {
      calls.add("flaky");
      if (flakyCalls.incrementAndGet() == 1) {
        failedOnce.countDown();
        throw new IllegalStateException("down");
      }
    });
    reconciler = new LifecycleReconciler(List.of(recording("a"), flaky),
        List.of(() -> true), true, Duration.ofMillis(400), Duration.ofMillis(400));
    LifecycleReconciler r = reconciler;
    r.request("subscribed");
    assertThat(failedOnce.await(5, TimeUnit.SECONDS)).isTrue();
    await(() -> "retrying".equals(r.status().state()));
    r.request("reconnected"); // new events may have been missed: every pass runs again
    await(() -> r.status().completedRuns() == 1);
    Thread.sleep(600);
    assertThat(calls).containsExactly("a", "flaky", "a", "flaky");
    assertThat(r.status().completedRuns()).isEqualTo(1);
  }

  @Test
  void startupStatusReportsEachPassDoneOnceItHasCompleted() throws Exception {
    CountDownLatch release = new CountDownLatch(1);
    LifecycleReconciler.Pass blocking = new LifecycleReconciler.Pass("orderFills", () -> {
      try {
        release.await(5, TimeUnit.SECONDS);
      } catch (InterruptedException e) {
        Thread.currentThread().interrupt();
      }
    });
    LifecycleReconciler r = reconciler(List.of(recording("directTrades"),
        recording("openOrders"), blocking, recording("canceledOrders")), List.of(() -> true));
    r.request("subscribed");
    await(() -> "done".equals(r.startupStatus().openOrders()));
    SeedTradeBackfill.Status mid = r.startupStatus();
    assertThat(mid.directTrades()).isEqualTo("done");
    assertThat(mid.orderFills()).isEqualTo("running");
    assertThat(mid.complete()).isFalse();
    release.countDown();
    await(() -> r.startupStatus().complete());
  }

  @Test
  void disabledReconcilerNeverRuns() throws Exception {
    reconciler = new LifecycleReconciler(List.of(recording("a")), List.of(() -> true), false,
        FAST, CAP);
    reconciler.request("subscribed");
    Thread.sleep(200);
    assertThat(calls).isEmpty();
    assertThat(reconciler.status().state()).isEqualTo("disabled");
    assertThat(reconciler.startupStatus()).isEqualTo(SeedTradeBackfill.Status.DISABLED);
  }

  @Test
  void stoppedReconcilerIgnoresTriggers() throws Exception {
    LifecycleReconciler r = reconciler(List.of(recording("a")), List.of(() -> true));
    r.stop();
    r.request("reconnected");
    Thread.sleep(200);
    assertThat(calls).isEmpty();
  }
}
