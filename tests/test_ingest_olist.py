import csv
import subprocess
import sys
from pathlib import Path

import duckdb
import pytest

from insightops.datasets import ingest_olist
from insightops.datasets.verify_olist import EXPECTED_HEADERS


def write_csv(data_dir, filename, rows):
    with (data_dir / filename).open("w", encoding="utf-8", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=EXPECTED_HEADERS[filename])
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def csv_dir(tmp_path):
    # Exercise parameter binding with an apostrophe in the CSV path.
    data_dir = tmp_path / "raw's copy"
    data_dir.mkdir()
    write_csv(
        data_dir,
        "olist_orders_dataset.csv",
        [
            {"order_id": "001", "customer_id": "010", "order_status": "delivered"},
            {"order_id": "002", "customer_id": "020", "order_status": "delivered"},
            {"order_id": "003", "customer_id": "030", "order_status": "canceled"},
        ],
    )
    write_csv(
        data_dir,
        "olist_order_items_dataset.csv",
        [
            {
                "order_id": "001",
                "order_item_id": "1",
                "product_id": "004",
                "seller_id": "005",
                "price": "10.50",
                "freight_value": "2.00",
            },
            {
                "order_id": "002",
                "order_item_id": "1",
                "product_id": "004",
                "seller_id": "005",
                "price": "20.00",
                "freight_value": "3.00",
            },
        ],
    )
    write_csv(
        data_dir,
        "olist_products_dataset.csv",
        [
            {
                "product_id": "004",
                "product_category_name": "books",
                "product_weight_g": "500",
            },
        ],
    )
    return data_dir


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "processed" / "olist.duckdb"


def test_ingest_persists_tables_columns_counts_and_identifiers(csv_dir, db_path):
    assert ingest_olist.ingest_dataset(csv_dir, db_path) == {
        "orders": 3,
        "order_items": 2,
        "products": 1,
    }

    with duckdb.connect(str(db_path), read_only=True) as connection:
        assert connection.execute("SHOW TABLES").fetchall() == [
            ("order_items",),
            ("orders",),
            ("products",),
        ]
        for table, filename in ingest_olist.TABLE_FILES.items():
            columns = connection.execute(f"DESCRIBE {table}").fetchall()
            assert [row[0] for row in columns] == EXPECTED_HEADERS[filename]
            assert all(
                row[1] == "VARCHAR"
                for row in columns
                if row[0] in {"order_id", "customer_id", "product_id", "seller_id"}
            )
        assert connection.execute(
            "SELECT order_id, customer_id FROM orders ORDER BY order_id"
        ).fetchall() == [("001", "010"), ("002", "020"), ("003", "030")]
        assert connection.execute(
            "SELECT product_id, seller_id FROM order_items ORDER BY order_id"
        ).fetchall() == [("004", "005"), ("004", "005")]
        assert connection.execute("SELECT product_id FROM products").fetchall() == [
            ("004",)
        ]
        assert connection.execute(ingest_olist.ORDER_COUNT_SQL).fetchall() == [(3,)]
        assert connection.execute(ingest_olist.ORDER_STATUS_SQL).fetchall() == [
            ("canceled", 1),
            ("delivered", 2),
        ]


def test_rerunning_does_not_duplicate_rows(csv_dir, db_path):
    first_counts = ingest_olist.ingest_dataset(csv_dir, db_path)
    assert ingest_olist.ingest_dataset(csv_dir, db_path) == first_counts

    with duckdb.connect(str(db_path), read_only=True) as connection:
        for table, expected in first_counts.items():
            assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchall() == [
                (expected,)
            ]


def test_rerunning_replaces_previous_rows_and_preserves_other_tables(csv_dir, db_path):
    ingest_olist.ingest_dataset(csv_dir, db_path)
    with duckdb.connect(str(db_path)) as connection:
        connection.execute("CREATE TABLE notes AS SELECT 'keep me' AS note")

    write_csv(
        csv_dir,
        "olist_orders_dataset.csv",
        [
            {"order_id": "009", "customer_id": "090", "order_status": "shipped"},
        ],
    )
    assert ingest_olist.ingest_dataset(csv_dir, db_path)["orders"] == 1

    with duckdb.connect(str(db_path), read_only=True) as connection:
        assert connection.execute("SELECT order_id FROM orders").fetchall() == [
            ("009",)
        ]
        assert connection.execute("SELECT note FROM notes").fetchall() == [("keep me",)]


@pytest.mark.parametrize("invalid", ["missing", "header"])
def test_invalid_input_fails_before_creating_database(csv_dir, db_path, invalid):
    path = csv_dir / "olist_products_dataset.csv"
    if invalid == "missing":
        path.unlink()
    else:
        path.write_text("wrong\nvalue\n", encoding="utf-8")

    with pytest.raises((FileNotFoundError, ValueError), match="olist_products_dataset"):
        ingest_olist.ingest_dataset(csv_dir, db_path)
    assert not db_path.exists()


@pytest.mark.parametrize("failure", ["count", "load"])
def test_failed_replacement_rolls_back_all_tables(
    csv_dir, db_path, monkeypatch, failure
):
    ingest_olist.ingest_dataset(csv_dir, db_path)
    write_csv(
        csv_dir,
        "olist_orders_dataset.csv",
        [
            {"order_id": "009", "customer_id": "090", "order_status": "shipped"},
        ],
    )
    original_verify = ingest_olist.verify_dataset

    def fail_after_validation(data_dir):
        counts = original_verify(data_dir)
        if failure == "count":
            counts["olist_products_dataset.csv"] += 1
        else:
            # Fail the third load after earlier tables have been replaced.
            (data_dir / "olist_products_dataset.csv").unlink()
        return counts

    monkeypatch.setattr(ingest_olist, "verify_dataset", fail_after_validation)
    error_type = ValueError if failure == "count" else duckdb.Error
    with pytest.raises(error_type):
        ingest_olist.ingest_dataset(csv_dir, db_path)

    with duckdb.connect(str(db_path), read_only=True) as connection:
        assert connection.execute(
            "SELECT order_id FROM orders ORDER BY order_id"
        ).fetchall() == [
            ("001",),
            ("002",),
            ("003",),
        ]
        assert connection.execute("SELECT COUNT(*) FROM order_items").fetchall() == [
            (2,)
        ]
        assert connection.execute("SELECT product_id FROM products").fetchall() == [
            ("004",)
        ]


def test_main_prints_source_counts_columns_and_verification_queries(
    csv_dir, db_path, capsys
):
    assert ingest_olist.main(["--data-dir", str(csv_dir), "--db", str(db_path)]) == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    assert "orders: CSV rows = 3, database rows = 3" in captured.out
    assert "order_items: CSV rows = 2, database rows = 2" in captured.out
    assert "products: CSV rows = 1, database rows = 1" in captured.out
    assert "Columns: order_id, customer_id, order_status" in captured.out
    assert "SELECT COUNT(*) AS order_count FROM orders" in captured.out
    assert "GROUP BY order_status" in captured.out
    assert "canceled: 1" in captured.out
    assert "delivered: 2" in captured.out


def test_main_reports_database_error(csv_dir, tmp_path, capsys):
    invalid_db = tmp_path / "not_a_database.duckdb"
    invalid_db.write_text("not a DuckDB database", encoding="utf-8")

    assert ingest_olist.main(["--data-dir", str(csv_dir), "--db", str(invalid_db)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("ERROR:")
    assert "Traceback" not in captured.err


@pytest.mark.parametrize("valid", [True, False])
def test_module_cli_returns_exit_status(csv_dir, db_path, valid):
    if not valid:
        (csv_dir / "olist_orders_dataset.csv").unlink()

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "insightops.datasets.ingest_olist",
            "--data-dir",
            str(csv_dir),
            "--db",
            str(db_path),
        ],
        cwd=Path(__file__).resolve().parents[1] / "src",
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == (0 if valid else 1)
    if valid:
        assert "order_count: 3" in result.stdout
        assert result.stderr == ""
    else:
        assert result.stdout == ""
        assert "ERROR:" in result.stderr
        assert "olist_orders_dataset.csv" in result.stderr
        assert not db_path.exists()
