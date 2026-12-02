from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, Optional

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLES = ROOT / "examples"


@pytest.fixture
def fixtures() -> Path:
    return FIXTURES


@pytest.fixture
def example_runs() -> Path:
    return EXAMPLES / "runs"


def junit_xml(
    cases: Dict[str, str],
    sha: Optional[str] = None,
    run_id: Optional[str] = None,
    timestamp: Optional[str] = None,
) -> str:
    """Build a small JUnit report. ``cases`` maps ``class::name`` to P, F, S or R (retry-pass)."""
    props = ""
    if sha:
        props += f'<property name="sha" value="{sha}"/>'
    if run_id:
        props += f'<property name="run_id" value="{run_id}"/>'
    stamp = f' timestamp="{timestamp}"' if timestamp else ""
    body = ""
    for key, code in cases.items():
        cls, _, name = key.rpartition("::")
        head = f'<testcase classname="{cls}" name="{name}" time="0.1"'
        if code == "P":
            body += head + "/>"
        elif code == "F":
            body += head + '><failure message="bad"/></testcase>'
        elif code == "S":
            body += head + "><skipped/></testcase>"
        elif code == "R":
            body += head + '><failure message="first try"/></testcase>' + head + "/>"
    return (
        f"<testsuites><testsuite name='s'{stamp}><properties>{props}</properties>"
        f"{body}</testsuite></testsuites>"
    )


@pytest.fixture
def write_runs(tmp_path: Path):
    """Write one report per run into tmp_path and return the folder."""

    def _write(runs, with_ts: bool = True) -> Path:
        for i, (sha, cases) in enumerate(runs, 1):
            ts = f"2026-11-{i:02d}T10:00:00" if with_ts else None
            (tmp_path / f"run-{i:02d}.xml").write_text(
                junit_xml(cases, sha=sha, run_id=str(i), timestamp=ts), encoding="utf-8"
            )
        return tmp_path

    return _write
