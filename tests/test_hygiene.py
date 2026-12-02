"""Refuse to publish forbidden wording, secrets, or personal contact details."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

SKIP_DIRS = {
    ".git",
    "dev-venv",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".eggs",
    "htmlcov",
}

SKIP_SUFFIXES = {
    ".pyc",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".woff",
    ".woff2",
    ".ttf",
    ".parquet",
}


# Patterns that must never appear in the published tree.
def _p(*parts: str) -> str:
    return "".join(parts)


FORBIDDEN = [
    (_p(r"\bF", r"-1\b"), "forbidden status wording"),
    (_p(r"\bF1 vis", r"a\b"), "forbidden status wording"),
    (_p(r"\bO", r"-1\b"), "forbidden status wording"),
    (_p(r"\bO", r"1\b"), "forbidden status wording"),
    (_p(r"(?i)\bim", r"migr", r"ation\b"), "forbidden status wording"),
    (_p(r"(?i)\bvis", r"a status\b"), "forbidden status wording"),
    (r"(?i)project\s+\d+\s+of\s+\d+", "series numbering"),
    (r"(?i)project\s+0*\d+\s*/\s*0*\d+", "series numbering"),
    (r"NPM_TOKEN\s*=\s*\S+", "NPM_TOKEN value"),
    (r"PYPI_API_TOKEN\s*=\s*\S+", "PYPI_API_TOKEN value"),
    (r"HF_TOKEN\s*=\s*\S+", "HF_TOKEN value"),
    (r"\bghp_[A-Za-z0-9]{20,}\b", "GitHub token"),
    (r"\bgho_[A-Za-z0-9]{20,}\b", "GitHub token"),
    (r"\bsk-[A-Za-z0-9]{20,}\b", "API key"),
    (r"(?i)shaikbasha1437@.+\.(com|org|net|edu)", "personal email"),
    (r"(?i)basha\.shaik@", "personal email"),
    (r"(?i)@users\.noreply\.github\.com", "noreply commit email in tree"),
]


def _iter_files() -> list[Path]:
    files: list[Path] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        files.append(path)
    return files


def test_hygiene_forbidden_wording():
    failures: list[str] = []
    for path in _iter_files():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        rel = path.relative_to(ROOT).as_posix()
        for pattern, label in FORBIDDEN:
            for match in re.finditer(pattern, text):
                line = text[: match.start()].count("\n") + 1
                failures.append(f"{rel}:{line}: {label}: {match.group(0)!r}")
    if failures:
        pytest.fail(f"hygiene fail {len(failures)}\n" + "\n".join(failures))
