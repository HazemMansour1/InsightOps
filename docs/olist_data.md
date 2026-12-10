# Olist dataset (SCRUM-12)

## Source and attribution

Brazilian E-Commerce Public Dataset by Olist, provided by Olist through Kaggle:
<https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce>.

The Kaggle listing identifies the dataset license as **CC BY-NC-SA 4.0**:
<https://creativecommons.org/licenses/by-nc-sa/4.0/>.
The terms require attribution and noncommercial use; shared adaptations must use
the same license. Review the source's current terms and the full license before
redistributing data or adaptations. This repository does not distribute raw data.

## Manual download

1. Open the official Kaggle dataset page above and sign in if prompted.
2. Review the dataset terms and download the dataset ZIP.
3. Create `data/raw/` at the repository root and extract the CSVs directly into it.
   Avoid an extra nested directory. Keep the ZIP outside the repository or inside
   `data/raw/` as well.
4. Record the download date and Kaggle dataset version when obtaining a new copy.
5. Run the verification command below from the repository root.

The current copy was checked locally on 2026-12-09. Its original download date and
Kaggle version were not recorded; do not infer a version from the row counts.

## Required files

| Path | Contents |
| --- | --- |
| `data/raw/olist_orders_dataset.csv` | Orders, status, and timestamps |
| `data/raw/olist_order_items_dataset.csv` | Order items, products, sellers, and prices |
| `data/raw/olist_products_dataset.csv` | Product categories and physical attributes |

Other downloaded CSVs may remain in `data/raw/`; this check only reads these three.
The entire `data/raw/` directory is ignored by Git. Commit this guide, source code,
and tests, but not the CSVs or archive.

## Verification

After following the project setup instructions in the root README, run:

```powershell
uv run python src/insightops/datasets/verify_olist.py --data-dir data/raw
```

The checker uses only the Python standard library. It requires exact headers in
the expected order, including the original `product_name_lenght` and
`product_description_lenght` spellings. It accepts UTF-8 with or without a BOM,
allows empty field values, and checks that every data record has the expected
number of fields. Files must contain at least one data record. Quoted values with
embedded newlines are counted as one record.

It streams records and prints counts excluding headers. Missing files, incorrect
headers, empty files, invalid encoding, or detected malformed CSVs produce an
`ERROR:` message on standard error and exit code 1. It does not validate business
values, types, relationships, or fixed dataset row counts.

Local verification on 2026-12-09 reported:

```text
olist_orders_dataset.csv: 99441 rows
olist_order_items_dataset.csv: 112650 rows
olist_products_dataset.csv: 32951 rows
```

Run the independent tests and lint check with:

```powershell
uv run pytest
uv run ruff check .
```

Tests generate small synthetic CSVs in temporary directories; they do not read
`data/raw/`, contact Kaggle, or require credentials. The downloaded files are only
needed for the manual verification command.

Validation on 2026-12-09: all 27 tests passed, Ruff passed, and `git diff --check`
passed. Git confirmed the three required CSVs are ignored and no files under
`data/raw/` are tracked. In the coding sandbox, checks used the existing virtual
environment with `uv run --offline --no-sync` and temporary cache directories
because the default uv and pytest cache locations were not writable.

## DuckDB ingestion (SCRUM-19)

Install the locked dependencies and run ingestion from the repository root:

```powershell
uv sync --locked
uv run --directory src python -m insightops.datasets.ingest_olist
```

`--directory src` allows Python to import the source package without installing
the project itself. Default input and database paths are anchored to the project
root, so this change of working directory does not change their meaning.

To override paths, use absolute paths or paths relative to `src`:

```powershell
uv run --directory src python -m insightops.datasets.ingest_olist --data-dir ../data/raw --db ../data/processed/olist.duckdb
```

The three required CSVs map to `orders`, `order_items`, and `products`. The existing
CSV checker validates all inputs before the database is opened. DuckDB then
replaces those tables inside one explicit transaction and checks each table's
columns and row count against its source CSV before committing. A load or
validation failure rolls back the table replacements. Other existing tables are
left alone. Repeating ingestion replaces data rather than appending it.

Identifier columns `order_id`, `customer_id`, `product_id`, and `seller_id` are
explicitly read as `VARCHAR`, preserving leading zeros. DuckDB infers remaining
types using the entire CSV. This is an initial load, not a fixed business schema;
type inference can change with different input data. No key constraints, cleaning,
or relationship validation are added.

After closing the writer, the command reopens the database in read-only mode,
prints verified source/database counts and columns, and executes these queries:

```sql
SELECT COUNT(*) AS order_count FROM orders;

SELECT order_status, COUNT(*) AS order_count
FROM orders
GROUP BY order_status
ORDER BY order_status;
```

The database persists at `data/processed/olist.duckdb`. The complete
`data/processed/` directory, including journals and temporary files, is ignored by
Git. Keep this generated database and all downloaded CSVs out of commits.
Errors print `ERROR:` to standard error and return exit code 1.

The ingestion tests create synthetic CSVs and temporary database files. They
verify persistence, identifiers, query results, repeatability, replacement,
rollback, and CLI errors without reading the downloaded dataset or using a
network connection. Run them with the normal project checks:

```powershell
uv run pytest
uv run ruff check .
```

### Verified local results (2026-12-10)

Both ingestion runs completed successfully with the same CSV and database counts:

| Table | CSV rows | Database rows |
| --- | ---: | ---: |
| `orders` | 99,441 | 99,441 |
| `order_items` | 112,650 | 112,650 |
| `products` | 32,951 | 32,951 |

The first read-only query returned `order_count = 99441`. The second returned:

| order_status | order_count |
| --- | ---: |
| approved | 2 |
| canceled | 625 |
| created | 5 |
| delivered | 96,478 |
| invoiced | 314 |
| processing | 301 |
| shipped | 1,107 |
| unavailable | 609 |

All 38 tests and Ruff passed with DuckDB 2.0.1 on Python 3.12.12. Locked offline
sync also succeeded. Sandbox verification used a temporary uv cache and
`uv run --offline --no-sync`, with a temporary pytest cache, to avoid the cache
permission restrictions described above. The normal commands remain unchanged.

## Schema and sales joins (SCRUM-20)

See [the schema and join reference](olist_schema.md) for table grain, observed column
types and null counts, verified keys, and reproducible SQL commands. The SQL files
contain no local paths; the caller selects the database through a read-only
connection.

Run `sql/check_olist_joins.sql` before trusting the aggregation in
`sql/monthly_merchandise_value.sql`. The example measures item-price merchandise
value for delivered orders purchased in January 2018, excluding freight and
payments; it is not necessarily recognized revenue. The schema document records
the result and compares it with the aggregation before the products join.
