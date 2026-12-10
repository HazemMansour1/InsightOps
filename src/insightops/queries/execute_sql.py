"""Opt-in local SQL execution with bounded workers; not an OS-level sandbox."""

import argparse
import json
import math
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import duckdb

from ..datasets.registry import dataset_schema, load_dataset
from .validate_sql import MAX_SQL_BYTES, validate_sql

PROJECT_ROOT = Path(__file__).resolve().parents[3]
MAX_RESULT_BYTES = 1_048_576
MAX_REQUEST_BYTES = 128 * 1024


def restricted_connect(db_path: Path, memory_mb: int, timeout_ms: int):
    """Open the trusted database with restrictions set before accepting a query."""
    connection = duckdb.connect(
        str(db_path),
        read_only=True,
        config={
            "enable_external_access": "false",
            "autoload_known_extensions": "false",
            "autoinstall_known_extensions": "false",
            "allow_unsigned_extensions": "false",
            "allow_persistent_secrets": "false",
            "threads": "1",
            "memory_limit": f"{memory_mb}MB",
            "temp_directory": "",
            "max_temp_directory_size": "0B",
            "max_execution_time": str(timeout_ms),
        },
    )
    try:
        connection.execute("SET lock_configuration = true")
    except Exception:
        connection.close()
        raise
    return connection


def _check_database(connection, schema: dict[str, dict[str, str]]):
    """Require registered base tables and their complete column/type definitions."""
    objects = connection.execute("""
        SELECT table_name, table_type FROM information_schema.tables
        WHERE table_catalog = current_database() AND table_schema = 'main'
    """).fetchall()
    table_types = {name.lower(): kind for name, kind in objects}
    if any(table_types.get(table) != "BASE TABLE" for table in schema):
        raise ValueError(
            "The trusted database must contain the registered base tables, not views."
        )
    columns = connection.execute("""
        SELECT table_name, column_name, data_type FROM information_schema.columns
        WHERE table_catalog = current_database() AND table_schema = 'main'
    """).fetchall()
    actual_schema = {table: {} for table in schema}
    for table, column, data_type in columns:
        if table.lower() in actual_schema:
            actual_schema[table.lower()][column.lower()] = data_type
    if actual_schema != schema:
        raise ValueError("Database schema does not match the selected Dataset Context.")
    if connection.execute(
        "SELECT COUNT(*) FROM duckdb_functions() WHERE NOT internal"
    ).fetchall()[0][0]:
        raise ValueError(
            "User-defined functions and macros are not allowed in the query database."
        )


def _encode(payload: dict) -> bytes:
    # Decimal amounts and timestamps retain their precision as JSON strings.
    return json.dumps(payload, default=str, ensure_ascii=False, allow_nan=False).encode(
        "utf-8"
    )


def _error_response(kind: str, message: str) -> dict:
    return {"ok": False, "error": message, "kind": kind}


def _remaining_time(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Query exceeded the execution deadline.")
    return remaining


def _validate_execution_options(
    db_path: Path | None,
    timeout: float,
    memory_mb: int,
    max_rows: int = 100,
    max_bytes: int = MAX_RESULT_BYTES,
    *,
    dataset: dict,
) -> Path:
    """Share preflight checks between the CLI and direct Python callers."""
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Execution timeout must be positive and finite.")
    if any(type(value) is not int or value <= 0 for value in (memory_mb, max_rows)):
        raise ValueError("Memory and row limits must be positive integers.")
    if type(max_bytes) is not int or not 256 <= max_bytes <= MAX_RESULT_BYTES:
        raise ValueError("Output byte limit must be between 256 bytes and 1 MiB.")
    registered_db = dataset["db_path"]
    if db_path is not None and Path(db_path).resolve() != registered_db:
        raise ValueError(
            "Database path does not match the selected dataset registration."
        )
    if not registered_db.is_file():
        raise ValueError(
            "Local DuckDB database is missing. Prepare the registered dataset first."
        )
    return registered_db


def _query_in_worker(request: dict) -> dict:
    sql = validate_sql(request["sql"], allowed_tables=set(request["schema"]))
    with restricted_connect(
        Path(request["db"]),
        request["memory_mb"],
        max(1, int(_remaining_time(request["deadline"]) * 1000)),
    ) as connection:
        _check_database(connection, request["schema"])
        # The normalized SELECT is wrapped, never the original untrusted SQL text.
        cursor = connection.execute(
            f"SELECT * FROM ({sql}) AS bounded_result LIMIT {request['max_rows'] + 1}"
        )
        result = {
            "ok": True,
            "columns": [column[0] for column in cursor.description],
            "rows": [],
            "truncated": False,
        }
        if len(_encode(result)) > request["max_bytes"]:
            raise ValueError("Result column metadata exceeds the output byte limit.")
        while row := cursor.fetchone():
            if len(result["rows"]) == request["max_rows"]:
                result["truncated"] = True
                break
            result["rows"].append(row)
            if len(_encode(result)) > request["max_bytes"]:
                result["rows"].pop()
                result["truncated"] = True
                break
        return result


def _worker_main() -> int:
    """Internal pipe protocol. Never receive credentials or echo engine error bodies."""
    try:
        data = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(data) > MAX_REQUEST_BYTES:
            raise ValueError("Worker input exceeds the protocol limit.")
        result = _query_in_worker(json.loads(data))
    except (duckdb.InterruptException, TimeoutError):
        result = _error_response("timeout", "Query exceeded the execution deadline.")
    except duckdb.OutOfMemoryException:
        result = _error_response("resource", "Query exceeded the DuckDB memory budget.")
    except (duckdb.BinderException, duckdb.CatalogException):
        result = _error_response(
            "execution", "Query could not be bound to the documented schema."
        )
    except duckdb.Error:
        result = _error_response(
            "execution",
            "DuckDB rejected the query or database under the configured restrictions.",
        )
    except (ValueError, RecursionError) as error:
        # Validation messages are ours; JSON/encoding failures must not echo input.
        message = (
            "Invalid query or worker input."
            if isinstance(error, (json.JSONDecodeError, UnicodeError))
            else str(error)
        )
        result = _error_response("validation", message)
    except (TypeError, KeyError, AttributeError, OverflowError):
        result = _error_response("execution", "Query worker failed.")
    sys.stdout.buffer.write(_encode(result))
    return 0


def _run_worker(request: bytes, deadline: float) -> bytes:
    """Own process startup, bounded pipe I/O, the deadline, and unconditional cleanup."""
    # -I ignores user Python settings; only this trusted source directory is added.
    bootstrap = (
        "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));"
        "runpy.run_module('insightops.queries.execute_sql',run_name='__main__')"
    )
    environment = {
        name: os.environ[name]
        for name in ("SystemRoot", "WINDIR", "TEMP", "TMP")
        if name in os.environ
    }
    with tempfile.TemporaryDirectory(prefix="insightops-query-") as working_dir:
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                bootstrap,
                str(PROJECT_ROOT / "src"),
                "--worker",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=environment,
            cwd=working_dir,
            shell=False,
        )
        output = queue.Queue(maxsize=1)

        def exchange():
            try:
                with process.stdin:
                    process.stdin.write(request)
                output.put(process.stdout.read(MAX_RESULT_BYTES + 1))
            except (OSError, ValueError):
                output.put(b"")

        reader = threading.Thread(target=exchange, daemon=True)
        reader.start()
        try:
            data = output.get(timeout=_remaining_time(deadline))
            if len(data) > MAX_RESULT_BYTES:
                raise RuntimeError("Query worker exceeded the output byte limit.")
            process.wait(timeout=_remaining_time(deadline))
            if process.returncode != 0 or not data:
                raise RuntimeError("Query worker exited without a valid result.")
            _remaining_time(deadline)
            return data
        except (queue.Empty, subprocess.TimeoutExpired, TimeoutError):
            raise TimeoutError(
                "Query exceeded the execution deadline; worker terminated."
            ) from None
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            reader.join(timeout=1)
            process.stdout.close()


def execute_sql(
    sql: str,
    db_path: Path | None = None,
    *,
    dataset: dict | None = None,
    timeout: float = 10.0,
    memory_mb: int = 256,
    max_rows: int = 100,
    max_bytes: int = MAX_RESULT_BYTES,
) -> dict:
    """Validate/execute in a fresh worker; kill and reap it on timeout or output overflow."""
    if not isinstance(sql, str) or len(sql.encode("utf-8")) > MAX_SQL_BYTES:
        raise ValueError("SQL must be text of at most 16 KiB.")
    if dataset is None:
        dataset = load_dataset()
    db_path = _validate_execution_options(
        db_path, timeout, memory_mb, max_rows, max_bytes, dataset=dataset
    )
    deadline = time.monotonic() + timeout
    request = _encode(
        {
            "sql": sql,
            "db": str(db_path),
            "schema": dataset_schema(dataset),
            "deadline": deadline,
            "memory_mb": memory_mb,
            "max_rows": max_rows,
            "max_bytes": max_bytes,
        }
    )
    if len(request) > MAX_REQUEST_BYTES:
        raise ValueError("Worker input exceeds the protocol limit.")
    data = _run_worker(request, deadline)
    try:
        result = json.loads(data)
    except (ValueError, UnicodeError):
        raise RuntimeError("Query worker returned an invalid result.") from None
    if not isinstance(result, dict) or type(result.get("ok")) is not bool:
        raise RuntimeError("Query worker returned an invalid result.")
    if not result["ok"]:
        message = result.get("error", "Query failed.")
        if result.get("kind") == "timeout":
            raise TimeoutError(message)
        if result.get("kind") == "validation":
            raise ValueError(message)
        raise RuntimeError(message)
    if len(data) > max_bytes:
        raise RuntimeError("Query result exceeded the output byte limit.")
    _remaining_time(deadline)
    result.pop("ok")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Opt in to local execution; not an OS sandbox.",
    )
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--memory-mb", type=int, default=256)
    parser.add_argument("--dataset", default="olist", help="Registered dataset ID.")
    parser.add_argument(
        "--db", type=Path, help="Must match the selected dataset's registered database."
    )
    args = parser.parse_args(argv)
    if not args.execute:
        parser.error(
            "Execution requires --execute. Use insightops.queries.generate_sql for generation only."
        )
    from .generate_sql import generate_sql

    try:
        dataset = load_dataset(args.dataset)
        db_path = _validate_execution_options(
            args.db, args.timeout, args.memory_mb, dataset=dataset
        )
        sql = generate_sql(args.question, dataset=dataset)
        result = execute_sql(
            sql,
            db_path,
            dataset=dataset,
            timeout=args.timeout,
            memory_mb=args.memory_mb,
        )
    except (ValueError, RuntimeError, TimeoutError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print("SQL:")
    print(sql)
    print("Result:")
    print(_encode(result).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(_worker_main() if sys.argv[1:] == ["--worker"] else main())
