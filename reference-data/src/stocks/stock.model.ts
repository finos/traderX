export interface Stock {
  ticker: string;
  companyName: string;
  /** Reference to the CDM Security this stock is projected from, e.g. cdm:security:IBM. */
  cdmRef?: string;
}
