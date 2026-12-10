import csv
import subprocess
import sys
from pathlib import Path

import pytest

from insightops.datasets.verify_olist import count_csv_rows, main, verify_dataset

# Explicit source headers keep the fixtures independent of checker constants.
FIXTURE_HEADERS = {
    "olist_orders_dataset.csv": [
        "order_id",
        "customer_id",
        "order_status",
        "order_purchase_timestamp",
        "order_approved_at",
        "order_delivered_carrier_date",
        "order_delivered_customer_date",
        "order_estimated_delivery_date",
    ],
    "olist_order_items_dataset.csv": [
        "order_id",
        "order_item_id",
        "product_id",
        "seller_id",
        "shipping_limit_date",
        "price",
        "freight_value",
    ],
    "olist_products_dataset.csv": [
        "product_id",
        "product_category_name",
        "product_name_lenght",
        "product_description_lenght",
        "product_photos_qty",
        "product_weight_g",
        "product_length_cm",
        "product_height_cm",
        "product_width_cm",
    ],
}


def write_csv(path, header, rows, encoding="utf-8"):
    with path.open("w", encoding=encoding, newline="") as csv_file:
        writer = csv.writer(csv_file)
        writer.writerow(header)
        writer.writerows(rows)


@pytest.fixture
def dataset_dir(tmp_path):
    for count, (filename, header) in enumerate(FIXTURE_HEADERS.items(), start=1):
        write_csv(tmp_path / filename, header, [[""] * len(header)] * count)
    return tmp_path


def test_verify_dataset_counts_all_required_files(dataset_dir):
    assert verify_dataset(dataset_dir) == {
        "olist_orders_dataset.csv": 1,
        "olist_order_items_dataset.csv": 2,
        "olist_products_dataset.csv": 3,
    }


@pytest.mark.parametrize("filename", FIXTURE_HEADERS)
def test_verify_dataset_reports_missing_file(dataset_dir, filename):
    (dataset_dir / filename).unlink()

    with pytest.raises(FileNotFoundError, match=filename):
        verify_dataset(dataset_dir)


@pytest.mark.parametrize("filename", FIXTURE_HEADERS)
@pytest.mark.parametrize("change", ["missing", "incorrect", "reordered"])
def test_verify_dataset_rejects_wrong_headers(dataset_dir, filename, change):
    header = FIXTURE_HEADERS[filename].copy()
    if change == "missing":
        header.pop()
    elif change == "incorrect":
        header[0] = "unexpected_column"
    else:
        header.reverse()
    write_csv(dataset_dir / filename, header, [[""] * len(header)])

    with pytest.raises(ValueError, match="header mismatch") as error:
        verify_dataset(dataset_dir)
    assert filename in str(error.value)
    assert "Expected:" in str(error.value)
    assert "Found:" in str(error.value)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("", "CSV file is empty"),
        ("id,value\n", "no data records"),
        ("id,value\n1\n", "data record 1 has 1 fields"),
        ("id,value\n1,a,extra\n", "data record 1 has 3 fields"),
        ('id,value\n1,"unterminated', "cannot read CSV"),
    ],
)
def test_count_csv_rows_rejects_invalid_input(tmp_path, content, message):
    path = tmp_path / "invalid.csv"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(ValueError, match=message) as error:
        count_csv_rows(path, ["id", "value"])
    assert str(path) in str(error.value)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_count_csv_rows_accepts_quoted_multiline_values(tmp_path, encoding):
    path = tmp_path / "valid.csv"
    write_csv(
        path,
        ["id", "value"],
        [["1", 'two lines\nwith a comma, and "quotes"'], ["2", ""]],
        encoding=encoding,
    )

    assert count_csv_rows(path, ["id", "value"]) == 2


def test_count_csv_rows_rejects_invalid_encoding(tmp_path):
    path = tmp_path / "invalid.csv"
    path.write_bytes(b"id,value\n1,\xff\n")

    with pytest.raises(ValueError, match="cannot read CSV"):
        count_csv_rows(path, ["id", "value"])


def test_count_csv_rows_rejects_directory(tmp_path):
    with pytest.raises(FileNotFoundError, match="not a regular file"):
        count_csv_rows(tmp_path, ["id"])


def test_main_prints_counts(dataset_dir, capsys):
    assert main(["--data-dir", str(dataset_dir)]) == 0

    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.splitlines() == [
        "olist_orders_dataset.csv: 1 rows",
        "olist_order_items_dataset.csv: 2 rows",
        "olist_products_dataset.csv: 3 rows",
    ]


@pytest.mark.parametrize("invalid", ["missing", "header"])
def test_main_reports_failure_without_partial_counts(dataset_dir, capsys, invalid):
    filename = "olist_products_dataset.csv"
    path = dataset_dir / filename
    if invalid == "missing":
        path.unlink()
    else:
        write_csv(path, ["wrong"], [["value"]])

    assert main(["--data-dir", str(dataset_dir)]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("ERROR:")
    assert filename in captured.err


def test_script_exits_nonzero_for_missing_dataset(tmp_path):
    script = (
        Path(__file__).resolve().parents[1] / "src/insightops/datasets/verify_olist.py"
    )
    result = subprocess.run(
        [sys.executable, str(script), "--data-dir", str(tmp_path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert result.stdout == ""
    assert "ERROR:" in result.stderr
    assert "olist_orders_dataset.csv" in result.stderr
    assert "Traceback" not in result.stderr
