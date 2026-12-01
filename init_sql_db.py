import sqlite3

import pandas as pd

from databases import (DATA_COLUMNS, DICTIONARY_FILE, KEY, SQL_FILE, SQL_TABLE,
                       load_and_split)

# Create the SQL database (SQLite) and fill it with its part of the CSV file:
# the rows marked 'sql' (only in SQL) and 'both' (also copied to NoSQL)


def create_sql_db():
    df = load_and_split()
    sql_rows = df[df["location"].isin(["sql", "both"])]
    dictionary = pd.read_csv(DICTIONARY_FILE, dtype=str, encoding="utf-8-sig")
    dictionary = dictionary.set_index("Column_Name")["Data_Type"]

    # Map the documented field types to SQLite types and quote CSV column names
    sql_type_map = {"integer": "INTEGER", "decimal": "REAL", "text": "TEXT",
                    "date": "TEXT", "time": "TEXT"}

    def quote_identifier(name):
        return '"' + name.replace('"', '""') + '"'

    definitions = []
    for column in DATA_COLUMNS:
        if column not in dictionary:
            raise ValueError(f"Column '{column}' is missing from {DICTIONARY_FILE}")
        data_type = str(dictionary[column]).strip().lower()
        if data_type not in sql_type_map:
            raise ValueError(f"Unsupported data type '{data_type}' for column '{column}'")
        primary_key = " PRIMARY KEY" if column == KEY else ""
        definitions.append(
            f"{quote_identifier(column)} {sql_type_map[data_type]}{primary_key}")

    definitions.extend([
        "location TEXT NOT NULL CHECK (location IN ('sql', 'both'))",
        "version INTEGER NOT NULL",
        "updated TEXT NOT NULL",
    ])

    conn = sqlite3.connect(SQL_FILE)
    cursor = conn.cursor()

    # Recreate the table using the CSV and its data dictionary
    cursor.execute(f"DROP TABLE IF EXISTS {SQL_TABLE}")
    cursor.execute(
        f"CREATE TABLE {SQL_TABLE} ({', '.join(definitions)})")

    # Insert the selected rows into the new table
    sql_rows = sql_rows.astype(object).where(sql_rows.notna(), None).replace("", None)
    sql_rows.to_sql(SQL_TABLE, conn, if_exists="append", index=False)
    # Add indexes for common search fields when they exist in the source data
    for column in ("Customer_Name", "City", "Order_Date"):
        if column in DATA_COLUMNS:
            cursor.execute(
                f"CREATE INDEX idx_{column} ON {SQL_TABLE} ({quote_identifier(column)})")
    conn.commit()
    conn.close()

    print(f"SQL database '{SQL_FILE}' created with {len(sql_rows)} records "
          f"({(sql_rows['location'] == 'sql').sum()} SQL only, "
          f"{(sql_rows['location'] == 'both').sum()} shared)")


if __name__ == "__main__":
    create_sql_db()
