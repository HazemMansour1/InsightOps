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
spelling and case are preserved. This is an initial identifier convention; future
CSV ingestion will need to map other source labels to safe internal identifiers.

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

[contexts/olist.json](contexts/olist.json) registers Olist's three tables and all
24 columns. It records observed types, table grains, the two observed item-to-parent
relationships, and business definitions from [schema.md](schema.md). It preserves
the original `lenght` column spellings. Source attribution and data reproduction
remain in [README.md](README.md).

`OLIST_CONTEXT_PATH` is the application-owned metadata location, anchored to the
repository rather than the working directory. No database is rebuilt or moved.
From the repository root:

```powershell
@'
from insightops.dataset_context import OLIST_CONTEXT_PATH, load_dataset_context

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

SCRUM-23 does not connect the context to SQL generation, validation, or execution.
Those modules retain their existing Olist behavior and restrictions. Context-driven
SQL, schema discovery, uploads, dataset isolation, and user-review workflows belong
to later issues. Offline tests use synthetic metadata and the checked-in Olist
context; they do not require downloaded data or a local database.
