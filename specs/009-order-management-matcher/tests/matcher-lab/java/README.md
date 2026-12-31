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

## Can the matcher take this path?

In a disposable copy of the [009 test fixture](https://github.com/finos/traderX/blob/543daac8e156933c575fcd97d1a7bc1712043421/order-matcher/src/test/java/finos/traderx/ordermatcher/service/OrderMatcherBehaviorTest.java),
add this test inside `OrderMatcherBehaviorTest`. Run that class before
and after substituting the ceiling division in the scratch matcher.

```java
@Test
void largestLimitUsesRoundedHalfOnFirstTick() {
    OrderCreateRequest request = request(OrderType.LIMIT, OrderSide.Buy);
    request.setLimitPrice(new BigDecimal("100"));
    request.setQuantity(Integer.MAX_VALUE);
    OrderResponse order = service.createOrder(request);
    assertEquals(Integer.MAX_VALUE, order.getRemainingQuantity());
    verifyNoInteractions(tradeClient);
    service.onPriceTick("IBM", new BigDecimal("99"));
    OrderResponse after = service.getOrder(order.getOrderId());
    ArgumentCaptor<Map> payload = ArgumentCaptor.forClass(Map.class);
    verify(tradeClient).postForEntity(eq("http://trade"), payload.capture(), eq(Map.class));
    assertAll(
        () -> assertEquals(OrderStatus.PARTIALLY_FILLED, after.getStatus()),
        () -> assertEquals(1073741824, payload.getValue().get("quantity")),
        () -> assertEquals(1073741824, after.getLastFillQuantity()),
        () -> assertEquals(1073741823, after.getRemainingQuantity())
    );
}
```

With Java 21, JUnit Platform Console 6.0.3 and Mockito 5.20.0, the
unmodified service accepted the order and submitted **one** share to
the mock trade client. All eight existing tests passed and this test
failed. After changing just the division, all nine tests passed.

The repository, publisher and HTTP client were mocked. This checks the
service method and outgoing payload. Live ingress, persistence, concurrent
ticks and booking remain open. See the [service conformance pack](../../conformance/README.md)
for the separate runtime checks.
