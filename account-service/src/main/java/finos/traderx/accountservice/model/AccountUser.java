package finos.traderx.accountservice.model;

public class AccountUser {
  private Integer accountId;
  private String username;
  private String cdmRef;

  public Integer getAccountId() {
    return accountId;
  }

  public void setAccountId(Integer accountId) {
    this.accountId = accountId;
  }

  public String getUsername() {
    return username;
  }

  public void setUsername(String username) {
    this.username = username;
  }

  /** Reference of the CDM object this row projects (state 017), e.g. {@code cdm:person:user01}. */
  public String getCdmRef() {
    return cdmRef;
  }

  public void setCdmRef(String cdmRef) {
    this.cdmRef = cdmRef;
  }
}
