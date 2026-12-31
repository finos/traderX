package finos.traderx.accountservice.model;

import com.fasterxml.jackson.annotation.JsonInclude;

public class Account {
  private Integer id;
  private String displayName;
  private String cdmRef;
  @JsonInclude(JsonInclude.Include.NON_NULL)
  private String servicingPartyRef;
  @JsonInclude(JsonInclude.Include.NON_NULL)
  private String servicingPartyName;

  public Integer getId() {
    return id;
  }

  public void setId(Integer id) {
    this.id = id;
  }

  public String getDisplayName() {
    return displayName;
  }

  public void setDisplayName(String displayName) {
    this.displayName = displayName;
  }

  /** Reference of the CDM object this row projects (state 017), e.g. {@code cdm:party:22214}. */
  public String getCdmRef() {
    return cdmRef;
  }

  public void setCdmRef(String cdmRef) {
    this.cdmRef = cdmRef;
  }

  /**
   * cdmRef of the TraderX subsidiary that services the account and trades with it as dealer
   * (state 017: the CDM Party's {@code account.servicingParty}), e.g.
   * {@code cdm:party:traderx-nyc}. Omitted when there is none.
   */
  public String getServicingPartyRef() {
    return servicingPartyRef;
  }

  public void setServicingPartyRef(String servicingPartyRef) {
    this.servicingPartyRef = servicingPartyRef;
  }

  /** Name of the servicing subsidiary (state 017), e.g. {@code TraderX NYC}. Omitted when there is none. */
  public String getServicingPartyName() {
    return servicingPartyName;
  }

  public void setServicingPartyName(String servicingPartyName) {
    this.servicingPartyName = servicingPartyName;
  }
}
