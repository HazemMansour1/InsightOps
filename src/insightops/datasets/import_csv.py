"""Import local CSVs into an isolated, automatically registered dataset.

The parent reserves an ID, runs a bounded import worker, then publishes its bundle.
Only completed bundles are visible to the registry; the query engine is unchanged.
"""

import argparse
import csv
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import duckdb

from . import registry
from .dataset_context import load_dataset_context, validate_dataset_context

MIB = 1024 * 1024
MAX_JOB_BYTES = 128 * 1024
MAX_SCHEMA_BYTES = 64 * 1024
MAX_PROFILE_BYTES = MIB
DEFAULT_LIMITS = {
    "max_files": 10,
    "max_file_bytes": 50 * MIB,
    "max_total_bytes": 100 * MIB,
    "max_columns": 256,
    "max_rows": 1_000_000,
    "max_field_bytes": MIB,
    "max_db_bytes": 512 * MIB,
    "timeout": 30.0,
    "memory_mb": 256,
}


def _import_limits(overrides: dict | None) -> dict:
    settings = dict(DEFAULT_LIMITS)
    if overrides is not None:
        if set(overrides) - settings.keys():
            raise ValueError("Unknown import limit.")
        settings.update(overrides)
    for key, value in settings.items():
        if key == "timeout":
            if (
                not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError("Import timeout must be positive and finite.")
        elif type(value) is not int or value <= 0:
            raise ValueError("Import limits must be positive integers.")
    return settings


def _safe_identifier(value: str) -> str:
    name = re.sub(r"[^a-z0-9_]+", "_", value.strip().lower()).strip("_")
    if not name:
        raise ValueError("Names must contain at least one ASCII letter or digit.")
    if name[0].isdigit():
        name = "_" + name
    if len(name) > 63:
        raise ValueError("Generated identifiers must not exceed 63 characters.")
    return name


def _parse_overrides(values: list[str]) -> dict[str, dict[str, str]]:
    overrides = {}
    for value in values:
        target, separator, data_type = value.partition("=")
        parts = target.split(".")
        if (
            not separator
            or len(parts) != 2
            or not all(registry.MANAGED_ID.fullmatch(part) for part in parts)
        ):
            raise ValueError(
                "Type overrides must use normalized table.column=TYPE names."
            )
        data_type = data_type.strip().upper()
        decimal = re.fullmatch(r"DECIMAL\((\d+),\s*(\d+)\)", data_type)
        if decimal:
            precision, scale = map(int, decimal.groups())
            if not 1 <= precision <= 38 or not 0 <= scale <= precision:
                raise ValueError("Invalid DECIMAL precision or scale.")
            data_type = f"DECIMAL({precision},{scale})"
        elif data_type not in {
            "VARCHAR",
            "BOOLEAN",
            "BIGINT",
            "DOUBLE",
            "DATE",
            "TIMESTAMP",
        }:
            raise ValueError("Unsupported CSV type override.")
        table, column = parts
        columns = overrides.setdefault(table, {})
        if column in columns:
            raise ValueError("Duplicate type override.")
        columns[column] = data_type
    return overrides


def _write_json(path: Path, payload: dict, max_bytes: int) -> None:
    data = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False).encode(
        "utf-8"
    )
    if len(data) > max_bytes:
        raise ValueError("Generated metadata exceeds the size limit.")
    path.write_bytes(data)


def _prepare_csv(
    source: Path, staging: Path, number: int, limits: dict, remaining: int
) -> dict:
    """Take a bounded private copy, then validate the exact bytes DuckDB will read."""
    if source.suffix.lower() != ".csv" or not source.is_file():
        raise ValueError("Each input must be a readable, regular .csv file.")
    name = _safe_identifier(source.stem)
    snapshot = staging / f"input_{number}.csv"
    copied = 0
    with source.open("rb") as original, snapshot.open("xb") as target:
        while chunk := original.read(64 * 1024):
            copied += len(chunk)
            if copied > limits["max_file_bytes"] or copied > remaining:
                raise ValueError("CSV file or total input size limit exceeded.")
            target.write(chunk)
    csv.field_size_limit(limits["max_field_bytes"])
    with snapshot.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        headers = next(reader, None)
        if not headers or not all(header.strip() for header in headers):
            raise ValueError("CSV headers must be nonempty.")
        if len(headers) > limits["max_columns"] or any(
            len(header) > 256 for header in headers
        ):
            raise ValueError("CSV column count or header length limit exceeded.")
        columns = [_safe_identifier(header) for header in headers]
        if len(set(columns)) != len(columns):
            raise ValueError("Duplicate CSV columns after identifier normalization.")
        text_columns = {
            column for column in columns if column == "id" or column.endswith("_id")
        }
        row_count = 0
        for row_count, row in enumerate(reader, 1):
            if row_count > limits["max_rows"]:
                raise ValueError("CSV row limit exceeded.")
            if len(row) != len(columns):
                raise ValueError(
                    f"{name}: row {row_count} has an incorrect field count."
                )
            for column, value in zip(columns, row, strict=True):
                if len(value.encode("utf-8")) > limits["max_field_bytes"]:
                    raise ValueError("CSV field size limit exceeded.")
                if re.fullmatch(r"[+-]?0[0-9]+", value.strip()):
                    text_columns.add(column)
        if not row_count:
            raise ValueError("CSV must contain a header and at least one data row.")
    return {
        "name": name,
        "path": snapshot,
        "source_file": source.name,
        "headers": headers,
        "columns": columns,
        "row_count": row_count,
        "text_columns": text_columns,
        "bytes": copied,
    }


def _connect_import(path: Path, csv_paths: list[str], memory_mb: int, timeout_ms: int):
    """Grant only staged CSV access; this writable connection is never used for LLM SQL."""
    connection = duckdb.connect(
        str(path),
        config={
            "autoload_known_extensions": False,
            "autoinstall_known_extensions": False,
            "allow_unsigned_extensions": False,
            "allow_persistent_secrets": False,
            "threads": 1,
            "memory_limit": f"{memory_mb}MB",
            "temp_directory": "",
            "max_temp_directory_size": "0B",
            "max_execution_time": timeout_ms,
        },
    )
    try:
        connection.execute("SET allowed_paths = ?", [csv_paths])
        connection.execute("SET enable_external_access = false")
        connection.execute("SET lock_configuration = true")
    except Exception:
        connection.close()
        raise
    return connection


def _import_table(
    connection, item: dict, explicit: dict, max_field_bytes: int
) -> tuple[dict, dict]:
    """Create one table from a checked snapshot and measure its actual schema/nulls."""
    name = item["name"]
    types = {column: "VARCHAR" for column in item["text_columns"]}
    if set(explicit) - set(item["columns"]):
        raise ValueError("Type override references an unknown column.")
    types.update(explicit)
    # DuckDB rejects an empty types mapping; omit it when every type is inferred.
    types_clause = ", types=?" if types else ""
    parameters = [str(item["path"]), item["columns"]]
    if types:
        parameters.append(types)
    parameters.append(max_field_bytes)
    connection.execute(
        f"""
        CREATE TABLE "{name}" AS SELECT * FROM read_csv(
            ?, header=true, delim=',', quote='"', escape='"', names=?{types_clause},
            sample_size=-1, strict_mode=true, ignore_errors=false, null_padding=false,
            parallel=false, max_line_size=?, nullstr='', allow_quoted_nulls=true
        )
        """,
        parameters,
    )
    columns = connection.execute(f'DESCRIBE "{name}"').fetchall()
    counts = ", ".join(f'COUNT(*) - COUNT("{column}")' for column in item["columns"])
    stats = connection.execute(f'SELECT COUNT(*), {counts} FROM "{name}"').fetchone()
    if (
        stats[0] != item["row_count"]
        or [column[0] for column in columns] != item["columns"]
    ):
        raise ValueError("Imported rows or columns do not match validated CSV input.")
    table = {
        "name": name,
        "columns": [{"name": column[0], "type": column[1]} for column in columns],
    }
    profile = {
        "name": name,
        "source_file": item["source_file"],
        "row_count": stats[0],
        "columns": [
            {
                "name": column[0],
                "source_name": original,
                "type": column[1],
                "null_count": nulls,
            }
            for column, original, nulls in zip(
                columns, item["headers"], stats[1:], strict=True
            )
        ],
    }
    return table, profile


def _import_tables(staging: Path, job: dict) -> None:
    """Validate all files, import one transaction, and write context plus profiling."""
    limits = job["limits"]
    inputs = []
    total_bytes = 0
    for number, source in enumerate(job["files"]):
        prepared = _prepare_csv(
            Path(source),
            staging,
            number,
            limits,
            limits["max_total_bytes"] - total_bytes,
        )
        if any(item["name"] == prepared["name"] for item in inputs):
            raise ValueError("Duplicate table names after identifier normalization.")
        inputs.append(prepared)
        total_bytes += prepared["bytes"]
    overrides = job["overrides"]
    if set(overrides) - {item["name"] for item in inputs}:
        raise ValueError("Type override references an unknown table.")
    context = {
        "version": 1,
        "dataset_id": job["dataset_id"],
        "tables": [],
        "relationships": [],
        "business_definitions": {},
    }
    profile = {"dataset_id": job["dataset_id"], "tables": []}
    timeout_ms = max(1, int((job["deadline"] - time.monotonic()) * 1000))
    with _connect_import(
        staging / "dataset.duckdb",
        [str(item["path"]) for item in inputs],
        limits["memory_mb"],
        timeout_ms,
    ) as connection:
        connection.begin()
        try:
            for item in inputs:
                table, table_profile = _import_table(
                    connection,
                    item,
                    overrides.get(item["name"], {}),
                    limits["max_field_bytes"],
                )
                context["tables"].append(table)
                profile["tables"].append(table_profile)
            validate_dataset_context(context)
            schema = registry.dataset_schema({"context": context})
            if len(json.dumps(schema).encode("utf-8")) > MAX_SCHEMA_BYTES:
                raise ValueError(
                    "Discovered schema exceeds the SQL worker metadata limit."
                )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    _write_json(staging / "context.json", context, registry.MAX_CONTEXT_BYTES)
    _write_json(staging / "profile.json", profile, MAX_PROFILE_BYTES)
    for item in inputs:
        item["path"].unlink()


def _worker_main(staging: Path) -> int:
    try:
        with (staging / "job.json").open("rb") as handle:
            data = handle.read(MAX_JOB_BYTES + 1)
        if len(data) > MAX_JOB_BYTES:
            raise ValueError("Import request exceeds the size limit.")
        _import_tables(staging, json.loads(data))
        return 0
    except (csv.Error, UnicodeError):
        message = "Malformed CSV or invalid UTF-8; check quoting and field sizes."
    except duckdb.OutOfMemoryException:
        message = "CSV import exceeded the DuckDB memory budget."
    except duckdb.InterruptException:
        message = "CSV import exceeded the execution deadline."
    except duckdb.Error:
        message = "DuckDB could not import the CSVs; check formats and type overrides."
    except (ValueError, OSError) as error:
        message = (
            str(error)
            if not isinstance(error, json.JSONDecodeError)
            else "Invalid import request."
        )
    _write_json(staging / "error.json", {"error": message[:2000]}, 16 * 1024)
    return 1


def _run_worker(staging: Path, deadline: float, max_db_bytes: int) -> None:
    """Bound the entire copy/parse/import job and always terminate/reap its process."""
    bootstrap = "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('insightops.datasets.import_csv',run_name='__main__')"
    environment = {
        name: os.environ[name]
        for name in ("SystemRoot", "WINDIR", "TEMP", "TMP")
        if name in os.environ
    }
    process = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            bootstrap,
            str(registry.PROJECT_ROOT / "src"),
            "--worker",
            str(staging),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=staging,
        env=environment,
        shell=False,
    )
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    "CSV import exceeded the execution deadline; worker terminated."
                )
            try:
                process.wait(timeout=min(remaining, 0.1))
            except subprocess.TimeoutExpired:
                pass
            database_size = 0
            for path in (staging / "dataset.duckdb", staging / "dataset.duckdb.wal"):
                try:
                    database_size += path.stat().st_size
                except FileNotFoundError:
                    pass  # The worker can remove its WAL during checkpoint/close.
            if database_size > max_db_bytes:
                raise ValueError("Import database size limit exceeded.")
            if process.poll() is not None:
                break
        if process.returncode:
            error = staging / "error.json"
            if error.is_file():
                with error.open("rb") as handle:
                    message = json.loads(handle.read(16 * 1024))["error"]
                raise ValueError(message)
            raise RuntimeError("CSV import worker failed.")
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()


def import_dataset(
    name: str,
    files: list[Path | str],
    *,
    type_overrides: list[str] | None = None,
    limits: dict | None = None,
) -> dict:
    """Publish a new managed dataset only after all CSVs and metadata succeed."""
    if "/" in name or "\\" in name or ".." in name:
        raise ValueError("Dataset name must not be a path.")
    dataset_id = _safe_identifier(name)
    destination = registry.managed_directory(dataset_id)
    if dataset_id in registry.DATASETS:
        raise ValueError("Dataset ID is reserved by an existing registration.")
    settings = _import_limits(limits)
    if not files or len(files) > settings["max_files"]:
        raise ValueError(
            "Import requires one or more CSVs within the file count limit."
        )
    overrides = _parse_overrides(type_overrides or [])
    destination.parent.mkdir(parents=True, exist_ok=True)
    lock = destination.parent / f".{dataset_id}.lock"
    staging = None
    try:
        reservation = lock.open("x")
    except FileExistsError:
        raise ValueError("Dataset ID already has an import reservation.") from None
    try:
        with reservation:
            if destination.exists():
                raise ValueError("Dataset already exists; imports never overwrite it.")
            staging = Path(
                tempfile.mkdtemp(
                    prefix=f".staging-{dataset_id}-", dir=destination.parent
                )
            )
            deadline = time.monotonic() + settings["timeout"]
            job = {
                "dataset_id": dataset_id,
                "files": [str(Path(path).absolute()) for path in files],
                "overrides": overrides,
                "limits": settings,
                "deadline": deadline,
            }
            _write_json(staging / "job.json", job, MAX_JOB_BYTES)
            _run_worker(staging, deadline, settings["max_db_bytes"])
            context = load_dataset_context(staging / "context.json")
            if (
                context["dataset_id"] != dataset_id
                or not (staging / "dataset.duckdb").is_file()
            ):
                raise ValueError("Incomplete import output.")
            with (staging / "profile.json").open("rb") as handle:
                report = json.loads(handle.read(MAX_PROFILE_BYTES + 1))
            (staging / "job.json").unlink()
            # The reservation serializes app imports; staging and destination share a filesystem.
            if destination.exists() or destination.is_symlink():
                raise ValueError("Dataset already exists; imports never overwrite it.")
            if time.monotonic() >= deadline:
                raise TimeoutError("CSV import exceeded the execution deadline.")
            staging.rename(destination)
            return report
    finally:
        try:
            if staging is not None and staging.exists():
                # Only this application's freshly created staging directory is removed.
                if (
                    staging.resolve().parent != destination.parent
                    or not staging.name.startswith(".staging-")
                ):
                    raise RuntimeError(
                        "Refusing cleanup outside the managed staging directory."
                    )
                shutil.rmtree(staging)
        finally:
            lock.unlink()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "dataset", help="New dataset name; the generated ID is printed."
    )
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument(
        "--type",
        action="append",
        default=[],
        dest="overrides",
        help="Normalized table.column=TYPE; repeat as needed.",
    )
    parser.add_argument("--timeout", type=float, default=DEFAULT_LIMITS["timeout"])
    parser.add_argument("--memory-mb", type=int, default=DEFAULT_LIMITS["memory_mb"])
    parser.add_argument("--max-files", type=int, default=DEFAULT_LIMITS["max_files"])
    parser.add_argument(
        "--max-file-mb", type=int, default=DEFAULT_LIMITS["max_file_bytes"] // MIB
    )
    parser.add_argument(
        "--max-total-mb", type=int, default=DEFAULT_LIMITS["max_total_bytes"] // MIB
    )
    parser.add_argument(
        "--max-columns", type=int, default=DEFAULT_LIMITS["max_columns"]
    )
    parser.add_argument("--max-rows", type=int, default=DEFAULT_LIMITS["max_rows"])
    parser.add_argument(
        "--max-field-bytes", type=int, default=DEFAULT_LIMITS["max_field_bytes"]
    )
    parser.add_argument(
        "--max-db-mb", type=int, default=DEFAULT_LIMITS["max_db_bytes"] // MIB
    )
    args = parser.parse_args(argv)
    limits = {
        "timeout": args.timeout,
        "memory_mb": args.memory_mb,
        "max_files": args.max_files,
        "max_file_bytes": args.max_file_mb * MIB,
        "max_total_bytes": args.max_total_mb * MIB,
        "max_columns": args.max_columns,
        "max_rows": args.max_rows,
        "max_field_bytes": args.max_field_bytes,
        "max_db_bytes": args.max_db_mb * MIB,
    }
    try:
        report = import_dataset(
            args.dataset, args.files, type_overrides=args.overrides, limits=limits
        )
    except (ValueError, OSError, RuntimeError, TimeoutError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(
        _worker_main(Path(sys.argv[2]))
        if len(sys.argv) == 3 and sys.argv[1] == "--worker"
        else main()
    )
