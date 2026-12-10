"""Small registered databases shared by Text-to-SQL tests; no external data."""

import json

import duckdb
import pytest

from insightops.datasets import registry as datasets


@pytest.fixture
def database(tmp_path, monkeypatch):
    """Register a temporary database with Olist's complete observed schema."""
    path = tmp_path / "olist.duckdb"
    with duckdb.connect(str(path)) as connection:
        connection.execute("""
            CREATE TABLE orders (
                order_id VARCHAR, customer_id VARCHAR, order_status VARCHAR,
                order_purchase_timestamp TIMESTAMP, order_approved_at TIMESTAMP,
                order_delivered_carrier_date TIMESTAMP, order_delivered_customer_date TIMESTAMP,
                order_estimated_delivery_date TIMESTAMP
            );
            CREATE TABLE order_items (
                order_id VARCHAR, order_item_id BIGINT, product_id VARCHAR,
                seller_id VARCHAR, shipping_limit_date TIMESTAMP, price DOUBLE,
                freight_value DOUBLE
            );
            CREATE TABLE products (
                product_id VARCHAR, product_category_name VARCHAR,
                product_name_lenght BIGINT, product_description_lenght BIGINT,
                product_photos_qty BIGINT, product_weight_g BIGINT,
                product_length_cm BIGINT, product_height_cm BIGINT, product_width_cm BIGINT
            );
            INSERT INTO orders (order_id, order_status, order_purchase_timestamp) VALUES
                ('o1', 'delivered', '2018-01-01'),
                ('o2', 'delivered', '2018-01-31'),
                ('o3', 'canceled', '2018-01-10');
            INSERT INTO order_items (order_id, order_item_id, product_id, price) VALUES
                ('o1', 1, 'p1', 10.10), ('o1', 2, 'p1', 10.10),
                ('o2', 1, 'p2', 0.20), ('o3', 1, 'p2', 50);
            INSERT INTO products (product_id, product_category_name)
                VALUES ('p1', 'books'), ('p2', NULL);
        """)
    monkeypatch.setitem(
        datasets.DATASETS, "olist", {**datasets.DATASETS["olist"], "db_path": path}
    )
    return path


@pytest.fixture
def shop_dataset(database, tmp_path, monkeypatch):
    """A second registration shares orders' schema, but has its own rows and joins."""
    olist = datasets.load_dataset()
    order_columns = olist["context"]["tables"][0]["columns"]
    context = {
        "version": 1,
        "dataset_id": "shop",
        "tables": [
            {
                "name": "orders",
                "description": "One row per shop order.",
                "columns": [
                    {"name": column["name"], "type": column["type"]}
                    for column in order_columns
                ],
            },
            {
                "name": "customers",
                "columns": [
                    {"name": "customer_id", "type": "VARCHAR"},
                    {"name": "region", "type": "VARCHAR"},
                ],
            },
        ],
        "relationships": [
            {
                "from_table": "orders",
                "from_column": "customer_id",
                "to_table": "customers",
                "to_column": "customer_id",
                "cardinality": "many_to_one",
                "status": "confirmed",
            }
        ],
        "business_definitions": {"order_count": "Count shop orders with COUNT(*)."},
    }
    context_path = tmp_path / "shop.json"
    context_path.write_text(json.dumps(context), encoding="utf-8")
    path = tmp_path / "shop.duckdb"
    with duckdb.connect(str(path)) as connection:
        connection.execute("""
            CREATE TABLE orders (
                order_id VARCHAR, customer_id VARCHAR, order_status VARCHAR,
                order_purchase_timestamp TIMESTAMP, order_approved_at TIMESTAMP,
                order_delivered_carrier_date TIMESTAMP, order_delivered_customer_date TIMESTAMP,
                order_estimated_delivery_date TIMESTAMP
            );
            CREATE TABLE customers (customer_id VARCHAR, region VARCHAR);
            INSERT INTO orders (order_id, customer_id) VALUES ('shop-1', 'c1'), ('shop-2', 'c2');
            INSERT INTO customers VALUES ('c1', 'east'), ('c2', 'west');
        """)
    monkeypatch.setitem(
        datasets.DATASETS, "shop", {"context_path": context_path, "db_path": path}
    )
    return datasets.load_dataset("shop")
