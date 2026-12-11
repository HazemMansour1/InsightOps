# Local multi-CSV import (SCRUM-25)

Import one or more local CSVs as one dataset. Each file becomes a separate table;
all tables share one isolated DuckDB database and one Dataset Context. No Groq
request, API key, Kaggle download, or network service is needed to import or query
reviewed SQL after environment setup. This is a local development feature.

## Import two files

From the repository root, create these files under ignored `data/raw/csv_example/`.

`orders.csv`:

```csv
order_id,customer_id,amount
0001,001,10.50
0002,001,5.00
0003,002,7.25
```

`customers.csv`:

```csv
customer_id,region
001,North
002,South
003,
```

Run:

```powershell
uv sync --locked
uv run --directory src python -m insightops.datasets.import_csv shop_example ../data/raw/csv_example/orders.csv ../data/raw/csv_example/customers.csv --type orders.order_id=VARCHAR --type "orders.amount=DECIMAL(18,2)"
```

The command prints JSON with the generated `dataset_id`, each table's actual row
count, column names/types, original names, and null counts. It exits with code 1
and an `ERROR:` message on failure, without reporting partial success. The example
creates three orders and three customers; `customers.region` has one null.

The published files are:

```text
data/processed/datasets/shop_example/
├── dataset.duckdb
├── context.json
└── profile.json
```

All are generated local state under the already ignored `data/processed/` tree.
Do not commit them or raw CSVs. The original inputs are left unchanged, and the
worker's private CSV copies are removed. Imported contexts are stored with their
database, separately from the committed Olist context in `data/contexts/olist.json`.

Reusing an existing dataset ID fails instead of replacing its data. Choose a new
ID to rerun an import. Built-in registrations, including `olist`, cannot be replaced
or shadowed by the importer.

## Names, types, and CSV rules

- File stems become table names; headers become column names. Names are converted
  to lowercase ASCII letters, digits, and underscores. A leading digit is prefixed
  with `_`. Generated identifiers are limited to 63 characters; names without an
  ASCII letter or digit are rejected. Dataset names cannot be paths, and Windows
  device names such as `con` are rejected for dataset IDs.
- Empty headers, duplicate headers, and collisions after normalization are errors.
  For example, `Order ID` and `order-id` collide. Two files producing the same table
  name also fail, even when they are in different input directories. The profile
  records original filenames/header spellings and their generated names.
- Inputs must be regular `.csv` files, UTF-8 with an optional BOM, comma-delimited,
  with double-quote escaping. A header and at least one data row are required.
  Quoted multiline values are supported within limits. Incorrect field counts,
  bad quoting, invalid encoding, and excess sizes fail; rows are never skipped to
  make an import succeed. This is not a general dialect/encoding detection framework.
- Types are inferred using the complete bounded snapshot. Columns named `id` or
  ending in `_id`, and columns containing integer-looking strings with leading
  zeros, default to `VARCHAR`. These are conservative preservation rules, not
  inferred keys, relationships, or business meanings.
- Empty fields, including quoted empty strings, are configured as SQL `NULL`.
  Null statistics describe the imported values. No cleaning or business validation
  is performed, and relationships/business definitions start empty. Descriptions
  are omitted rather than invented.

Use explicit type overrides whenever a value's spelling matters:

```powershell
uv run --directory src python -m insightops.datasets.import_csv codes ../data/raw/codes.csv --type codes.account=VARCHAR --type codes.flag=VARCHAR
```

Repeat `--type normalized_table.normalized_column=TYPE`. Supported types are
`VARCHAR`, `BOOLEAN`, `BIGINT`, `DOUBLE`, `DATE`, `TIMESTAMP`, and `DECIMAL(p,s)`
with precision 1–38 and scale 0–precision. Unknown targets, invalid types, and
duplicate overrides are rejected. Overrides are applied **during ingestion**, not
after inference/conversion. Failed conversions abort the entire dataset.

Explicit overrides take precedence over the preservation rules. A numeric override
can intentionally remove leading zeros; `DECIMAL` can round to its chosen scale.
Use `VARCHAR` for identifiers/codes whose exact textual representation must remain
unchanged. Inference cannot determine which numeric-looking fields are business IDs.

## Use the existing SQL pipeline

The importer does not edit `DATASETS` in Python. The registry resolves completed
managed directories using fixed filenames, validates Context v1 and dataset ID,
and rejects escaping paths/links. No database path is taken from CSV contents,
profile text, descriptions, or model output. No global active dataset is changed.

Run this offline example from the repository root:

```powershell
@'
from insightops.datasets.registry import load_dataset
from insightops.queries.execute_sql import execute_sql

dataset = load_dataset("shop_example")
sql = """
SELECT c.region, COUNT(*) AS order_count, SUM(o.amount) AS total_amount
FROM orders o JOIN customers c ON o.customer_id = c.customer_id
GROUP BY c.region ORDER BY c.region
"""
print(execute_sql(sql, dataset=dataset))
'@ | uv run --directory src python -
```

Result rows are `[["North", 2, "15.50"], ["South", 1, "7.25"]]`. Decimal values
are serialized as strings by the existing executor. The join above is explicitly
supplied in reviewed SQL; the importer does not discover or assert that relationship.

With Groq credentials configured, the existing generation/execution CLIs can use
`--dataset shop_example`. See [Text-to-SQL](text_to_sql.md) for commands, API error
handling, SQL allowlists, and execution limits. Context schema and business text
are supplied through the existing prompt boundaries; imported rows and profile
reports are not automatically sent to the model.

## Add reviewed business context

After import, add descriptions and confirm joins with the metadata editor:

```powershell
uv run --directory src python -m insightops.datasets.edit_context shop_example `
  --describe "orders.amount=Total order value in USD, excluding shipping." `
  --relationship orders.customer_id customers.customer_id many_to_one
```

The next SQL request uses the saved annotations. Schema, original values, database
permissions, and Olist remain unchanged. See [annotation editing](dataset_context.md#user-reviewed-annotations-scrum-26)
for batch updates, limits, atomic saves, and the meaning of `confirmed`.

## Limits and safe publication

| Limit | Default | CLI option |
| --- | ---: | --- |
| Files | 10 | `--max-files` |
| Bytes per file | 50 MiB | `--max-file-mb` |
| Total input bytes | 100 MiB | `--max-total-mb` |
| Columns per table | 256 | `--max-columns` |
| Data rows per table | 1,000,000 | `--max-rows` |
| Field bytes / DuckDB CSV line limit | 1 MiB | `--max-field-bytes` |
| DuckDB file plus WAL | 512 MiB | `--max-db-mb` |
| Overall import deadline | 30 seconds | `--timeout` |
| DuckDB memory setting | 256 decimal MB | `--memory-mb` |

Headers are additionally limited to 256 characters. Schema size is capped at
64 KiB for compatibility with the bounded SQL worker protocol; Context JSON is
capped at 256 KiB, the profile at 1 MiB, and the internal job at 128 KiB. Very large
schemas/queries can still exceed downstream limits and fail clearly. A row with
many large fields may exceed the CSV line limit even when each field fits.

The Python API `import_dataset(name, files, type_overrides=[...], limits={...})`
accepts byte-level limit overrides. Its keys/defaults are in `DEFAULT_LIMITS` in
`src/insightops/datasets/import_csv.py`. Limits must be positive; timeout must also
be finite. No output path or arbitrary database selection option is exposed.

The parent reserves the normalized ID using exclusive file creation. A fresh
worker copies and validates inputs, imports all tables in one transaction, validates
the generated context, and writes profiling. It uses isolated Python with a minimal
environment excluding API credentials. DuckDB allows only the private CSV paths,
disables extension installation/loading and persistent secrets, locks settings,
uses one thread and the memory budget, and disables temporary spill.

The parent monitors deadline and database/WAL size, terminates and reaps the worker
when necessary, then cleans failed staging files. After successful worker exit and
metadata checks, it renames the complete directory into its final location on the
same filesystem. Staging directories are never registrations. The per-ID reservation
prevents cooperating importers from racing; existing datasets are never overwritten.
The query engine's read-only settings, table/schema checks, external-access block,
timeouts, process cleanup, and row/byte limits remain unchanged.

An abrupt parent crash or OS/filesystem failure can leave `.staging-...` directories
or `.<dataset_id>.lock` files. They remain unregistered. Inspect them and confirm no
importer is active before manually removing stale artifacts; no force-overwrite or
automatic stale-lock recovery is provided.

These are application/engine limits, **not hard OS memory or disk quotas**. The
database size monitor can observe overshoot between polls, process startup/cleanup
adds timing overhead, and Python/CSV/native allocations are not all covered by
DuckDB's memory setting. The Windows subprocess is **not an OS sandbox**. Storage
must remain application-controlled; hostile same-user filesystem writers, multi-user
authorization, public uploads, and network/OS isolation require separate work.

## Verification

```powershell
uv run pytest
uv run ruff check .
uv run ruff format --check src/insightops/datasets/import_csv.py src/insightops/datasets/registry.py tests/test_import_csv.py tests/test_datasets.py
git diff --check
```

Offline tests use synthetic CSVs and temporary managed stores. They cover single-
and multi-file import, inference/null statistics, overrides and original values,
name collisions, invalid input, bounds, cleanup, no overwrites, reservations,
worker termination, restricted file access, managed path bindings, Olist defaults,
and mocked generation followed by actual SQL validation/restricted execution.

A separate live check on 2026-12-10 used the imported `scrum25_demo` dataset and
the configured Groq model `openai/gpt-oss-20b`. Three requests asked for total
orders, total order amount, and totals/counts by customer region. All generated
queries passed SQLGlot validation and restricted execution without repairs or
retries, matching independent reference SQL and source CSV calculations:

| Question | Verified result |
| --- | --- |
| Total orders | 3 |
| Total order amount | 22.75 |
| Amount / orders by region | North: 15.50 / 2; South: 7.25 / 1 |

The database SHA-256 was unchanged after execution. This verifies the three
questions against this small fixture; it is not a general model accuracy evaluation.
Live API calls remain separate from the offline automated tests.
