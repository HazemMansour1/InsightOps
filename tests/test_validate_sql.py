from pathlib import Path

import pytest

from insightops.datasets.registry import dataset_schema
from insightops.queries.validate_sql import MAX_SQL_BYTES, validate_sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT COUNT(*) FROM orders",
        "SELECT * FROM MAIN.ORDERS ORDER BY order_id LIMIT 5",
        "SELECT order_status, COUNT(DISTINCT order_id) FROM orders GROUP BY order_status HAVING COUNT(*) > 1",
        "SELECT o.order_id, i.price FROM orders o LEFT JOIN order_items i USING (order_id)",
        "WITH delivered AS (SELECT * FROM orders WHERE order_status = 'delivered') SELECT COUNT(*) FROM delivered",
        "SELECT * FROM (SELECT order_id FROM orders) AS selected",
        "SELECT order_id FROM orders WHERE order_id IN (SELECT order_id FROM order_items)",
        "SELECT o.order_id FROM orders o WHERE EXISTS (SELECT 1 FROM order_items i WHERE i.order_id = o.order_id)",
        "SELECT DATE_TRUNC('month', order_purchase_timestamp), EXTRACT(YEAR FROM order_purchase_timestamp), COUNT(*) FROM orders GROUP BY 1, 2",
        "SELECT CASE WHEN price > 5 THEN 'high' ELSE 'low' END FROM order_items",
        "SELECT 'DROP; UPDATE; read_csv' AS label FROM orders; -- harmless comment",
        "SELECT AVG(price), MIN(price), MAX(price), SUM(price), NULLIF(COUNT(*), 0) FROM order_items",
    ],
)
def test_supported_queries_normalize(sql):
    normalized = validate_sql(sql)
    assert normalized.startswith(("SELECT", "WITH"))
    assert validate_sql(normalized) == normalized


def test_scrum20_reference_query_is_supported():
    sql = (
        Path(__file__).resolve().parents[1] / "sql/monthly_merchandise_value.sql"
    ).read_text()
    assert "DECIMAL(18, 2)" in validate_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "   ",
        "-- comment only",
        "SELECT FROM",
        "SELECT 1",
        "DROP TABLE orders",
        "UPDATE orders SET order_status = 'canceled'",
        "INSERT INTO orders VALUES ('x')",
        "DELETE FROM orders",
        "CREATE TABLE stolen AS SELECT * FROM orders",
        "COPY orders TO 'output.csv'",
        "COPY orders FROM 'input.csv'",
        "ATTACH 'other.duckdb' AS other",
        "INSTALL httpfs",
        "LOAD httpfs",
        "PRAGMA database_list",
        "SET enable_external_access = true",
        "RESET memory_limit",
        "CALL checkpoint()",
        "EXPORT DATABASE 'dump'",
        "VACUUM",
        "SELECT * FROM orders; DROP TABLE orders",
        "SELECT * FROM orders; SELECT * FROM products",
        "SELECT * FROM customers",
        "SELECT * FROM other.orders",
        "SELECT * FROM olist.main.orders",
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM sqlite_master",
        "SELECT * FROM 'orders.csv'",
        "SELECT * FROM read_csv('private.csv')",
        "SELECT * FROM read_parquet('https://example.com/data')",
        "SELECT * FROM glob('*')",
        "SELECT * FROM query_table('orders')",
        "SELECT * FROM query('SELECT * FROM orders')",
        "SELECT * FROM range(100)",
        "SELECT getenv('GROQ_API_KEY') FROM orders",
        "SELECT current_setting('memory_limit') FROM orders",
        "SELECT write_log('text') FROM orders",
        "SELECT main.count(*) FROM orders",
        "SELECT repeat(order_id, 1000000000) FROM orders",
        "SELECT * FROM orders WHERE order_id IN (SELECT order_id FROM customers)",
        "SELECT (SELECT content FROM read_text('private.txt')) FROM orders",
        "WITH hidden AS (SELECT * FROM read_csv('private.csv')) SELECT * FROM orders",
        "WITH hidden AS (SELECT * FROM customers) SELECT * FROM orders",
        "WITH orders AS (SELECT * FROM products) SELECT * FROM orders",
        "WITH c AS (SELECT * FROM orders), c AS (SELECT * FROM products) SELECT * FROM c",
        "WITH RECURSIVE c AS (SELECT * FROM orders) SELECT * FROM c",
        "SELECT * FROM orders UNION ALL SELECT * FROM orders",
        "SELECT ROW_NUMBER() OVER () FROM orders",
        "SELECT * FROM orders USING SAMPLE 10 ROWS",
        "SELECT CAST(order_id AS BLOB) FROM orders",
        "SELECT * FROM orders INTO OUTFILE 'dump.csv'",
    ],
)
def test_unsafe_invalid_or_unsupported_sql_is_rejected(sql):
    with pytest.raises(ValueError):
        validate_sql(sql)


def test_large_input_is_rejected_before_parsing():
    with pytest.raises(ValueError, match="16 KiB"):
        validate_sql("SELECT '" + "x" * MAX_SQL_BYTES + "' FROM orders")


def test_qualified_cte_name_cannot_hide_a_physical_table():
    with pytest.raises(ValueError, match="Qualified references"):
        validate_sql("WITH hidden AS (SELECT * FROM orders) SELECT * FROM main.hidden")


def test_deep_expression_is_rejected():
    with pytest.raises(ValueError, match="complexity|parsed"):
        validate_sql("SELECT " + "(" * 80 + "price" + ")" * 80 + " FROM order_items")


def test_allowlists_are_scoped_to_each_call(shop_dataset):
    shop_tables = set(dataset_schema(shop_dataset))
    sql = "SELECT region FROM customers"
    assert validate_sql(sql, allowed_tables=shop_tables) == sql
    with pytest.raises(ValueError, match="outside the selected dataset"):
        validate_sql(sql)
    assert validate_sql("SELECT * FROM products")
    with pytest.raises(ValueError, match="outside the selected dataset"):
        validate_sql("SELECT * FROM products", allowed_tables=shop_tables)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM order_items",
        "SELECT * FROM main.products",
        "WITH hidden AS (SELECT * FROM products) SELECT * FROM orders",
        "SELECT * FROM orders WHERE order_id IN (SELECT order_id FROM order_items)",
        "WITH customers AS (SELECT * FROM orders) SELECT * FROM customers",
        "DROP TABLE orders",
        "UPDATE orders SET order_status = 'bad'",
        "COPY orders TO 'dump.csv'",
        "ATTACH 'other.duckdb' AS other",
        "SET enable_external_access = true",
        "SELECT * FROM orders; SELECT * FROM customers",
        "SELECT * FROM read_csv('private.csv')",
        "WITH hidden AS (SELECT * FROM read_text('private.txt')) SELECT * FROM orders",
        "SELECT getenv('GROQ_API_KEY') FROM orders",
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM other.main.orders",
        "WITH RECURSIVE c AS (SELECT * FROM orders) SELECT * FROM c",
    ],
)
def test_selected_dataset_preserves_sql_restrictions(shop_dataset, sql):
    with pytest.raises(ValueError):
        validate_sql(sql, allowed_tables=set(dataset_schema(shop_dataset)))


def test_empty_allowlist_does_not_fall_back_to_olist():
    with pytest.raises(ValueError, match="outside the selected dataset"):
        validate_sql("SELECT * FROM orders", allowed_tables=set())


def test_allowlist_identifiers_are_case_insensitive():
    assert validate_sql("SELECT * FROM MAIN.ORDERS", allowed_tables={"ORDERS"})
