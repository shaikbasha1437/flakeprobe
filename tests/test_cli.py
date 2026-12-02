from __future__ import annotations

import json
import subprocess
import sys

import pytest

from flakeprobe.cli import main


def run(*argv):
    return main([str(a) for a in argv])


def test_default_table_output(example_runs, capsys):
    assert run("analyze", example_runs) == 0
    out = capsys.readouterr().out
    assert "5 flaky, 1 suspect" in out
    assert "tests.test_login::test_redirect_after_login" in out


@pytest.mark.parametrize(
    "fmt, needle",
    [
        ("json", '"tool": "flakeprobe"'),
        ("markdown", "## Flaky test report"),
        ("html", "<!DOCTYPE html>"),
    ],
)
def test_stdout_formats(example_runs, capsys, fmt, needle):
    assert run("analyze", example_runs, "--format", fmt) == 0
    assert needle in capsys.readouterr().out


def test_none_format_prints_nothing(example_runs, capsys):
    assert run("analyze", example_runs, "--format", "none") == 0
    assert capsys.readouterr().out == ""


def test_output_files_and_quarantine(example_runs, tmp_path):
    out = tmp_path / "nested"
    assert (
        run(
            "analyze",
            example_runs,
            "--format",
            "none",
            "--json",
            out / "r.json",
            "--markdown",
            out / "r.md",
            "--html",
            out / "r.html",
            "--quarantine",
            out / "q.args",
            "--quarantine-format",
            "pytest",
            "--include-suspects",
        )
        == 0
    )
    assert json.loads((out / "r.json").read_text())["summary"]["flaky"] == 5
    assert (out / "r.md").read_text().startswith("## Flaky")
    assert "<table>" in (out / "r.html").read_text()
    assert (out / "q.args").read_text().count("--deselect=") == 4


def test_pytest_quarantine_warns_about_non_python_ids(example_runs, tmp_path, capsys):
    run(
        "analyze",
        example_runs,
        "--format",
        "none",
        "--quarantine",
        tmp_path / "q",
        "--quarantine-format",
        "pytest",
    )
    assert "left out of the pytest file" in capsys.readouterr().err


def test_exit_code_with_threshold_and_baseline(example_runs, tmp_path, capsys):
    report_path = tmp_path / "base.json"
    assert run("analyze", example_runs, "--format", "none", "--json", report_path) == 0
    # Everything is known, so nothing is new.
    assert run("analyze", example_runs, "--baseline", report_path, "--max-new-flaky", "0") == 0
    assert "new flaky tests: 0" in capsys.readouterr().out
    # No baseline means every flaky test is new.
    assert run("analyze", example_runs, "--format", "none", "--max-new-flaky", "4") == 1
    assert "5 new flaky test(s)" in capsys.readouterr().err
    assert run("analyze", example_runs, "--format", "none", "--max-new-flaky", "5") == 0


def test_baseline_text_file_allows_known_tests(example_runs, tmp_path):
    ids = tmp_path / "known.txt"
    assert run("analyze", example_runs, "--format", "none", "--quarantine", ids) == 0
    assert (
        run("analyze", example_runs, "--format", "none", "--baseline", ids, "--max-new-flaky", "0")
        == 0
    )


def test_json_includes_new_flaky_when_tracking(example_runs, capsys, tmp_path):
    ids = tmp_path / "known.txt"
    ids.write_text("# comment\n\ntests.test_login::test_redirect_after_login\n")
    run("analyze", example_runs, "--format", "json", "--baseline", ids)
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["new_flaky"] == 4
    assert "tests.test_login::test_redirect_after_login" not in data["new_flaky"]


def test_github_summary(example_runs, tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    summary.write_text("existing\n")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert run("analyze", example_runs, "--format", "none", "--github-summary") == 0
    text = summary.read_text()
    assert text.startswith("existing\n## Flaky test report")


def test_github_summary_without_env_warns(example_runs, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert run("analyze", example_runs, "--format", "none", "--github-summary") == 0
    assert "GITHUB_STEP_SUMMARY is not set" in capsys.readouterr().err


def test_sha_and_run_id_arguments(fixtures, capsys):
    assert (
        run(
            "analyze",
            fixtures / "jest.xml",
            "--sha",
            "ABC1234",
            "--run-id",
            "5",
            "--format",
            "json",
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["summary"]["commits"] == 1


def test_invalid_input_is_a_clean_error(fixtures, tmp_path, capsys):
    assert run("analyze", fixtures / "broken.xml") == 2
    assert capsys.readouterr().err.startswith("error:")
    assert run("analyze", tmp_path / "nothing-here") == 2
    assert run("analyze", fixtures / "jest.xml", fixtures / "broken.xml", "--strict") == 2


def test_invalid_file_is_skipped_with_warning(fixtures, capsys):
    assert run("analyze", fixtures / "jest.xml", fixtures / "broken.xml") == 0
    assert "warning: skipped" in capsys.readouterr().err


def test_bad_baseline_is_an_error(example_runs, tmp_path, capsys):
    assert run("analyze", example_runs, "--baseline", tmp_path / "missing.txt") == 2
    bad = tmp_path / "bad.json"
    bad.write_text("{oops")
    assert run("analyze", example_runs, "--baseline", bad) == 2


def test_fetch_requires_a_token(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    assert run("fetch", "owner/repo", "-o", tmp_path) == 2
    assert "GITHUB_TOKEN" in capsys.readouterr().err


def test_fetch_wiring(monkeypatch, capsys, tmp_path):
    from flakeprobe import cli

    calls = {}

    def fake_fetch(client, repo, out, **kw):
        calls.update(repo=repo, out=str(out), **kw)
        return []

    monkeypatch.setenv("GITHUB_TOKEN", "token-for-tests")
    monkeypatch.setattr(cli, "fetch_artifacts", fake_fetch)
    assert (
        run("fetch", "o/r", "--workflow", "ci.yml", "--limit", "3", "--artifact-name", "junit-*")
        == 0
    )
    assert (
        calls["workflow"] == "ci.yml" and calls["limit"] == 3 and calls["name_pattern"] == "junit-*"
    )
    assert "downloaded 0 report file(s)" in capsys.readouterr().out


def test_module_entry_point(example_runs):
    proc = subprocess.run(
        [sys.executable, "-m", "flakeprobe", "analyze", str(example_runs), "--format", "json"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(proc.stdout)["tool"] == "flakeprobe"


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        run("--version")
    assert exc.value.code == 0
    assert "flakeprobe 0.1.0" in capsys.readouterr().out
