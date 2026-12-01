from tinydb import TinyDB

from databases import NOSQL_FILE, load_and_split, to_document

# Create the NoSQL database (TinyDB) and fill it with its part of the CSV file:
# the rows marked 'nosql' (only in NoSQL) and 'both' (also copied to SQL).
# Every transaction becomes one document with customer, order, product and store sub-documents.


def create_nosql_db():
    df = load_and_split()
    nosql_rows = df[df["location"].isin(["nosql", "both"])]

    with TinyDB(NOSQL_FILE, indent=1) as db:
        table = db.table("records")

        # Empty the collection, then store every row as a nested JSON document (no fixed schema)
        table.truncate()
        documents = []
        for record in nosql_rows.to_dict(orient="records"):
            record["version"] = int(record["version"])
            documents.append(to_document(record))
        table.insert_multiple(documents)

    print(f"NoSQL database '{NOSQL_FILE}' created with {len(nosql_rows)} documents "
          f"({(nosql_rows['location'] == 'nosql').sum()} NoSQL only, "
          f"{(nosql_rows['location'] == 'both').sum()} shared)")


if __name__ == "__main__":
    create_nosql_db()
