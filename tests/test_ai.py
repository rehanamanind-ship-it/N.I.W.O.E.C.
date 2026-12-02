import json
from pathlib import Path

import pytest

from niwoec.ai import (
    AIError,
    AIReport,
    _parse_review,
    _response_content,
    analyze,
    render,
)


def _project(tmp_path: Path) -> tuple[Path, Path, Path]:
    source = tmp_path / "src"
    source.mkdir()
    (source / "app.py").write_text(
        "def add(left, right):\n    return left + right\n", encoding="utf-8"
    )
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_app.py").write_text(
        "def test_add():\n    assert True\n", encoding="utf-8"
    )
    spec = tmp_path / "requirements.frs"
    spec.write_text("add: add two values\n", encoding="utf-8")
    return spec, source, tests


def test_ai_review_uses_loopback_openai_compatible_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec, source, tests = _project(tmp_path)
    review = {
        "summary": "Consider testing negative values.",
        "findings": [
            {
                "severity": "low",
                "file": "source/app.py",
                "line": 1,
                "issue": "No type validation",
                "recommendation": "Define behavior for non-integers.",
            }
        ],
        "test_suggestions": ["Check addition with a negative operand."],
        "generated_tests": (
            "def test_add_negative():\n    assert add(-1, 2) == 1\n"
        ),
    }
    response_body = json.dumps(
        {"choices": [{"message": {"content": json.dumps(review)}}]}
    ).encode()

    class Response:
        def __enter__(self) -> "Response":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self, size: int) -> bytes:
            return response_body

    class Opener:
        def open(self, request: object, timeout: int) -> Response:
            assert (
                request.full_url
                == "http://127.0.0.1:11434/v1/chat/completions"
            )
            body = json.loads(request.data)
            assert body["model"] == "test-model"
            assert "def add" in body["messages"][1]["content"]
            return Response()

    def build_opener(*handlers: object) -> Opener:
        assert len(handlers) == 2
        assert handlers[0].proxies == {}
        return Opener()

    monkeypatch.setattr("urllib.request.build_opener", build_opener)
    report = analyze(
        spec, source, tests, "http://127.0.0.1:11434/v1", "test-model"
    )
    assert report.summary == "Consider testing negative values."
    assert report.findings[0].severity == "low"
    assert report.test_suggestions == (
        "Check addition with a negative operand.",
    )
    assert "def test_add_negative" in report.generated_tests


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://api.example.test/v1",
        "http://localhost.example.test/v1",
        "http://user:password@localhost/v1",
    ],
)
def test_ai_rejects_non_loopback_or_credentialed_endpoint(
    tmp_path: Path, endpoint: str
) -> None:
    spec, source, tests = _project(tmp_path)
    with pytest.raises(AIError, match="endpoint"):
        analyze(spec, source, tests, endpoint, "test-model")


def test_ai_rejects_malformed_advisory_fields() -> None:
    content = json.dumps(
        {
            "summary": "Review",
            "findings": [{"severity": [], "file": "app.py", "line": 1}],
            "test_suggestions": [],
            "generated_tests": "",
        }
    )
    with pytest.raises(AIError, match="invalid fields"):
        _parse_review(content, "test-model", ())


def test_ai_report_renders_text_markdown_and_json() -> None:
    report = AIReport(
        "local-model",
        "Review summary.",
        (),
        ("Test an empty value.",),
        "def test_empty():\n    assert True\n",
        ("source/app.py",),
        "tests/test_generated.py",
    )
    text = render(report, "text")
    markdown = render(report, "markdown")
    data = json.loads(render(report, "json"))
    assert "advisory only" in text
    assert "Generated tests saved to: tests/test_generated.py" in text
    assert "```python" in markdown
    assert data["advisory_only"] is True
    assert data["generated_tests_path"] == "tests/test_generated.py"


@pytest.mark.parametrize(
    "endpoint",
    [
        "file:///tmp/endpoint",
        "http://localhost:invalid/v1",
        "http://localhost/v1?token=hidden",
        "http://localhost/v1#fragment",
        "http://localhost/\n",
    ],
)
def test_ai_rejects_malformed_endpoint(tmp_path: Path, endpoint: str) -> None:
    spec, source, tests = _project(tmp_path)
    with pytest.raises(AIError, match="endpoint"):
        analyze(spec, source, tests, endpoint, "test-model")


def test_ai_rejects_missing_or_oversized_inputs(tmp_path: Path) -> None:
    spec, source, tests = _project(tmp_path)
    with pytest.raises(AIError, match="source path not found"):
        analyze(
            spec, tmp_path / "missing", tests, "http://localhost/v1", "model"
        )
    (source / "large.py").write_text("x = 1\n" * 100_000, encoding="utf-8")
    with pytest.raises(AIError, match="exceeds 500000 bytes"):
        analyze(spec, source, tests, "http://localhost/v1", "model")


def test_ai_rejects_missing_model_and_invalid_timeout(tmp_path: Path) -> None:
    spec, source, tests = _project(tmp_path)
    endpoint = "http://localhost/v1"
    with pytest.raises(AIError, match="model is required"):
        analyze(spec, source, tests, endpoint, " ")
    with pytest.raises(AIError, match="timeout"):
        analyze(spec, source, tests, endpoint, "model", timeout_seconds=0)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"not-json", "invalid chat-completions response"),
        (b"\xff", "invalid chat-completions response"),
        (b'{"choices":[]}', "invalid chat-completions response"),
        (
            json.dumps({"choices": [{"message": {"content": 1}}]}).encode(),
            "non-text message content",
        ),
    ],
)
def test_ai_rejects_malformed_endpoint_responses(
    payload: bytes, message: str
) -> None:
    with pytest.raises(AIError, match=message):
        _response_content(payload)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not-json", "not valid JSON"),
        ("[]", "must be a JSON object"),
        (
            json.dumps(
                {
                    "summary": "ok",
                    "findings": [],
                    "test_suggestions": [],
                    "generated_tests": "@",
                }
            ),
            "not valid Python syntax",
        ),
        (
            json.dumps(
                {
                    "summary": "ok",
                    "findings": [],
                    "test_suggestions": [],
                    "generated_tests": "x = " + "x" * 100_001,
                }
            ),
            "exceeded 100000 bytes",
        ),
    ],
)
def test_ai_rejects_invalid_review_content(content: str, message: str) -> None:
    with pytest.raises(AIError, match=message):
        _parse_review(content, "model", ())
