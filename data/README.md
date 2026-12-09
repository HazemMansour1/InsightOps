# Olist dataset (SCRUM-12)

## Source and attribution

Brazilian E-Commerce Public Dataset by Olist, provided by Olist through Kaggle:
<https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce>.

The Kaggle listing identifies the dataset license as **CC BY-NC-SA 4.0**:
<https://creativecommons.org/licenses/by-nc-sa/4.0/>.
The terms require attribution and noncommercial use; shared adaptations must use
the same license. Review the source's current terms and the full license before
redistributing data or adaptations. This repository does not distribute raw data.

## Manual download

1. Open the official Kaggle dataset page above and sign in if prompted.
2. Review the dataset terms and download the dataset ZIP.
3. Create `data/raw/` at the repository root and extract the CSVs directly into it.
   Avoid an extra nested directory. Keep the ZIP outside the repository or inside
   `data/raw/` as well.
4. Record the download date and Kaggle dataset version when obtaining a new copy.
5. Run the verification command below from the repository root.

The current copy was checked locally on 2026-12-09. Its original download date and
Kaggle version were not recorded; do not infer a version from the row counts.

## Required files

| Path | Contents |
| --- | --- |
| `data/raw/olist_orders_dataset.csv` | Orders, status, and timestamps |
| `data/raw/olist_order_items_dataset.csv` | Order items, products, sellers, and prices |
| `data/raw/olist_products_dataset.csv` | Product categories and physical attributes |

Other downloaded CSVs may remain in `data/raw/`; this check only reads these three.
The entire `data/raw/` directory is ignored by Git. Commit this README, source code,
and tests, but not the CSVs or archive.

## Verification

After following the project setup instructions in the root README, run:

```powershell
uv run python src/insightops/verify_olist.py --data-dir data/raw
```

The checker uses only the Python standard library. It requires exact headers in
the expected order, including the original `product_name_lenght` and
`product_description_lenght` spellings. It accepts UTF-8 with or without a BOM,
allows empty field values, and checks that every data record has the expected
number of fields. Files must contain at least one data record. Quoted values with
embedded newlines are counted as one record.

It streams records and prints counts excluding headers. Missing files, incorrect
headers, empty files, invalid encoding, or detected malformed CSVs produce an
`ERROR:` message on standard error and exit code 1. It does not validate business
values, types, relationships, or fixed dataset row counts.

Local verification on 2026-12-09 reported:

```text
olist_orders_dataset.csv: 99441 rows
olist_order_items_dataset.csv: 112650 rows
olist_products_dataset.csv: 32951 rows
```

Run the independent tests and lint check with:

```powershell
uv run pytest
uv run ruff check .
```

Tests generate small synthetic CSVs in temporary directories; they do not read
`data/raw/`, contact Kaggle, or require credentials. The downloaded files are only
needed for the manual verification command.

Validation on 2026-12-09: all 27 tests passed, Ruff passed, and `git diff --check`
passed. Git confirmed the three required CSVs are ignored and no files under
`data/raw/` are tracked. In the coding sandbox, checks used the existing virtual
environment with `uv run --offline --no-sync` and temporary cache directories
because the default uv and pytest cache locations were not writable.
