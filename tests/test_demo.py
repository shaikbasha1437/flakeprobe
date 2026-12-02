"""The browser demo must agree with the Python tool, and its samples must stay current."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from flakeprobe.analyze import analyze_reports
from flakeprobe.junit import read_reports
from flakeprobe.report import quarantine_ids, to_dict, to_markdown

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"

NODE = shutil.which("node")

SCRIPT = """
const fs = require('fs'), path = require('path');
const FP = require(process.argv[1]);
const dir = process.argv[2];
const reports = fs.readdirSync(dir).filter(f => f.endsWith('.xml')).sort()
  .map(f => FP.parseJUnit(fs.readFileSync(path.join(dir, f), 'utf8'), f));
const result = FP.analyze(reports, { minFlips: Number(process.argv[3] || 2) });
console.log(JSON.stringify({ result, markdown: FP.toMarkdown(result),
  quarantine: FP.quarantineText(result, false) }));
"""


def run_js(folder: Path, min_flips: int = 2):
    proc = subprocess.run(
        [NODE, "-e", SCRIPT, str(DOCS / "flakeprobe.js"), str(folder), str(min_flips)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def test_samples_js_matches_example_runs():
    spec = importlib.util.spec_from_file_location(
        "build_samples", ROOT / "scripts" / "build_samples.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["build_samples"] = module
    spec.loader.exec_module(module)
    assert (DOCS / "samples.js").read_text(encoding="utf-8") == module.render(), (
        "docs/samples.js is stale; run python scripts/build_samples.py"
    )


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("min_flips", [2, 3])
def test_browser_analysis_matches_python(example_runs, min_flips):
    js = run_js(example_runs, min_flips)
    reports, _ = read_reports([str(example_runs)])
    py = to_dict(analyze_reports(reports, min_flips=min_flips))
    assert js["result"]["summary"] == py["summary"]
    assert len(js["result"]["tests"]) == len(py["tests"])
    keys = ["id", "verdict", "score", "runs", "passes", "failures", "skipped", "retry_passes",
            "flips", "flip_rate", "fail_rate", "sha_conflicts", "flaky_shas", "last_outcome",
            "last_failure", "reasons", "history"]  # fmt: skip
    for a, b in zip(js["result"]["tests"], py["tests"]):
        for key in keys:
            assert a[key] == b[key], (a["id"], key)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_browser_markdown_and_quarantine_match_python(example_runs):
    js = run_js(example_runs)
    reports, _ = read_reports([str(example_runs)])
    analysis = analyze_reports(reports)
    assert js["markdown"] == to_markdown(analysis)
    assert js["quarantine"].splitlines() == quarantine_ids(analysis)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_browser_parser_handles_odd_xml(tmp_path):
    (tmp_path / "a.xml").write_text(
        '<?xml version="1.0"?><!-- c --><testsuites>'
        '<testsuite name="s" timestamp="2026-01-01T00:00:00Z">'
        '<properties><property name="flakeprobe.sha" value="ABCDEF1"/></properties>'
        '<testcase classname="c" name="x &amp; y &#8250; &lt;z&gt;">'
        '<failure message="m"><![CDATA[<b>]]></failure>'
        "</testcase></testsuite></testsuites>",
        encoding="utf-8",
    )
    (tmp_path / "b.xml").write_text(
        "<testsuite><testcase classname='c' name='x &amp; y &#8250; &lt;z&gt;'/></testsuite>",
        encoding="utf-8",
    )
    js = run_js(tmp_path)
    reports, _ = read_reports([str(tmp_path)])
    py = to_dict(analyze_reports(reports))
    assert [t["id"] for t in js["result"]["tests"]] == [t["id"] for t in py["tests"]]
    assert js["result"]["tests"][0]["history"][0]["sha"] == "abcdef1"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_browser_parser_rejects_bad_input():
    script = (
        "const FP=require(process.argv[1]);"
        "for (const t of ['<a><b></a>','<html/>','<!DOCTYPE x><testsuite/>','nope']) {"
        " try { FP.parseJUnit(t,'f.xml'); console.log('accepted'); }"
        " catch (e) { console.log('rejected'); } }"
    )
    out = subprocess.run([NODE, "-e", script, str(DOCS / "flakeprobe.js")], capture_output=True,
                         text=True, check=True).stdout.split()  # fmt: skip
    assert out == ["rejected"] * 4


def test_demo_page_has_required_files():
    for name in ["index.html", "demo.js", "flakeprobe.js", "samples.js", "styles.css"]:
        assert (DOCS / name).is_file()
    html = (DOCS / "index.html").read_text(encoding="utf-8")
    assert "samples.js" in html and "flakeprobe.js" in html
