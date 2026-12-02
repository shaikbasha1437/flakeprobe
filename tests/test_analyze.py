from __future__ import annotations

from flakeprobe.analyze import (
    FAILING,
    FLAKY,
    STABLE,
    SUSPECT,
    analyze_reports,
    group_runs,
    order_runs,
    run_label,
    short_sha,
)
from flakeprobe.junit import read_reports

T = "t.mod::test_x"


def analyze(write_runs, runs, **kw):
    folder = write_runs(runs, with_ts=kw.pop("with_ts", True))
    reports, _ = read_reports([str(folder)])
    return analyze_reports(reports, **kw)


def stats(analysis, test_id=T):
    return next(t for t in analysis.tests if t.test_id == test_id)


def test_same_sha_pass_and_fail_is_flaky(write_runs):
    a = analyze(write_runs, [("aaa1111", {T: "P"}), ("aaa1111", {T: "F"}), ("bbb2222", {T: "P"})])
    t = stats(a)
    assert t.verdict == FLAKY
    assert t.sha_conflicts == 1 and t.flaky_shas == ["aaa1111"]
    assert t.score > 0
    assert "same commit" in t.reasons[0]


def test_pass_on_retry_is_flaky_even_with_one_run(write_runs):
    a = analyze(write_runs, [("aaa1111", {T: "R"})])
    t = stats(a)
    assert (t.verdict, t.retry_passes, t.runs, t.failures) == (FLAKY, 1, 1, 0)
    assert t.history[0].retried


def test_regression_is_failing_not_flaky(write_runs):
    runs = [(f"{i}{i}{i}{i}{i}{i}{i}", {T: "P" if i < 3 else "F"}) for i in range(1, 6)]
    t = stats(analyze(write_runs, runs))
    assert t.verdict == FAILING and t.flips == 1
    assert "latest run" in t.reasons[0]


def test_always_failing(write_runs):
    t = stats(analyze(write_runs, [("aaaaaaa", {T: "F"}), ("bbbbbbb", {T: "F"})]))
    assert t.verdict == FAILING
    assert "every run" in t.reasons[0]


def test_flip_only_is_suspect_and_threshold_is_configurable(write_runs):
    runs = [(f"{c}{c}{c}{c}{c}{c}{c}", {T: o}) for c, o in zip("abcd", "PFPF")]
    assert stats(analyze(write_runs, runs)).verdict == SUSPECT
    t = stats(analyze(write_runs, runs, min_flips=5))
    assert t.verdict == FAILING  # ends on a failure and never flaked in the same commit


def test_stable_and_skipped(write_runs):
    a = analyze(
        write_runs,
        [("aaaaaaa", {T: "P", "x::skipme": "S"}), ("bbbbbbb", {T: "P", "x::skipme": "S"})],
    )
    assert stats(a).verdict == STABLE and stats(a).score == 0
    skipped = stats(a, "x::skipme")
    assert skipped.runs == 0 and skipped.skipped == 2 and skipped.last_outcome == "skipped"


def test_runs_without_sha_cannot_conflict(write_runs):
    t = stats(analyze(write_runs, [(None, {T: "P"}), (None, {T: "F"}), (None, {T: "P"})]))
    assert t.sha_conflicts == 0
    assert t.verdict == SUSPECT  # two flips


def test_ranking_orders_by_verdict_then_score(write_runs):
    runs = [
        ("aaaaaaa", {"m::a": "P", "m::b": "P", "m::c": "F"}),
        ("aaaaaaa", {"m::a": "F", "m::b": "R", "m::c": "F"}),
        ("bbbbbbb", {"m::a": "P", "m::b": "P", "m::c": "F"}),
    ]
    ids = [t.test_id for t in analyze(write_runs, runs).tests]
    assert ids == ["m::a", "m::b", "m::c"]


def test_shards_with_same_run_id_merge(tmp_path):
    for name, test in [("s1.xml", "a"), ("s2.xml", "b")]:
        (tmp_path / name).write_text(
            f'<testsuite><properties><property name="run_id" value="9"/>'
            f'<property name="sha" value="abc1234"/></properties>'
            f'<testcase classname="m" name="{test}"/></testsuite>'
        )
    reports, _ = read_reports([str(tmp_path)])
    runs = group_runs(reports)
    assert len(runs) == 1 and {c.test_id for c in runs[0].cases} == {"m::a", "m::b"}


def test_same_test_in_two_shards_of_one_run_counts_as_retry(tmp_path):
    for name, body in [("s1.xml", '<failure message="x"/>'), ("s2.xml", "")]:
        (tmp_path / name).write_text(
            '<testsuite><properties><property name="run_id" value="9"/></properties>'
            f'<testcase classname="m" name="a">{body}</testcase></testsuite>'
        )
    reports, _ = read_reports([str(tmp_path)])
    analysis = analyze_reports(reports)
    assert analysis.tests[0].verdict == FLAKY


def test_run_ordering_fallbacks(tmp_path):
    def run(name, ts=None, rid=None):
        stamp = f' timestamp="{ts}"' if ts else ""
        props = f'<properties><property name="run_id" value="{rid}"/></properties>' if rid else ""
        (tmp_path / name).write_text(
            f'<testsuite{stamp}>{props}<testcase classname="m" name="a"/></testsuite>'
        )

    run("b.xml", ts="2026-01-02T00:00:00")
    run("a.xml", ts="2026-01-01T00:00:00")
    reports, _ = read_reports([str(tmp_path)])
    labels = [run_label(r) for r in order_runs(group_runs(reports))]
    assert labels == ["a.xml", "b.xml"]

    (tmp_path / "a.xml").unlink()
    (tmp_path / "b.xml").unlink()
    run("x.xml", rid="10")
    run("y.xml", rid="9")
    reports, _ = read_reports([str(tmp_path)])
    assert [r.run_id for r in order_runs(group_runs(reports))] == ["9", "10"]


def test_short_sha():
    assert short_sha("abcdef123456") == "abcdef1"
    assert short_sha(None) == "-"


def test_example_runs_have_the_expected_story(example_runs):
    reports, _ = read_reports([str(example_runs)])
    analysis = analyze_reports(reports)
    verdicts = {t.test_id: t.verdict for t in analysis.tests}
    assert verdicts["tests.test_login::test_redirect_after_login"] == FLAKY
    assert verdicts["tests.test_checkout.TestCart::test_apply_coupon"] == FLAKY
    assert verdicts["tests.test_reports::test_export_waits_for_job"] == FLAKY
    assert verdicts["com.example.shop.OrderServiceTest::shouldCreateOrderWithTwoItems"] == FLAKY
    assert verdicts["tests.api.test_search::test_results_sorted_by_relevance"] == SUSPECT
    assert verdicts["tests.test_payments::test_refund_rounding"] == FAILING
    assert len(analysis.runs) == 10
