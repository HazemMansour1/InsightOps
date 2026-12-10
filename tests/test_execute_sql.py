import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import duckdb
import pytest

from insightops.datasets import registry as datasets
from insightops.queries import execute_sql
from insightops.queries import generate_sql as generator


def test_reference_query_executes_correctly(database):
    sql = (
        Path(__file__).resolve().parents[1] / "sql/monthly_merchandise_value.sql"
    ).read_text()
    result = execute_sql.execute_sql(sql, database)
    assert result == {
        "columns": ["order_count", "item_count", "item_price_merchandise_value"],
        "rows": [[2, 3, "20.40"]],
        "truncated": False,
    }


def test_cte_join_and_date_grouping_execute(database):
    result = execute_sql.execute_sql(
        """
        WITH delivered AS (
            SELECT * FROM orders WHERE order_status = 'delivered'
        )
        SELECT DATE_TRUNC('month', d.order_purchase_timestamp) AS month,
            COUNT(DISTINCT d.order_id) AS orders
        FROM delivered d JOIN order_items i ON d.order_id = i.order_id
        GROUP BY 1
    """,
        database,
    )
    assert result["rows"] == [["2018-01-01 00:00:00", 2]]


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE orders",
        "UPDATE orders SET order_status = 'bad'",
        "SELECT * FROM read_csv('private.csv')",
        "WITH hidden AS (SELECT * FROM customers) SELECT * FROM orders",
        "SELECT * FROM orders; DROP TABLE products",
    ],
)
def test_worker_rejects_untrusted_sql_without_changing_database(database, sql):
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    with pytest.raises(ValueError):
        execute_sql.execute_sql(sql, database)
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_successful_execution_preserves_database_bytes(database):
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    execute_sql.execute_sql("SELECT COUNT(*) FROM orders", database)
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_row_limit_and_truncation(database):
    result = execute_sql.execute_sql(
        "SELECT order_id FROM orders ORDER BY order_id", database, max_rows=2
    )
    assert result == {
        "columns": ["order_id"],
        "rows": [["o1"], ["o2"]],
        "truncated": True,
    }


def test_exact_row_limit_is_not_reported_as_truncated(database):
    result = execute_sql.execute_sql(
        "SELECT order_id FROM orders", database, max_rows=3
    )
    assert len(result["rows"]) == 3
    assert result["truncated"] is False


def test_byte_limit_bounds_even_a_single_large_cell(database):
    with duckdb.connect(str(database)) as connection:
        connection.execute(
            "UPDATE products SET product_category_name = ? WHERE product_id = 'p1'",
            ["x" * 2000],
        )
    result = execute_sql.execute_sql(
        "SELECT product_category_name FROM products ORDER BY product_id",
        database,
        max_bytes=256,
    )
    assert result["truncated"] is True
    assert result["rows"] == []
    assert len(execute_sql._encode({"ok": True, **result})) <= 256


def test_invalid_column_has_clear_engine_error(database):
    with pytest.raises(RuntimeError, match="bound to the documented schema"):
        execute_sql.execute_sql("SELECT nonexistent FROM orders", database)


@pytest.mark.parametrize(
    "alteration",
    [
        "ALTER TABLE products RENAME TO original_products; CREATE VIEW products AS SELECT * FROM original_products",
        "CREATE MACRO harmless(x) AS x",
    ],
)
def test_views_and_user_macros_are_rejected(database, alteration):
    with duckdb.connect(str(database)) as connection:
        connection.execute(alteration)
    with pytest.raises(ValueError, match="base tables|functions and macros"):
        execute_sql.execute_sql("SELECT COUNT(*) FROM orders", database)


def test_restricted_connection_is_read_only_external_disabled_and_locked(
    database, tmp_path
):
    sentinel = tmp_path / "private.csv"
    sentinel.write_text("value\nsecret\n", encoding="utf-8")
    with execute_sql.restricted_connect(database, 256, 1000) as connection:
        for setting, expected in {
            "access_mode": "read_only",
            "enable_external_access": "false",
            "lock_configuration": "true",
            "threads": "1",
            "max_temp_directory_size": "0 bytes",
            "autoinstall_known_extensions": "false",
            "autoload_known_extensions": "false",
            "allow_persistent_secrets": "false",
        }.items():
            assert connection.execute(
                "SELECT value FROM duckdb_settings() WHERE name = ?", [setting]
            ).fetchall() == [(expected,)]
        with pytest.raises(duckdb.Error):
            connection.execute("UPDATE orders SET order_status = 'changed'")
        with pytest.raises(duckdb.Error):
            connection.execute("SELECT * FROM read_csv(?)", [str(sentinel)])
        with pytest.raises(duckdb.Error):
            connection.execute("SET memory_limit = '1TB'")


def test_worker_does_not_inherit_credentials_and_uses_isolated_python(
    database, monkeypatch
):
    original_popen = subprocess.Popen
    calls = []

    def record(*args, **kwargs):
        calls.append((args, kwargs))
        return original_popen(*args, **kwargs)

    monkeypatch.setenv("GROQ_API_KEY", "must-not-reach-worker")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "also-must-not-reach-worker")
    monkeypatch.setattr(execute_sql.subprocess, "Popen", record)
    execute_sql.execute_sql("SELECT COUNT(*) FROM orders", database)
    args, kwargs = calls[0]
    assert "-I" in args[0]
    assert kwargs["shell"] is False
    assert "GROQ_API_KEY" not in kwargs["env"]
    assert "AWS_SECRET_ACCESS_KEY" not in kwargs["env"]


def test_expensive_query_hits_deadline_and_worker_is_reaped(database, monkeypatch):
    with duckdb.connect(str(database)) as connection:
        connection.execute("DELETE FROM orders")
        connection.execute(
            "INSERT INTO orders (order_id, order_status, order_purchase_timestamp) SELECT CAST(i AS VARCHAR), 'delivered', TIMESTAMP '2018-01-01' FROM range(20000) AS t(i)"
        )
    processes = []
    original_popen = subprocess.Popen

    def record(*args, **kwargs):
        process = original_popen(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(execute_sql.subprocess, "Popen", record)
    slow_sql = """
        SELECT SUM(CAST(a.order_id AS BIGINT) * CAST(b.order_id AS BIGINT))
        FROM orders a JOIN orders b ON a.order_id <> b.order_id
    """
    with pytest.raises(TimeoutError, match="deadline"):
        execute_sql.execute_sql(slow_sql, database, timeout=1.5)
    assert processes[0].poll() is not None
    # A new worker can immediately query the unchanged database after cancellation.
    assert execute_sql.execute_sql("SELECT COUNT(*) FROM orders", database)["rows"] == [
        [20000]
    ]


def test_memory_setting_is_configurable_and_resource_failure_is_clear(database):
    with duckdb.connect(str(database)) as connection:
        connection.execute(
            "INSERT INTO orders (order_id, order_status, order_purchase_timestamp) SELECT CAST(i AS VARCHAR), 'delivered', TIMESTAMP '2018-01-01' FROM range(100000) AS t(i)"
        )
    with pytest.raises(RuntimeError, match="memory budget"):
        execute_sql.execute_sql(
            "SELECT DISTINCT order_id FROM orders ORDER BY order_id",
            database,
            memory_mb=1,
        )


def test_parent_kills_and_reaps_worker_without_cooperation(database, monkeypatch):
    original_popen = subprocess.Popen
    processes = []

    def unresponsive_worker(*args, **kwargs):
        process = original_popen(
            [
                sys.executable,
                "-I",
                "-c",
                "import sys,time;sys.stdin.buffer.read();time.sleep(30)",
            ],
            **kwargs,
        )
        process.kill = Mock(wraps=process.kill)
        processes.append(process)
        return process

    monkeypatch.setattr(execute_sql.subprocess, "Popen", unresponsive_worker)
    started = time.monotonic()
    with pytest.raises(TimeoutError, match="worker terminated"):
        execute_sql.execute_sql("SELECT COUNT(*) FROM orders", database, timeout=0.5)
    assert time.monotonic() - started < 5
    processes[0].kill.assert_called_once()
    assert processes[0].poll() is not None


def test_parent_caps_worker_output_and_terminates_overflow(database, monkeypatch):
    original_popen = subprocess.Popen
    processes = []

    def overflowing_worker(*args, **kwargs):
        script = (
            "import sys,time;sys.stdin.buffer.read();"
            f"sys.stdout.buffer.write(b'x'*{execute_sql.MAX_RESULT_BYTES + 1});"
            "sys.stdout.flush();time.sleep(30)"
        )
        process = original_popen([sys.executable, "-I", "-c", script], **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(execute_sql.subprocess, "Popen", overflowing_worker)
    with pytest.raises(RuntimeError, match="output byte limit"):
        execute_sql.execute_sql("SELECT COUNT(*) FROM orders", database)
    assert processes[0].poll() is not None


def test_invalid_worker_response_has_clear_error(database, monkeypatch):
    original_popen = subprocess.Popen

    def invalid_worker(*args, **kwargs):
        return original_popen(
            [
                sys.executable,
                "-I",
                "-c",
                "import sys;sys.stdin.buffer.read();print('[]')",
            ],
            **kwargs,
        )

    monkeypatch.setattr(execute_sql.subprocess, "Popen", invalid_worker)
    with pytest.raises(RuntimeError, match="invalid result"):
        execute_sql.execute_sql("SELECT COUNT(*) FROM orders", database)


@pytest.mark.parametrize(
    "options",
    [
        {"timeout": 0},
        {"timeout": float("nan")},
        {"memory_mb": 0},
        {"max_rows": 0},
        {"max_bytes": 10},
    ],
)
def test_invalid_limits_are_rejected(database, options):
    with pytest.raises(ValueError):
        execute_sql.execute_sql("SELECT COUNT(*) FROM orders", database, **options)


def test_cli_requires_opt_in_before_generation(monkeypatch):
    generate = Mock(side_effect=AssertionError("Must not call Groq without opt-in."))
    monkeypatch.setattr(generator, "generate_sql", generate)
    with pytest.raises(SystemExit) as error:
        execute_sql.main(["How many orders?"])
    assert error.value.code == 2
    generate.assert_not_called()


@pytest.mark.parametrize(
    "options",
    [
        ["--timeout", "0"],
        ["--timeout", "-1"],
        ["--timeout", "nan"],
        ["--timeout", "inf"],
        ["--memory-mb", "0"],
        ["--memory-mb", "-1"],
    ],
)
def test_cli_rejects_invalid_options_before_generation(
    database, monkeypatch, capsys, options
):
    generate = Mock(side_effect=AssertionError("Invalid options must not call Groq."))
    monkeypatch.setattr(generator, "generate_sql", generate)

    assert (
        execute_sql.main(
            [
                "How many orders?",
                "--execute",
                "--db",
                str(database),
                *options,
            ]
        )
        == 1
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("ERROR:")
    generate.assert_not_called()


@pytest.mark.parametrize("path_kind", ["missing", "directory"])
def test_cli_rejects_unavailable_database_before_generation(
    tmp_path, monkeypatch, capsys, path_kind
):
    path = tmp_path / "missing.duckdb" if path_kind == "missing" else tmp_path
    monkeypatch.setitem(
        datasets.DATASETS, "olist", {**datasets.DATASETS["olist"], "db_path": path}
    )
    generate = Mock(
        side_effect=AssertionError("A missing database must not call Groq.")
    )
    monkeypatch.setattr(generator, "generate_sql", generate)

    assert execute_sql.main(["How many orders?", "--execute", "--db", str(path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "database is missing" in captured.err
    generate.assert_not_called()


def test_cli_executes_mocked_generation_and_prints_bounded_result(
    database, monkeypatch, capsys
):
    generate = Mock(return_value="SELECT COUNT(*) AS order_count FROM orders")
    monkeypatch.setattr(generator, "generate_sql", generate)
    assert (
        execute_sql.main(["How many orders?", "--execute", "--db", str(database)]) == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "SELECT COUNT(*)" in captured.out
    assert '"rows": [[3]]' in captured.out
    generate.assert_called_once()
    assert generate.call_args.args == ("How many orders?",)
    assert generate.call_args.kwargs["dataset"]["db_path"] == database


def test_cli_reports_rejected_generation_without_retry(database, monkeypatch, capsys):
    generate = Mock(return_value="DROP TABLE orders")
    monkeypatch.setattr(generator, "generate_sql", generate)
    assert execute_sql.main(["Bad question", "--execute", "--db", str(database)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "ERROR: Exactly one SELECT" in captured.err
    assert "Traceback" not in captured.err
    generate.assert_called_once()


def test_shared_table_names_use_only_selected_database(database, shop_dataset):
    sql = "SELECT order_id FROM orders ORDER BY order_id"
    assert execute_sql.execute_sql(sql)["rows"] == [["o1"], ["o2"], ["o3"]]
    assert execute_sql.execute_sql(sql, dataset=shop_dataset)["rows"] == [
        ["shop-1"],
        ["shop-2"],
    ]
    # Selecting another dataset must not change the default selection for later calls.
    assert execute_sql.execute_sql(sql)["rows"] == [["o1"], ["o2"], ["o3"]]


def test_second_dataset_join_executes(shop_dataset):
    result = execute_sql.execute_sql(
        """
        SELECT c.region, COUNT(*) AS order_count
        FROM orders o JOIN customers c ON o.customer_id = c.customer_id
        GROUP BY c.region ORDER BY c.region
        """,
        dataset=shop_dataset,
    )
    assert result == {
        "columns": ["region", "order_count"],
        "rows": [["east", 1], ["west", 1]],
        "truncated": False,
    }


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM products",
        "WITH hidden AS (SELECT * FROM order_items) SELECT * FROM orders",
        "SELECT * FROM orders WHERE order_id IN (SELECT order_id FROM order_items)",
        "DROP TABLE customers",
        "SELECT * FROM read_csv('private.csv')",
    ],
)
def test_worker_enforces_selected_allowlist_and_preserves_database(shop_dataset, sql):
    path = shop_dataset["db_path"]
    before = hashlib.sha256(path.read_bytes()).digest()
    with pytest.raises(ValueError):
        execute_sql.execute_sql(sql, dataset=shop_dataset)
    assert hashlib.sha256(path.read_bytes()).digest() == before


@pytest.mark.parametrize(
    "alteration",
    [
        "ALTER TABLE orders ADD COLUMN secret VARCHAR",
        "ALTER TABLE orders DROP COLUMN order_approved_at",
        "ALTER TABLE orders ALTER COLUMN order_approved_at TYPE VARCHAR",
    ],
)
def test_worker_rejects_mismatched_schema_before_select_star(shop_dataset, alteration):
    with duckdb.connect(str(shop_dataset["db_path"])) as connection:
        connection.execute(alteration)
    with pytest.raises(ValueError, match="schema does not match"):
        execute_sql.execute_sql("SELECT * FROM orders", dataset=shop_dataset)


def test_extra_database_tables_do_not_grant_access(database):
    with duckdb.connect(str(database)) as connection:
        connection.execute("CREATE TABLE private_notes AS SELECT 'secret' AS note")
    assert execute_sql.execute_sql("SELECT COUNT(*) FROM orders")["rows"] == [[3]]
    with pytest.raises(ValueError, match="outside the selected dataset"):
        execute_sql.execute_sql("SELECT * FROM private_notes")


def test_python_api_rejects_database_override_from_another_dataset(
    database, shop_dataset
):
    with pytest.raises(ValueError, match="does not match the selected dataset"):
        execute_sql.execute_sql(
            "SELECT COUNT(*) FROM orders", database, dataset=shop_dataset
        )


def test_cli_rejects_conflicting_database_before_generation(
    database, shop_dataset, monkeypatch, capsys
):
    generate = Mock(side_effect=AssertionError("Conflicting paths must not call Groq."))
    monkeypatch.setattr(generator, "generate_sql", generate)
    assert (
        execute_sql.main(
            ["Count orders", "--execute", "--dataset", "shop", "--db", str(database)]
        )
        == 1
    )
    assert "does not match the selected dataset" in capsys.readouterr().err
    generate.assert_not_called()


def test_execution_cli_rejects_unknown_dataset_before_generation(monkeypatch, capsys):
    generate = Mock(side_effect=AssertionError("Unknown datasets must not call Groq."))
    monkeypatch.setattr(generator, "generate_sql", generate)
    assert (
        execute_sql.main(["Count orders", "--execute", "--dataset", "../unknown"]) == 1
    )
    assert "Unknown registered dataset" in capsys.readouterr().err
    generate.assert_not_called()


def test_cli_reuses_one_snapshot_when_registry_and_context_change(
    shop_dataset, database, monkeypatch, capsys
):
    context_path = datasets.DATASETS["shop"]["context_path"]
    load_context = Mock(wraps=datasets.load_dataset_context)
    monkeypatch.setattr(datasets, "load_dataset_context", load_context)

    def generate(question, *, dataset):
        assert dataset["db_path"] == shop_dataset["db_path"]
        changed = json.loads(context_path.read_text(encoding="utf-8"))
        changed["tables"][0]["columns"].append(
            {"name": "future_column", "type": "VARCHAR"}
        )
        context_path.write_text(json.dumps(changed), encoding="utf-8")
        # Neither the edited file nor a new registry path can rebind this request.
        monkeypatch.setitem(
            datasets.DATASETS,
            "shop",
            {"context_path": context_path, "db_path": database},
        )
        return "SELECT COUNT(*) AS order_count FROM orders"

    monkeypatch.setattr(generator, "generate_sql", generate)
    assert execute_sql.main(["Count orders", "--execute", "--dataset", "shop"]) == 0
    assert '"rows": [[2]]' in capsys.readouterr().out
    load_context.assert_called_once_with(context_path)
