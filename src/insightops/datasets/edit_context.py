"""Edit descriptions and confirmed relationships for managed imported datasets."""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from . import registry
from .dataset_context import validate_dataset_context

MAX_DESCRIPTION_BYTES = 4 * 1024
RELATIONSHIP_ENDPOINTS = ("from_table", "from_column", "to_table", "to_column")


def _apply_annotations(context: dict, descriptions: dict, relationships: list) -> None:
    """Change annotations only; existing structural identifiers and types stay intact."""
    if not isinstance(descriptions, dict) or not isinstance(relationships, list):
        # Match the context validator's exception for malformed metadata shapes.
        raise ValueError(  # noqa: TRY004
            "Descriptions must be a mapping and relationships a list."
        )
    columns = {
        f"{table['name'].lower()}.{column['name'].lower()}": column
        for table in context["tables"]
        for column in table["columns"]
    }
    seen = set()
    for target, text in descriptions.items():
        if not isinstance(target, str) or target.lower() not in columns:
            raise ValueError("Description must reference an existing table.column.")
        target = target.lower()
        if target in seen:
            raise ValueError("Duplicate column description target.")
        seen.add(target)
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Descriptions must be nonempty plain text.")
        if len(text.encode("utf-8")) > MAX_DESCRIPTION_BYTES:
            raise ValueError("Description exceeds the 4 KiB UTF-8 limit.")
        if any(not char.isprintable() and char not in "\n\r\t" for char in text):
            raise ValueError("Descriptions must not contain non-printable characters.")
        columns[target]["description"] = text

    # Reuse v1 validation for incoming fields, references, cardinalities and statuses.
    validate_dataset_context({**context, "relationships": relationships})
    seen = set()
    for relationship in relationships:
        if relationship["status"] != "confirmed":
            raise ValueError("Relationship edits require status 'confirmed'.")
        key = tuple(relationship[field].lower() for field in RELATIONSHIP_ENDPOINTS)
        if key in seen:
            raise ValueError("Duplicate relationship endpoints in one update.")
        seen.add(key)
        existing = context["relationships"]
        for index, item in enumerate(existing):
            if tuple(item[field].lower() for field in RELATIONSHIP_ENDPOINTS) == key:
                existing[index] = dict(relationship)
                break
        else:
            existing.append(dict(relationship))


def _save_context_atomically(path: Path, context: dict) -> None:
    """Replace a complete context on the same filesystem; never truncate the original."""
    data = (
        json.dumps(context, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")
    if len(data) > registry.MAX_CONTEXT_BYTES:
        raise ValueError("Updated Dataset Context exceeds the metadata size limit.")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=".context-", suffix=".tmp", delete=False
        ) as handle:
            temporary = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        # Close the handle first so replacement also works on Windows.
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def update_dataset_context(
    dataset_id: str,
    *,
    descriptions: dict[str, str] | None = None,
    relationships: list[dict] | None = None,
) -> dict:
    """Validate one batch under the importer's reservation, then publish it atomically."""
    directory = registry.managed_directory(dataset_id)
    if dataset_id in registry.DATASETS:
        raise ValueError(
            "Only managed imported datasets can be edited; Olist is unchanged."
        )
    if descriptions is None:
        descriptions = {}
    if relationships is None:
        relationships = []
    if not descriptions and not relationships:
        raise ValueError("Provide at least one description or confirmed relationship.")
    lock = directory.parent / f".{dataset_id}.lock"
    try:
        reservation = lock.open("x")
    except FileExistsError:
        raise ValueError(
            "Dataset ID already has an import or edit reservation."
        ) from None
    try:
        with reservation:
            # Load after reserving: cooperating editors cannot overwrite a stale snapshot.
            context = registry.load_dataset(dataset_id)["context"]
            _apply_annotations(context, descriptions, relationships)
            validate_dataset_context(context)
            _save_context_atomically(directory / "context.json", context)
            return context
    finally:
        lock.unlink()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "dataset", help="Registered managed import ID; Olist is read-only."
    )
    parser.add_argument(
        "--describe", action="append", default=[], metavar="TABLE.COLUMN=TEXT"
    )
    parser.add_argument(
        "--relationship",
        action="append",
        nargs=3,
        default=[],
        metavar=("FROM_TABLE.COLUMN", "TO_TABLE.COLUMN", "CARDINALITY"),
        help="Explicitly confirm a directed relationship; repeat as needed.",
    )
    args = parser.parse_args(argv)
    try:
        descriptions = {}
        for value in args.describe:
            target, separator, text = value.partition("=")
            if not separator:
                raise ValueError("Descriptions must use table.column=TEXT.")
            target = target.lower()
            if target in descriptions:
                raise ValueError("Duplicate column description target.")
            descriptions[target] = text
        relationships = []
        for source, target, cardinality in args.relationship:
            source_parts, target_parts = source.split("."), target.split(".")
            if len(source_parts) != 2 or len(target_parts) != 2:
                raise ValueError("Relationship endpoints must use table.column.")
            relationships.append(
                {
                    "from_table": source_parts[0],
                    "from_column": source_parts[1],
                    "to_table": target_parts[0],
                    "to_column": target_parts[1],
                    "cardinality": cardinality,
                    "status": "confirmed",
                }
            )
        update_dataset_context(
            args.dataset, descriptions=descriptions, relationships=relationships
        )
    except (ValueError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(f"Updated dataset context for {args.dataset}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
