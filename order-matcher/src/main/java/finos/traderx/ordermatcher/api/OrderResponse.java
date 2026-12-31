package finos.traderx.ordermatcher.api;

import finos.traderx.ordermatcher.model.OrderRecord;
import finos.traderx.ordermatcher.model.OrderSide;
import finos.traderx.ordermatcher.model.OrderStatus;
import finos.traderx.ordermatcher.model.OrderType;

import java.math.BigDecimal;
import java.time.Instant;

public class OrderResponse {
    private String orderId;
    private Integer accountId;
    private String security;
    private OrderSide side;
    private Integer quantity;
    private Integer remainingQuantity;
    private OrderType orderType;
    private BigDecimal limitPrice;
    private OrderStatus status;
    private Instant createdAt;
    private Instant updatedAt;
    private BigDecimal lastExecutionPrice;
    private Integer lastFillQuantity;
    private BigDecimal marketPrice;
    private Integer filledQuantity;
    private Integer canceledQuantity;

    public static OrderResponse from(OrderRecord order, BigDecimal marketPrice) {
        OrderResponse response = new OrderResponse();
        response.orderId = order.getOrderId();
        response.accountId = order.getAccountId();
        response.security = order.getSecurity();
        response.side = order.getSide();
        response.quantity = order.getQuantity();
        response.remainingQuantity = order.getRemainingQuantity();
        response.orderType = order.getOrderType();
        response.limitPrice = order.getLimitPrice();
        response.status = order.getStatus();
        response.createdAt = order.getCreatedAt();
        response.updatedAt = order.getUpdatedAt();
        response.lastExecutionPrice = order.getLastExecutionPrice();
        response.lastFillQuantity = order.getLastFillQuantity();
        response.marketPrice = marketPrice;
        // State 017 (additive): shares executed, and on CANCELED the remainder that was canceled
        // (remainingQuantity is 0 once canceled, so it no longer tells how much was filled).
        Integer canceled = order.getStatus() == OrderStatus.CANCELED ? order.getCanceledQuantity() : null;
        if (order.getQuantity() != null && order.getRemainingQuantity() != null) {
            response.filledQuantity = order.getQuantity() - order.getRemainingQuantity()
                - (canceled == null ? 0 : canceled);
        }
        response.canceledQuantity = canceled;
        return response;
    }

    public String getOrderId() {
        return orderId;
    }

    public Integer getAccountId() {
        return accountId;
    }

    public String getSecurity() {
        return security;
    }

    public OrderSide getSide() {
        return side;
    }

    public Integer getQuantity() {
        return quantity;
    }

    public Integer getRemainingQuantity() {
        return remainingQuantity;
    }

    public OrderType getOrderType() {
        return orderType != null ? orderType : OrderType.LIMIT;
    }

    public void setOrderType(OrderType orderType) {
        this.orderType = orderType;
    }

    public BigDecimal getLimitPrice() {
        return limitPrice;
    }

    public OrderStatus getStatus() {
        return status;
    }

    public Instant getCreatedAt() {
        return createdAt;
    }

    public Instant getUpdatedAt() {
        return updatedAt;
    }

    public BigDecimal getLastExecutionPrice() {
        return lastExecutionPrice;
    }

    public Integer getLastFillQuantity() {
        return lastFillQuantity;
    }

    public BigDecimal getMarketPrice() {
        return marketPrice;
    }

    /** Shares executed so far (quantity minus the open and the canceled remainder); additive. */
    public Integer getFilledQuantity() {
        return filledQuantity;
    }

    /** Only on CANCELED: the unfilled remainder at the moment of the cancel; additive. */
    public Integer getCanceledQuantity() {
        return canceledQuantity;
    }

    /** Deterministic CDM reference ({@code cdm:order:<orderId>}); additive and optional. */
    public String getCdmRef() {
        return orderId == null ? null : "cdm:order:" + orderId;
    }
}
