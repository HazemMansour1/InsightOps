"""Load the three required Olist CSVs into a persistent local DuckDB database."""

import argparse
import sys
from pathlib import Path

import duckdb

from .verify_olist import EXPECTED_HEADERS, verify_dataset

PROJECT_ROOT = Path(__file__).resolve().parents[3]

TABLE_FILES = {
    "orders": "olist_orders_dataset.csv",
    "order_items": "olist_order_items_dataset.csv",
    "products": "olist_products_dataset.csv",
}
ID_COLUMNS = {"order_id", "customer_id", "product_id", "seller_id"}

ORDER_COUNT_SQL = "SELECT COUNT(*) AS order_count FROM orders"
ORDER_STATUS_SQL = """
    SELECT order_status, COUNT(*) AS order_count
    FROM orders
    GROUP BY order_status
    ORDER BY order_status
"""


def ingest_dataset(data_dir: Path, db_path: Path) -> dict[str, int]:
    """Replace all three tables atomically after validating their source CSVs."""
    source_counts = verify_dataset(data_dir)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(str(db_path))

    try:
        connection.begin()
        try:
            counts = {}
            for table, filename in TABLE_FILES.items():
                id_types = {
                    column: "VARCHAR"
                    for column in EXPECTED_HEADERS[filename]
                    if column in ID_COLUMNS
                }
                # Table names come only from the fixed mapping; paths are parameters.
                connection.execute(
                    f"""
                    CREATE OR REPLACE TABLE {table} AS
                    SELECT * FROM read_csv(
                        ?, header = true, sample_size = -1, types = ?
                    )
                    """,
                    [str((data_dir / filename).resolve()), id_types],
                )
                count = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchall()[
                    0
                ][0]
                if count != source_counts[filename]:
                    raise ValueError(
                        f"{table}: row count mismatch: CSV has "
                        f"{source_counts[filename]}, database has {count}."
                    )

                columns = [
                    row[0] for row in connection.execute(f"DESCRIBE {table}").fetchall()
                ]
                if columns != EXPECTED_HEADERS[filename]:
                    raise ValueError(
                        f"{table}: database columns do not match the CSV header."
                    )
                counts[table] = count
        except Exception:
            connection.rollback()
            raise
        connection.commit()
    finally:
        connection.close()
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=PROJECT_ROOT / "data/raw",
        help="CSV directory (default: project data/raw).",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=PROJECT_ROOT / "data/processed/olist.duckdb",
        help="Database file (default: project data/processed/olist.duckdb).",
    )
    args = parser.parse_args(argv)

    try:
        counts = ingest_dataset(args.data_dir, args.db)
        # Reopen read-only to verify persistence after closing the writer.
        connection = duckdb.connect(str(args.db), read_only=True)
        try:
            columns = {
                table: [
                    row[0] for row in connection.execute(f"DESCRIBE {table}").fetchall()
                ]
                for table in TABLE_FILES
            }
            order_count = connection.execute(ORDER_COUNT_SQL).fetchall()[0][0]
            status_counts = connection.execute(ORDER_STATUS_SQL).fetchall()
        finally:
            connection.close()
    except (OSError, ValueError, duckdb.Error) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1

    print(f"Database: {args.db.resolve()}")
    for table, count in counts.items():
        print(f"{table}: CSV rows = {count}, database rows = {count}")
        print(f"  Columns: {', '.join(columns[table])}")
    print(f"\nSQL: {ORDER_COUNT_SQL}")
    print(f"order_count: {order_count}")
    print(f"\nSQL: {ORDER_STATUS_SQL.strip()}")
    for status, count in status_counts:
        print(f"{status}: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
