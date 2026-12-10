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
in your shell and omit `--env-file ../.env`. Reference-file paths are anchored to
the project root. The prompt reads the committed
[schema and business rules](data/schema.md) and
[reference SQL](sql/monthly_merchandise_value.sql) as static context. It authorizes
only `orders`, `order_items`, and `products`, explains their grain and joins, and
uses purchase timestamps, distinct order counts, and item-price merchandise value
excluding freight/payments. The reference month's dates and delivery filter are
examples, not defaults for every question. Only the question and static reference
context are sent to Groq; the generator does not read raw CSVs or database rows.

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
untrusted; SQL validation and sandboxed read-only execution belong to a separate
task. Do not treat valid-looking SQL as a verified answer.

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

This matches the SCRUM-20 reference query supplied in the prompt. The generated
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
