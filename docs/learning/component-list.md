# Component List

State: `017-cdm-lifecycle-mapping`

| ID | Label | Kind | Description |
| --- | --- | --- | --- |
| `developer` | Developer / Trader | actor | Uses the TraderX UI (including the CDM view) and REST APIs through the ingress. |
| `cdm_consumer` | External CDM Consumer | actor | Any client reading CDM over /cdm-service/ REST or the cdm.* NATS subjects. |
| `ingress` | NGINX Ingress | service | Single origin on :8080; adds the /cdm-service/ route in this state. |
| `trade_ui` | Angular Trade UI | service | Trade and order tickets, blotters with CDM links, admin tab and the new CDM view (/cdm). |
| `account_service` | Account Service | service | Accounts and account users as projections of CDM Party objects (+ cdmRef); writes go through cdm-service. |
| `people_service` | People Service | service | Person directory as a projection of CDM NaturalPerson objects (+ cdmRef). |
| `reference_data` | Reference Data | service | Stocks as projections of CDM Security objects (+ cdmRef). |
| `trade_service` | Trade Service | service | Validates trades against account/reference data and passes the optional orderId to /trades. |
| `order_matcher` | Order Matcher | service | Order lifecycle (+ filledQuantity, canceledQuantity, cdmRef), fills with orderId, rejected requests on /orders/rejected, partial force-fill. |
| `trade_processor` | Trade Processor | service | Books trades and positions; publishes each committed trade on /trades/booked. |
| `position_service` | Position Service | service | Positions (+ cdmRef) and trades from the shared database. |
| `cdm_service` | CDM Service | service | Java 21 / Spring Boot / cdm-java 7.8.0. Party, person and security masters; lifecycle adapter (NATS -> WorkflowStep, BusinessEvent, TradeState); CDM validation; lineage, resolve, positions and diagnostics APIs; publishes cdm.* subjects. |
| `nats` | NATS Broker | service | Pricing, trade, position and order subjects plus /trades/booked, /orders/rejected and cdm.workflow, cdm.events, cdm.tradestate. |
| `postgres` | Postgres | datastore | Shared database: 009 tables (trades.orderid, orderbook.canceledquantity added) plus cdm_documents, cdm_pending_trades, cdm_pending_cancels, cdm_lifecycle_failures. |
| `price_publisher` | Price Publisher | service | Market prices for the matcher and UI (unchanged). |
| `observability` | Observability (Prometheus, Grafana, Loki, Tempo) | boundary | Inherited LGTM stack; Prometheus scrapes cdm-service and blackbox probes its /health. |
