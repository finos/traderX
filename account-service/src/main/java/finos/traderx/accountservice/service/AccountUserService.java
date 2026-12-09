package finos.traderx.accountservice.service;

import finos.traderx.accountservice.client.CdmServiceClient;
import finos.traderx.accountservice.exceptions.ResourceNotFoundException;
import finos.traderx.accountservice.model.AccountUser;
import java.util.List;
import org.springframework.stereotype.Service;

/**
 * Account users are the persons related (role Trader) to an account's CDM party in cdm-service
 * (state 017); account-service no longer reads or writes the {@code accountusers} table.
 */
@Service
public class AccountUserService {

  private final CdmServiceClient cdmService;

  public AccountUserService(CdmServiceClient cdmService) {
    this.cdmService = cdmService;
  }

  public List<AccountUser> getAllAccountUsers() {
    return cdmService.listAccountUsers(null);
  }

  /** The first user (by username) of the account, as account-service has always answered. */
  public AccountUser getAccountUserById(int id) {
    return cdmService.listAccountUsers(id).stream().findFirst()
        .orElseThrow(() -> new ResourceNotFoundException("AccountUser with id " + id + " not found"));
  }

  public AccountUser upsertAccountUser(AccountUser accountUser) {
    if (accountUser.getAccountId() == null) {
      throw new ResourceNotFoundException("Account with id null not found");
    }
    return cdmService.addAccountUser(accountUser.getAccountId(), accountUser.getUsername())
        .orElseThrow(() -> new ResourceNotFoundException(
            "Account with id " + accountUser.getAccountId() + " not found"));
  }
}
