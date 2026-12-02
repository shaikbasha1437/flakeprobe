"""flakeprobe: find flaky tests in JUnit XML reports from many CI runs."""

from __future__ import annotations

__version__ = "0.1.0"

from .analyze import Analysis, TestStats, analyze_reports, analyze_runs, group_runs  # noqa: E402
from .baseline import load_baseline, new_flaky_tests  # noqa: E402
from .errors import FlakeprobeError  # noqa: E402,F401
from .junit import parse_junit_text, read_reports  # noqa: E402

__all__ = [
    "Analysis",
    "TestStats",
    "analyze_reports",
    "analyze_runs",
    "group_runs",
    "load_baseline",
    "new_flaky_tests",
    "parse_junit_text",
    "read_reports",
    "__version__",
]
