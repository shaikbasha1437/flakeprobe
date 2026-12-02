"""Read JUnit XML reports as written by pytest, Playwright, Jest and Maven Surefire."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .errors import ReportError
from .model import FAILED, PASSED, SKIPPED, CaseResult, Report

_SHA_KEYS = {
    "sha",
    "commit",
    "commit_sha",
    "git_commit",
    "git_sha",
    "github_sha",
    "ci_commit_sha",
    "build_vcs_number",
}
_RUN_KEYS = {"run_id", "run", "github_run_id", "ci_pipeline_id", "build_number", "build_id"}
_BRANCH_KEYS = {"branch", "git_branch", "github_ref_name", "ci_commit_ref_name"}
_FAIL_TAGS = {"failure", "error"}
# Maven Surefire writes failed earlier attempts of a test that finally passed.
_FLAKY_TAGS = {"flakyFailure", "flakyError"}
# Surefire writes the failed reruns of a test that never passed.
_RERUN_TAGS = {"rerunFailure", "rerunError"}


def _local(tag: object) -> str:
    text = tag if isinstance(tag, str) else ""
    return text.rsplit("}", 1)[-1]


def parse_timestamp(value: object) -> Optional[float]:
    """Turn an ISO-8601 string or a number of seconds into epoch seconds, or None."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass
    text = re.sub(r"Z$", "+00:00", text)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def normalize_sha(value: object) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text.lower() if re.fullmatch(r"[0-9a-fA-F]{7,64}", text) else text


def _clean(value: object) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _property_key(name: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    return key[len("flakeprobe_") :] if key.startswith("flakeprobe_") else key


def _case_id(classname: str, name: str) -> str:
    classname, name = classname.strip(), name.strip()
    if not classname or classname == name:
        return name
    return f"{classname}::{name}"


def _text_of(element: ET.Element) -> str:
    message = element.get("message") or (element.text or "")
    return " ".join(message.split())[:240]


def _attempts_for(case: ET.Element) -> Tuple[List[str], str]:
    """Return the ordered attempts for one <testcase> element and a failure message."""
    earlier: List[str] = []
    final = PASSED
    message = ""
    reruns = 0
    for child in case:
        tag = _local(child.tag)
        if tag in _FLAKY_TAGS:
            earlier.append(FAILED)
            message = message or _text_of(child)
        elif tag in _RERUN_TAGS:
            reruns += 1
            message = message or _text_of(child)
        elif tag in _FAIL_TAGS:
            final = FAILED
            message = _text_of(child)
        elif tag == "skipped" and final == PASSED:
            final = SKIPPED
    if reruns and final == PASSED:
        final = FAILED
    return earlier + [FAILED] * reruns + [final], message


def _collect_properties(root: ET.Element) -> Dict[str, str]:
    props: Dict[str, str] = {}
    for element in root.iter():
        if _local(element.tag) != "property":
            continue
        name, value = element.get("name"), element.get("value")
        if name and value is not None and value.strip():
            props.setdefault(_property_key(name), value.strip())
    return props


def _first(props: Dict[str, str], keys: Iterable[str]) -> Optional[str]:
    for key in keys:
        if key in props:
            return props[key]
    return None


def parse_junit_text(text: str, path: str = "<memory>") -> Report:
    """Parse JUnit XML text into a Report. Raises ReportError for anything else."""
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.IGNORECASE):
        raise ReportError(f"{path}: DOCTYPE and ENTITY declarations are not accepted")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ReportError(f"{path}: not valid XML ({exc})") from exc
    if _local(root.tag) not in {"testsuites", "testsuite"}:
        raise ReportError(f"{path}: root element <{_local(root.tag)}> is not a JUnit report")

    merged: Dict[str, CaseResult] = {}
    stamps: List[float] = []
    for element in root.iter():
        tag = _local(element.tag)
        if tag == "testsuite":
            stamp = parse_timestamp(element.get("timestamp"))
            if stamp is not None:
                stamps.append(stamp)
        if tag != "testcase":
            continue
        name = element.get("name") or ""
        if not name.strip():
            continue
        test_id = _case_id(element.get("classname") or "", name)
        attempts, message = _attempts_for(element)
        try:
            duration = float(element.get("time") or 0)
        except ValueError:
            duration = 0.0
        existing = merged.get(test_id)
        if existing is None:
            merged[test_id] = CaseResult(test_id, attempts, duration, message)
        else:
            # The same test twice in one file is how some runners record retries.
            existing.attempts.extend(attempts)
            existing.duration += duration
            existing.message = message or existing.message

    props = _collect_properties(root)
    return Report(
        path=path,
        cases=list(merged.values()),
        run_id=_clean(_first(props, _RUN_KEYS)),
        sha=normalize_sha(_first(props, _SHA_KEYS)),
        timestamp=min(stamps) if stamps else None,
        branch=_clean(_first(props, _BRANCH_KEYS)),
    )


def _read_json(path: Path) -> Dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReportError(f"{path}: cannot read metadata ({exc})") from exc
    if not isinstance(data, dict):
        raise ReportError(f"{path}: metadata must be a JSON object")
    return data


def load_sidecar(path: Path) -> Dict[str, object]:
    """Metadata for a report: ``<file>.meta.json`` wins over ``meta.json`` in the same folder."""
    merged: Dict[str, object] = {}
    for candidate in (path.parent / "meta.json", path.with_name(path.name + ".meta.json")):
        if candidate.is_file():
            merged.update(_read_json(candidate))
    return merged


def read_report(
    path: Path,
    sha: Optional[str] = None,
    run_id: Optional[str] = None,
) -> Report:
    """Read one JUnit file. Order of precedence: arguments, sidecar JSON, XML properties."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ReportError(f"{path}: cannot read file ({exc})") from exc
    report = parse_junit_text(text, str(path))
    side = load_sidecar(path)
    if side.get("sha") or side.get("commit"):
        report.sha = normalize_sha(side.get("sha") or side.get("commit"))
    if side.get("run_id") is not None:
        report.run_id = _clean(side.get("run_id"))
        attempt = side.get("run_attempt")
        if attempt not in (None, "", 1, "1"):
            report.run_id = f"{report.run_id}.{attempt}"
    stamp = parse_timestamp(side.get("timestamp"))
    if stamp is not None:
        report.timestamp = stamp
    if side.get("branch"):
        report.branch = _clean(side.get("branch"))
    if sha:
        report.sha = normalize_sha(sha)
    if run_id:
        report.run_id = _clean(run_id)
    return report


def expand_paths(inputs: Iterable[str]) -> List[Path]:
    """Expand files, folders (searched recursively for ``*.xml``) and glob patterns."""
    found: List[Path] = []
    seen = set()
    for item in inputs:
        base = Path(item)
        if base.is_dir():
            matches = sorted(base.rglob("*.xml"))
        elif base.is_file():
            matches = [base]
        else:
            import glob

            matches = sorted(Path(p) for p in glob.glob(item, recursive=True) if Path(p).is_file())
            if not matches:
                raise ReportError(f"{item}: no files match")
        for match in matches:
            resolved = match.resolve()
            if resolved not in seen:
                seen.add(resolved)
                found.append(match)
    if not found:
        raise ReportError("no JUnit XML files found")
    return found


def read_reports(
    inputs: Iterable[str],
    sha: Optional[str] = None,
    run_id: Optional[str] = None,
    skip_invalid: bool = True,
) -> Tuple[List[Report], List[str]]:
    """Read every report under ``inputs``. Unreadable files become warnings, not errors,
    unless nothing at all could be read."""
    paths = expand_paths(inputs)
    reports: List[Report] = []
    warnings: List[str] = []
    for path in paths:
        try:
            reports.append(read_report(path, sha=sha, run_id=run_id))
        except ReportError as exc:
            if not skip_invalid:
                raise
            warnings.append(str(exc))
    if not reports:
        raise ReportError("no readable JUnit XML reports found; " + "; ".join(warnings[:3]))
    return reports, warnings
