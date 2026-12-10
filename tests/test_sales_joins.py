from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

SQL_DIR = Path(__file__).resolve().parents[1] / "sql"
CHECK_SQL = (SQL_DIR / "check_olist_joins.sql").read_text(encoding="utf-8")
MONTHLY_SQL = (SQL_DIR / "monthly_merchandise_value.sql").read_text(encoding="utf-8")

# Independent two-table baseline: no product join and no SQL text rewriting.
BASELINE_SQL = """
    SELECT COUNT(DISTINCT orders.order_id), COUNT(*),
        COALESCE(SUM(CAST(order_items.price AS DECIMAL(18, 2))), 0)
    FROM orders
    JOIN order_items ON orders.order_id = order_items.order_id
    WHERE orders.order_status = 'delivered'
        AND orders.order_purchase_timestamp >= TIMESTAMP '2018-01-01'
        AND orders.order_purchase_timestamp < TIMESTAMP '2018-02-01'
"""


@pytest.fixture
def connection(tmp_path):
    with duckdb.connect(str(tmp_path / "sales.duckdb")) as connection:
        connection.execute("""
            CREATE TABLE orders (
                order_id VARCHAR, order_status VARCHAR,
                order_purchase_timestamp TIMESTAMP
            );
            CREATE TABLE order_items (
                order_id VARCHAR, order_item_id BIGINT, product_id VARCHAR,
                price DOUBLE, freight_value DOUBLE
            );
            CREATE TABLE products (product_id VARCHAR, product_category_name VARCHAR);

            INSERT INTO orders VALUES
                ('start', 'delivered', '2018-01-01 00:00:00'),
                ('end', 'delivered', '2018-01-31 23:59:59.999999'),
                ('middle', 'delivered', '2018-01-15 12:00:00'),
                ('before', 'delivered', '2017-12-31 23:59:59.999999'),
                ('after', 'delivered', '2018-02-01 00:00:00'),
                ('canceled', 'canceled', '2018-01-15 12:00:00'),
                ('shipped', 'shipped', '2018-01-15 12:00:00'),
                ('no_items', 'delivered', '2018-01-15 12:00:00');

            INSERT INTO order_items VALUES
                ('start', 1, 'p1', 10.10, 1000),
                ('start', 2, 'p1', 10.10, 1000),
                ('end', 1, 'p2', 0.20, 1000),
                ('middle', 1, 'p2', 5.05, 1000),
                ('before', 1, 'p1', 100, 1000),
                ('after', 1, 'p2', 200, 1000),
                ('canceled', 1, 'p1', 300, 1000),
                ('shipped', 1, 'p1', 400, 1000);

            INSERT INTO products VALUES
                ('p1', 'books'), ('p2', NULL), ('unused', 'unused category');
        """)
        yield connection


def test_products_join_preserves_value_and_counts_for_valid_references(connection):
    assert all(count == 0 for _, count in connection.execute(CHECK_SQL).fetchall())
    baseline = connection.execute(BASELINE_SQL).fetchall()[0]
    joined = connection.execute(MONTHLY_SQL).fetchall()[0]

    # Equal item prices must both contribute; SUM(DISTINCT price) would be wrong.
    assert baseline == (3, 4, Decimal("25.45"))
    assert joined == baseline


def test_order_count_is_distinct_from_item_count(connection):
    connection.execute("DELETE FROM orders WHERE order_id <> 'start'")
    connection.execute("DELETE FROM order_items WHERE order_id <> 'start'")

    assert connection.execute(MONTHLY_SQL).fetchall() == [(1, 2, Decimal("20.20"))]


@pytest.mark.parametrize(
    ("order_id", "expected"),
    [
        ("start", (1, 2, Decimal("20.20"))),
        ("end", (1, 1, Decimal("0.20"))),
        ("middle", (1, 1, Decimal("5.05"))),
        ("before", (0, 0, Decimal("0.00"))),
        ("after", (0, 0, Decimal("0.00"))),
        ("canceled", (0, 0, Decimal("0.00"))),
        ("shipped", (0, 0, Decimal("0.00"))),
        ("no_items", (0, 0, Decimal("0.00"))),
    ],
)
def test_month_boundaries_status_and_empty_results(connection, order_id, expected):
    connection.execute("DELETE FROM orders WHERE order_id <> ?", [order_id])
    connection.execute("DELETE FROM order_items WHERE order_id <> ?", [order_id])

    assert connection.execute(MONTHLY_SQL).fetchall() == [expected]


@pytest.mark.parametrize(
    ("mutation", "check_name"),
    [
        (
            "UPDATE orders SET order_id = NULL WHERE order_id = 'no_items'",
            "orders_null_order_id",
        ),
        (
            "INSERT INTO orders SELECT * FROM orders WHERE order_id = 'start'",
            "orders_duplicate_order_id_groups",
        ),
        (
            "UPDATE orders SET order_purchase_timestamp = NULL WHERE order_id = 'start'",
            "orders_null_purchase_timestamp",
        ),
        (
            "UPDATE order_items SET order_id = NULL WHERE order_id = 'middle'",
            "items_null_order_id",
        ),
        (
            "UPDATE order_items SET order_item_id = NULL WHERE order_id = 'middle'",
            "items_null_order_item_id",
        ),
        (
            "INSERT INTO order_items SELECT * FROM order_items WHERE order_id = 'middle'",
            "items_duplicate_key_groups",
        ),
        (
            "UPDATE order_items SET product_id = NULL WHERE order_id = 'middle'",
            "items_null_product_id",
        ),
        (
            "UPDATE order_items SET price = NULL WHERE order_id = 'middle'",
            "items_null_price",
        ),
        (
            "UPDATE products SET product_id = NULL WHERE product_id = 'unused'",
            "products_null_product_id",
        ),
        (
            "INSERT INTO products SELECT * FROM products WHERE product_id = 'p1'",
            "products_duplicate_product_id_groups",
        ),
        (
            "UPDATE order_items SET order_id = 'missing' WHERE order_id = 'middle'",
            "items_orphan_order_rows",
        ),
        (
            "UPDATE order_items SET product_id = 'missing' WHERE order_id = 'middle'",
            "items_orphan_product_rows",
        ),
    ],
)
def test_join_checks_detect_invalid_keys_and_inputs(connection, mutation, check_name):
    connection.execute(mutation)
    checks = dict(connection.execute(CHECK_SQL).fetchall())

    assert checks[check_name] == 1
    assert sum(checks.values()) == 1


def test_duplicate_products_are_reported_before_trusting_inflated_value(connection):
    connection.execute("INSERT INTO products VALUES ('p1', 'duplicate')")

    checks = dict(connection.execute(CHECK_SQL).fetchall())
    baseline = connection.execute(BASELINE_SQL).fetchall()[0]
    joined = connection.execute(MONTHLY_SQL).fetchall()[0]

    assert checks["products_duplicate_product_id_groups"] == 1
    assert baseline == (3, 4, Decimal("25.45"))
    assert joined == (3, 6, Decimal("45.65"))


def test_missing_products_are_reported_before_trusting_reduced_value(connection):
    connection.execute("DELETE FROM products WHERE product_id = 'p2'")

    checks = dict(connection.execute(CHECK_SQL).fetchall())
    baseline = connection.execute(BASELINE_SQL).fetchall()[0]
    joined = connection.execute(MONTHLY_SQL).fetchall()[0]

    assert checks["items_orphan_product_rows"] == 3
    assert baseline == (3, 4, Decimal("25.45"))
    assert joined == (1, 2, Decimal("20.20"))
