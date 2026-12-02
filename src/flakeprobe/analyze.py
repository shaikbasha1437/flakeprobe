"""Group reports into runs and score every test for flakiness."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set

from .model import FAILED, PASSED, SKIPPED, CaseResult, Report, Run

FLAKY = "flaky"
SUSPECT = "suspect"
FAILING = "failing"
STABLE = "stable"

VERDICT_ORDER = {FLAKY: 0, SUSPECT: 1, FAILING: 2, STABLE: 3}

# Score weights. They add up to 1 and are documented in the README.
W_SHA, W_RETRY, W_FLIP = 0.4, 0.3, 0.3
RETRY_SATURATION = 4


@dataclass
class HistoryPoint:
    run: str
    sha: Optional[str]
    outcome: str
    retried: bool


@dataclass
class TestStats:
    test_id: str
    verdict: str = STABLE
    score: int = 0
    runs: int = 0
    passes: int = 0
    failures: int = 0
    skipped: int = 0
    retry_passes: int = 0
    flips: int = 0
    flip_rate: float = 0.0
    fail_rate: float = 0.0
    sha_conflicts: int = 0
    flaky_shas: List[str] = field(default_factory=list)
    last_outcome: str = PASSED
    last_failure: str = ""
    history: List[HistoryPoint] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)


@dataclass
class Analysis:
    runs: List[Run]
    tests: List[TestStats]
    min_flips: int
    warnings: List[str] = field(default_factory=list)

    def by_verdict(self, verdict: str) -> List[TestStats]:
        return [t for t in self.tests if t.verdict == verdict]


def group_runs(reports: Iterable[Report]) -> List[Run]:
    """Merge reports that share a run id; every other report is its own run."""
    runs: Dict[str, Run] = {}
    for report in reports:
        key = f"run:{report.run_id}" if report.run_id else f"file:{report.path}"
        run = runs.get(key)
        if run is None:
            run = Run(
                key=key,
                run_id=report.run_id,
                sha=report.sha,
                timestamp=report.timestamp,
                branch=report.branch,
            )
            runs[key] = run
        else:
            run.sha = run.sha or report.sha
            run.branch = run.branch or report.branch
            if report.timestamp is not None:
                run.timestamp = (
                    report.timestamp
                    if run.timestamp is None
                    else min(run.timestamp, report.timestamp)
                )
        run.sources.append(report.path)
        by_id = {c.test_id: c for c in run.cases}
        for case in report.cases:
            known = by_id.get(case.test_id)
            if known is None:
                copy = CaseResult(case.test_id, list(case.attempts), case.duration, case.message)
                run.cases.append(copy)
                by_id[case.test_id] = copy
            else:
                known.attempts.extend(case.attempts)
                known.message = case.message or known.message
    return list(runs.values())


def _numeric(value: Optional[str]) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def order_runs(runs: List[Run]) -> List[Run]:
    """Oldest first: by timestamp if every run has one, else by numeric run id, else as given."""
    if runs and all(r.timestamp is not None for r in runs):
        return sorted(runs, key=lambda r: r.timestamp or 0.0)
    if runs and all(_numeric(r.run_id) is not None for r in runs):
        return sorted(runs, key=lambda r: _numeric(r.run_id) or 0.0)
    return list(runs)


def run_label(run: Run) -> str:
    if run.run_id:
        return run.run_id
    return run.sources[0].replace("\\", "/").rsplit("/", 1)[-1] if run.sources else run.key


def short_sha(sha: Optional[str]) -> str:
    if not sha:
        return "-"
    return sha[:7]


def _score(stats: TestStats, multi_sha_total: int) -> int:
    sha_part = stats.sha_conflicts / multi_sha_total if multi_sha_total else 0.0
    retry_part = min(1.0, RETRY_SATURATION * stats.retry_passes / stats.runs) if stats.runs else 0
    flip_part = stats.flip_rate if stats.runs >= 3 else 0.0
    return int(round(100 * (W_SHA * sha_part + W_RETRY * retry_part + W_FLIP * flip_part)))


def analyze_runs(runs: List[Run], min_flips: int = 2) -> Analysis:
    """Score every test that appears in at least one run."""
    ordered = order_runs(runs)
    ids: List[str] = []
    seen: Set[str] = set()
    for run in ordered:
        for case in run.cases:
            if case.test_id not in seen:
                seen.add(case.test_id)
                ids.append(case.test_id)

    per_test: Dict[str, List[tuple]] = {test_id: [] for test_id in ids}
    for run in ordered:
        for case in run.cases:
            per_test[case.test_id].append((run, case))

    tests: List[TestStats] = []
    for test_id in ids:
        stats = TestStats(test_id=test_id)
        outcomes_by_sha: Dict[str, List[str]] = {}
        sequence: List[str] = []
        for run, case in per_test[test_id]:
            if case.outcome == SKIPPED:
                stats.skipped += 1
                continue
            stats.runs += 1
            sequence.append(case.outcome)
            if case.outcome == PASSED:
                stats.passes += 1
            else:
                stats.failures += 1
                stats.last_failure = case.message or stats.last_failure
            if case.passed_on_retry:
                stats.retry_passes += 1
            if run.sha:
                outcomes_by_sha.setdefault(run.sha, []).append(case.outcome)
            stats.history.append(
                HistoryPoint(run_label(run), run.sha, case.outcome, case.passed_on_retry)
            )
        if not sequence:
            stats.last_outcome = SKIPPED
            tests.append(stats)
            continue

        stats.last_outcome = sequence[-1]
        stats.flips = sum(1 for a, b in zip(sequence, sequence[1:]) if a != b)
        stats.flip_rate = round(stats.flips / (len(sequence) - 1), 4) if len(sequence) > 1 else 0.0
        stats.fail_rate = round(stats.failures / stats.runs, 4)
        multi = {sha: o for sha, o in outcomes_by_sha.items() if len(o) > 1}
        conflicts = sorted(sha for sha, o in multi.items() if PASSED in o and FAILED in o)
        stats.sha_conflicts = len(conflicts)
        stats.flaky_shas = conflicts

        if conflicts:
            names = ", ".join(short_sha(s) for s in conflicts[:3])
            more = ", ..." if len(conflicts) > 3 else ""
            stats.reasons.append(f"passed and failed on the same commit ({names}{more})")
        if stats.retry_passes:
            stats.reasons.append(f"passed on retry in {stats.retry_passes} run(s)")
        if conflicts or stats.retry_passes:
            stats.verdict = FLAKY
        elif stats.flips >= min_flips and stats.passes and stats.failures:
            stats.verdict = SUSPECT
            stats.reasons.append(f"changed result {stats.flips} times across {stats.runs} runs")
        elif stats.failures and stats.last_outcome == FAILED:
            stats.verdict = FAILING
            stats.reasons.append(
                "failed in every run"
                if stats.failures == stats.runs
                else "failing in the latest run"
            )
        stats.score = _score(stats, len(multi))
        if stats.verdict == STABLE:
            stats.score = 0
        tests.append(stats)

    tests.sort(
        key=lambda t: (VERDICT_ORDER[t.verdict], -t.score, -t.failures, t.test_id),
    )
    return Analysis(runs=ordered, tests=tests, min_flips=min_flips)


def analyze_reports(reports: Iterable[Report], min_flips: int = 2) -> Analysis:
    return analyze_runs(group_runs(reports), min_flips=min_flips)
