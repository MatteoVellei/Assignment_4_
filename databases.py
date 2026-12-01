import sqlite3
from datetime import datetime

import pandas as pd
from tinydb import Query, TinyDB

# Shared configuration used by the init scripts, the replication module and the web app
CSV_FILE = "data/Sales_transactions_2022_2025.csv"
DICTIONARY_FILE = "data/sales_data_dictionary.csv"
SQL_FILE = "sales_sql.db"            # SQL database (SQLite)
NOSQL_FILE = "sales_nosql.json"      # NoSQL database (TinyDB document store)
SQL_TABLE = "records"                # SQL view that joins the star schema back into one row per transaction

# Columns coming from the transaction CSV file
KEY = "Transaction_ID"
DATA_COLUMNS = pd.read_csv(CSV_FILE, nrows=0, encoding="utf-8-sig").columns.tolist()

# Extra columns added to every record to support the split and the replication
# location: 'sql', 'nosql' or 'both'   version: change counter   updated: time of last change
META_COLUMNS = ["location", "version", "updated"]


# --- DATA MODEL ---
#
# SQL (star schema): the attributes that never change for the same key go into dimension tables,
# everything that can change from one transaction to the next stays in the fact table.
# The data shows that Order_ID does not group transactions consistently (same order id with
# different customers, dates and stores), so the order fields stay in the fact table.
SQL_DIMENSIONS = {
    "dim_customers": ("Customer_ID", ["Customer_Name", "Customer_Gender"]),
    "dim_products": ("Product_ID", ["Product_Name", "Product_Category", "Product_Subcategory"]),
    "dim_stores": ("Store_ID", ["Store_Name", "City", "Region", "Country"]),
}
# The date dimension (dim_dates) is derived from Order_Date; Order_Year is one of its attributes
DIMENSION_COLUMNS = [c for key, attrs in SQL_DIMENSIONS.values() for c in attrs] + ["Order_Year"]
FACT_COLUMNS = [c for c in DATA_COLUMNS if c not in DIMENSION_COLUMNS]

# NoSQL (documents): every transaction is one document that embeds its customer, order,
# product and store as sub-documents. Each document keeps its own values, so values that
# change between transactions are not a problem here.
NOSQL_GROUPS = {
    "customer": ["Customer_ID", "Customer_Name", "Customer_Age", "Customer_Gender",
                 "Customer_Segment", "Customer_Rating"],
    "order": ["Order_ID", "Order_Date", "Order_Time", "Order_Year", "Order_Status", "Sales_Channel",
              "Sales_Representative", "Payment_Method", "Shipping_Method", "Delivery_Days"],
    "product": ["Product_ID", "Product_Name", "Product_Category", "Product_Subcategory", "Unit_Price"],
    "store": ["Store_ID", "Store_Name", "City", "Region", "Country"],
}

# Columns the user must not edit in a single transaction: the key, the replication fields,
# the foreign keys and the dimension attributes (changing a customer name in SQL would change it
# for all of that customer's transactions, while NoSQL would change only one document)
READ_ONLY_COLUMNS = ([KEY] + META_COLUMNS + [key for key, _ in SQL_DIMENSIONS.values()]
                     + DIMENSION_COLUMNS)


def now():
    # Utility helper returning the current time as text (used to order changes)
    return datetime.now().isoformat(timespec="microseconds")


def same_value(a, b):
    # Treat missing values and numerically equivalent representations as equal
    def is_missing(value):
        if value is None:
            return True
        if isinstance(value, str) and not value.strip():
            return True
        try:
            return bool(pd.isna(value))
        except (TypeError, ValueError):
            return False

    missing_a, missing_b = is_missing(a), is_missing(b)
    if missing_a or missing_b:
        return missing_a and missing_b

    left = str(a).strip()
    right = str(b).strip()
    try:
        return float(left) == float(right)
    except ValueError:
        return left == right


# --- DATA CLEANING (shared by both init scripts, so both databases get the same values) ---

# Spellings of the same value found in the dataset ("rare anomalies included")
VALUE_ALIASES = {
    "Region": {"NRW": "North Rhine-Westphalia", "North East": "Northeast"},
    "Customer_Gender": {"Non Binary": "Non-binary"},
}
# Columns where the same value appears with different capitalisation (e.g. 'electronics', 'FURNITURE')
CASE_COLUMNS = ["Product_Category", "City", "Region", "Customer_Gender"]


def integer_columns():
    # Columns documented as Integer in the data dictionary
    dictionary = pd.read_csv(DICTIONARY_FILE, dtype=str, encoding="utf-8-sig")
    return dictionary.loc[dictionary["Data_Type"].str.lower() == "integer", "Column_Name"].tolist()


def clean_data(df):
    # Remove extra spaces from every value
    df = df.apply(lambda col: col.str.strip())

    # Replace known alternative spellings, then use the most common capitalisation of each value
    for column, aliases in VALUE_ALIASES.items():
        df[column] = df[column].replace(aliases)
    for column in CASE_COLUMNS:
        lower = df[column].str.lower()
        canonical = df[column].groupby(lower).agg(lambda s: s.value_counts().index[0])
        df[column] = lower.map(canonical)

    # Whole numbers stored as '28.0' become '28'
    for column in integer_columns():
        numbers = pd.to_numeric(df[column], errors="coerce")
        whole = numbers.notna() & (numbers == numbers.round())
        df.loc[whole, column] = numbers[whole].astype("int64").astype(str)

    # A customer, product or store with a missing attribute in some rows (e.g. no Customer_Name)
    # gets the value recorded for the same key in the other rows
    for key, attributes in SQL_DIMENSIONS.values():
        for attribute in attributes:
            known = df.dropna(subset=[attribute]).groupby(key)[attribute].first()
            df[attribute] = df[attribute].fillna(df[key].map(known))
    return df


def check_dimensions(df):
    # Every dimension key must have exactly one value per attribute, otherwise the star schema would lose data
    for table, (key, attributes) in SQL_DIMENSIONS.items():
        conflicts = df.groupby(key)[attributes].nunique().gt(1).sum()
        if conflicts.any():
            raise ValueError(f"{table}: conflicting values for the same {key}: {conflicts[conflicts > 0].to_dict()}")


# --- DATA SPLIT (shared by both init scripts) ---

def load_and_split():
    # Read the CSV file, remove the exact duplicate rows and clean the values, then assign
    # every row to a location, in turn:
    # 1st row -> SQL only, 2nd row -> NoSQL only, 3rd row -> both, 4th row -> SQL only, ...
    # Keeping this rule in one place guarantees that both databases agree on the thirds
    df = pd.read_csv(CSV_FILE, dtype=str, encoding="utf-8-sig")
    df = clean_data(df.drop_duplicates())
    check_dimensions(df)
    df = df.fillna("").reset_index(drop=True)
    df["location"] = [["sql", "nosql", "both"][i % 3] for i in range(len(df))]
    df["version"] = 1
    df["updated"] = now()
    return df


def date_attributes(order_date):
    # Attributes of the date dimension derived from one Order_Date (format YYYY-MM-DD)
    try:
        d = datetime.strptime(order_date, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"Order_Date '{order_date}' is not a valid date (use the format YYYY-MM-DD)")
    return {"Order_Date": order_date, "Order_Year": d.year, "Month_Of_Year": d.month,
            "Month_Name": d.strftime("%B"), "Day_Of_Month": d.day, "Day_Name": d.strftime("%A"),
            "Quarter": (d.month - 1) // 3 + 1}


def prepare_record(record):
    # Make a new or edited record consistent with the data model before it is saved:
    # Order_Year is derived from Order_Date, and existing customers, products and stores keep
    # the attributes already stored in the SQL dimension tables
    record = dict(record)
    record["Order_Year"] = str(date_attributes(str(record["Order_Date"]).strip())["Order_Year"])
    conn = sql_connection()
    conn.row_factory = sqlite3.Row
    for table, (key, attributes) in SQL_DIMENSIONS.items():
        row = conn.execute(f"SELECT * FROM {table} WHERE {q(key)} = ?", (record[key],)).fetchone()
        if row:
            for attribute in attributes:
                record[attribute] = "" if row[attribute] is None else row[attribute]
    conn.close()
    return record


# --- SQL DATABASE (SQLite, star schema) ---

def q(name):
    # Quote an SQL identifier (column or table name)
    return '"' + name.replace('"', '""') + '"'


def sql_connection():
    # Open a connection to the SQLite database file; foreign keys are checked on every connection
    conn = sqlite3.connect(SQL_FILE)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def sql_read_all():
    # Load every SQL record into a Pandas DataFrame (from the view that joins the star schema)
    conn = sql_connection()
    df = pd.read_sql_query(f"SELECT * FROM {SQL_TABLE} ORDER BY {q(KEY)}", conn)
    conn.close()
    return df


def sql_get(key):
    # Return one SQL record as a dictionary, or None if it does not exist
    conn = sql_connection()
    conn.row_factory = sqlite3.Row
    row = conn.execute(f"SELECT * FROM {SQL_TABLE} WHERE {q(KEY)} = ?", (key,)).fetchone()
    conn.close()
    return dict(row) if row else None


def sql_values(record, columns):
    # Values of a record for the given columns, with empty strings stored as NULL
    return [None if record[c] in ("", None) else record[c] for c in columns]


def sql_insert_star(conn, record):
    # Write one transaction into the star schema: new customers, products, stores and dates are
    # added to their dimension tables (existing ones are kept), then the fact row is inserted or replaced
    for table, (key, attributes) in SQL_DIMENSIONS.items():
        cols = [key] + attributes
        conn.execute(f"INSERT OR IGNORE INTO {table} ({', '.join(q(c) for c in cols)}) "
                     f"VALUES ({', '.join(['?'] * len(cols))})", sql_values(record, cols))
    dates = date_attributes(str(record["Order_Date"]).strip())
    conn.execute(f"INSERT OR IGNORE INTO dim_dates ({', '.join(q(c) for c in dates)}) "
                 f"VALUES ({', '.join(['?'] * len(dates))})", list(dates.values()))
    cols = FACT_COLUMNS + META_COLUMNS
    conn.execute(f"INSERT OR REPLACE INTO fct_transactions ({', '.join(q(c) for c in cols)}) "
                 f"VALUES ({', '.join(['?'] * len(cols))})", sql_values(record, cols))


def sql_put(record):
    # Insert a new SQL record or replace the existing one with the same key (in one transaction)
    conn = sql_connection()
    with conn:
        sql_insert_star(conn, record)
    conn.close()


def sql_delete(key):
    # Remove a transaction from the fact table (customers, products, stores and dates stay)
    conn = sql_connection()
    with conn:
        conn.execute(f"DELETE FROM fct_transactions WHERE {q(KEY)} = ?", (key,))
    conn.close()


# --- NoSQL DATABASE (TinyDB, nested documents) ---

Record = Query()


def to_document(record):
    # Turn a flat record into a document with customer, order, product and store sub-documents
    grouped = {c for columns in NOSQL_GROUPS.values() for c in columns}
    doc = {c: record[c] for c in DATA_COLUMNS + META_COLUMNS if c not in grouped}
    for group, columns in NOSQL_GROUPS.items():
        doc[group] = {c: record[c] for c in columns}
    return doc


def from_document(doc):
    # Turn a nested document back into a flat record (the format used by the rest of the program)
    record = {k: v for k, v in doc.items() if k not in NOSQL_GROUPS}
    for group in NOSQL_GROUPS:
        record.update(doc.get(group, {}))
    return record


def nosql_read_all():
    # Load every NoSQL document into a Pandas DataFrame (flattened)
    with TinyDB(NOSQL_FILE) as db:
        docs = db.table("records").all()
    df = pd.DataFrame([from_document(d) for d in docs], columns=DATA_COLUMNS + META_COLUMNS)
    return df.sort_values(KEY).reset_index(drop=True)


def nosql_get(key):
    # Return one NoSQL document as a flat dictionary, or None if it does not exist
    with TinyDB(NOSQL_FILE) as db:
        doc = db.table("records").get(Record[KEY] == key)
    return from_document(doc) if doc else None


def nosql_put(record):
    # Insert a new document or replace the existing one with the same key
    with TinyDB(NOSQL_FILE, indent=1) as db:
        db.table("records").upsert(to_document(record), Record[KEY] == record[KEY])


def nosql_delete(key):
    # Remove a document from the NoSQL database
    with TinyDB(NOSQL_FILE, indent=1) as db:
        db.table("records").remove(Record[KEY] == key)


# Map database names to their access functions so the other modules can treat both the same way
GET = {"sql": sql_get, "nosql": nosql_get}
PUT = {"sql": sql_put, "nosql": nosql_put}
DELETE = {"sql": sql_delete, "nosql": nosql_delete}
READ_ALL = {"sql": sql_read_all, "nosql": nosql_read_all}
