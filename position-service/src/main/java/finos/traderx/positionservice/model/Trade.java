package finos.traderx.positionservice.model;

import java.math.BigDecimal;
import java.util.Date;

public class Trade {
  private String id;
  private Integer accountId;
  private String security;
  private String side;
  private String state;
  private Integer quantity;
  private BigDecimal price;
  private Date updated;
  private Date created;

  public String getId() {
    return id;
  }

  public void setId(String id) {
    this.id = id;
  }

  public Integer getAccountId() {
    return accountId;
  }

  public void setAccountId(Integer accountId) {
    this.accountId = accountId;
  }

  public String getSecurity() {
    return security;
  }

  public void setSecurity(String security) {
    this.security = security;
  }

  public String getSide() {
    return side;
  }

  public void setSide(String side) {
    this.side = side;
  }

  public String getState() {
    return state;
  }

  public void setState(String state) {
    this.state = state;
  }

  public Integer getQuantity() {
    return quantity;
  }

  public void setQuantity(Integer quantity) {
    this.quantity = quantity;
  }

  public BigDecimal getPrice() {
    return price;
  }

  public void setPrice(BigDecimal price) {
    this.price = price;
  }

  public Date getUpdated() {
    return updated;
  }

  public void setUpdated(Date updated) {
    this.updated = updated;
  }

  public Date getCreated() {
    return created;
  }

  public void setCreated(Date created) {
    this.created = created;
  }

  /**
   * State 017: the trade's CDM reference, {@code cdm:trade:<id>} (derived from the id, not
   * stored). It resolves at cdm-service {@code /cdm/resolve/{cdmRef}} once the trade is in CDM.
   * Optional and additive: {@code null} without an id.
   */
  public String getCdmRef() {
    return id == null ? null : "cdm:trade:" + id;
  }
}
