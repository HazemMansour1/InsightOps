"""Load dataset metadata; never select a database or authorize SQL."""

import json
import re
from pathlib import Path

FORMAT_VERSION = 1
OLIST_CONTEXT_PATH = Path(__file__).resolve().parents[3] / "data/contexts/olist.json"


def _validate_fields(value, required, optional, label):
    if not isinstance(value, dict):
        # Invalid JSON shapes use one consistent metadata-validation exception.
        raise ValueError(f"{label} must be an object.")  # noqa: TRY004
    missing = required - value.keys()
    unknown = value.keys() - required - optional
    if missing or unknown:
        raise ValueError(
            f"{label}: missing fields {sorted(missing)}; "
            f"unknown fields {sorted(unknown, key=str)}."
        )


def _validate_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be nonempty text.")


def _validate_identifier(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ValueError(f"{label} must be a simple ASCII identifier.")


def _validate_tables(tables: object) -> dict[str, set[str]]:
    """Validate tables and columns, returning a lookup for relationship checks."""
    if not isinstance(tables, list) or not tables:
        raise ValueError("tables must be a nonempty array.")

    # DuckDB resolves these ASCII identifiers without case sensitivity.
    schema = {}
    for table in tables:
        _validate_fields(table, {"name", "columns"}, {"description"}, "table")
        _validate_identifier(table["name"], "table.name")
        name = table["name"].lower()
        if name in schema:
            raise ValueError(f"Duplicate table identifier: {table['name']}.")
        if "description" in table:
            _validate_text(table["description"], f"{name}.description")
        if not isinstance(table["columns"], list) or not table["columns"]:
            raise ValueError(f"{name}.columns must be a nonempty array.")
        columns = set()
        for column in table["columns"]:
            _validate_fields(
                column, {"name", "type"}, {"description"}, f"{name}.column"
            )
            _validate_identifier(column["name"], f"{name}.column.name")
            column_name = column["name"].lower()
            if column_name in columns:
                raise ValueError(
                    f"Duplicate column identifier: {name}.{column['name']}."
                )
            columns.add(column_name)
            _validate_text(column["type"], f"{name}.{column_name}.type")
            if "description" in column:
                _validate_text(
                    column["description"], f"{name}.{column_name}.description"
                )
        schema[name] = columns
    return schema


def _validate_relationships(relationships: object, schema: dict[str, set[str]]) -> None:
    """Check relationship endpoints and labels against the validated schema."""
    if not isinstance(relationships, list):
        raise ValueError("relationships must be an array.")  # noqa: TRY004
    for relationship in relationships:
        _validate_fields(
            relationship,
            {
                "from_table",
                "from_column",
                "to_table",
                "to_column",
                "cardinality",
                "status",
            },
            set(),
            "relationship",
        )
        for side in ("from", "to"):
            table = relationship[f"{side}_table"]
            column = relationship[f"{side}_column"]
            _validate_identifier(table, f"relationship.{side}_table")
            _validate_identifier(column, f"relationship.{side}_column")
            if (
                table.lower() not in schema
                or column.lower() not in schema[table.lower()]
            ):
                raise ValueError(f"Unknown relationship reference: {table}.{column}.")
        if relationship["cardinality"] not in (
            "one_to_one",
            "one_to_many",
            "many_to_one",
            "many_to_many",
        ):
            raise ValueError("Unsupported relationship cardinality.")
        if relationship["status"] not in ("observed", "confirmed"):
            raise ValueError("Relationship status must be observed or confirmed.")


def validate_dataset_context(context: object) -> None:
    """Validate version 1 structure and references, not database facts or permissions."""
    _validate_fields(
        context,
        {"version", "dataset_id", "tables", "relationships"},
        {"business_definitions"},
        "context",
    )
    if type(context["version"]) is not int or context["version"] != FORMAT_VERSION:
        raise ValueError(f"Unsupported context version; expected {FORMAT_VERSION}.")
    _validate_identifier(context["dataset_id"], "dataset_id")

    schema = _validate_tables(context["tables"])
    _validate_relationships(context["relationships"], schema)

    definitions = context.get("business_definitions", {})
    if not isinstance(definitions, dict):
        raise ValueError("business_definitions must be an object.")  # noqa: TRY004
    for name, definition in definitions.items():
        _validate_identifier(name, "business_definitions key")
        _validate_text(definition, f"business_definitions.{name}")


def _reject_duplicate_json_keys(pairs):
    """Reject repeated keys instead of letting JSON parsing overwrite their values."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON field: {key}.")
        result[key] = value
    return result


def load_dataset_context(path: Path | str) -> dict:
    """Read UTF-8 JSON from an application-chosen metadata path and validate it."""
    path = Path(path)
    try:
        context = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except (json.JSONDecodeError, UnicodeError) as error:
        raise ValueError(
            f"{path}: expected valid UTF-8 dataset context JSON."
        ) from error
    validate_dataset_context(context)
    return context
