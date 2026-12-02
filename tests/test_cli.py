import json
import subprocess
import sys
from pathlib import Path

from niwoec.ai import AIFinding, AIReport
from niwoec.cli import main


def test_help_command() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "niwoec.cli", "help"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "check" in result.stdout


def test_version_command() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "niwoec.cli", "--version"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert result.stdout.strip() == "3.1.0"


def test_cli_commands(tmp_path: Path, capsys: object) -> None:
    source = tmp_path / "app.py"
    source.write_text("def save():\n    return 1\n", encoding="utf-8")
    spec = tmp_path / "spec.txt"
    spec.write_text("save: save data\n", encoding="utf-8")
    tests = tmp_path / "test_app.py"
    tests.write_text("# save\n", encoding="utf-8")
    assert main(["scan", str(source), "--format", "json"]) == 0
    assert main(["review", str(source)]) == 0
    assert main(["map", str(spec), str(source)]) == 0
    assert main(["verify", str(spec), str(tests)]) == 0
    assert main(["check", str(spec), str(source), "--tests", str(tests)]) == 0
    assert main(["stubs", str(source)]) == 0
    assert main(["help"]) == 0
    assert main(["scan", str(tmp_path / "missing.py")]) == 2
    assert capsys.readouterr().out


def test_cli_online_and_coverage_errors(
    tmp_path: Path, capsys: object
) -> None:
    source = tmp_path / "client.py"
    source.write_text('value = "https://example.test"\n', encoding="utf-8")
    assert main(["online", str(source)]) == 0
    assert (
        main(
            [
                "check",
                str(tmp_path / "spec.frs"),
                str(source),
                "--min-coverage",
                "101",
            ]
        )
        == 2
    )
    assert "between 0 and 100" in capsys.readouterr().err


def test_dynamic_cli_requires_two_confirmations(
    tmp_path: Path, monkeypatch: object
) -> None:
    source = tmp_path / "app.py"
    source.write_text("def save():\n    return 1\n", encoding="utf-8")
    spec = tmp_path / "spec.frs"
    spec.write_text("save: save data\n", encoding="utf-8")
    tests = tmp_path / "test_app.py"
    tests.write_text("def test_save():\n    assert True\n", encoding="utf-8")
    answers = iter(("yes", "yes"))
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert (
        main(
            [
                "check",
                str(spec),
                str(source),
                "--tests",
                str(tests),
                "--dynamic",
                "--dynamic-project",
                str(tmp_path),
            ]
        )
        == 0
    )


def test_dynamic_cli_stops_after_first_confirmation(
    tmp_path: Path, monkeypatch: object
) -> None:
    source = tmp_path / "app.py"
    source.write_text("def save():\n    return 1\n", encoding="utf-8")
    spec = tmp_path / "spec.frs"
    spec.write_text("save: save data\n", encoding="utf-8")
    monkeypatch.setattr("builtins.input", lambda _: "no")
    assert main(["check", str(spec), str(source), "--dynamic"]) == 2


def test_ai_cli_reports_advice_and_saves_generated_tests_without_running_them(
    tmp_path: Path, monkeypatch: object, capsys: object
) -> None:
    source = tmp_path / "app.py"
    source.write_text("def save():\n    return 1\n", encoding="utf-8")
    spec = tmp_path / "spec.frs"
    spec.write_text("save: save data\n", encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_save.py").write_text("# save\n", encoding="utf-8")
    output = tmp_path / "test_ai_generated.py"
    monkeypatch.setattr(
        "niwoec.cli.ai_analyze",
        lambda *args: AIReport(
            "local-model",
            "Review complete.",
            (
                AIFinding(
                    "high",
                    "source/app.py",
                    1,
                    "Possible issue",
                    "Review behavior.",
                ),
            ),
            ("Test an empty message.",),
            "def test_generated():\n    assert True\n",
            ("source/app.py", "tests/test_save.py"),
        ),
    )
    result = main(
        [
            "check",
            str(spec),
            str(source),
            "--tests",
            str(tests),
            "--ai",
            "--ai-model",
            "local-model",
            "--ai-tests-output",
            str(output),
        ]
    )
    assert result == 0
    assert "AI-assisted review (advisory only" in capsys.readouterr().out
    assert (
        output.read_text(encoding="utf-8")
        == "def test_generated():\n    assert True\n"
    )


def test_ai_cli_combines_json_without_changing_deterministic_verdict(
    tmp_path: Path, monkeypatch: object, capsys: object
) -> None:
    source = tmp_path / "app.py"
    source.write_text("def save():\n    return 1\n", encoding="utf-8")
    spec = tmp_path / "spec.frs"
    spec.write_text("save: save data\n", encoding="utf-8")
    tests = tmp_path / "test_save.py"
    tests.write_text("# save\n", encoding="utf-8")
    monkeypatch.setattr(
        "niwoec.cli.ai_analyze",
        lambda *args: AIReport(
            "local-model", "Review complete.", (), (), "", ("source/app.py",)
        ),
    )
    result = main(
        [
            "check",
            str(spec),
            str(source),
            "--tests",
            str(tests),
            "--ai",
            "--ai-model",
            "local-model",
            "--format",
            "json",
        ]
    )
    assert result == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ai_review"]["advisory_only"] is True
    assert data["check"]["verdicts"][0]["status"] == "satisfied"


def test_ai_cli_rejects_sarif_output(tmp_path: Path, capsys: object) -> None:
    spec = tmp_path / "spec.frs"
    spec.write_text("item: an item\n", encoding="utf-8")
    source = tmp_path / "app.py"
    source.write_text("item = 1\n", encoding="utf-8")
    result = main(
        ["check", str(spec), str(source), "--ai", "--format", "sarif"]
    )
    assert result == 2
    assert "supports text, json, and markdown" in capsys.readouterr().err
