"""Plain data classes shared across the package."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

PASSED = "passed"
FAILED = "failed"
SKIPPED = "skipped"


@dataclass
class CaseResult:
    """One test as recorded in a single report, with every attempt that was made."""

    test_id: str
    attempts: List[str]
    duration: float = 0.0
    message: str = ""

    @property
    def outcome(self) -> str:
        """The final outcome: what the last attempt did."""
        return self.attempts[-1]

    @property
    def passed_on_retry(self) -> bool:
        """True when the test failed at least once and then passed in the same run."""
        return self.attempts[-1] == PASSED and FAILED in self.attempts[:-1]


@dataclass
class Report:
    """The tests found in one JUnit XML file, plus where and when they ran."""

    path: str
    cases: List[CaseResult] = field(default_factory=list)
    run_id: Optional[str] = None
    sha: Optional[str] = None
    timestamp: Optional[float] = None
    branch: Optional[str] = None


@dataclass
class Run:
    """One CI run. Several report files with the same run id (shards) merge into one run."""

    key: str
    run_id: Optional[str]
    sha: Optional[str]
    timestamp: Optional[float]
    branch: Optional[str]
    cases: List[CaseResult] = field(default_factory=list)
    sources: List[str] = field(default_factory=list)
