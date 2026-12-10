# Olist schema and sales joins (SCRUM-20)

Observed in the local database created by SCRUM-19 on 2026-12-10, using DuckDB
2.0.1. These are measurements of this copy, not guarantees about future downloads.
See [the Olist data guide](olist_data.md) for source attribution, licensing, and ingestion.

## Table grain and relationships

Grain means what one row represents.

| Table | Grain | Rows | Observed unique key |
| --- | --- | ---: | --- |
| `orders` | One order | 99,441 | `order_id` |
| `order_items` | One item line within an order | 112,650 | (`order_id`, `order_item_id`) |
| `products` | One product | 32,951 | `product_id` |

| Join | Relationship |
| --- | --- |
| `orders.order_id = order_items.order_id` | One order to zero or many item lines; each item references one order |
| `order_items.product_id = products.product_id` | Many item lines to one product; products may have no referencing items |

An `order_item_id` identifies a line within its order, not across the whole table.
The same product may appear in multiple lines, including within one order.
Joining items repeats the order row, so count contributing orders with
`COUNT(DISTINCT orders.order_id)` and item lines with `COUNT(*)`.

The keys above are verified unique and non-null in this copy. No primary-key,
foreign-key, or other constraints are declared in these tables; all columns are
nullable in the database schema. Future loads must be checked again.

## Observed column types and nulls

Types come from `DESCRIBE`, not assumed CSV schemas. IDs are stored as text;
other types were inferred during ingestion. Original `lenght` spellings are kept.

### orders

| Column | Type | Null rows | Meaning |
| --- | --- | ---: | --- |
| `order_id` | VARCHAR | 0 | Order identifier; observed key |
| `customer_id` | VARCHAR | 0 | Customer reference; customer table is not loaded |
| `order_status` | VARCHAR | 0 | Status in the downloaded snapshot |
| `order_purchase_timestamp` | TIMESTAMP | 0 | Purchase time; monthly aggregation date |
| `order_approved_at` | TIMESTAMP | 160 | Approval time |
| `order_delivered_carrier_date` | TIMESTAMP | 1,783 | Carrier handoff time |
| `order_delivered_customer_date` | TIMESTAMP | 2,965 | Customer delivery time |
| `order_estimated_delivery_date` | TIMESTAMP | 0 | Estimated delivery date |

### order_items

| Column | Type | Null rows | Meaning |
| --- | --- | ---: | --- |
| `order_id` | VARCHAR | 0 | Order reference; part of observed key |
| `order_item_id` | BIGINT | 0 | Item line identifier within the order; part of observed key |
| `product_id` | VARCHAR | 0 | Product reference |
| `seller_id` | VARCHAR | 0 | Seller reference; seller table is not loaded |
| `shipping_limit_date` | TIMESTAMP | 0 | Shipping deadline |
| `price` | DOUBLE | 0 | Item price; measure summed below |
| `freight_value` | DOUBLE | 0 | Item freight amount; excluded from merchandise value |

### products

| Column | Type | Null rows | Meaning |
| --- | --- | ---: | --- |
| `product_id` | VARCHAR | 0 | Product identifier; observed key |
| `product_category_name` | VARCHAR | 610 | Category name |
| `product_name_lenght` | BIGINT | 610 | Name character count |
| `product_description_lenght` | BIGINT | 610 | Description character count |
| `product_photos_qty` | BIGINT | 610 | Photo count |
| `product_weight_g` | BIGINT | 2 | Weight in grams |
| `product_length_cm` | BIGINT | 2 | Length in centimeters |
| `product_height_cm` | BIGINT | 2 | Height in centimeters |
| `product_width_cm` | BIGINT | 2 | Width in centimeters |

Missing metadata is not a missing product reference. A null category does not
exclude a product from the example join, which uses only `product_id`.

## Verified key and join checks

Run [check_olist_joins.sql](../sql/check_olist_joins.sql) before relying on the
monthly query. It returns one row per check, including explicit zeros:

| check_name | violation_count |
| --- | ---: |
| items_duplicate_key_groups | 0 |
| items_null_order_id | 0 |
| items_null_order_item_id | 0 |
| items_null_price | 0 |
| items_null_product_id | 0 |
| items_orphan_order_rows | 0 |
| items_orphan_product_rows | 0 |
| orders_duplicate_order_id_groups | 0 |
| orders_null_order_id | 0 |
| orders_null_purchase_timestamp | 0 |
| products_duplicate_product_id_groups | 0 |
| products_null_product_id | 0 |

Duplicate counts measure repeated non-null key groups, not excess rows. Null key
rows are reported separately. Orphan counts measure item rows with a non-null
reference that has no matching parent. Repeated item references to a valid parent
are expected and are not duplicate parent keys.

There are also **775 orders without any item rows**. This is different from an
orphan item: these orders contribute no item-price value and are not counted by
the inner-join aggregation. The check is reproducible with:

```sql
SELECT COUNT(*) AS orders_without_items
FROM orders
WHERE NOT EXISTS (
    SELECT 1 FROM order_items WHERE order_items.order_id = orders.order_id
);
```

Inspect the loaded types with `DESCRIBE orders;`, `DESCRIBE order_items;`, and
`DESCRIBE products;`. To reproduce a column's null count, use, for example:

```sql
SELECT COUNT(*) AS null_rows
FROM products
WHERE product_category_name IS NULL;
```

## January 2018 item-price merchandise value

[monthly_merchandise_value.sql](../sql/monthly_merchandise_value.sql) is the
executable example. It uses purchase timestamps from **2018-01-01 inclusive to
2018-02-01 exclusive**, using the stored timestamps without timezone conversion.
Only orders whose snapshot status is `delivered` are included. This is not a
filter on delivery date or a reconstruction of the status as of January 2018.

The query sums item `price`, excluding freight and payments. It is **item-price
merchandise value, not necessarily recognized revenue**. It does not reconcile
payments, returns, refunds, or accounting adjustments. Each price is cast to
`DECIMAL(18,2)` before summing for decimal arithmetic at two-place precision; the
stored `DOUBLE` column is unchanged. An empty selection returns zero value and
zero counts. The query does not use `SUM(DISTINCT price)`: equal prices can belong
to different legitimate item lines.

The observed result, verified with and without the products join, is:

| Aggregation | Distinct contributing orders | Item rows | Item-price merchandise value |
| --- | ---: | ---: | ---: |
| `orders` + `order_items` | 7,069 | 8,037 | 924,645.00 |
| `orders` + `order_items` + `products` | 7,069 | 8,037 | 924,645.00 |

Both SQL scripts contain only read-only SQL over the three tables. They contain
no local database paths, CSV paths, credentials, or environment configuration.
The caller chooses the database connection. Neither script repairs bad data or
enforces constraints: stop and investigate if any key/join check is nonzero.

## Run the SQL against the local database

From the repository root, after setup and SCRUM-19 ingestion:

```powershell
@'
from pathlib import Path
import duckdb

with duckdb.connect("data/processed/olist.duckdb", read_only=True) as connection:
    checks = connection.execute(
        Path("sql/check_olist_joins.sql").read_text(encoding="utf-8")
    ).fetchall()
    for name, count in checks:
        print(f"{name}: {count}")
    if any(count for _, count in checks):
        raise SystemExit("Key/join checks failed; investigate before using totals.")

    result = connection.execute(
        Path("sql/monthly_merchandise_value.sql").read_text(encoding="utf-8")
    ).fetchall()
    print("order_count, item_count, item_price_merchandise_value")
    print(result)
'@ | uv run python -
```

The file path is supplied by this caller, not embedded in SQL. To use a different
database, change the connection argument. All validation above used a read-only
connection and did not rebuild or modify the local tables.

## Automated checks

`tests/test_sales_joins.py` executes the SQL files against temporary synthetic
tables. It compares the two-table baseline with the three-table result, asserts
known exact totals, and checks distinct order counts, repeated prices, month
boundaries, status filtering, and empty results. It also injects invalid keys and
shows how duplicate products inflate values and missing products reduce them.

On 2026-12-10, all **62 tests** passed, Ruff passed, and all 12 local SQL checks
reported zero violations. Tests need no downloaded data, secrets, or network.
Sandbox runs used temporary uv/pytest caches and the existing environment via
`uv run --offline --no-sync`; normal project commands remain:

```powershell
uv run pytest
uv run ruff check .
```
