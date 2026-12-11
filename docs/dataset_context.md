# Dataset Context version 1 (SCRUM-23)

A Dataset Context is JSON metadata describing a dataset. It contains no data
rows, credentials, database paths, SQL permissions, or executable configuration.
The standard-library loader returns an ordinary Python dictionary. No new
dependencies, classes, services, or database connector framework are required.

## Minimal example

```json
{
  "version": 1,
  "dataset_id": "example",
  "tables": [
    {
      "name": "sales",
      "columns": [
        {"name": "sale_id", "type": "VARCHAR"},
        {"name": "amount", "type": "DOUBLE", "description": "Item price excluding tax."}
      ]
    }
  ],
  "relationships": [],
  "business_definitions": {
    "sale_count": "One row represents one sale; count rows."
  }
}
```

## Fields and validation

| Field | Requirement |
| --- | --- |
| `version` | Required integer `1`; booleans and other versions are rejected. This versions the format, not the underlying dataset. |
| `dataset_id` | Required simple ASCII identifier. It identifies metadata, not a filesystem path or authorization token. |
| `tables` | Required nonempty array of objects containing `name`, a nonempty `columns` array, and an optional `description`. |
| `columns` entry | Required `name` and `type`, with an optional `description`. Types are nonempty observed DuckDB type labels, such as `VARCHAR`, `DOUBLE`, or `DECIMAL(18,2)`. |
| `relationships` | Required array; use `[]` when none are known. Each entry has the six fields shown below. |
| `business_definitions` | Optional object mapping simple identifier names to nonempty text describing metrics or business rules. |

Identifiers match `[A-Za-z_][A-Za-z0-9_]*`. Table names must be unique within the
context; column names must be unique within each table. Checks and relationship
lookups ignore ASCII case, matching DuckDB identifier resolution. Original
spelling and case are preserved. The CSV importer maps other source labels to
these safe internal identifiers and keeps the source names in its profile.

Optional descriptions must be nonempty text when present. Unknown fields,
missing required fields, duplicate JSON object keys, and malformed JSON or UTF-8
are rejected. Unsupported format versions fail explicitly rather than being
silently interpreted as version 1. Missing/unreadable files raise normal
filesystem errors; malformed metadata raises `ValueError`.

Relationships use this form:

```json
{
  "from_table": "order_items",
  "from_column": "product_id",
  "to_table": "products",
  "to_column": "product_id",
  "cardinality": "many_to_one",
  "status": "observed"
}
```

Both endpoints must reference columns belonging to their named tables in the
same context. Cardinality is relative to `from` and `to`: `one_to_one`,
`one_to_many`, `many_to_one`, or `many_to_many`. Status is `observed` (supported by
checks on a dataset copy) or `confirmed` (explicitly reviewed by a person).
Neither status declares or enforces a database constraint. Version 1 represents
single-column joins only; composite relationships are outside this task.

The validator checks metadata shape and internal references. It does not open a
database, verify type labels with DuckDB, check data values, or prove that a
relationship/cardinality is true. A changed dataset must be checked again.

## Olist registration and usage

[data/contexts/olist.json](../data/contexts/olist.json) registers Olist's three tables and all
24 columns. It records observed types, table grains, the two observed item-to-parent
relationships, and business definitions from [the Olist schema](olist_schema.md). It preserves
the original `lenght` column spellings. Source attribution and data reproduction
remain in [the Olist data guide](olist_data.md).

`OLIST_CONTEXT_PATH` is the application-owned metadata location, anchored to the
repository rather than the working directory. No database is rebuilt or moved.
From the repository root:

```powershell
@'
from insightops.datasets.dataset_context import OLIST_CONTEXT_PATH, load_dataset_context

context = load_dataset_context(OLIST_CONTEXT_PATH)
print(context["dataset_id"])
for table in context["tables"]:
    print(f"{table['name']}: {len(table['columns'])} columns")
'@ | uv run --directory src python -
```

Expected output is `olist`, followed by `orders: 8 columns`,
`order_items: 7 columns`, and `products: 9 columns`. This works without Kaggle
files, a DuckDB database, an API key, or network access after environment setup.
`validate_dataset_context(context)` also checks an already-loaded dictionary
without modifying it.

## Trust and integration boundaries

The checked-in Olist schema is maintained by the application. Successfully
parsing another JSON file does **not** make its schema trusted or authorize its
tables. The caller chooses the metadata path; dataset IDs are not resolved into
arbitrary file paths. Database selection and SQL permissions remain under
application control in the existing SQL code.

Descriptions and business definitions are untrusted text, even when reviewed by
a user. Keep them separate from structural fields and system instructions; never
execute them, interpret them as permissions, or promote them to LLM instructions.
This loader stores text without sending it to an LLM. It is not a prompt-injection
filter or an upload security boundary; it currently reads application-chosen
local metadata, without upload-size/resource controls.

SCRUM-23 introduced metadata only. SCRUM-24 connects the context to SQL generation,
validation, and execution as described below. SCRUM-25 adds local multi-CSV import
and schema discovery; SCRUM-26 adds explicit annotation editing through a local CLI.
Upload UI remains future work. Offline tests use synthetic metadata,
temporary databases, and the checked-in Olist context; no downloaded data is needed.

## Registered selection (SCRUM-24)

`src/insightops/datasets/registry.py` contains the application-owned `DATASETS` dictionary:

```python
DATASETS = {
    "olist": {
        "context_path": OLIST_CONTEXT_PATH,
        "db_path": PROJECT_ROOT / "data/processed/olist.duckdb",
    },
}
```

A trusted application maintainer can add an entry pointing to another validated
context and prepared DuckDB database. The context's `dataset_id` must match the
registry key. Olist remains the default built-in registration. The synthetic `shop`
registration exists in tests and needs no committed database or production setup.
SCRUM-25 also resolves completed imports under `data/processed/datasets/<id>/`
without editing this dictionary. See [CSV import](csv_import.md) for the CLI.
Registering a dataset does not change the generation, validation, or execution code.

`load_dataset("olist")` resolves both paths and loads the context once, returning
an ordinary dictionary with `context` and `db_path`. Generation does not check for
or open the database. For a complete Python request, reuse that snapshot:

```python
from insightops.datasets.registry import load_dataset
from insightops.queries.generate_sql import generate_sql
from insightops.queries.execute_sql import execute_sql

dataset = load_dataset("olist")
sql = generate_sql("How many orders are there?", dataset=dataset)
result = execute_sql(sql, dataset=dataset)
```

The generation call requires configured Groq credentials, as documented in the
[Text-to-SQL setup guide](text_to_sql.md#setup). `execute_sql` still accepts previously generated/reviewed SQL without
Groq. Existing calls without a snapshot retain Olist defaults. For standalone
validation of another dataset, pass its trusted table set:

```python
from insightops.datasets.registry import dataset_schema
from insightops.queries.validate_sql import validate_sql

normalized = validate_sql(sql, allowed_tables=set(dataset_schema(dataset)))
```

The snapshots and allowlist arguments are for trusted application code. Never
construct them directly from a user/model JSON response; successful metadata
validation does not register a dataset or grant permissions. Treat a snapshot as
read-only for the request. The CLI resolves one snapshot before calling Groq and
passes it through to execution, without a global active dataset, reloading files,
or selecting a new registry entry midway. No fingerprint is needed for this flow:
the worker receives the same database path and structural schema from the parent.
Descriptions and business text are excluded from worker requests.

The worker retains all existing restrictions, validates SQL with the selected
table allowlist, and checks the opened database before executing. Registered
objects must be base tables, and their complete column names and canonical
DuckDB type labels must match the snapshot. Identifier comparison ignores ASCII
case. Use observed type labels rather than aliases. Extra columns, missing columns,
changed types, views, and user-defined functions/macros cause clear failures.
Unregistered tables may exist in a database but remain inaccessible to SQL.

The generation prompt separates generic system instructions and authorized schema
from a user-role message containing descriptive metadata. It includes no other
dataset's rules/examples or local database path. Descriptions can inform business
meaning but cannot change the schema allowlist, file binding, or execution policy.
This is not a guarantee against prompt injection or incorrect generated answers;
SQL authorization and restricted execution remain independent of the model.

Both CLIs support `--dataset <registered_id>`, defaulting to `olist`. Execution
retains `--execute`, limit options, and `--db`; the latter must resolve to the
selected registration's path. Unknown IDs, conflicting overrides, invalid limits,
and missing database files fail before generation. Relative `--db` paths are still
relative to the command's working directory. There is no user-supplied context-path
or arbitrary database-path selection option.

Tests cover Olist regressions, a second dataset with the same `orders` schema but
different rows, different permitted joins, forbidden nested references, schema
drift, and registry/context changes during generation. This consistency check
does not version row contents, validate business descriptions, or provide user
authentication. The local subprocess remains **not an OS sandbox**, including on
Windows; trusted registration is not protection against hostile filesystem writers.

## Discovered metadata and profiling (SCRUM-25)

Local CSV imports write the same version 1 context, using actual DuckDB column
names/types and empty relationships/business definitions. No descriptions or
business meanings are inferred. Row counts, per-column null counts, original
filenames/header mappings, and observed types are stored separately in `profile.json`;
statistics do not extend this context format or grant SQL permissions.

A completed managed registration contains fixed `dataset.duckdb`, `context.json`,
and `profile.json` files. The registry derives their locations from a validated ID
and the application-owned store, requires all three files, rejects links/path
escapes, bounds the context size, and checks its dataset ID. Context JSON cannot
select a different database. Built-in registrations take precedence and their IDs
are reserved by the importer. Generated local metadata and databases remain ignored
by Git; Olist's committed context remains in its existing location.

## User-reviewed annotations (SCRUM-26)

Add or update column descriptions and explicitly confirm single-column joins
without editing JSON. Only managed imported datasets can be edited; Olist and
other application-owned `DATASETS` registrations are rejected. Run from the
repository root after importing the two-table example in [CSV import](csv_import.md):

```powershell
uv run --directory src python -m insightops.datasets.edit_context shop_example `
  --describe "orders.amount=Total order value in USD, excluding shipping." `
  --describe "orders.order_id=Unique identifier for each order." `
  --relationship orders.customer_id customers.customer_id many_to_one
```

The same command works with the local `scrum25_demo` dataset. Both options can
be repeated in one command; all edits succeed together or none are published.
The CLI prints the selected ID on success, or `ERROR:` to stderr and exit code 1
on failure. It needs no API key, network connection, or database rebuild.

- `--describe table.column=TEXT` adds or replaces the description of an existing
  column. Identifiers are matched without ASCII case sensitivity; original schema
  names and types stay intact. The first `=` separates the target from the text,
  so text may itself contain `=`. Descriptions are preserved as supplied, must
  contain non-whitespace text, and are limited to 4 KiB of UTF-8 bytes each.
  Non-printable characters are rejected except newlines, carriage returns, and
  tabs. Text is stored as annotation data, never parsed as commands or permissions.
- `--relationship FROM_TABLE.COLUMN TO_TABLE.COLUMN CARDINALITY` requires existing
  references in this dataset and one of the four v1 cardinalities above. This is
  an explicit user declaration, so the CLI saves `status: confirmed`. The Python
  operation also requires `confirmed` on relationship edits. Existing unrelated
  relationships, including `observed` entries, are preserved.
- Repeating an existing directed pair of endpoints updates its cardinality/status
  rather than creating a duplicate. Duplicate targets or directed relationships
  within one edit batch are rejected. Reversed endpoints remain separate declared
  relationships; no equivalence or join inference is performed.
- At least one edit is required. This task does not add deletion, table description
  editing, business-definition editing, composite joins, or data-integrity checks.

Python callers can use `update_dataset_context(dataset_id, descriptions={...},
relationships=[...])` from `insightops.datasets.edit_context`. Description keys use
`table.column`; relationship dictionaries use the complete six-field v1 shape
shown above with `status: confirmed`. The function returns the saved context.
It accepts an ID, never a caller-selected metadata or database path.

The operation reserves `.<dataset_id>.lock` using the importer's existing exclusive
reservation convention, then loads the current registered context under that
reservation. It validates edits with the v1 validator and checks the serialized
context against the existing 256 KiB limit before creating any temporary file.
The new JSON is written to a private temporary file beside `context.json`, flushed
and synchronized, then atomically replaces the original after its handle closes
(including on Windows). Validation and pre-replacement write failures preserve
the original bytes. Normal failure cleanup removes owned temporary files and
reservations; it never removes another operation's reservation.

The schema, database, profile, unrelated metadata, and SQL permissions remain
unchanged. Reload the dataset for the next SQL request to receive the updated
annotations. An already-loaded request snapshot stays unchanged. The existing
Groq prompt includes annotations as descriptive data separate from its authorized
system schema; validation and restricted execution do not grant privileges based
on descriptions or confirmed joins. A mock-Groq integration test verifies this
flow with a fresh two-CSV import and actual restricted execution.

`confirmed` means a person declared the relationship; it does not guarantee unique
keys, matching types, or referential integrity. Incorrect descriptions can still
cause incorrect analytics, and prompt boundaries are not a complete injection
defense. Existing SQL security controls remain necessary.

Reservations coordinate cooperating local processes, not hostile filesystem
writers or multiple users. An abrupt crash may leave a `.context-*.tmp` file or
reservation requiring manual inspection, as with import staging. Atomic replacement
prevents partial JSON visibility; it does not guarantee durability across power
loss. If Windows prevents replacement because of another process's open handle,
the operation fails without truncating the original. No new revision system,
automatic retries, stale-lock recovery, or OS sandbox is introduced.
