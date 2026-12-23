# Component Diagram

State: `017-cdm-lifecycle-mapping`

```mermaid
flowchart LR
  developer["Developer / Trader"]
  cdm_consumer["External CDM Consumer"]
  ingress["NGINX Ingress"]
  trade_ui["Angular Trade UI"]
  account_service["Account Service"]
  people_service["People Service"]
  reference_data["Reference Data"]
  trade_service["Trade Service"]
  order_matcher["Order Matcher"]
  trade_processor["Trade Processor"]
  position_service["Position Service"]
  cdm_service["CDM Service"]
  nats["NATS Broker"]
  postgres["Postgres"]
  price_publisher["Price Publisher"]
  observability["Observability (Prometheus, Grafana, Loki, Tempo)"]

  developer -->|UI and REST| ingress
  cdm_consumer -->|/cdm-service/ REST| ingress
  cdm_consumer -->|Subscribes cdm.*| nats
  ingress -->|Serves UI| trade_ui
  ingress -->|/cdm-service/| cdm_service
  trade_ui -->|CDM view: lineage, resolve| cdm_service
  trade_ui -->|Orders| order_matcher
  trade_ui -->|Trade ticket| trade_service
  account_service -->|Party projections and writes| cdm_service
  people_service -->|Person projections| cdm_service
  reference_data -->|Security projections| cdm_service
  trade_service -->|Validates account| account_service
  trade_service -->|Validates ticker| reference_data
  trade_service -->|/trades (+ orderId)| nats
  order_matcher -->|Fills (+ orderId)| trade_service
  order_matcher -->|Reads prices| price_publisher
  order_matcher -->|/orders, /orders/rejected| nats
  trade_processor -->|/trades/booked, account trades/positions| nats
  nats -->|/trades| trade_processor
  nats -->|/orders, /orders/rejected, /trades/booked| cdm_service
  cdm_service -->|cdm.workflow, cdm.events, cdm.tradestate| nats
  cdm_service -->|Order read-back (recovery, backfill)| order_matcher
  cdm_service -->|CDM store, FK anchors, backfill reads| postgres
  trade_processor -->|Books trades, positions| postgres
  order_matcher -->|Order book| postgres
  position_service -->|Reads positions, trades| postgres
  observability -->|Scrapes metrics, probes health| cdm_service
```
