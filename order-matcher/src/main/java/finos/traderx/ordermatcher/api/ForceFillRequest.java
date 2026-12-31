package finos.traderx.ordermatcher.api;

/** Optional body of {@code POST /orders/{orderId}/force-fill} (state 017, additive). */
public class ForceFillRequest {
    private Integer quantity;

    public Integer getQuantity() {
        return quantity;
    }

    public void setQuantity(Integer quantity) {
        this.quantity = quantity;
    }
}
