export interface Account {
    id: number;
    displayName: string;
    /** Reference of the CDM Party this account projects (state 017), e.g. cdm:party:22214. */
    cdmRef?: string;
    /** cdmRef of the TraderX subsidiary servicing the account (state 017: CDM account.servicingParty). */
    servicingPartyRef?: string;
    /** Name of that subsidiary, e.g. TraderX NYC: the dealer the client trades with. */
    servicingPartyName?: string;
}
