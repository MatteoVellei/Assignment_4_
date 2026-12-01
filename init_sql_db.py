import sqlite3

import pandas as pd

from databases import (DATA_COLUMNS, DICTIONARY_FILE, FACT_COLUMNS, KEY, SQL_DIMENSIONS,
                       SQL_FILE, SQL_TABLE, load_and_split, q, sql_insert_star)

# Create the SQL database (SQLite) as a star schema and fill it with its part of the CSV file:
# the rows marked 'sql' (only in SQL) and 'both' (also copied to NoSQL)
#
#   dim_customers   dim_products   dim_stores   dim_dates
#          \             |              |          /
#           +------- fct_transactions -----------+
#
# A view called 'records' joins the tables back into one row per transaction for the web app.


def column_types():
    # Map the documented field types of the data dictionary to SQLite types
    sql_type_map = {"integer": "INTEGER", "decimal": "REAL", "text": "TEXT", "date": "TEXT", "time": "TEXT"}
    dictionary = pd.read_csv(DICTIONARY_FILE, dtype=str, encoding="utf-8-sig")
    types = {}
    for column, data_type in zip(dictionary["Column_Name"], dictionary["Data_Type"]):
        if data_type.strip().lower() not in sql_type_map:
            raise ValueError(f"Unsupported data type '{data_type}' for column '{column}'")
        types[column] = sql_type_map[data_type.strip().lower()]
    missing = [c for c in DATA_COLUMNS if c not in types]
    if missing:
        raise ValueError(f"Columns missing from {DICTIONARY_FILE}: {missing}")
    return types


def create_sql_db():
    df = load_and_split()
    sql_rows = df[df["location"].isin(["sql", "both"])]
    types = column_types()

    conn = sqlite3.connect(SQL_FILE)
    conn.execute("PRAGMA foreign_keys = ON")
    cursor = conn.cursor()

    # Recreate all tables from scratch ('records' is a view now, but a table in databases
    # created by the earlier single-table version of the project)
    old = cursor.execute("SELECT type FROM sqlite_master WHERE name = ?", (SQL_TABLE,)).fetchone()
    if old:
        cursor.execute(f"DROP {old[0].upper()} {SQL_TABLE}")
    for table in ["fct_transactions", "dim_dates"] + list(SQL_DIMENSIONS):
        cursor.execute(f"DROP TABLE IF EXISTS {table}")

    # Dimension tables: one row per customer, product and store
    for table, (key, attributes) in SQL_DIMENSIONS.items():
        columns = [f"{q(key)} TEXT PRIMARY KEY"] + [f"{q(a)} {types[a]}" for a in attributes]
        cursor.execute(f"CREATE TABLE {table} ({', '.join(columns)})")

    # Date dimension: one row per order date, with the parts of the date as attributes
    cursor.execute("""
        CREATE TABLE dim_dates (
            "Order_Date"    TEXT PRIMARY KEY,
            "Order_Year"    INTEGER NOT NULL,
            "Month_Of_Year" INTEGER NOT NULL,
            "Month_Name"    TEXT NOT NULL,
            "Day_Of_Month"  INTEGER NOT NULL,
            "Day_Name"      TEXT NOT NULL,
            "Quarter"       INTEGER NOT NULL
        )""")

    # Fact table: one row per transaction, with foreign keys to every dimension
    foreign_keys = {key: table for table, (key, _) in SQL_DIMENSIONS.items()}
    foreign_keys["Order_Date"] = "dim_dates"
    columns = []
    for column in FACT_COLUMNS:
        definition = f"{q(column)} {types[column]}"
        if column == KEY:
            definition += " PRIMARY KEY"
        elif column in foreign_keys:
            definition += f" NOT NULL REFERENCES {foreign_keys[column]}({q(column)})"
        columns.append(definition)
    columns += ["location TEXT NOT NULL CHECK (location IN ('sql', 'both'))",
                "version INTEGER NOT NULL",
                "updated TEXT NOT NULL"]
    cursor.execute(f"CREATE TABLE fct_transactions ({', '.join(columns)})")

    # Indexes on the foreign keys (used by the joins) and on frequently searched columns
    for column in foreign_keys:
        cursor.execute(f"CREATE INDEX idx_fct_{column} ON fct_transactions ({q(column)})")
    cursor.execute('CREATE INDEX idx_customer_name ON dim_customers ("Customer_Name")')
    cursor.execute('CREATE INDEX idx_city ON dim_stores ("City")')

    # View that joins the star schema back into the original 36 columns, in the CSV order
    source = {c: "f" for c in FACT_COLUMNS}
    for alias, (table, (key, attributes)) in zip("cps", SQL_DIMENSIONS.items()):
        source.update({a: alias for a in attributes})
    source["Order_Year"] = "d"
    select = ", ".join(f"{source[c]}.{q(c)}" for c in DATA_COLUMNS)
    cursor.execute(f"""
        CREATE VIEW {SQL_TABLE} AS
        SELECT {select}, f.location, f.version, f.updated
        FROM fct_transactions f
        JOIN dim_customers c ON c."Customer_ID" = f."Customer_ID"
        JOIN dim_products  p ON p."Product_ID"  = f."Product_ID"
        JOIN dim_stores    s ON s."Store_ID"    = f."Store_ID"
        JOIN dim_dates     d ON d."Order_Date"  = f."Order_Date"
    """)

    # Insert every selected transaction into the star schema
    with conn:
        for record in sql_rows.to_dict(orient="records"):
            sql_insert_star(conn, record)
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in list(SQL_DIMENSIONS) + ["dim_dates", "fct_transactions"]}
    conn.close()

    print(f"SQL database '{SQL_FILE}' created with {len(sql_rows)} records "
          f"({(sql_rows['location'] == 'sql').sum()} SQL only, "
          f"{(sql_rows['location'] == 'both').sum()} shared)")
    print("Star schema rows: " + ", ".join(f"{t} {n:,}" for t, n in counts.items()))


if __name__ == "__main__":
    create_sql_db()
