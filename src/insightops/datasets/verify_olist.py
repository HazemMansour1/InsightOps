"""Check the structure of the three required Olist CSV files."""

import argparse
import csv
import sys
from pathlib import Path

EXPECTED_HEADERS = {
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


def count_csv_rows(path: Path, expected_header: list[str]) -> int:
    """Validate a CSV header and record widths, returning its data row count."""
    if not path.is_file():
        raise FileNotFoundError(
            f"{path}: required CSV file is missing or not a regular file."
        )

    try:
        with path.open(encoding="utf-8-sig", newline="") as csv_file:
            reader = csv.reader(csv_file, strict=True)
            header = next(reader, None)
            if header is None:
                raise ValueError(f"{path}: CSV file is empty.")
            if header != expected_header:
                raise ValueError(
                    f"{path}: header mismatch. "
                    f"Expected: {expected_header}. Found: {header}."
                )

            row_count = 0
            for row_count, row in enumerate(reader, start=1):
                if len(row) != len(expected_header):
                    raise ValueError(
                        f"{path}: data record {row_count} has {len(row)} fields; "
                        f"expected {len(expected_header)}."
                    )
            if row_count == 0:
                raise ValueError(f"{path}: CSV file has a header but no data records.")
            return row_count
    except (csv.Error, UnicodeError) as error:
        raise ValueError(f"{path}: cannot read CSV: {error}") from error


def verify_dataset(data_dir: Path) -> dict[str, int]:
    """Validate all required files before returning their row counts."""
    return {
        filename: count_csv_rows(data_dir / filename, header)
        for filename, header in EXPECTED_HEADERS.items()
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data/raw"),
        help="Directory containing the downloaded CSVs (default: data/raw).",
    )
    args = parser.parse_args(argv)

    try:
        counts = verify_dataset(args.data_dir)
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1

    for filename, count in counts.items():
        print(f"{filename}: {count} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
