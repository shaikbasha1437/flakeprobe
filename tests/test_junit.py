from __future__ import annotations

import json

import pytest

from flakeprobe.errors import ReportError
from flakeprobe.junit import (
    expand_paths,
    load_sidecar,
    normalize_sha,
    parse_junit_text,
    parse_timestamp,
    read_report,
    read_reports,
)


def test_pytest_report_outcomes_and_properties(fixtures):
    report = read_report(fixtures / "pytest_basic.xml")
    outcomes = {c.test_id: c.outcome for c in report.cases}
    assert outcomes == {
        "tests.test_a::test_ok": "passed",
        "tests.test_a::test_fail": "failed",
        "tests.test_b::test_error": "failed",
        "tests.test_b::test_skip": "skipped",
    }
    assert report.sha == "abcdef1234567"
    assert report.run_id == "77"
    assert report.timestamp is not None
    assert report.cases[1].message == "assert 1 == 2"


def test_surefire_flaky_and_rerun_elements(fixtures):
    report = read_report(fixtures / "surefire_retries.xml")
    cases = {c.test_id: c for c in report.cases}
    retry = cases["com.acme.OrderTest::passesAfterRetry"]
    assert retry.attempts == ["failed", "failed", "passed"]
    assert retry.passed_on_retry
    always = cases["com.acme.OrderTest::alwaysFails"]
    assert always.attempts == ["failed", "failed"]
    assert not always.passed_on_retry
    assert cases["com.acme.OrderTest::rerunOnly"].outcome == "failed"


def test_playwright_duplicate_testcases_are_retries(fixtures):
    report = read_report(fixtures / "playwright_retry.xml")
    cases = {c.test_id: c for c in report.cases}
    card = cases["checkout.spec.ts::checkout pays with a card"]
    assert card.attempts == ["failed", "passed"]
    assert card.passed_on_retry
    assert cases["checkout.spec.ts::checkout shows total"].attempts == ["passed"]


def test_jest_ids_do_not_repeat_the_title(fixtures):
    report = read_report(fixtures / "jest.xml")
    assert [c.test_id for c in report.cases] == ["Cart shows the total", "Cart empties"]


@pytest.mark.parametrize("name", ["doctype.xml", "not_junit.xml", "broken.xml"])
def test_invalid_files_raise(fixtures, name):
    with pytest.raises(ReportError):
        read_report(fixtures / name)


def test_missing_file_raises(tmp_path):
    with pytest.raises(ReportError):
        read_report(tmp_path / "missing.xml")


def test_namespaced_xml_is_accepted():
    xml = (
        '<testsuites xmlns="urn:x"><testsuite name="s"><testcase classname="c" name="n"/>'
        "</testsuite></testsuites>"
    )
    assert parse_junit_text(xml).cases[0].test_id == "c::n"


def test_testcases_without_a_name_are_ignored():
    xml = (
        '<testsuite><testcase classname="c" name=" "/>'
        '<testcase classname="c" name="ok"/></testsuite>'
    )
    assert [c.test_id for c in parse_junit_text(xml).cases] == ["c::ok"]


def test_bad_time_attribute_is_zero():
    xml = '<testsuite><testcase classname="c" name="n" time="fast"/></testsuite>'
    assert parse_junit_text(xml).cases[0].duration == 0.0


def test_parse_timestamp_variants():
    assert parse_timestamp("2026-01-01T00:00:00Z") == parse_timestamp("2026-01-01T00:00:00+00:00")
    assert parse_timestamp("2026-01-01T00:00:00") == parse_timestamp("2026-01-01T00:00:00Z")
    assert parse_timestamp(12) == 12.0
    assert parse_timestamp("1700000000") == 1700000000.0
    assert parse_timestamp("yesterday") is None
    assert parse_timestamp(None) is None
    assert parse_timestamp("") is None


def test_normalize_sha():
    assert normalize_sha("  ABCDEF1 ") == "abcdef1"
    assert normalize_sha("release-1") == "release-1"
    assert normalize_sha("") is None
    assert normalize_sha(None) is None


def test_sidecar_precedence(tmp_path):
    report = tmp_path / "report.xml"
    report.write_text(
        '<testsuite><properties><property name="sha" value="1111111"/></properties>'
        '<testcase classname="c" name="n"/></testsuite>',
        encoding="utf-8",
    )
    (tmp_path / "meta.json").write_text(
        json.dumps(
            {"sha": "2222222", "run_id": 5, "branch": "main", "timestamp": "2026-02-01T00:00:00Z"}
        )
    )
    (tmp_path / "report.xml.meta.json").write_text(json.dumps({"sha": "3333333", "run_attempt": 2}))
    assert load_sidecar(report)["sha"] == "3333333"
    parsed = read_report(report)
    assert parsed.sha == "3333333"
    assert parsed.run_id == "5.2"
    assert parsed.branch == "main"
    assert parsed.timestamp == parse_timestamp("2026-02-01T00:00:00Z")
    # Arguments beat everything else.
    forced = read_report(report, sha="ABCDEF9", run_id="99")
    assert (forced.sha, forced.run_id) == ("abcdef9", "99")


def test_bad_sidecar_raises(tmp_path):
    report = tmp_path / "r.xml"
    report.write_text("<testsuite/>", encoding="utf-8")
    (tmp_path / "meta.json").write_text("[1, 2]")
    with pytest.raises(ReportError):
        read_report(report)
    (tmp_path / "meta.json").write_text("{nope")
    with pytest.raises(ReportError):
        read_report(report)


def test_expand_paths_folder_glob_and_file(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "one.xml").write_text("<testsuite/>")
    (tmp_path / "two.xml").write_text("<testsuite/>")
    (tmp_path / "notes.txt").write_text("x")
    assert len(expand_paths([str(tmp_path)])) == 2
    assert len(expand_paths([str(tmp_path / "*.xml")])) == 1
    assert len(expand_paths([str(tmp_path / "two.xml"), str(tmp_path / "**/*.xml")])) == 2
    with pytest.raises(ReportError):
        expand_paths([str(tmp_path / "*.nothing")])


def test_expand_paths_empty_folder(tmp_path):
    with pytest.raises(ReportError):
        expand_paths([str(tmp_path)])


def test_read_reports_skips_or_raises(fixtures):
    reports, warnings = read_reports([str(fixtures / "jest.xml"), str(fixtures / "broken.xml")])
    assert len(reports) == 1 and len(warnings) == 1
    with pytest.raises(ReportError):
        read_reports([str(fixtures / "jest.xml"), str(fixtures / "broken.xml")], skip_invalid=False)
    with pytest.raises(ReportError):
        read_reports([str(fixtures / "broken.xml")])
