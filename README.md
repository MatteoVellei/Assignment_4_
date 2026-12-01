# SQL + NoSQL with replication (Streamlit version)

## File structure
The `data/` folder contains three CSV files: `Sales_transactions_2022_2025.csv` is the original dataset, `Sales_transactions_2022_2025_clean.csv` is the cleaned copy that the program loads, and `sales_data_dictionary.csv` documents each column and defines its SQL type.

| File | What it does |
|---|---|
| `databases.py` | Shared configuration, the data model of both databases, data cleaning, the split of the transaction CSV into three parts, and functions to read/write/delete in both databases |
| `init_sql_db.py` | Creates the SQL database (SQLite, `sales_sql.db`) as a star schema with the *sql* and *both* rows |
| `init_nosql_db.py` | Creates the NoSQL database (TinyDB, `sales_nosql.json`) as nested documents with the *nosql* and *both* rows |
| `replication.py` | Replication protocol: change log, propagation of changes to the other database, pause switch, consistency check. It creates the replication log and makes sure it starts empty |
| `web_app.py` | Streamlit front end: search, paginated results, edit, insert, delete, replication monitor. The Add New Record form is prefilled with a valid example record and an available demo key |

## How to run it
```
pip install -r requirements.txt
python init_sql_db.py
python init_nosql_db.py
python replication.py
streamlit run web_app.py
```
Run the commands from the project folder. To go back to the original data, run all three initialisation commands again (init_sql_db.py, init_nosql_db.py and replication.py): the last one also empties the replication log.

## Data model
The two databases store the same transactions in the way that fits each model.

**SQL: star schema (SQLite).** Attributes that never change for the same key are stored once, in dimension tables; everything that can change from one transaction to the next stays in the fact table.

| Table | Columns |
|---|---|
| `dim_customers` | `Customer_ID` (PK), `Customer_Name`, `Customer_Gender` |
| `dim_products` | `Product_ID` (PK), `Product_Name`, `Product_Category`, `Product_Subcategory` |
| `dim_stores` | `Store_ID` (PK), `Store_Name`, `City`, `Region`, `Country` |
| `dim_dates` | `Order_Date` (PK), `Order_Year`, `Month_Of_Year`, `Month_Name`, `Day_Of_Month`, `Day_Name`, `Quarter` |
| `fct_transactions` | `Transaction_ID` (PK), foreign keys `Customer_ID`, `Product_ID`, `Store_ID`, `Order_Date`, and all the other transaction columns |

Column types (INTEGER, REAL, TEXT) come from the data dictionary, foreign keys are enforced (`PRAGMA foreign_keys = ON`), and the foreign keys and frequently searched columns are indexed. A view called `records` joins the tables back into one row per transaction, which is what the web app reads.

Design choices based on the data:
- `Order_ID` is **not** a dimension: the same order id appears with different customers, dates and stores (none of the 3,053 order ids with more than one transaction is consistent), so the order fields stay in the fact table.
- `Customer_Age`, `Customer_Segment` and `Customer_Rating` change between transactions of the same customer, and `Unit_Price` changes for every product, so they also stay in the fact table.
- `Order_Year` can be derived from `Order_Date`, so it lives in the date dimension.

**NoSQL: nested documents (TinyDB).** Each transaction is one JSON document with `customer`, `order`, `product` and `store` sub-documents. Every document keeps its own values, so attributes that change between transactions are not a problem here.

**Data cleaning** was done once, directly on the file, before loading: the original dataset is kept unchanged and the program reads the cleaned copy. Changes:
- 45 exact duplicate rows removed (18,045 → 18,000 transactions).
- Extra spaces removed (e.g. `" New York "`).
- One spelling per value: `Product_Category` (130 cells, e.g. `electronics` → `Electronics`), `City` (34, e.g. `LOS ANGELES` → `Los Angeles`), `Region` (26, e.g. `NRW` → `North Rhine-Westphalia`, `North East` → `Northeast`), `Customer_Gender` (e.g. `male` → `Male`, `Non Binary` → `Non-binary`).
- Missing customer and product attributes filled from other rows with the same key: 144 `Product_Name`, 102 `Customer_Name`, and missing `Customer_Gender` values (6 customers have no name in any row and stay empty).
- Whole numbers written as integers: `Customer_Age`, `Delivery_Days` and `Inventory_Level` (`28.0` → `28`).

When the databases are created, `load_and_split()` only checks the file (unique `Transaction_ID`, one value per customer, product and store attribute) and stops with an error if the file is not clean.

**Editing rules:** the key, the replication fields, the foreign keys and the customer, product and store attributes are read-only in the table, because in SQL they are shared by many transactions. `Order_Year` is recalculated from `Order_Date`, and a new record that uses an existing customer, product or store takes its stored attributes.

## Data split
The original dataset has 18,045 rows; the cleaned file has 18,000 unique transactions (45 exact duplicates removed). The rule is: 1st row → SQL only, 2nd → NoSQL only, 3rd → both, and so on. This gives 6,000 SQL-only, 6,000 NoSQL-only, and 6,000 shared records. Each database contains 12,000 records. `Transaction_ID` is the unique key. The data dictionary documents the 36 transaction columns and provides the SQL types.

Results are shown 50 per page, with page navigation and the total number of matches. The page resets to 1 when the selected database or search changes. Save edits on the current page before navigating to another page.

## Replication
- **Where:** in `replication.py`. The log (`replication_log.db`) is a separate file because it belongs to neither database: it acts as the network channel between them.
- **How:** every change to a shared record is written to the chosen database and recorded in the log as *pending*. `replicate()` sends it to the other database, which applies it only if it is newer than the copy it already has (version number and timestamp).
- **Simulating a failure:** the *Pause replication* switch in the sidebar. While it is on, changes wait in the log; when you turn it off, they are all sent.

### Try it
1. Turn on *Pause replication*.
2. Choose a transaction whose location is *both* and change its `Order_Status` in *SQL DB*, then click *Save Table Changes*.
3. Choose *NoSQL DB*, change the same transaction's `Order_Status` again, and save.
4. Section 4 shows 2 pending changes and 5,999 of 6,000 shared records in sync.
5. Turn off the pause: one change shows as *applied*, the other as *skipped*, and all 6,000 shared records are back in sync (the most recent change wins).
