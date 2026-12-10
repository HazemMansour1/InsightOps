"""A deliberately small DuckDB SELECT allowlist, not a security sandbox."""

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError, TokenError, UnsupportedError
from sqlglot.optimizer.normalize_identifiers import normalize_identifiers
from sqlglot.optimizer.scope import Scope, traverse_scope

from ..datasets.registry import dataset_schema, load_dataset

MAX_SQL_BYTES = 16_384

# Exact node types: unknown functions and syntax are rejected, including subclasses.
ALLOWED_NODES = {
    exp.Select,
    exp.From,
    exp.Table,
    exp.TableAlias,
    exp.Identifier,
    exp.Column,
    exp.Star,
    exp.Alias,
    exp.Where,
    exp.Join,
    exp.Group,
    exp.Having,
    exp.Order,
    exp.Ordered,
    exp.Limit,
    exp.Offset,
    exp.Distinct,
    exp.With,
    exp.CTE,
    exp.Subquery,
    exp.Paren,
    exp.Literal,
    exp.Null,
    exp.Boolean,
    exp.And,
    exp.Or,
    exp.Not,
    exp.EQ,
    exp.NEQ,
    exp.GT,
    exp.GTE,
    exp.LT,
    exp.LTE,
    exp.Is,
    exp.In,
    exp.Between,
    exp.Like,
    exp.ILike,
    exp.Exists,
    exp.Add,
    exp.Sub,
    exp.Mul,
    exp.Div,
    exp.Mod,
    exp.Neg,
    exp.Case,
    exp.If,
    exp.Count,
    exp.Sum,
    exp.Avg,
    exp.Min,
    exp.Max,
    exp.Coalesce,
    exp.Nullif,
    exp.Cast,
    exp.DataType,
    exp.DataTypeParam,
    exp.TimestampTrunc,
    exp.Extract,
    exp.Var,
}
CAST_TYPES = {
    "BOOLEAN",
    "INT",
    "BIGINT",
    "DOUBLE",
    "DECIMAL",
    "TEXT",
    "DATE",
    "TIMESTAMPNTZ",
}
DATE_PARTS = {"YEAR", "QUARTER", "MONTH", "WEEK", "DAY", "HOUR", "MINUTE", "SECOND"}


def validate_sql(sql: str, *, allowed_tables: set[str] | None = None) -> str:
    """Return normalized SQL only when every expression and source is supported."""
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError("SQL must be nonempty text.")
    if len(sql.encode("utf-8")) > MAX_SQL_BYTES:
        raise ValueError("SQL exceeds the 16 KiB input limit.")
    if allowed_tables is None:
        allowed_tables = set(dataset_schema(load_dataset()))
    tables = {name.lower() for name in allowed_tables}
    try:
        statements = [
            statement
            for statement in sqlglot.parse(
                sql, read="duckdb", error_level=sqlglot.ErrorLevel.RAISE
            )
            if statement is not None
            and not (type(statement) is exp.Semicolon and not statement.args)
        ]
        if len(statements) != 1 or type(statements[0]) is not exp.Select:
            raise ValueError("Exactly one SELECT statement is required.")
        tree = normalize_identifiers(statements[0], dialect="duckdb")
        cte_names = []
        for count, node in enumerate(tree.walk(), start=1):
            if count > 2048 or node.depth > 64:
                raise ValueError("SQL exceeds the supported complexity limit.")
            if type(node) not in ALLOWED_NODES:
                raise ValueError(f"Unsupported SQL construct: {type(node).__name__}.")
            if isinstance(node, exp.Select) and node.args.get("kind"):
                raise ValueError("Only ordinary SELECT projections are supported.")
            if isinstance(node, exp.Select) and not node.expressions:
                raise ValueError("SELECT must contain a projection.")
            if isinstance(node, exp.With) and node.args.get("recursive"):
                raise ValueError("Recursive CTEs are not supported.")
            if isinstance(node, exp.CTE):
                cte_names.append(node.alias_or_name)
            if isinstance(node, exp.Table):
                if type(node.this) is not exp.Identifier:
                    raise ValueError("Table functions and file scans are forbidden.")
                if node.catalog or node.db not in {"", "main"}:
                    raise ValueError("Other catalogs and schemas are forbidden.")
                if node.db and node.name not in tables:
                    raise ValueError(
                        "Qualified references must name an authorized base table."
                    )
            if isinstance(node, exp.DataType) and node.this.name not in CAST_TYPES:
                raise ValueError("Unsupported SQL cast type.")
            if isinstance(node, exp.Var) and (
                type(node.parent) not in {exp.Extract, exp.TimestampTrunc}
                or node.name.upper() not in DATE_PARTS
            ):
                raise ValueError("Unsupported date part or SQL variable.")

        if len(cte_names) != len(set(cte_names)) or tables.intersection(cte_names):
            raise ValueError("Duplicate or shadowing CTE names are not supported.")
        physical_sources = 0
        for scope in traverse_scope(tree):
            for _, source in scope.selected_sources.values():
                if isinstance(source, exp.Table):
                    if source.name not in tables:
                        raise ValueError(
                            "Query references a table outside the selected dataset."
                        )
                    physical_sources += 1
                elif not isinstance(source, Scope):
                    raise TypeError("Unsupported query source.")
        if not physical_sources:
            raise ValueError("The query must read an authorized dataset table.")
        return tree.sql(
            dialect="duckdb", comments=False, unsupported_level=sqlglot.ErrorLevel.RAISE
        )
    except (
        ParseError,
        TokenError,
        OptimizeError,
        UnsupportedError,
        RecursionError,
        TypeError,
    ):
        raise ValueError(
            "SQL could not be parsed or resolved within the supported subset."
        ) from None
