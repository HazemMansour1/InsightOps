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
```

The smoke test checks that the source package imports.
These checks require no external services, API keys, or datasets.
Initial setup requires internet access to download Python and dependencies.

Commit `.python-version`, `pyproject.toml`, and `uv.lock`.
After changing dependencies, commit the updated lockfile.