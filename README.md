# InsightOps
An Agentic AI platform for e-commerce analytics, combining natural language-to-SQL, RAG, and autonomous data investigation to generate evidence-based business insights.


## Development setup

Prerequisite: install uv.
This project uses Python 3.12, selected by `.python-version`.

From the repository root:

```powershell
uv sync --locked
uv run python --version
```

uv creates a local `.venv` and downloads Python if needed.
No manual virtual environment activation is required.

## Quality checks

```powershell
uv run pytest
uv run ruff check .
git diff --check
```

The smoke test checks that the source package imports.
These checks require no external services, API keys, or datasets.
Initial setup requires internet access to download Python and dependencies.

Commit `.python-version`, `pyproject.toml`, and `uv.lock`.
After changing dependencies, commit the updated lockfile.

## Repository layout

- `src/insightops/datasets/`: dataset metadata, registration, ingestion, and verification.
- `src/insightops/queries/`: SQL generation, validation, and restricted execution.
- `docs/`: technical documentation and detailed commands.
- `data/contexts/`: committed Dataset Context JSON metadata.
- `data/raw/` and `data/processed/`: ignored CSV files and generated DuckDB databases.
- `sql/`: reference SQL files.
- `tests/`: offline automated tests.

## Documentation

- [Import one or multiple local CSVs and discover schemas](docs/csv_import.md)
- [Olist download, attribution, verification, and ingestion](docs/olist_data.md)
- [Olist schema, relationships, and business calculations](docs/olist_schema.md)
- [Dataset Context format and trusted registrations](docs/dataset_context.md)
- [Text-to-SQL setup, commands, execution controls, and limitations](docs/text_to_sql.md)

Run documented commands from the repository root. CLI modules now live under
`insightops.datasets` and `insightops.queries`; flags, defaults, and output formats
are unchanged. The previous flat module paths are not retained as wrappers.
