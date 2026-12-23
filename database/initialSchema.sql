Drop Table Trades IF EXISTS;
Drop Table OrderBook IF EXISTS;
Drop Table AccountUsers IF EXISTS;
Drop Table Positions IF EXISTS;
Drop Table Accounts IF EXISTS;
Drop Sequence ACCOUNTS_SEQ IF EXISTS;

CREATE TABLE Accounts ( ID INTEGER PRIMARY KEY, DisplayName VARCHAR (50) );
CREATE TABLE AccountUsers ( AccountID INTEGER NOT NULL, Username VARCHAR(15) NOT NULL, PRIMARY KEY (AccountID,Username));
ALTER TABLE AccountUsers ADD FOREIGN KEY (AccountID) References Accounts(ID);

CREATE TABLE Positions (
  AccountID INTEGER,
  Security VARCHAR(15),
  Updated TIMESTAMP,
  Quantity INTEGER,
  AverageCostBasis DECIMAL(18,3),
  Primary Key (AccountID, Security)
);
Alter Table Positions ADD FOREIGN KEY (AccountID) References Accounts(ID);

CREATE TABLE Trades (
  ID Varchar (50) Primary Key,
  AccountID INTEGER,
  Created TIMESTAMP,
  Updated TIMESTAMP,
  Security VARCHAR (15),
  Side VARCHAR(10) check (CASE Side WHEN 'Buy' THEN TRUE WHEN 'Sell' THEN TRUE ELSE Side IS NULL END),
  Quantity INTEGER check Quantity > 0,
  Price DECIMAL(18,3),
  State VARCHAR(20) check (CASE State WHEN 'New' THEN TRUE WHEN 'Processing' THEN TRUE WHEN 'Settled' THEN TRUE WHEN 'Cancelled' THEN TRUE ELSE State IS NULL END),
  OrderId VARCHAR(32) NULL
);
Alter Table Trades Add Foreign Key (AccountID) references Accounts(ID);

CREATE TABLE OrderBook (
  OrderId VARCHAR(32) PRIMARY KEY,
  AccountId INTEGER NOT NULL,
  Security VARCHAR(16) NOT NULL,
  Side VARCHAR(16) check (CASE Side WHEN 'Buy' THEN TRUE WHEN 'Sell' THEN TRUE ELSE Side IS NULL END),
  Quantity INTEGER NOT NULL check (Quantity > 0),
  RemainingQuantity INTEGER NOT NULL check (RemainingQuantity >= 0),
  LimitPrice DECIMAL(18,3),
  Status VARCHAR(24) check (CASE Status WHEN 'NEW' THEN TRUE WHEN 'PARTIALLY_FILLED' THEN TRUE WHEN 'FILLED' THEN TRUE WHEN 'CANCELED' THEN TRUE WHEN 'REJECTED' THEN TRUE ELSE Status IS NULL END),
  CreatedAt TIMESTAMP NOT NULL,
  UpdatedAt TIMESTAMP NOT NULL,
  LastExecutionPrice DECIMAL(18,3),
  LastFillQuantity INTEGER,
  CanceledQuantity INTEGER NULL,
  OrderType VARCHAR(20) DEFAULT 'LIMIT' NOT NULL check (CASE OrderType WHEN 'LIMIT' THEN TRUE WHEN 'MARKET' THEN TRUE ELSE OrderType IS NULL END)
);
CREATE INDEX idx_orderbook_status ON OrderBook(Status);
CREATE INDEX idx_orderbook_updatedat ON OrderBook(UpdatedAt);

CREATE SEQUENCE ACCOUNTS_SEQ start with 65000 INCREMENT BY 1;

INSERT into Accounts (ID, DisplayName) VALUES (22214, 'Test Account 20');
INSERT into Accounts (ID, DisplayName) VALUES (11413, 'Private Clients Fund TTXX');
INSERT into Accounts (ID, DisplayName) VALUES (42422, 'Algo Execution Partners');
INSERT into Accounts (ID, DisplayName) VALUES (52355, 'Big Corporate Fund');
INSERT into Accounts (ID, DisplayName) VALUES (62654, 'Hedge Fund TXY1');
INSERT into Accounts (ID, DisplayName) VALUES (10031, 'Internal Trading Book');
INSERT into Accounts (ID, DisplayName) VALUES (44044, 'Trading Account 1');

INSERT into AccountUsers (AccountID, Username) VALUES (22214, 'user01');
INSERT into AccountUsers (AccountID, Username) VALUES (22214, 'user03');
INSERT into AccountUsers (AccountID, Username) VALUES (22214, 'user09');
INSERT into AccountUsers (AccountID, Username) VALUES (22214, 'user05');
INSERT into AccountUsers (AccountID, Username) VALUES (22214, 'user07');
INSERT into AccountUsers (AccountID, Username) VALUES (62654, 'user09');
INSERT into AccountUsers (AccountID, Username) VALUES (62654, 'user05');
INSERT into AccountUsers (AccountID, Username) VALUES (62654, 'user07');
INSERT into AccountUsers (AccountID, Username) VALUES (62654, 'user01');
INSERT into AccountUsers (AccountID, Username) VALUES (10031, 'user01');
INSERT into AccountUsers (AccountID, Username) VALUES (10031, 'user03');
INSERT into AccountUsers (AccountID, Username) VALUES (10031, 'user09');
INSERT into AccountUsers (AccountID, Username) VALUES (44044, 'user09');
INSERT into AccountUsers (AccountID, Username) VALUES (44044, 'user05');
INSERT into AccountUsers (AccountID, Username) VALUES (44044, 'user07');
INSERT into AccountUsers (AccountID, Username) VALUES (44044, 'user04');
INSERT into AccountUsers (AccountID, Username) VALUES (44044, 'user01');
INSERT into AccountUsers (AccountID, Username) VALUES (44044, 'user06');

INSERT into Trades(ID, Created, Updated, Security, Side, Quantity, Price, State, AccountID) VALUES('TRADE-22214-AABBCC', NOW(), NOW(), 'IBM', 'Sell', 100, 136.250, 'Settled', 22214);
INSERT into Trades(ID, Created, Updated, Security, Side, Quantity, Price, State, AccountID) VALUES('TRADE-22214-DDEEFF', NOW(), NOW(), 'MS', 'Buy', 1000, 95.125, 'Settled', 22214);
INSERT into Trades(ID, Created, Updated, Security, Side, Quantity, Price, State, AccountID) VALUES('TRADE-22214-GGHHII', NOW(), NOW(), 'C', 'Sell', 2000, 57.500, 'Settled', 22214);

INSERT into Positions (AccountID, Security, Updated, Quantity, AverageCostBasis) VALUES(22214, 'MS',NOW(), 1000, 95.125);
INSERT into Positions (AccountID, Security, Updated, Quantity, AverageCostBasis) VALUES(22214, 'IBM',NOW(), -100, 136.250);
INSERT into Positions (AccountID, Security, Updated, Quantity, AverageCostBasis) VALUES(22214, 'C',NOW(), -2000, 57.500);

INSERT into Trades(ID, Created, Updated, Security, Side, Quantity, Price, State, AccountID) VALUES('TRADE-52355-AABBCC', NOW(), NOW(), 'BAC', 'Sell', 2400, 41.125, 'Settled', 52355);
INSERT into Positions (AccountID, Security, Updated, Quantity, AverageCostBasis) VALUES(52355, 'BAC',NOW(), -2400, 41.125);
