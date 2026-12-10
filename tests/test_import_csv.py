import hashlib
import json
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import duckdb
import httpx
import pytest

from insightops.datasets import import_csv, registry
from insightops.queries import execute_sql, generate_sql, validate_sql


@pytest.fixture(autouse=True)
def managed_store(tmp_path, monkeypatch):
    root = tmp_path / "managed"
    monkeypatch.setattr(registry, "MANAGED_ROOT", root)
    return root


@pytest.fixture
def csv_files(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    orders = raw / "orders.csv"
    orders.write_text(
        "order_id,customer_id,amount\n0001,001,10.50\n0002,001,5.00\n0003,002,7.25\n",
        encoding="utf-8",
    )
    customers = raw / "customers.csv"
    customers.write_text(
        "customer_id,region\n001,North\n002,South\n003,\n", encoding="utf-8"
    )
    return [orders, customers]


def test_single_file_infers_schema_and_preserves_original_names_and_values(
    tmp_path, managed_store
):
    source = tmp_path / "Sales' 2026.csv"
    data = "Order Code,Amount,Note\n00123,10.50,\n00124,5.25,hello\n"
    source.write_text(data, encoding="utf-8-sig")
    report = import_csv.import_dataset("My Sales", [source])
    selected = registry.load_dataset("my_sales")

    assert selected["context"] == {
        "version": 1,
        "dataset_id": "my_sales",
        "tables": [
            {
                "name": "sales_2026",
                "columns": [
                    {"name": "order_code", "type": "VARCHAR"},
                    {"name": "amount", "type": "DOUBLE"},
                    {"name": "note", "type": "VARCHAR"},
                ],
            }
        ],
        "relationships": [],
        "business_definitions": {},
    }
    assert report["tables"][0]["row_count"] == 2
    assert report["tables"][0]["columns"][0]["source_name"] == "Order Code"
    assert report["tables"][0]["columns"][2]["null_count"] == 1
    assert execute_sql.execute_sql(
        "SELECT order_code FROM sales_2026 ORDER BY order_code", dataset=selected
    )["rows"] == [["00123"], ["00124"]]
    assert source.read_text(encoding="utf-8-sig") == data
    assert {path.name for path in (managed_store / "my_sales").iterdir()} == {
        "dataset.duckdb",
        "context.json",
        "profile.json",
    }
    assert (
        json.loads(
            (managed_store / "my_sales/profile.json").read_text(encoding="utf-8")
        )
        == report
    )


def test_numeric_and_date_inference_without_identifier_overrides(tmp_path):
    source = tmp_path / "measurements.csv"
    source.write_text(
        "quantity,price,measured\n2,1.25,2026-12-01\n3,2.50,2026-12-02\n",
        encoding="utf-8",
    )
    import_csv.import_dataset("metrics", [source])
    assert registry.dataset_schema(registry.load_dataset("metrics")) == {
        "measurements": {"quantity": "BIGINT", "price": "DOUBLE", "measured": "DATE"}
    }


def test_explicit_types_are_applied_before_ingestion(tmp_path):
    source = tmp_path / "measurements.csv"
    source.write_text(
        "account,balance,flag,occurred\n123456789012345678901,0.10,false,2026-12-01\n",
        encoding="utf-8",
    )
    import_csv.import_dataset(
        "typed",
        [source],
        type_overrides=[
            "measurements.account=VARCHAR",
            "measurements.balance=DECIMAL(18,2)",
            "measurements.flag=VARCHAR",
            "measurements.occurred=DATE",
        ],
    )
    selected = registry.load_dataset("typed")
    assert registry.dataset_schema(selected)["measurements"] == {
        "account": "VARCHAR",
        "balance": "DECIMAL(18,2)",
        "flag": "VARCHAR",
        "occurred": "DATE",
    }
    result = execute_sql.execute_sql(
        "SELECT account, balance, flag, occurred FROM measurements", dataset=selected
    )
    assert result["rows"] == [["123456789012345678901", "0.10", "false", "2026-12-01"]]


def test_explicit_override_takes_precedence_over_id_policy(csv_files):
    import_csv.import_dataset(
        "numeric_ids", csv_files[:1], type_overrides=["orders.order_id=BIGINT"]
    )
    selected = registry.load_dataset("numeric_ids")
    assert registry.dataset_schema(selected)["orders"]["order_id"] == "BIGINT"
    assert execute_sql.execute_sql(
        "SELECT order_id FROM orders ORDER BY order_id", dataset=selected
    )["rows"] == [[1], [2], [3]]


def test_multiple_csvs_register_and_work_through_existing_sql_pipeline(
    csv_files, managed_store, monkeypatch
):
    assert "new_shop" not in registry.DATASETS
    original_olist = registry.load_dataset()["context"]
    report = import_csv.import_dataset(
        "New Shop", csv_files, type_overrides=["orders.amount=DECIMAL(18,2)"]
    )
    assert (
        "new_shop" not in registry.DATASETS
    )  # Registration survives without Python dictionary edits.
    assert {table["name"] for table in report["tables"]} == {"orders", "customers"}
    assert [table["row_count"] for table in report["tables"]] == [3, 3]
    selected = registry.load_dataset("new_shop")
    assert selected["db_path"] == managed_store / "new_shop/dataset.duckdb"
    assert selected["context"]["relationships"] == []
    assert selected["context"]["business_definitions"] == {}

    sql = """SELECT c.region, COUNT(*) AS order_count, SUM(o.amount) AS total_amount
        FROM orders o JOIN customers c ON o.customer_id = c.customer_id
        GROUP BY c.region ORDER BY c.region"""
    monkeypatch.setenv("GROQ_API_KEY", "offline-test-key")
    monkeypatch.setenv("GROQ_MODEL", "offline-model")
    monkeypatch.setattr(
        httpx.Client, "send", Mock(side_effect=AssertionError("No live HTTP."))
    )
    factory = MagicMock()
    factory.return_value.__enter__.return_value.chat.completions.create.return_value = (
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason="stop", message=SimpleNamespace(content=sql)
                )
            ]
        )
    )
    monkeypatch.setattr(generate_sql.groq, "Groq", factory)
    generated = generate_sql.generate_sql(
        "Sum amount by region, joining customer_id", dataset=selected
    )
    normalized = validate_sql.validate_sql(
        generated, allowed_tables=set(registry.dataset_schema(selected))
    )
    before = hashlib.sha256(selected["db_path"].read_bytes()).digest()
    result = execute_sql.execute_sql(normalized, dataset=selected)
    assert result == {
        "columns": ["region", "order_count", "total_amount"],
        "rows": [["North", 2, "15.50"], ["South", 1, "7.25"]],
        "truncated": False,
    }
    assert hashlib.sha256(selected["db_path"].read_bytes()).digest() == before
    with pytest.raises(ValueError, match="outside the selected dataset"):
        execute_sql.execute_sql("SELECT * FROM products", dataset=selected)
    assert registry.load_dataset()["context"] == original_olist


def test_imported_datasets_with_identical_table_names_are_isolated(csv_files):
    import_csv.import_dataset("shop_a", csv_files)
    csv_files[0].write_text(
        "order_id,customer_id,amount\nnew-order,001,99.99\n", encoding="utf-8"
    )
    import_csv.import_dataset("shop_b", csv_files)
    first = registry.load_dataset("shop_a")
    second = registry.load_dataset("shop_b")
    assert registry.dataset_schema(first) == registry.dataset_schema(second)
    sql = "SELECT COUNT(*) FROM orders"
    assert execute_sql.execute_sql(sql, dataset=first)["rows"] == [[3]]
    assert execute_sql.execute_sql(sql, dataset=second)["rows"] == [[1]]
    assert execute_sql.execute_sql(sql, dataset=first)["rows"] == [[3]]
    with pytest.raises(ValueError, match="does not match"):
        execute_sql.execute_sql(sql, second["db_path"], dataset=first)


def test_metadata_size_limit_is_checked_before_writing(tmp_path):
    path = tmp_path / "profile.json"
    with pytest.raises(ValueError, match="metadata exceeds"):
        import_csv._write_json(path, {"source_name": "é" * 100}, max_bytes=100)
    assert not path.exists()


@pytest.mark.parametrize(
    "contents",
    [
        b"",
        b"\n",
        b"id,name\n",
        b"id,,name\n1,a,b\n",
        b"id,ID\n1,2\n",
        b"Order ID,order-id\n1,2\n",
        b"id,name\n1\n",
        b"id,name\n1,a,extra\n",
        b'id,name\n1,"unterminated',
        b"id,name\n1,\xff\n",
    ],
)
def test_invalid_csvs_never_publish_a_dataset(tmp_path, managed_store, contents):
    source = tmp_path / "invalid.csv"
    source.write_bytes(contents)
    with pytest.raises(ValueError) as error:
        import_csv.import_dataset("invalid", [source])
    assert str(error.value)
    assert list(managed_store.iterdir()) == []
    with pytest.raises(ValueError, match="Unknown registered dataset"):
        registry.load_dataset("invalid")


@pytest.mark.parametrize("kind", ["missing", "directory", "extension"])
def test_non_csv_files_are_rejected(tmp_path, managed_store, kind):
    source = tmp_path / "input.csv"
    if kind == "directory":
        source.mkdir()
    elif kind == "extension":
        source = tmp_path / "input.txt"
        source.write_text("id\n1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="regular .csv file"):
        import_csv.import_dataset("invalid", [source])
    assert list(managed_store.iterdir()) == []


def test_duplicate_normalized_table_names_are_rejected(
    csv_files, tmp_path, managed_store
):
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    other = other_dir / "ORDERS.csv"
    other.write_bytes(csv_files[0].read_bytes())
    with pytest.raises(ValueError, match="Duplicate table"):
        import_csv.import_dataset("duplicates", [csv_files[0], other])
    assert list(managed_store.iterdir()) == []


@pytest.mark.parametrize(
    "overrides",
    [
        ["bad-format"],
        ["orders.order_id=VARCHAR); DROP TABLE orders"],
        ["orders.order_id=DECIMAL(99,2)"],
        ["orders.order_id=DECIMAL(2,3)"],
        ["orders.order_id=VARCHAR", "orders.order_id=BIGINT"],
        ["orders.missing=VARCHAR"],
        ["missing.order_id=VARCHAR"],
    ],
)
def test_invalid_type_overrides_fail_clearly_and_leave_no_dataset(
    csv_files, managed_store, overrides
):
    with pytest.raises(ValueError):
        import_csv.import_dataset("invalid_types", csv_files, type_overrides=overrides)
    assert not managed_store.exists() or list(managed_store.iterdir()) == []


def test_failure_loading_second_file_cleans_up_all_outputs(csv_files, managed_store):
    csv_files[1].write_text(
        "customer_id,region\n001,private-not-an-integer\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="type overrides") as error:
        import_csv.import_dataset(
            "failed", csv_files, type_overrides=["customers.region=BIGINT"]
        )
    assert "private-not-an-integer" not in str(error.value)
    assert list(managed_store.iterdir()) == []


def test_existing_datasets_are_never_overwritten(csv_files, managed_store):
    import_csv.import_dataset("existing", csv_files)
    directory = managed_store / "existing"
    before = {path.name: path.read_bytes() for path in directory.iterdir()}
    with pytest.raises(ValueError, match="never overwrite"):
        import_csv.import_dataset("existing", csv_files[:1])
    assert {path.name: path.read_bytes() for path in directory.iterdir()} == before
    assert [path.name for path in managed_store.iterdir()] == ["existing"]


@pytest.mark.parametrize(
    "name",
    [
        "olist",
        "OLIST",
        "../outside",
        "folder/name",
        "folder\\name",
        "CON",
        "",
        "x" * 64,
    ],
)
def test_reserved_or_unsafe_dataset_names_are_rejected(csv_files, managed_store, name):
    with pytest.raises(ValueError):
        import_csv.import_dataset(name, csv_files)
    assert not managed_store.exists()


@pytest.mark.parametrize(
    ("limit", "value"),
    [
        ("max_files", 1),
        ("max_file_bytes", 5),
        ("max_total_bytes", 100),
        ("max_columns", 1),
        ("max_rows", 2),
        ("max_field_bytes", 5),
        ("max_db_bytes", 1),
    ],
)
def test_configurable_resource_limits_fail_without_registration(
    csv_files, managed_store, limit, value
):
    with pytest.raises(ValueError):
        import_csv.import_dataset("limited", csv_files, limits={limit: value})
    assert not managed_store.exists() or list(managed_store.iterdir()) == []


@pytest.mark.parametrize(
    "limits",
    [
        {"timeout": 0},
        {"timeout": float("nan")},
        {"memory_mb": 0},
        {"max_rows": -1},
        {"max_files": True},
        {"unknown": 1},
    ],
)
def test_invalid_limits_fail_before_worker_start(
    csv_files, managed_store, monkeypatch, limits
):
    worker = Mock(side_effect=AssertionError("Invalid limits must not start a worker."))
    monkeypatch.setattr(import_csv, "_run_worker", worker)
    with pytest.raises(ValueError):
        import_csv.import_dataset("invalid", csv_files, limits=limits)
    worker.assert_not_called()
    assert not managed_store.exists()


def test_simultaneous_imports_cannot_claim_the_same_id(csv_files, managed_store):
    managed_store.mkdir()
    reservation = managed_store / ".reserved.lock"
    reservation.write_text("active", encoding="utf-8")
    with pytest.raises(ValueError, match="reservation"):
        import_csv.import_dataset("reserved", csv_files)
    assert reservation.read_text(encoding="utf-8") == "active"


def test_incomplete_worker_output_never_becomes_registered(
    csv_files, managed_store, monkeypatch
):
    def fail(staging, deadline, max_db_bytes):
        (staging / "context.json").write_text("{}", encoding="utf-8")
        with pytest.raises(ValueError, match="Unknown registered dataset"):
            registry.load_dataset("partial")
        raise RuntimeError("Simulated worker failure")

    monkeypatch.setattr(import_csv, "_run_worker", fail)
    with pytest.raises(RuntimeError, match="Simulated"):
        import_csv.import_dataset("partial", csv_files)
    assert list(managed_store.iterdir()) == []


def test_import_worker_is_terminated_and_reaped_on_timeout(
    csv_files, managed_store, monkeypatch
):
    original = subprocess.Popen
    processes = []

    def unresponsive(*args, **kwargs):
        process = original(
            [sys.executable, "-I", "-c", "import time; time.sleep(30)"], **kwargs
        )
        process.kill = Mock(wraps=process.kill)
        processes.append(process)
        return process

    monkeypatch.setattr(import_csv.subprocess, "Popen", unresponsive)
    with pytest.raises(TimeoutError, match="worker terminated"):
        import_csv.import_dataset("slow", csv_files, limits={"timeout": 0.3})
    processes[0].kill.assert_called_once()
    assert processes[0].poll() is not None
    assert list(managed_store.iterdir()) == []


def test_worker_uses_isolated_python_and_excludes_credentials(csv_files, monkeypatch):
    original = subprocess.Popen
    calls = []

    def record(*args, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(import_csv.subprocess, "Popen", record)
    monkeypatch.setenv("GROQ_API_KEY", "must-not-reach-import")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "also-excluded")
    import_csv.import_dataset("safe", csv_files)
    args, kwargs = calls[0]
    assert "-I" in args[0]
    assert kwargs["shell"] is False
    assert "GROQ_API_KEY" not in kwargs["env"]
    assert "AWS_SECRET_ACCESS_KEY" not in kwargs["env"]


def test_import_connection_allows_only_staged_paths_and_locks_configuration(tmp_path):
    allowed = tmp_path / "allowed.csv"
    private = tmp_path / "private.csv"
    allowed.write_text("id\n001\n", encoding="utf-8")
    private.write_text("secret\nprivate\n", encoding="utf-8")
    with import_csv._connect_import(
        tmp_path / "import.duckdb", [str(allowed)], 256, 1000
    ) as connection:
        assert connection.execute(
            "SELECT * FROM read_csv(?)", [str(allowed)]
        ).fetchall()
        with pytest.raises(duckdb.PermissionException):
            connection.execute("SELECT * FROM read_csv(?)", [str(private)])
        with pytest.raises(duckdb.Error):
            connection.execute("SET enable_external_access = true")
        for setting in (
            "autoload_known_extensions",
            "autoinstall_known_extensions",
            "allow_unsigned_extensions",
            "allow_persistent_secrets",
        ):
            assert connection.execute(
                "SELECT value FROM duckdb_settings() WHERE name = ?", [setting]
            ).fetchone() == ("false",)


def test_memory_budget_limits_engine_work(tmp_path):
    with (
        import_csv._connect_import(
            tmp_path / "memory.duckdb", [], 1, 1000
        ) as connection,
        pytest.raises(duckdb.OutOfMemoryException),
    ):
        connection.execute(
            "SELECT COUNT(DISTINCT i) FROM range(100000) AS t(i)"
        ).fetchall()


def test_cli_prints_profile_and_selectable_id(csv_files, capsys):
    assert (
        import_csv.main(
            ["CLI Shop", *map(str, csv_files), "--type", "orders.amount=DECIMAL(18,2)"]
        )
        == 0
    )
    output = capsys.readouterr()
    assert output.err == ""
    assert json.loads(output.out)["dataset_id"] == "cli_shop"
    assert registry.load_dataset("cli_shop")["context"]["dataset_id"] == "cli_shop"


def test_cli_uses_shared_limit_defaults(csv_files, managed_store, monkeypatch, capsys):
    monkeypatch.setitem(import_csv.DEFAULT_LIMITS, "max_rows", 1)

    assert import_csv.main(["default_limits", *map(str, csv_files)]) == 1

    output = capsys.readouterr()
    assert output.out == ""
    assert "CSV row limit exceeded" in output.err
    assert list(managed_store.iterdir()) == []


def test_cli_reports_error_without_data_or_partial_success(
    tmp_path, managed_store, capsys
):
    assert import_csv.main(["missing", str(tmp_path / "missing.csv")]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.startswith("ERROR:")
    assert list(managed_store.iterdir()) == []
