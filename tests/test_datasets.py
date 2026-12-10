import json
from copy import deepcopy
from pathlib import Path

import duckdb
import pytest

from insightops.datasets import registry as datasets


@pytest.mark.parametrize("dataset_id", ["unknown", "../olist", "", None])
def test_unknown_ids_cannot_choose_paths(dataset_id):
    with pytest.raises(ValueError, match="Unknown registered dataset"):
        datasets.load_dataset(dataset_id)


def test_context_id_must_match_registration(monkeypatch):
    monkeypatch.setitem(datasets.DATASETS, "alias", datasets.DATASETS["olist"])
    with pytest.raises(ValueError, match="ID does not match"):
        datasets.load_dataset("alias")


def test_schema_extraction_ignores_descriptions_and_preserves_context(shop_dataset):
    original = deepcopy(shop_dataset)
    schema = datasets.dataset_schema(shop_dataset)
    assert set(schema) == {"orders", "customers"}
    assert schema["customers"] == {"customer_id": "VARCHAR", "region": "VARCHAR"}
    assert "description" not in schema["orders"]
    assert shop_dataset == original


def test_each_load_owns_its_context(shop_dataset):
    other = datasets.load_dataset("shop")
    shop_dataset["context"]["tables"][0]["columns"].clear()
    assert other["context"]["tables"][0]["columns"]


@pytest.fixture
def managed_entry(tmp_path, monkeypatch):
    root = tmp_path / "managed"
    monkeypatch.setattr(datasets, "MANAGED_ROOT", root)
    directory = root / "imported"
    directory.mkdir(parents=True)
    context = {
        "version": 1,
        "dataset_id": "imported",
        "tables": [
            {"name": "events", "columns": [{"name": "value", "type": "VARCHAR"}]}
        ],
        "relationships": [],
        "business_definitions": {},
    }
    (directory / "context.json").write_text(json.dumps(context), encoding="utf-8")
    (directory / "profile.json").write_text("{}", encoding="utf-8")
    with duckdb.connect(str(directory / "dataset.duckdb")) as connection:
        connection.execute("CREATE TABLE events (value VARCHAR)")
    return directory, context


def test_managed_registration_uses_fixed_application_paths(managed_entry):
    directory, context = managed_entry
    selected = datasets.load_dataset("imported")
    assert selected == {"context": context, "db_path": directory / "dataset.duckdb"}
    assert "imported" not in datasets.DATASETS
    assert datasets.load_dataset()["context"]["dataset_id"] == "olist"


@pytest.mark.parametrize("missing", ["dataset.duckdb", "context.json", "profile.json"])
def test_incomplete_managed_entries_are_not_selectable(managed_entry, missing):
    directory, _ = managed_entry
    (directory / missing).unlink()
    with pytest.raises(ValueError, match="Unknown registered dataset"):
        datasets.load_dataset("imported")


def test_managed_context_cannot_choose_its_own_database(managed_entry):
    directory, context = managed_entry
    context["db_path"] = "../../private.duckdb"
    (directory / "context.json").write_text(json.dumps(context), encoding="utf-8")
    with pytest.raises(ValueError, match="unknown fields"):
        datasets.load_dataset("imported")


def test_managed_context_id_must_match_directory(managed_entry):
    directory, context = managed_entry
    context["dataset_id"] = "another_dataset"
    (directory / "context.json").write_text(json.dumps(context), encoding="utf-8")
    with pytest.raises(ValueError, match="ID does not match"):
        datasets.load_dataset("imported")


def test_managed_context_size_is_bounded_before_loading(managed_entry, monkeypatch):
    monkeypatch.setattr(datasets, "MAX_CONTEXT_BYTES", 1)
    with pytest.raises(ValueError, match="metadata limit"):
        datasets.load_dataset("imported")


def test_managed_file_cannot_resolve_outside_dataset_directory(
    managed_entry, tmp_path, monkeypatch
):
    directory, _ = managed_entry
    target = directory / "dataset.duckdb"
    original_resolve = Path.resolve

    def redirected(path, *args, **kwargs):
        return (
            tmp_path / "private.duckdb"
            if path == target
            else original_resolve(path, *args, **kwargs)
        )

    monkeypatch.setattr(Path, "resolve", redirected)
    with pytest.raises(ValueError, match="Unsafe managed dataset file binding"):
        datasets.load_dataset("imported")


def test_directory_junctions_are_not_managed_registrations(managed_entry, monkeypatch):
    directory, _ = managed_entry
    original = Path.is_junction
    monkeypatch.setattr(
        Path, "is_junction", lambda path: path == directory or original(path)
    )
    with pytest.raises(ValueError, match="Unsafe managed dataset path"):
        datasets.load_dataset("imported")


def test_staging_names_cannot_be_selected(managed_entry):
    with pytest.raises(ValueError, match="Unknown registered dataset"):
        datasets.load_dataset(".staging-imported-job")
