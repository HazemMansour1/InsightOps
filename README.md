# InsightOps
An Agentic AI platform for e-commerce analytics, combining natural language-to-SQL, RAG, and autonomous data investigation to generate evidence-based business insights.


## Development setup

Prerequisite: install uv.
This project uses Python 3.12, selected by `.python-version`.

From the repository root:

```powershell
uv sync --locked
uv run python --version
```

uv creates a local `.venv` and downloads Python if needed.
No manual virtual environment activation is required.

## Quality checks

```powershell
uv run pytest
uv run ruff check .
```

The smoke test checks that the source package imports.
These checks require no external services, API keys, or datasets.
Initial setup requires internet access to download Python and dependencies.

Commit `.python-version`, `pyproject.toml`, and `uv.lock`.
After changing dependencies, commit the updated lockfile.

## Local Olist data (SCRUM-12)

Follow [the dataset instructions](data/README.md) to download the Olist CSVs into
the ignored `data/raw/` directory. From the repository root, verify them with:

```powershell
uv run python src/insightops/verify_olist.py --data-dir data/raw
```

The checker prints data row counts for the three required files and exits with a
nonzero status if validation fails. Unit tests use temporary synthetic CSVs, so
`uv run pytest` works without downloading the dataset.

## Local DuckDB ingestion (SCRUM-19)

After downloading the CSVs, load them into `data/processed/olist.duckdb`:

```powershell
uv sync --locked
uv run --directory src python -m insightops.ingest_olist
```

The command replaces `orders`, `order_items`, and `products` in one transaction,
verifies CSV/database counts and columns, and displays total orders and counts by
order status using a new read-only connection. Reruns replace the three tables
without duplicating rows. The generated database directory is ignored by Git.
See [the data README](data/README.md#duckdb-ingestion-scrum-19) for options, SQL,
and verification details.

## Dataset metadata (SCRUM-23)

Olist is registered in [data/contexts/olist.json](data/contexts/olist.json), using
the version 1 Dataset Context format. See [the format and usage guide](data/dataset_context.md)
for its schema, relationships, business definitions, loading example, and trust
boundaries. Loading this metadata requires no database, downloaded data, or API key.
SCRUM-23 introduced metadata only. SCRUM-24 connects registered contexts to SQL
generation, validation, and execution; Olist remains the default dataset.

## Registered datasets (SCRUM-24)

The application-owned `DATASETS` dictionary in `src/insightops/datasets.py` binds
each dataset ID to its context file and DuckDB file. Only Olist ships as a default
registration; offline tests also register a small synthetic shop dataset.
Adding a trusted registration requires metadata and a prepared local database,
not changes to the SQL tools. There is no upload or automatic discovery feature.

Existing commands default to Olist. To select it explicitly:

```powershell
uv run --directory src --env-file ../.env python -m insightops.generate_sql "How many orders are there?" --dataset olist
uv run --directory src --env-file ../.env python -m insightops.execute_sql "How many orders are there?" --dataset olist --execute
```

Dataset IDs do not resolve arbitrary paths. Unknown IDs and conflicting `--db`
overrides fail before Groq. `--db` remains supported only when it matches the
selected registration; use `--dataset` to select another registered database.
For Python usage, snapshot consistency, schema checks, and registration details,
see [the Dataset Context guide](data/dataset_context.md#registered-selection-scrum-24).

## Generate SQL with Groq (SCRUM-21)

This prototype accepts one English question and prints a generated DuckDB query.
It **never connects to DuckDB or executes model-generated SQL**. The downloaded
CSVs and local database are not needed for generation.

### Setup

From the repository root, install the locked dependencies:

```powershell
uv sync --locked
```

Create an API key in the [Groq console](https://console.groq.com/keys). Create an
ignored `.env` file at the repository root with both required variables:

```dotenv
GROQ_API_KEY=replace_with_your_actual_key
GROQ_MODEL=openai/gpt-oss-20b
```

Replace the key placeholder locally and never commit this file. Confirm it is
ignored with `git check-ignore -v .env`. uv loads it into the child process's
environment when explicitly given `--env-file`; no dotenv Python dependency is
needed. Existing shell variables override values in the file, so clear stale
`GROQ_API_KEY` or `GROQ_MODEL` shell variables if configuration differs from `.env`.

The model ID above is an example from the
[official Groq SDK](https://github.com/groq/groq-python). Verify its availability
and free-tier limits in your account before making a manual request; change
`GROQ_MODEL` if needed. The application has no default model, automatic retries,
or fallback to another model, provider, or paid plan. It uses the configured
account and model; it cannot enforce your provider account's billing settings.
Never commit or share the key. The application reads environment variables only;
it does not automatically load a `.env` file or need `python-dotenv`.

### Optional manual generation example

Run from the repository root:

```powershell
uv run --directory src --env-file ../.env python -m insightops.generate_sql "How much delivered-order merchandise value did we have in January 2018?"
```

`--directory src` makes the source package importable; `../.env` refers to the
root dotenv file from that directory. Alternatively, set both variables directly
in your shell and omit `--env-file ../.env`. Context-file paths are anchored to
the project root through the trusted registry. The prompt now reads the selected
Dataset Context, with structural schema in the system message and descriptive
metadata in a separate user message. For Olist, that metadata preserves grains,
joins, purchase periods, distinct order counts, and merchandise value excluding
freight/payments. Olist's Markdown and reference SQL remain documentation and
regression fixtures; they are no longer injected into every generation request.
Only the question and selected metadata are sent to Groq; database paths, raw
CSVs, and database rows are excluded. Description text cannot grant permissions,
and prompt separation alone does not guarantee resistance to prompt injection.

One request uses a 30-second timeout, zero SDK retries, temperature 0, and a
1,024-token completion limit. A low temperature does not guarantee deterministic
live output. Successful output is SQL text on standard output, with an optional
single enclosing SQL code fence removed. Errors go to standard error with exit
code 1. Missing credentials/model, authentication failures, rate limits or quota,
network errors, timeouts, API failures, and invalid completion formats are reported
without printing raw provider error bodies or credentials. Missing CLI arguments
use argparse's exit code 2. No request is retried automatically.

The basic format checks reject missing choices, incomplete responses, empty
content, obvious prose, and text not starting with `SELECT` or `WITH`. Unsupported
questions are requested to return a refusal marker, which becomes a clear error.
These checks **do not parse SQL or prove a single statement, authorized tables,
read-only behavior, syntax validity, or business correctness**. Model output is
untrusted. The separate SCRUM-22 executor below adds validation and restricted
local execution. Do not treat valid-looking SQL as a verified answer.

Manual live-generation status on 2026-12-10: **the user reported a successful
run** for the question above, using the configured model `openai/gpt-oss-20b`.
The reported SQL was:

```sql
SELECT
    COUNT(DISTINCT orders.order_id) AS order_count,
    COUNT(*) AS item_count,
    COALESCE(
        SUM(CAST(order_items.price AS DECIMAL(18, 2))), 0
    ) AS item_price_merchandise_value
FROM orders
JOIN order_items ON orders.order_id = order_items.order_id
JOIN products ON order_items.product_id = products.product_id
WHERE orders.order_status = 'delivered'
    AND orders.order_purchase_timestamp >= TIMESTAMP '2018-01-01 00:00:00'
    AND orders.order_purchase_timestamp < TIMESTAMP '2018-02-01 00:00:00';
```

This matched the SCRUM-20 reference query supplied in the prompt at that time. The generated
SQL was not executed in SCRUM-21, and reproducing a supplied example does not
demonstrate accuracy on unseen questions. No claim about the account's billing or
remaining free-tier quota was verified by this run.

### Offline tests

```powershell
uv run pytest
uv run ruff check .
git diff --check
```

`tests/test_generate_sql.py` mocks the Groq client and blocks HTTP sends. Tests
cover prompt grounding, environment configuration, successful output, API errors,
redacted diagnostics, invalid/truncated responses, CLI behavior, and generation
without opening DuckDB or requiring downloaded data. These tests verify application
behavior, not the semantic accuracy of a live model.

Offline validation on 2026-12-10: all 107 tests passed, Ruff passed, locked sync
passed, and `git diff --check` passed. Sandbox checks used temporary uv/pytest
caches and `uv run --offline --no-sync` against the synced environment.

## Validate and execute locally (SCRUM-22)

This is an **opt-in, single-user local prototype**, not a public SQL execution
service or a complete OS-level sandbox. Use only trusted, application-registered
databases. Keep the existing generation-only command when you only
want to inspect SQL.

### Question to bounded results

After setup, ingestion, and configuring the ignored root `.env`, run from the
repository root:

```powershell
uv sync --locked
uv run --directory src --env-file ../.env python -m insightops.execute_sql "How much delivered-order merchandise value did we have in January 2018?" --execute --timeout 10 --memory-mb 256
```

`--execute` explicitly opts in to local execution. Without it the command exits
before calling Groq. Invalid execution limits or a missing database file also fail
before making a Groq request. `--timeout` configures the overall worker deadline
in seconds (default 10); `--memory-mb` configures DuckDB's memory setting in decimal
MB (default 256). The default Olist registration uses `data/processed/olist.duckdb`.
`--dataset` selects an application-owned registration; `--db` can only confirm
that registration's path, not override it. Relative `--db` paths are resolved from
`src` when using `--directory src`.

The parent generates SQL once. A fresh child validates and runs it, returning
column names, JSON rows, and a `truncated` flag. The parent prints the SQL and
results, or an `ERROR:` message with exit code 1. Missing opt-in/arguments use exit
code 2. Results and engine errors are not sent back to Groq; there is no automatic
repair or retry. Decimal values and timestamps are serialized as strings to avoid
losing decimal precision. Queries without `ORDER BY` have no promised row order.

### Supported SQL and validation

`validate_sql(sql)` uses SQLGlot's DuckDB parser, identifier normalization, and
scope analysis. It accepts one ordinary SELECT, including supported nonrecursive
CTEs, subqueries, joins, filters, grouping, HAVING, ordering, and limits. Every
nested expression is checked, including unused CTE definitions. Only references
to the selected context's authorized tables (unqualified or in `main`) are allowed;
Olist defaults to `orders`, `order_items`, and `products`.
CTE names must be unique and cannot shadow those base table names. Columns still
need to bind successfully in DuckDB; parsing does not establish semantic validity.

The expression/function allowlist is intentionally small: basic arithmetic,
comparisons, CASE, `COUNT`, `SUM`, `AVG`, `MIN`, `MAX`, `COALESCE`, `NULLIF`, simple
primitive casts, `DATE_TRUNC`, and `EXTRACT`. Unsupported functions and syntax are
rejected instead of being passed through. Input is limited to 16 KiB, 2,048 syntax
nodes, and depth 64. Comments are removed from the normalized SQL before execution.

Mutations, DDL, COPY, ATTACH, INSTALL/LOAD, PRAGMA/SET/RESET, multiple executable
statements, external/file scans, table functions, other catalogs/schemas, system
tables, user-defined functions, recursive CTEs, set operations, and windows are
not supported. The executor also rejects views in place of registered base tables
and stored user-defined functions/macros that might change name resolution. Before
query execution, authorized tables must match the context's complete column/type
definitions, including rejecting extra columns that `SELECT *` might expose.

### Execution controls and limits

- Parsing and execution occur in a fresh Python subprocess, with a minimal
  environment that excludes Groq and other API credentials. Python uses isolated
  import mode with only our trusted source directory added. SQL is sent through
  a size-limited pipe, never interpolated into a shell command.
- DuckDB opens the existing database with `read_only=True`. External access,
  extension auto-install/auto-load, unsigned extensions, and persistent secret
  creation are disabled. No external path exceptions are granted.
- Configuration is locked before processing query SQL. DuckDB uses one thread,
  the configured memory setting, no temporary spill directory, and zero spill
  capacity. Queries that need more supported memory fail rather than spilling.
- The overall worker deadline covers startup, parsing, database checks, execution,
  fetching, and IPC after process creation begins. DuckDB also receives an engine
  timeout based on the remaining budget. The parent kills and waits for the child
  on deadline or output overflow and discards partial results. OS process creation
  and termination/scheduling can add overhead; this is not a real-time guarantee.
- The normalized SELECT is wrapped with a row cap, then fetched incrementally.
  Defaults are at most 100 rows and 1 MiB of serialized worker output, with bounded
  reads in the parent. Oversized output is marked `truncated`, including when a
  single cell cannot fit. Excessive column metadata produces a clear error.
  Trusted Python callers can lower `max_rows`/`max_bytes`; the absolute pipe cap
  remains 1 MiB. A row limit does not bound aggregation or join work, so the time
  and memory controls still matter.

### Important Windows and security limitations

**Parsing, DuckDB configuration, and a subprocess are defense in depth, not an
OS security boundary.** On Windows the child still runs as your user. It is not
an AppContainer, restricted account, VM, or Windows Job Object. No OS filesystem
or network isolation is applied. Removing secrets from the environment does not
prevent a compromised process from reading user-accessible files, including
`.env`. Parent termination targets the worker, not an arbitrary descendant tree.

DuckDB's memory setting does not cap all native/Python process allocations.
Python's Unix `resource` limits are not available on Windows; there is no hard
process RSS/CPU quota here. The same-user subprocess design is not an OS sandbox
on other platforms either. It cannot eliminate parser/engine bugs, denial of
service, or mistakes in the supported SQL policy, and does not prove business
correctness. Database files from untrusted writers are also unsafe to open.

Before exposing execution to hostile users, use a real OS isolation boundary with
filesystem, network, and resource controls. That deployment work is outside this
ticket. See [DuckDB's security model](https://duckdb.org/security) and
[Python's resource availability](https://docs.python.org/3.12/library/resource.html).

### Offline execution example

This executes the reviewed reference query without Groq or credentials:

```powershell
@'
import json
from pathlib import Path
from insightops.execute_sql import execute_sql

sql = Path("../sql/monthly_merchandise_value.sql").read_text(encoding="utf-8")
print(json.dumps(execute_sql(sql), indent=2))
'@ | uv run --directory src python -
```

Verified on the local database on 2026-12-10:

```json
{
  "columns": ["order_count", "item_count", "item_price_merchandise_value"],
  "rows": [[7069, 8037, "924645.00"]],
  "truncated": false
}
```

`DROP TABLE orders` was rejected with `Exactly one SELECT statement is required.`
An external `read_csv` scan was rejected with `Table functions and file scans are
forbidden.` A SHA-256 comparison confirmed that the local database bytes were
unchanged after the successful query and rejected attempts. No new live Groq call
was made for these checks.

The new offline tests use temporary DuckDB fixtures and mocked generation. They
cover correct queries, malicious/nested SQL, read-only/external restrictions,
database integrity, row/byte caps, memory failures, an expensive query, parent
termination of an unresponsive worker, output overflow, and CLI opt-in/errors.

Validation on 2026-12-10: **204 tests passed**, Ruff passed, locked offline sync
passed, and `git diff --check` passed with DuckDB 2.0.1 and SQLGlot 30.40.0.
Tests used temporary data and mocked Groq responses. Sandbox runs used temporary
uv/pytest caches and the synced environment with `uv run --offline --no-sync`.
