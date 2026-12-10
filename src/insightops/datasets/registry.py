"""Application-owned dataset registrations and per-request context snapshots."""

import re
from pathlib import Path

from .dataset_context import OLIST_CONTEXT_PATH, load_dataset_context

PROJECT_ROOT = Path(__file__).resolve().parents[3]
MANAGED_ROOT = PROJECT_ROOT / "data/processed/datasets"
MAX_CONTEXT_BYTES = 256 * 1024
MANAGED_ID = re.compile(r"[a-z_][a-z0-9_]{0,62}")
RESERVED_IDS = {"con", "prn", "aux", "nul"} | {
    f"{prefix}{number}" for prefix in ("com", "lpt") for number in range(1, 10)
}
DATASETS = {
    "olist": {
        "context_path": OLIST_CONTEXT_PATH,
        "db_path": PROJECT_ROOT / "data/processed/olist.duckdb",
    },
}


def managed_directory(dataset_id: str) -> Path:
    """Derive a managed location; IDs and filesystem links cannot redirect it."""
    if (
        not isinstance(dataset_id, str)
        or not MANAGED_ID.fullmatch(dataset_id)
        or dataset_id in RESERVED_IDS
    ):
        raise ValueError("Invalid managed dataset ID.")
    root = MANAGED_ROOT.resolve()
    directory = root / dataset_id
    if (
        directory.is_symlink()
        or directory.is_junction()
        or directory.resolve().parent != root
    ):
        raise ValueError("Unsafe managed dataset path.")
    return directory


def load_dataset(dataset_id: str = "olist") -> dict:
    """Resolve a trusted registration once; generation does not require its DB."""
    if not isinstance(dataset_id, str) or not dataset_id:
        raise ValueError("Unknown registered dataset ID.")
    if dataset_id in DATASETS:
        registration = DATASETS[dataset_id]
    else:
        if not MANAGED_ID.fullmatch(dataset_id) or dataset_id in RESERVED_IDS:
            raise ValueError("Unknown registered dataset ID.")
        directory = managed_directory(dataset_id)
        files = [
            directory / name
            for name in ("dataset.duckdb", "context.json", "profile.json")
        ]
        if any(
            path.is_symlink() or path.resolve().parent != directory for path in files
        ):
            raise ValueError("Unsafe managed dataset file binding.")
        if not all(path.is_file() for path in files):
            raise ValueError("Unknown registered dataset ID.")
        if files[1].stat().st_size > MAX_CONTEXT_BYTES:
            raise ValueError("Managed Dataset Context exceeds the metadata limit.")
        registration = {"context_path": files[1], "db_path": files[0]}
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
