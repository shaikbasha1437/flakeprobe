"""Compare today's flaky tests with a known list so only new ones fail a build."""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Set

from .analyze import FLAKY, Analysis
from .errors import ReportError


def load_baseline(path: str) -> Set[str]:
    """Read test ids from a flakeprobe JSON report, a JSON list, or a text file.

    Text files hold one id per line (the default ``--quarantine`` format); blank
    lines and ``#`` comments are ignored.
    """
    file = Path(path)
    try:
        text = file.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReportError(f"{path}: cannot read baseline ({exc})") from exc
    stripped = text.lstrip()
    if stripped.startswith(("{", "[")):
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ReportError(f"{path}: baseline is not valid JSON ({exc})") from exc
        if isinstance(data, list):
            return {str(item) for item in data}
        tests = data.get("tests", []) if isinstance(data, dict) else []
        return {str(t["id"]) for t in tests if isinstance(t, dict) and t.get("verdict") == FLAKY}
    ids: Set[str] = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        ids.add(line)
    return ids


def new_flaky_tests(analysis: Analysis, known: Set[str]) -> List[str]:
    """Flaky test ids that are not in ``known``."""
    return sorted(
        t.test_id for t in analysis.tests if t.verdict == FLAKY and t.test_id not in known
    )
