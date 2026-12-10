"""Application-owned dataset registrations and per-request context snapshots."""

from pathlib import Path

from .dataset_context import OLIST_CONTEXT_PATH, load_dataset_context

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATASETS = {
    "olist": {
        "context_path": OLIST_CONTEXT_PATH,
        "db_path": PROJECT_ROOT / "data/processed/olist.duckdb",
    },
}


def load_dataset(dataset_id: str = "olist") -> dict:
    """Resolve a trusted registration once; generation does not require its DB."""
    if not isinstance(dataset_id, str) or dataset_id not in DATASETS:
        raise ValueError("Unknown registered dataset ID.")
    registration = DATASETS[dataset_id]
    context = load_dataset_context(registration["context_path"])
    if context["dataset_id"] != dataset_id:
        raise ValueError("Dataset context ID does not match its registration.")
    return {"context": context, "db_path": Path(registration["db_path"]).resolve()}


def dataset_schema(dataset: dict) -> dict[str, dict[str, str]]:
    """Extract schema only, excluding descriptive text and database configuration."""
    return {
        table["name"].lower(): {
            column["name"].lower(): column["type"] for column in table["columns"]
        }
        for table in dataset["context"]["tables"]
    }
