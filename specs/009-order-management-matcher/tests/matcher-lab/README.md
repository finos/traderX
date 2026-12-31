# Can an agent change the fill rule safely?

This is the first [#561](https://github.com/finos/traderX/issues/561) experiment
under [Monorepo Evolution](https://github.com/finos/traderX/issues/554).
It isolates **one automatic fill** after eligibility has been determined.
No database, broker, network or UI participates. This directory stays in
the spec repository and adds no dependencies to the generated services.

## Predict the result

An eligible order has 1,001 shares left. The threshold is 1,000. Will a
test that only checks the total quantity detect a fill of one share?

For [FR-01309](../../spec.md), fill the entire remainder **below** the
threshold. Otherwise fill half rounded up. The correct split is 501 filled
and 500 left. A one-share fill also conserves quantity, as do many other
wrong answers. On a split, the fill must equal the new remainder or exceed
it by exactly one. The [Rust harness](rust/README.md) uses this relationship
to check the implementation without repeating its division formula.

## Repeat the comparison

From the repository root, start with Python 3 and a Java 21 JDK.

```sh
cd specs/009-order-management-matcher/tests/matcher-lab
python3 -B test_check.py
python3 -B java/test_run.py
python3 -B check.py python3 java/run.py --ceil-div
python3 -B check.py python3 java/run.py
```

The last command deliberately measures the checked-in rule. At the
revision below it exits **1** with a counterexample. The preceding
`--ceil-div` experiment changes only the rounding expression in a temporary
Java probe. See [Java](java/README.md) for the extraction boundary.

To add another implementation, run `python3 check.py COMMAND [ARG ...]`.
The runner starts one process, sends a batch to standard input and reads
one decimal fill per line in order. Each input line is `remaining threshold`
with one space and two integers from 1 through 2,147,483,647. Diagnostics
belong on stderr. The JSON report includes the case count, mismatch count
and up to five examples. Exit codes are 0 for agreement, 1 for a wrong
answer and 2 for an unusable result, such as a truncated batch.

```sh
out="$(mktemp -d)"
rustc --edition=2021 -O rust/fill.rs -o "$out/fill"
python3 -B check.py "$out/fill"
```

See [Rust and Kani](rust/README.md) for the proof and mutation exercise
and [MoonBit](moonbit/README.md) for its JavaScript build and Node adapter.

## First observations

The runner checks 8,327 distinct pairs. It exhausts 1–64 on both axes,
crosses selected boundaries and adds deterministic samples including
equal quantities and thresholds. Reviewed examples in `test_check.py`
check the unbounded Python oracle. The 009 calculation is identical at
`a013336` and `cf934b1`.

| Calculation | Mismatches | Interpretation |
| --- | ---: | --- |
| 009 Java expression, OpenJDK 21.0.13 | 12 | All 12 sampled thresholds at the maximum remaining quantity |
| Same Java probe with `Math.ceilDiv` | 0 | Changing the arithmetic alone removed the observed discrepancy |
| Rust 1.101.0 | 0 | Kani also checked the rule over the full input domain |
| MoonBit compiled to JavaScript, Node 24.22.3 | 0 | The compiled function passed through the same protocol |

At 2,147,483,647 shares the addition in `(remaining + 1) / 2` overflows
a Java `int`. The minimum guard gives 1 instead of 1,073,741,824. The
[Java fixture](java/README.md) also reproduced the result on the first
price tick of a limit order with mocked dependencies. Live order entry
and booking still need separate checks.

**Try to fool the check.** Change the threshold comparison to inclusive,
round down, or return one share on a split. In separate Rust builds these
edits failed 2,120, 2,608 and 5,195 cases respectively. Kani rejected all
three under the full contract. Under just the bounds and conservation
checks the one-share mutation passed. A reviewer still needs to validate
the business rule used in the proof.

## Which approach deserves more work?

- A small Java change is sufficient to address this arithmetic example.
  Verified Rust adds a check for every in-domain pair. MoonBit demonstrates
  a portable rule behind a small adapter. These runs do not rank build
  speed, reviewer effort or agent productivity.
- [Rattle and AnTT](rattle/README.md) separate the cost of trying the
  language from the cost of its full compiler. The [documented bootstrap](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/README.md#building-from-source)
  uses 32 GiB and takes four to six hours on 12 cores. On a 16 GiB host
  the Stage 0 compiler with an empty prelude produced a program that
  passed 4,104 embedded checks. AnTT checked a separate arithmetic model.
  Proving the program's contract still needs a proof-enabled build.
- For a maintenance trial, use fresh agents with the same prompt, budgets
  and independent checks. Ask them to repair a seeded error, then measure
  retries, reviewer interventions and whether the change survives regeneration.
  An implementation exercise by one team cannot answer those questions.
- Before drawing service conclusions, run the [009 conformance pack](../conformance/README.md)
  on a real implementation and test partial fills, cancellation, transaction
  rollback and delivery separately. See the workflow work in
  [PR #555](https://github.com/finos/traderX/pull/555).

## What would change at monorepo scale?

**How much of the rule can the type express?** A small experiment with
TypeScript 5.8.3 in strict mode used the [009 request type](https://github.com/finos/traderX/blob/543daac8e156933c575fcd97d1a7bc1712043421/web-front-end/angular/main/app/model/order.model.ts#L19-L26).
The compiler accepted a LIMIT request with no price. The
[order ticket](https://github.com/finos/traderX/blob/543daac8e156933c575fcd97d1a7bc1712043421/web-front-end/angular/main/app/trade/order-ticket/order-ticket.component.ts#L92-L108)
already checks this at runtime. In a scratch type check, the variant below
rejected the missing price and accepted both a priced LIMIT and a MARKET
without a price. It still accepted zero. Input validation remains essential.

```ts
type Request = Omit<OrderCreateRequest, 'orderType' | 'limitPrice'> & (
  | { orderType: 'MARKET', limitPrice?: number }
  | { orderType: 'LIMIT', limitPrice: number }
)
```

Try to predict who has to review a change and which tests must run. Compare
the prediction against the build graph and the result of a full run.

| Exercise | What to observe |
| --- | --- |
| Change the fill policy while someone edits the blotter | Can both contributors build, test, run and merge independently? Record time to the first relevant test, unrelated rebuilds and any collisions in ports, data or generated files. |
| Add a STOP price to an order | Can the type represent a STOP order without a price? Where is malformed input rejected? Count edits to handwritten contracts, code, migrations and tests separately from regenerated files. |
| Change an event shared by several services | Test old and new producers and consumers together. Record which teams need to coordinate, which builds rerun and whether any change requires a simultaneous rollout. |

Repeat with multiple concurrent pull requests on the same runner budget.
Track queue time, time to merge, review cycles, conflicts and regressions.
A shorter function alone cannot tell us whether a team can ship faster.
For application performance, replay the same order mix and arrival rates
through each running stack. Compare correctly booked orders per second,
tail latency to a visible position, errors, CPU and memory at equal load.
Do not use this lab's process timings as a substitute.
