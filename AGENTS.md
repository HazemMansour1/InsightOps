
# InsightOps - Codex Instructions

## Engineering Principles
- Prefer the simplest correct, secure, and testable solution.
- Avoid overengineering and premature optimization.
- Use minimal dependencies and abstractions.
- Prefer small functions over unnecessary classes.
- Follow existing project conventions.
- Keep code readable and maintainable.

## Readability and Refactoring
- Write for a developer who knows Python but is new to this repository. Use descriptive names and straightforward control flow.
- Keep main functions easy to follow as a sequence of meaningful steps. Extract a helper only when it separates a clear responsibility, not merely to reduce function length.
- Prefer simple, explicit logic over clever expressions, generic validation frameworks, or additional layers.
- Use concise docstrings and comments to explain data flow and necessary complexity, especially security decisions. Avoid explaining obvious Python syntax.
- Before refactoring, identify high-impact improvements and their risks. Leave code that is already simple enough untouched; a longer implementation is acceptable when its complexity is necessary.
- During refactoring, preserve public interfaces, expected outputs, business logic, metadata and dataset access checks, SQL allowlists, read-only restrictions, worker isolation and termination, timeouts, resource/result limits, credential protection, and error handling.
- Group tests by meaningful behavior. Consolidate only genuinely duplicated coverage; preserve boundary cases and security regressions. Report actual verification results after changes.

## Development Workflow
- Work on one Jira issue at a time.
- Inspect existing code before proposing changes.
- Confirm the Jira issue ID and read its acceptance criteria before implementation.
- Present a concise implementation plan and wait for approval.
- Once the user approves a plan or explicitly requests an edit, proceed within that scope without repeatedly asking for the same approval.
- Do not implement unrelated features.
- Write meaningful tests for new functionality.
- Run pytest and Ruff before reporting completion.
- Explain changed files and important design decisions.
- Do not commit, push, or update Jira without approval.
- Report Jira reads and updates only when confirmed by the connected tools.
- After a subtask, report completed work, check results, remaining work, and the recommended next step. Wait for confirmation before starting another issue.
- Explain important design decisions and limitations so the user can discuss the implementation in AI Engineering interviews.

## Git Conventions
Use Conventional Commits:

type(scope): description (SCRUM-XX)

Examples:
- feat(sql): add query validation (SCRUM-XX)
- test(data): verify sales aggregation (SCRUM-XX)

## Project Stack
- Python 3.12 + uv
- DuckDB
- LangGraph (planned)
- Groq LLM (planned)
- RAG (planned)
- pytest + Ruff

Planned technologies are context, not permission to add them. Introduce a planned
component only when it is required by the approved Jira issue.

## Repository Layout and Commands
- Dataset code: `src/insightops/datasets/` for metadata, registration, ingestion, and verification.
- Query code: `src/insightops/queries/` for generation, validation, and restricted execution.
- Tests: `tests/`.
- Project overview, quick setup, and documentation navigation: root `README.md`.
- Technical documentation and detailed usage: `docs/`.
- Keep this responsibility-based directory structure; add folders only when new functionality genuinely requires them.
- Dataset attribution, download instructions, and data commands: `docs/olist_data.md`.
- Use uv for dependencies; retain `.python-version`, `pyproject.toml`, and `uv.lock` in Git. Do not replace system Python.
- Use `uv add <package>` for runtime dependencies and `uv add --dev <package>` for development dependencies. Commit the corresponding lockfile changes.

Run from the repository root:

```powershell
uv sync --locked
uv run pytest
uv run ruff check .
git diff --check
```

Manual local-data checks:

```powershell
uv run python src/insightops/datasets/verify_olist.py --data-dir data/raw
uv run --directory src python -m insightops.datasets.ingest_olist
```

The project is not currently installed as a distribution. The ingestion command
runs from `src` so Python can import `insightops`; its default data paths remain
anchored to the repository root.

## Data and Database Rules
- Keep downloaded CSVs and archives under ignored `data/raw/` or outside the repository.
- Keep generated DuckDB databases and related files under ignored `data/processed/`.
- Never force-add raw data, generated databases, or credentials to Git.
- Preserve raw files and source header spellings; reuse the existing CSV validator and header definitions.
- Document dataset source, attribution, applicable license, and manual reproduction commands in `docs/olist_data.md`.
- Keep ingestion repeatable, validate source/database row counts and columns, and preserve rollback behavior when changing the loader.
- Preserve identifiers as text. Current ingestion infers other column types; do not claim it enforces a fixed business schema or relational constraints.
- Parameterize SQL values and file paths. Interpolate SQL identifiers only from fixed, trusted mappings.

## Testing and Verification
- Unit tests must run without the Kaggle download, secrets, API keys, or network access.
- Use pytest `tmp_path`, synthetic CSVs, and temporary databases for data tests.
- Test meaningful behavior, including failure paths; ingestion changes should retain coverage for persistence, reruns, and rollback.
- Run real-data verification separately from unit tests when the approved issue requires it and local data is available.
- Report actual commands and results. If checks are blocked or require environment-specific workarounds, state that clearly rather than claiming unverified success.
- Update usage documentation when commands or behavior change.

## Quality Standards
- Prioritize correctness, security, and testability.
- Never commit API keys or credentials.
- Avoid unnecessary boilerplate.
- Test SQL calculations and agent behavior carefully.
- Keep changes small and reviewable.
