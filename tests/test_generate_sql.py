import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import duckdb
import groq
import httpx
import pytest
from groq.types.chat import ChatCompletion

from insightops import generate_sql

FAKE_KEY = "offline-test-key-not-a-real-credential"
QUESTION = "How much delivered-order merchandise value did we have in January 2018?"
SQL = "SELECT COUNT(*) FROM orders;"


def completion(content=SQL, finish_reason="stop"):
    return ChatCompletion(
        id="offline-completion",
        created=0,
        model="offline-model",
        object="chat.completion",
        choices=[
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": content},
            }
        ],
    )


@pytest.fixture(autouse=True)
def mocked_groq(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", FAKE_KEY)
    monkeypatch.setenv("GROQ_MODEL", "offline-model")
    monkeypatch.setattr(
        httpx.Client,
        "send",
        Mock(side_effect=AssertionError("Live HTTP is forbidden in tests.")),
    )
    factory = MagicMock()
    factory.return_value.__enter__.return_value.chat.completions.create.return_value = (
        completion()
    )
    monkeypatch.setattr(generate_sql.groq, "Groq", factory)
    return factory


def test_prompt_uses_committed_schema_and_business_rules():
    messages = generate_sql.build_messages(QUESTION)
    prompt = messages[0]["content"]
    root = Path(__file__).resolve().parents[1]

    assert messages[0]["role"] == "system"
    assert messages[1] == {"role": "user", "content": QUESTION}
    assert (root / "data/schema.md").read_text(encoding="utf-8") in prompt
    assert (root / "sql/monthly_merchandise_value.sql").read_text(
        encoding="utf-8"
    ) in prompt
    assert "only authorized tables are orders, order_items, and products" in prompt
    assert "COUNT(DISTINCT orders.order_id)" in prompt
    assert "SUM(order_items.price)" in prompt
    assert "orders.order_purchase_timestamp" in prompt
    assert "DECIMAL(18,2)" in prompt
    assert "product_name_lenght" in prompt
    assert "TIMESTAMP" in prompt
    assert "not necessarily recognized revenue" in prompt
    assert "do not copy January 2018 or delivered-only filters" in prompt


def test_generation_makes_one_bounded_request_with_environment_model(mocked_groq):
    assert generate_sql.generate_sql(f"  {QUESTION}  ") == SQL

    mocked_groq.assert_called_once_with(api_key=FAKE_KEY, timeout=30.0, max_retries=0)
    client = mocked_groq.return_value.__enter__.return_value
    client.chat.completions.create.assert_called_once()
    request = client.chat.completions.create.call_args.kwargs
    assert request["model"] == "offline-model"
    assert request["temperature"] == 0
    assert request["max_completion_tokens"] == 1024
    assert request["messages"][1]["content"] == QUESTION
    assert FAKE_KEY not in str(request)
    mocked_groq.return_value.__exit__.assert_called_once()


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (SQL, SQL),
        (f"  {SQL}\n", SQL),
        (f"```sql\n{SQL}\n```", SQL),
        (f"```\n{SQL}\n```", SQL),
        (
            "WITH totals AS (SELECT 1) SELECT * FROM totals;",
            "WITH totals AS (SELECT 1) SELECT * FROM totals;",
        ),
    ],
)
def test_successful_response_formats(mocked_groq, content, expected):
    client = mocked_groq.return_value.__enter__.return_value
    client.chat.completions.create.return_value = completion(content)

    assert generate_sql.generate_sql(QUESTION) == expected


@pytest.mark.parametrize("variable", ["GROQ_API_KEY", "GROQ_MODEL"])
@pytest.mark.parametrize("value", [None, "", "   "])
def test_missing_configuration_fails_before_client_creation(
    monkeypatch, mocked_groq, variable, value
):
    if value is None:
        monkeypatch.delenv(variable)
    else:
        monkeypatch.setenv(variable, value)

    with pytest.raises(ValueError, match=variable):
        generate_sql.generate_sql(QUESTION)
    mocked_groq.assert_not_called()


def test_empty_question_fails_before_client_creation(mocked_groq):
    with pytest.raises(ValueError, match="Question must not be empty"):
        generate_sql.generate_sql(" \n ")
    mocked_groq.assert_not_called()


@pytest.mark.parametrize(
    "content",
    [
        None,
        "",
        "   ",
        "Here is your SQL: SELECT 1;",
        "DROP TABLE orders;",
        "```sql\nSELECT 1;",
        "```python\nSELECT 1;\n```",
        "```sql\nSELECT 1;\n```\nExplanation",
        "SELECT",
        "UNSUPPORTED_QUESTION",
    ],
)
def test_invalid_content_is_reported_without_stdout(mocked_groq, capsys, content):
    client = mocked_groq.return_value.__enter__.return_value
    client.chat.completions.create.return_value = completion(content)

    assert generate_sql.main([QUESTION]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("ERROR:")
    assert FAKE_KEY not in captured.err


@pytest.mark.parametrize("reason", ["length", "tool_calls", "function_call"])
def test_incomplete_response_is_not_printed(mocked_groq, reason, capsys):
    client = mocked_groq.return_value.__enter__.return_value
    client.chat.completions.create.return_value = completion(SQL, finish_reason=reason)

    assert generate_sql.main([QUESTION]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "incomplete or non-text" in captured.err


@pytest.mark.parametrize(
    "response",
    [
        SimpleNamespace(choices=[]),
        SimpleNamespace(choices=None),
        SimpleNamespace(choices=[None]),
        SimpleNamespace(choices=[None, None]),
        SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop", message=None)]),
    ],
)
def test_malformed_completion_is_reported(mocked_groq, response, capsys):
    client = mocked_groq.return_value.__enter__.return_value
    client.chat.completions.create.return_value = response

    assert generate_sql.main([QUESTION]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("ERROR:")


@pytest.mark.parametrize(
    ("error_type", "status", "message"),
    [
        (groq.AuthenticationError, 401, "authentication failed"),
        (groq.RateLimitError, 429, "rate limit or quota"),
        (groq.PermissionDeniedError, 403, "HTTP 403"),
        (groq.NotFoundError, 404, "HTTP 404"),
        (groq.BadRequestError, 400, "HTTP 400"),
        (groq.InternalServerError, 503, "service error"),
    ],
)
def test_api_status_errors_are_clear_and_redacted(
    mocked_groq, capsys, error_type, status, message
):
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(status, request=request)
    client = mocked_groq.return_value.__enter__.return_value
    client.chat.completions.create.side_effect = error_type(
        f"provider body containing {FAKE_KEY}",
        response=response,
        body={"secret": FAKE_KEY},
    )

    assert generate_sql.main([QUESTION]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert message in captured.err
    assert FAKE_KEY not in captured.err
    assert "provider body" not in captured.err
    assert "Traceback" not in captured.err
    client.chat.completions.create.assert_called_once()


@pytest.mark.parametrize("failure", ["timeout", "connection", "response"])
def test_transport_and_response_errors_are_clear(mocked_groq, capsys, failure):
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    if failure == "timeout":
        error = groq.APITimeoutError(request)
        expected = "timed out"
    elif failure == "connection":
        error = groq.APIConnectionError(request=request, message=FAKE_KEY)
        expected = "Could not connect"
    else:
        error = groq.APIResponseValidationError(
            httpx.Response(200, request=request),
            body={"secret": FAKE_KEY},
            message=FAKE_KEY,
        )
        expected = "invalid API response"
    client = mocked_groq.return_value.__enter__.return_value
    client.chat.completions.create.side_effect = error

    assert generate_sql.main([QUESTION]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert expected in captured.err
    assert FAKE_KEY not in captured.err


def test_main_prints_only_sql(mocked_groq, capsys):
    assert generate_sql.main([QUESTION]) == 0

    captured = capsys.readouterr()
    assert captured.out == f"{SQL}\n"
    assert captured.err == ""


def test_generation_never_opens_database_or_requires_downloads(monkeypatch, tmp_path):
    root = Path(__file__).resolve().parents[1]
    for relative in ("data/schema.md", "sql/monthly_merchandise_value.sql"):
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            (root / relative).read_text(encoding="utf-8"), encoding="utf-8"
        )
    monkeypatch.setattr(generate_sql, "PROJECT_ROOT", tmp_path)
    connect = Mock(side_effect=AssertionError("Generated SQL must never be executed."))
    monkeypatch.setattr(duckdb, "connect", connect)

    assert generate_sql.generate_sql(QUESTION) == SQL
    connect.assert_not_called()
    assert not (tmp_path / "data/raw").exists()
    assert not (tmp_path / "data/processed").exists()


def test_missing_schema_fails_without_api_call(
    monkeypatch, mocked_groq, tmp_path, capsys
):
    monkeypatch.setattr(generate_sql, "PROJECT_ROOT", tmp_path)

    assert generate_sql.main([QUESTION]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Could not read the committed schema" in captured.err
    mocked_groq.assert_not_called()


def test_cli_missing_key_exits_cleanly_without_network():
    environment = dict(os.environ)
    environment.pop("GROQ_API_KEY", None)
    result = subprocess.run(
        [sys.executable, "-m", "insightops.generate_sql", QUESTION],
        cwd=Path(__file__).resolve().parents[1] / "src",
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert result.stdout == ""
    assert "Set GROQ_API_KEY" in result.stderr
    assert "Traceback" not in result.stderr
