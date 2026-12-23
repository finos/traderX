DROP TABLE IF EXISTS cdm_lifecycle_failures;
DROP TABLE IF EXISTS cdm_pending_cancels;
DROP TABLE IF EXISTS cdm_pending_trades;
DROP TABLE IF EXISTS cdm_documents;
DROP TABLE IF EXISTS trades;
DROP TABLE IF EXISTS orderbook;
DROP TABLE IF EXISTS accountusers;
DROP TABLE IF EXISTS positions;
DROP TABLE IF EXISTS accounts;
DROP SEQUENCE IF EXISTS accounts_seq;

CREATE TABLE accounts (
  id INTEGER PRIMARY KEY,
  displayname VARCHAR(50)
);

CREATE TABLE accountusers (
  accountid INTEGER NOT NULL,
  username VARCHAR(15) NOT NULL,
  PRIMARY KEY (accountid, username),
  FOREIGN KEY (accountid) REFERENCES accounts(id)
);

CREATE TABLE positions (
  accountid INTEGER,
  security VARCHAR(15),
  updated TIMESTAMP,
  quantity INTEGER,
  averagecostbasis DECIMAL(18,3),
  PRIMARY KEY (accountid, security),
  FOREIGN KEY (accountid) REFERENCES accounts(id)
);

CREATE TABLE trades (
  id VARCHAR(50) PRIMARY KEY,
  accountid INTEGER REFERENCES accounts(id),
  created TIMESTAMP,
  updated TIMESTAMP,
  security VARCHAR(15),
  side VARCHAR(10) CHECK (side in ('Buy', 'Sell')),
  quantity INTEGER CHECK (quantity > 0),
  price DECIMAL(18,3),
  state VARCHAR(20) CHECK (state in ('New', 'Processing', 'Settled', 'Cancelled')),
  orderid VARCHAR(32) NULL
);

CREATE TABLE orderbook (
  orderid VARCHAR(32) PRIMARY KEY,
  accountid INTEGER NOT NULL,
  security VARCHAR(16) NOT NULL,
  side VARCHAR(16) CHECK (side in ('Buy', 'Sell')),
  quantity INTEGER NOT NULL CHECK (quantity > 0),
  remainingquantity INTEGER NOT NULL CHECK (remainingquantity >= 0),
  limitprice DECIMAL(18,3),
  status VARCHAR(24) CHECK (status in ('NEW', 'PARTIALLY_FILLED', 'FILLED', 'CANCELED', 'REJECTED')),
  createdat TIMESTAMP NOT NULL,
  updatedat TIMESTAMP NOT NULL,
  lastexecutionprice DECIMAL(18,3),
  lastfillquantity INTEGER,
  canceledquantity INTEGER NULL,
  ordertype VARCHAR(20) NOT NULL DEFAULT 'LIMIT' CHECK (ordertype in ('LIMIT', 'MARKET'))
);
CREATE INDEX idx_orderbook_status ON orderbook(status);
CREATE INDEX idx_orderbook_updatedat ON orderbook(updatedat);

-- State 017: versioned store of FINOS CDM objects owned by cdm-service (one row per version;
-- id is the write order, global_key = SHA-256 of canonical JSON, not unique). previous_global_key
-- links versions within one cdm_ref; produced_by_ref/produced_by_global_key record the object
-- under another ref that produced this one (a trade's TradeState: its accepted workflow step).
CREATE TABLE cdm_documents (
  id BIGSERIAL PRIMARY KEY,
  global_key VARCHAR(128) NOT NULL,
  cdm_ref VARCHAR(160) NOT NULL,
  cdm_type VARCHAR(128) NOT NULL,
  payload TEXT NOT NULL,
  previous_global_key VARCHAR(128) NULL,
  validation_status VARCHAR(16) NOT NULL,
  validation_messages TEXT NULL,
  created_at TIMESTAMP NOT NULL,
  produced_by_ref VARCHAR(160) NULL,
  produced_by_global_key VARCHAR(128) NULL
);
CREATE INDEX idx_cdm_documents_global_key ON cdm_documents(global_key);
CREATE INDEX idx_cdm_documents_ref ON cdm_documents(cdm_ref);

-- State 017: CDM lifecycle adapter (cdm-service). Booked trades parked until their order's
-- approved proposal is stored, CANCELED events waiting for their order's last fills, and
-- lifecycle failures (events not fully turned into stored CDM) for the CDM view.
CREATE TABLE cdm_pending_trades (
  trade_id VARCHAR(100) PRIMARY KEY,
  order_id VARCHAR(100) NOT NULL,
  payload TEXT NOT NULL,
  received_at TIMESTAMP NOT NULL,
  reported_at TIMESTAMP NULL
);
CREATE INDEX idx_cdm_pending_trades_order ON cdm_pending_trades(order_id);
CREATE TABLE cdm_pending_cancels (
  order_id VARCHAR(100) PRIMARY KEY,
  payload TEXT NOT NULL,
  received_at TIMESTAMP NOT NULL,
  reported_at TIMESTAMP NULL
);
CREATE TABLE cdm_lifecycle_failures (
  id BIGSERIAL PRIMARY KEY,
  cdm_ref VARCHAR(160) NULL,
  stage VARCHAR(32) NOT NULL,
  message TEXT NOT NULL,
  payload TEXT NULL,
  failed_at TIMESTAMP NOT NULL
);
CREATE INDEX idx_cdm_lifecycle_failures_ref ON cdm_lifecycle_failures(cdm_ref);

CREATE SEQUENCE accounts_seq START WITH 65000 INCREMENT BY 1;

INSERT INTO accounts (id, displayname) VALUES (22214, 'Test Account 20');
INSERT INTO accounts (id, displayname) VALUES (11413, 'Private Clients Fund TTXX');
INSERT INTO accounts (id, displayname) VALUES (42422, 'Algo Execution Partners');
INSERT INTO accounts (id, displayname) VALUES (52355, 'Big Corporate Fund');
INSERT INTO accounts (id, displayname) VALUES (62654, 'Hedge Fund TXY1');
INSERT INTO accounts (id, displayname) VALUES (10031, 'Internal Trading Book');
INSERT INTO accounts (id, displayname) VALUES (44044, 'Trading Account 1');

INSERT INTO accountusers (accountid, username) VALUES (22214, 'user01');
INSERT INTO accountusers (accountid, username) VALUES (22214, 'user03');
INSERT INTO accountusers (accountid, username) VALUES (22214, 'user09');
INSERT INTO accountusers (accountid, username) VALUES (22214, 'user05');
INSERT INTO accountusers (accountid, username) VALUES (22214, 'user07');
INSERT INTO accountusers (accountid, username) VALUES (62654, 'user09');
INSERT INTO accountusers (accountid, username) VALUES (62654, 'user05');
INSERT INTO accountusers (accountid, username) VALUES (62654, 'user07');
INSERT INTO accountusers (accountid, username) VALUES (62654, 'user01');
INSERT INTO accountusers (accountid, username) VALUES (10031, 'user01');
INSERT INTO accountusers (accountid, username) VALUES (10031, 'user03');
INSERT INTO accountusers (accountid, username) VALUES (10031, 'user09');
INSERT INTO accountusers (accountid, username) VALUES (44044, 'user09');
INSERT INTO accountusers (accountid, username) VALUES (44044, 'user05');
INSERT INTO accountusers (accountid, username) VALUES (44044, 'user07');
INSERT INTO accountusers (accountid, username) VALUES (44044, 'user04');
INSERT INTO accountusers (accountid, username) VALUES (44044, 'user01');
INSERT INTO accountusers (accountid, username) VALUES (44044, 'user06');

INSERT INTO trades (id, created, updated, security, side, quantity, price, state, accountid) VALUES ('TRADE-22214-AABBCC', NOW(), NOW(), 'IBM', 'Sell', 100, 136.250, 'Settled', 22214);
INSERT INTO trades (id, created, updated, security, side, quantity, price, state, accountid) VALUES ('TRADE-22214-DDEEFF', NOW(), NOW(), 'MS', 'Buy', 1000, 95.125, 'Settled', 22214);
INSERT INTO trades (id, created, updated, security, side, quantity, price, state, accountid) VALUES ('TRADE-22214-GGHHII', NOW(), NOW(), 'C', 'Sell', 2000, 57.500, 'Settled', 22214);

INSERT INTO positions (accountid, security, updated, quantity, averagecostbasis) VALUES (22214, 'MS', NOW(), 1000, 95.125);
INSERT INTO positions (accountid, security, updated, quantity, averagecostbasis) VALUES (22214, 'IBM', NOW(), -100, 136.250);
INSERT INTO positions (accountid, security, updated, quantity, averagecostbasis) VALUES (22214, 'C', NOW(), -2000, 57.500);

INSERT INTO trades (id, created, updated, security, side, quantity, price, state, accountid) VALUES ('TRADE-52355-AABBCC', NOW(), NOW(), 'BAC', 'Sell', 2400, 41.125, 'Settled', 52355);
INSERT INTO positions (accountid, security, updated, quantity, averagecostbasis) VALUES (52355, 'BAC', NOW(), -2400, 41.125);
