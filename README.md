# SQL + NoSQL with replication (Streamlit version)

## File structure
Put both source CSV files in `data/`: `Sales_transactions_2022_2025.csv` contains the transactions, and `sales_data_dictionary.csv` documents each column and defines its SQL type.

| File | What it does |
|---|---|
| `databases.py` | Shared configuration (file names, columns), the split of the transaction CSV into three parts, and functions to read/write both databases |
| `init_sql_db.py` | Creates the SQL database (SQLite, `sales_sql.db`) with the *sql* and *both* rows |
| `init_nosql_db.py` | Creates the NoSQL database (TinyDB, `sales_nosql.json`) with the *nosql* and *both* rows |
| `replication.py` | Replication protocol: change log, propagation of changes to the other databas, pause switch, consistency check. It creates the replication log and makes sure it starts empty |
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

## Data split
The transaction dataset has 18,045 rows. `load_and_split()` removes its 45 exact duplicate rows before applying the split, leaving 18,000 unique transactions. The rule is: 1st row → SQL only, 2nd → NoSQL only, 3rd → both, and so on. This gives 6,000 SQL-only, 6,000 NoSQL-only, and 6,000 shared records. Each database contains 12,000 records. `Transaction_ID` is the unique key. The data dictionary documents the 36 transaction columns and provides the SQL types.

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
