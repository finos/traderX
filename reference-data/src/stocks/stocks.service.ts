import { Inject, Injectable, Logger, ServiceUnavailableException } from '@nestjs/common';
import { Stock } from './stock.model';

/** The HTTP client used to call cdm-service (the global fetch; injectable for tests). */
export type CdmFetch = (input: string, init?: RequestInit) => Promise<Response>;
export const CDM_FETCH = Symbol('CDM_FETCH');

const DEFAULT_CDM_SERVICE_URL = 'http://cdm-service:18120';
const DEFAULT_CDM_TIMEOUT_MS = 5000;

/**
 * Stocks are a projection of the CDM security master owned by cdm-service
 * (GET ${CDM_SERVICE_URL}/projections/stocks). The list is read on every request, so the
 * CDM record stays authoritative; when cdm-service is unreachable or answers badly, the
 * /stocks endpoints respond 503 instead of an empty or stale list.
 */
@Injectable()
export class StocksService {
  private readonly logger = new Logger(StocksService.name);
  private readonly projectionsUrl: string;
  private readonly timeoutMs: number;
  private readonly supportedTickers?: Set<string>;
  private readonly maxTickers?: number;

  constructor(@Inject(CDM_FETCH) private readonly fetchFn: CdmFetch) {
    const baseUrl = String(process.env.CDM_SERVICE_URL ?? '').trim() || DEFAULT_CDM_SERVICE_URL;
    this.projectionsUrl = `${baseUrl.replace(/\/+$/, '')}/projections/stocks`;
    this.timeoutMs =
      this.parsePositiveInt(process.env.CDM_SERVICE_TIMEOUT_MS) ?? DEFAULT_CDM_TIMEOUT_MS;
    this.supportedTickers = this.parseSupportedTickers(
      process.env.REFERENCE_DATA_SUPPORTED_TICKERS
    );
    this.maxTickers = this.parsePositiveInt(process.env.REFERENCE_DATA_MAX_TICKERS);
  }

  async findAll(): Promise<Stock[]> {
    const stocks = (await this.fetchProjections()).filter(
      (stock) => !this.supportedTickers || this.supportedTickers.has(stock.ticker)
    );
    return this.maxTickers ? stocks.slice(0, this.maxTickers) : stocks;
  }

  async findByTicker(ticker: string): Promise<Stock | undefined> {
    return (await this.findAll()).find((stock) => stock.ticker === ticker);
  }

  private async fetchProjections(): Promise<Stock[]> {
    let body: unknown;
    try {
      const response = await this.fetchFn(this.projectionsUrl, {
        headers: { accept: 'application/json' },
        signal: AbortSignal.timeout(this.timeoutMs),
      });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      body = await response.json();
    } catch (error) {
      this.logger.warn(`cdm-service stock projections unavailable (${this.projectionsUrl}): ${error}`);
      throw new ServiceUnavailableException('Reference data unavailable: CDM service unreachable');
    }
    if (!Array.isArray(body)) {
      this.logger.warn(`cdm-service returned a non-list stock projection body (${this.projectionsUrl})`);
      throw new ServiceUnavailableException('Reference data unavailable: bad CDM response');
    }
    return body.filter((item) => this.isProjection(item)).map((item) => this.toStock(item));
  }

  private isProjection(item: unknown): item is Stock {
    const candidate = item as Partial<Stock> | null;
    return (
      typeof candidate?.ticker === 'string' &&
      candidate.ticker.length > 0 &&
      typeof candidate.companyName === 'string'
    );
  }

  private toStock(projection: Stock): Stock {
    const stock: Stock = { ticker: projection.ticker, companyName: projection.companyName };
    if (typeof projection.cdmRef === 'string' && projection.cdmRef.length > 0) {
      stock.cdmRef = projection.cdmRef;
    }
    return stock;
  }

  private parseSupportedTickers(input?: string): Set<string> | undefined {
    const raw = String(input ?? '').trim();
    if (!raw) {
      return undefined;
    }
    const tickers = raw
      .split(',')
      .map((ticker) => ticker.trim().toUpperCase())
      .filter(Boolean);
    if (tickers.length === 0) {
      return undefined;
    }
    return new Set(tickers);
  }

  private parsePositiveInt(input?: string): number | undefined {
    const parsed = Number(input);
    if (!Number.isInteger(parsed) || parsed <= 0) {
      return undefined;
    }
    return parsed;
  }
}
