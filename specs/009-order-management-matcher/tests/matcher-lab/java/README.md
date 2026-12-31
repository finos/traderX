# State 009 Java calculation

From `tests/matcher-lab/` in the 009 feature pack, use Python 3 and a Java 21
installation with source-file mode (`jdk.compiler`).

```sh
printf '999 1000\n1000 1000\n1001 1000\n1201 1000\n2147483647 1000\n' | python3 java/run.py
```

The adapter executes code from the checkout. Use a trusted revision.
It copies the single `int fillQty` statement from the
[matcher override](https://github.com/finos/traderX/blob/a013336ac156859eedaf20d6cfa263baaf7dae99/specs/009-order-management-matcher/generation/runtime-overrides/order-matcher/src/main/java/finos/traderx/ordermatcher/service/OrderMatcherService.java#L305-L320)
inside `tryAutoFill` into a temporary Java source file. It checks the enclosing
method, integer declarations and adjacent statements before compiling the
probe once per batch. If the structure changes, review the adapter alongside
the matcher. Elapsed time includes Java startup and compilation.

On `a013336` with OpenJDK 21.0.13 the output was `999, 500, 501, 601, 1`
(one value per line). The last case should fill **1,073,741,824** shares.
Adding one to `Integer.MAX_VALUE` wraps to a negative value before division,
so the minimum of one share takes effect. The adapter preserves this discrepancy.

To isolate the effect of rounding, compare the original probe with a second
run using `--ceil-div`. The option substitutes `Math.ceilDiv(remaining, 2)` for
`(remaining + 1) / 2` only in the temporary Java source. It fails if the
original expression cannot be identified uniquely. The matcher stays unchanged.

```sh
python3 -B java/test_run.py
python3 -B check.py python3 java/run.py             # historical mismatch, exit 1
python3 -B check.py python3 java/run.py --ceil-div  # experimental control, exit 0
```

This observation is limited to arithmetic after eligibility is assumed.
It says nothing about whether an order of that size reaches the matcher,
or about concurrent updates, persistence or booking. Use the
[service conformance pack](../../conformance/README.md) for its separate
runtime guarantees.
