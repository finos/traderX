package finos.traderx.accountservice.service;

import finos.traderx.accountservice.client.CdmServiceClient;
import finos.traderx.accountservice.exceptions.ResourceNotFoundException;
import finos.traderx.accountservice.model.Account;
import java.util.List;
import org.springframework.stereotype.Service;

/**
 * Accounts are CDM parties in cdm-service (state 017). Reads and writes go through
 * {@link CdmServiceClient}; account-service no longer reads or writes the {@code accounts}
 * table (cdm-service keeps that row as the foreign-key anchor for trades and positions).
 */
@Service
public class AccountService {

  private final CdmServiceClient cdmService;

  public AccountService(CdmServiceClient cdmService) {
    this.cdmService = cdmService;
  }

  public List<Account> getAllAccount() {
    return cdmService.listAccounts();
  }

  public Account getAccountById(int id) {
    return cdmService.findAccount(id)
        .orElseThrow(() -> new ResourceNotFoundException("Account with id " + id + " not found"));
  }

  /** No id (or id <= 0): a new account with the next sequence id; else update or create it. */
  public Account upsertAccount(Account account) {
    Integer accountId = account.getId();
    return accountId == null || accountId <= 0
        ? cdmService.createAccount(account.getDisplayName())
        : cdmService.upsertAccount(accountId, account.getDisplayName());
  }
}
