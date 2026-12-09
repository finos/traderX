# Reference-Data (Spec-First Generated)

This component is synthesized from the TraderSpec Spec Kit manifest for the baseline pre-containerized runtime.

## Run

```bash
npm install
npm run start
```

## Runtime Contract

- Default port: `18085` via `REFERENCE_DATA_SERVICE_PORT`
- CORS allowlist: `CORS_ALLOWED_ORIGINS` (default `*`)
- Stocks: projected from the CDM security master in cdm-service, read from
  `${CDM_SERVICE_URL}/projections/stocks` (default `http://cdm-service:18120`, timeout
  `CDM_SERVICE_TIMEOUT_MS`, default 5000). `/stocks` and `/stocks/{ticker}` respond 503 when
  cdm-service is unavailable. Each stock carries an optional `cdmRef` (e.g. `cdm:security:IBM`).
- Filters: `REFERENCE_DATA_SUPPORTED_TICKERS`, `REFERENCE_DATA_MAX_TICKERS` (unchanged).
- `data/s-and-p-500-companies.csv` is no longer read at runtime; cdm-service seeds from its copy.
