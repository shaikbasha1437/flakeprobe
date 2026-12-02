from __future__ import annotations

import json

from flakeprobe import report
from flakeprobe.analyze import analyze_reports
from flakeprobe.junit import read_reports


def make(example_runs):
    reports, _ = read_reports([str(example_runs)])
    return analyze_reports(reports)


def test_json_report_shape(example_runs):
    data = json.loads(report.to_json(make(example_runs), new_flaky=["a"]))
    assert data["tool"] == "flakeprobe"
    assert data["summary"]["runs"] == 10
    assert data["summary"]["flaky"] == 5
    assert data["summary"]["new_flaky"] == 1
    assert data["new_flaky"] == ["a"]
    first = data["tests"][0]
    assert {"id", "verdict", "score", "history", "reasons"} <= set(first)
    assert len(first["history"]) == 10


def test_table_lists_ranked_tests_and_truncates(example_runs):
    text = report.to_table(make(example_runs), top=3, width=70)
    assert "VERDICT" in text and "flaky" in text
    assert "more (see --json" in text
    assert all(len(line) <= 70 for line in text.splitlines()[2:6])
    assert "…" in text


def test_table_without_flaky_tests(write_runs):
    folder = write_runs([("aaaaaaa", {"m::a": "P"}), ("bbbbbbb", {"m::a": "P"})])
    reports, _ = read_reports([str(folder)])
    assert "No flaky tests found." in report.to_table(analyze_reports(reports))
    assert "No flaky tests found." in report.to_markdown(analyze_reports(reports))
    assert "No flaky tests found." in report.to_html(analyze_reports(reports))


def test_markdown_summary(example_runs):
    analysis = make(example_runs)
    md = report.to_markdown(analysis, top=2, new_flaky={analysis.tests[0].test_id})
    assert md.startswith("## Flaky test report")
    assert "| # | Verdict |" in md
    assert "(new)" in md
    assert "New flaky tests since the baseline: 1" in md
    assert "more not shown" in md
    assert "<details>" in md


def test_markdown_escapes_pipes():
    assert report._md("a|b`c") == "a\\|b'c"


def test_html_is_self_contained_and_escaped(tmp_path):
    (tmp_path / "r.xml").write_text(
        '<testsuite><testcase classname="m" name="a &lt;script&gt;alert(1)&lt;/script&gt;">'
        '<failure message="x"/></testcase>'
        '<testcase classname="m" name="a &lt;script&gt;alert(1)&lt;/script&gt;"/>'
        "</testsuite>"
    )
    reports, _ = read_reports([str(tmp_path)])
    html = report.to_html(analyze_reports(reports))
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "http://" not in html and "https://" not in html
    assert "<style>" in html


def test_html_for_examples(example_runs):
    analysis = make(example_runs)
    html = report.to_html(analysis, new_flaky={analysis.tests[0].test_id})
    assert html.count("<tr>") == 1 + 7  # header plus five flaky, one suspect, one failing
    assert "(new)" in html
    assert 'class="r"' in html and 'class="f"' in html


def test_quarantine_formats(example_runs):
    analysis = make(example_runs)
    ids = report.quarantine_ids(analysis)
    assert len(ids) == 5 and ids == sorted(ids)
    with_suspects = report.quarantine_ids(analysis, include_suspects=True)
    assert len(with_suspects) == 6
    assert report.format_quarantine(ids).splitlines() == ids
    assert json.loads(report.format_quarantine(ids, "json")) == ids
    lines = report.format_quarantine(ids, "pytest").splitlines()
    assert "--deselect=tests/test_login.py::test_redirect_after_login" in lines
    assert "--deselect=tests/test_checkout.py::TestCart::test_apply_coupon" in lines
    assert len(lines) == 3  # the Java and Playwright ids are not pytest tests


def test_pytest_node_conversion():
    assert report.pytest_node("tests.api.test_x::test_y") == "tests/api/test_x.py::test_y"
    assert (
        report.pytest_node("tests.test_x.TestA.Inner::test_y")
        == "tests/test_x.py::TestA::Inner::test_y"
    )
    assert report.pytest_node("test_top::test_y") == "test_top.py::test_y"
    assert report.pytest_node("bare_name") is None
    assert report.pytest_node("Cart shows::total") is None
    assert report.pytest_node("com.acme.OrderTest::x") is None
