from copy import deepcopy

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
