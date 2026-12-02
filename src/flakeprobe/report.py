"""Render an Analysis as a terminal table, JSON, Markdown or a self-contained HTML page."""

from __future__ import annotations

import html
import json
import re
import shutil
from typing import Dict, Iterable, List, Optional, Set

from . import __version__
from .analyze import FAILING, FLAKY, SUSPECT, Analysis, TestStats, short_sha
from .model import PASSED


def summary(analysis: Analysis, new_flaky: Optional[Iterable[str]] = None) -> Dict[str, object]:
    shas = {r.sha for r in analysis.runs if r.sha}
    counts = {v: len(analysis.by_verdict(v)) for v in (FLAKY, SUSPECT, FAILING, "stable")}
    data: Dict[str, object] = {
        "runs": len(analysis.runs),
        "commits": len(shas),
        "tests": len(analysis.tests),
        "flaky": counts[FLAKY],
        "suspect": counts[SUSPECT],
        "failing": counts[FAILING],
        "stable": counts["stable"],
        "pass_on_retry": sum(1 for t in analysis.tests if t.retry_passes),
    }
    if new_flaky is not None:
        data["new_flaky"] = len(list(new_flaky))
    return data


def to_dict(analysis: Analysis, new_flaky: Optional[List[str]] = None) -> Dict[str, object]:
    tests = []
    for t in analysis.tests:
        tests.append(
            {
                "id": t.test_id,
                "verdict": t.verdict,
                "score": t.score,
                "runs": t.runs,
                "passes": t.passes,
                "failures": t.failures,
                "skipped": t.skipped,
                "retry_passes": t.retry_passes,
                "flips": t.flips,
                "flip_rate": t.flip_rate,
                "fail_rate": t.fail_rate,
                "sha_conflicts": t.sha_conflicts,
                "flaky_shas": t.flaky_shas,
                "last_outcome": t.last_outcome,
                "last_failure": t.last_failure,
                "reasons": t.reasons,
                "history": [
                    {"run": h.run, "sha": h.sha, "outcome": h.outcome, "retried": h.retried}
                    for h in t.history
                ],
            }
        )
    data: Dict[str, object] = {
        "tool": "flakeprobe",
        "version": __version__,
        "summary": summary(analysis, new_flaky),
        "tests": tests,
    }
    if new_flaky is not None:
        data["new_flaky"] = sorted(new_flaky)
    if analysis.warnings:
        data["warnings"] = analysis.warnings
    return data


def to_json(analysis: Analysis, new_flaky: Optional[List[str]] = None) -> str:
    return json.dumps(to_dict(analysis, new_flaky), indent=2) + "\n"


def _interesting(analysis: Analysis, include_failing: bool = False) -> List[TestStats]:
    wanted = {FLAKY, SUSPECT} | ({FAILING} if include_failing else set())
    return [t for t in analysis.tests if t.verdict in wanted]


def _summary_line(analysis: Analysis) -> str:
    s = summary(analysis)
    return (
        f"{s['tests']} tests across {s['runs']} runs and {s['commits']} commits: "
        f"{s['flaky']} flaky, {s['suspect']} suspect, {s['failing']} failing, "
        f"{s['stable']} stable"
    )


def to_table(analysis: Analysis, top: int = 20, width: Optional[int] = None) -> str:
    width = width or shutil.get_terminal_size((100, 24)).columns
    rows = _interesting(analysis)
    lines = [_summary_line(analysis)]
    if not rows:
        lines.append("No flaky tests found.")
        return "\n".join(lines) + "\n"
    shown = rows[:top]
    head = ["#", "VERDICT", "SCORE", "RUNS", "FAIL", "RETRY", "FLIPS", "TEST"]
    body = [
        [
            str(i),
            t.verdict,
            str(t.score),
            str(t.runs),
            str(t.failures),
            str(t.retry_passes),
            str(t.flips),
            t.test_id,
        ]
        for i, t in enumerate(shown, 1)
    ]
    widths = [max(len(r[c]) for r in [head] + body) for c in range(len(head) - 1)]
    fixed = sum(widths) + 2 * (len(widths))
    room = max(20, width - fixed)

    def fmt(row: List[str]) -> str:
        cells = [row[c].ljust(widths[c]) for c in range(len(widths))]
        name = row[-1]
        if len(name) > room:
            name = name[: room - 1] + "…"
        return "  ".join(cells + [name]).rstrip()

    lines.append("")
    lines.append(fmt(head))
    lines.extend(fmt(r) for r in body)
    if len(rows) > top:
        lines.append(f"... and {len(rows) - top} more (see --json or --html for the full list)")
    return "\n".join(lines) + "\n"


def _md(text: str) -> str:
    return text.replace("|", "\\|").replace("`", "'").replace("\n", " ")


def to_markdown(
    analysis: Analysis,
    top: int = 20,
    new_flaky: Optional[Set[str]] = None,
) -> str:
    out = ["## Flaky test report", "", _summary_line(analysis) + ".", ""]
    if new_flaky is not None:
        out.append(f"**New flaky tests since the baseline: {len(new_flaky)}**")
        out.append("")
    rows = _interesting(analysis)
    if not rows:
        out.append("No flaky tests found.")
        return "\n".join(out) + "\n"
    out.append("| # | Verdict | Score | Runs | Failed | Passed on retry | Flips | Test |")
    out.append("| ---: | --- | ---: | ---: | ---: | ---: | ---: | --- |")
    for i, t in enumerate(rows[:top], 1):
        mark = " (new)" if new_flaky and t.test_id in new_flaky else ""
        out.append(
            f"| {i} | {t.verdict}{mark} | {t.score} | {t.runs} | {t.failures} | "
            f"{t.retry_passes} | {t.flips} | `{_md(t.test_id)}` |"
        )
    if len(rows) > top:
        out.append("")
        out.append(f"{len(rows) - top} more not shown.")
    out.append("")
    out.append("<details><summary>Why each test was flagged</summary>")
    out.append("")
    for t in rows[:top]:
        out.append(f"- `{_md(t.test_id)}`: {'; '.join(t.reasons)}")
    out.append("")
    out.append("</details>")
    return "\n".join(out) + "\n"


_CSS = """
body{font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;
background:#f6f7f9;color:#1c2330}
main{max-width:1100px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:1.6rem;margin:0 0 4px}
.sub{color:#5b6677;margin:0 0 20px}
.cards{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:22px}
.card{background:#fff;border:1px solid #dfe3ea;border-radius:8px;padding:10px 16px;min-width:110px}
.card b{display:block;font-size:1.5rem}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #dfe3ea}
th,td{padding:8px 10px;border-bottom:1px solid #eef0f4;text-align:left;vertical-align:top}
th{background:#eef1f6;font-size:.8rem;text-transform:uppercase;letter-spacing:.04em}
td.n{text-align:right;font-variant-numeric:tabular-nums}
code{font:13px ui-monospace,Menlo,Consolas,monospace;word-break:break-all}
.v{display:inline-block;padding:1px 8px;border-radius:99px;font-size:.78rem;font-weight:600}
.v-flaky{background:#fde2e0;color:#9b1c13}.v-suspect{background:#fff0cc;color:#7a5600}
.v-failing{background:#e6e9ef;color:#3d4757}.v-stable{background:#dcf3e1;color:#1d6b32}
.strip{display:flex;flex-wrap:wrap;gap:2px;margin-top:4px}
.strip i{width:9px;height:14px;border-radius:2px;background:#4caf6a}
.strip i.f{background:#e0533f}.strip i.r{background:#e8a317}
.why{color:#5b6677;font-size:.85rem}
.legend{color:#5b6677;font-size:.85rem;margin:10px 0 0}
"""


def to_html(analysis: Analysis, new_flaky: Optional[Set[str]] = None) -> str:
    s = summary(analysis)
    esc = html.escape
    cards = "".join(
        f'<div class="card"><b>{esc(str(s[k]))}</b>{esc(label)}</div>'
        for k, label in [
            ("runs", "runs"),
            ("commits", "commits"),
            ("tests", "tests"),
            ("flaky", "flaky"),
            ("suspect", "suspect"),
            ("pass_on_retry", "passed on retry"),
        ]
    )
    rows = _interesting(analysis, include_failing=True)
    body = []
    for i, t in enumerate(rows, 1):
        strip = "".join(
            '<i class="{}" title="{}"></i>'.format(
                "r" if h.retried else ("" if h.outcome == PASSED else "f"),
                esc(
                    f"run {h.run}, commit {short_sha(h.sha)}: {h.outcome}"
                    + (" after a retry" if h.retried else "")
                ),
            )
            for h in t.history
        )
        new = " <em>(new)</em>" if new_flaky and t.test_id in new_flaky else ""
        body.append(
            "<tr><td class='n'>{i}</td><td><span class='v v-{v}'>{v}</span>{new}</td>"
            "<td class='n'>{score}</td><td class='n'>{runs}</td><td class='n'>{fail}</td>"
            "<td class='n'>{retry}</td><td class='n'>{flips}</td>"
            "<td><code>{test}</code><div class='strip'>{strip}</div>"
            "<div class='why'>{why}</div></td></tr>".format(
                i=i,
                v=esc(t.verdict),
                new=new,
                score=t.score,
                runs=t.runs,
                fail=t.failures,
                retry=t.retry_passes,
                flips=t.flips,
                test=esc(t.test_id),
                strip=strip,
                why=esc("; ".join(t.reasons)),
            )
        )
    table = (
        "<table><thead><tr><th>#</th><th>Verdict</th><th>Score</th><th>Runs</th><th>Failed</th>"
        "<th>Passed on retry</th><th>Flips</th><th>Test</th></tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table>"
        if body
        else "<p>No flaky tests found.</p>"
    )
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Flaky test report</title><style>"
        + _CSS
        + "</style></head><body><main><h1>Flaky test report</h1>"
        f'<p class="sub">{esc(_summary_line(analysis))}. '
        f"Generated by flakeprobe {esc(__version__)}.</p>"
        f'<div class="cards">{cards}</div>{table}'
        '<p class="legend">Each small bar is one run, oldest first: green passed, red failed, '
        "amber passed after a retry.</p></main></body></html>\n"
    )


def quarantine_ids(analysis: Analysis, include_suspects: bool = False) -> List[str]:
    wanted = {FLAKY} | ({SUSPECT} if include_suspects else set())
    return sorted(t.test_id for t in analysis.tests if t.verdict in wanted)


def pytest_node(test_id: str) -> Optional[str]:
    """Best-effort conversion of ``pkg.module.Class::name`` into a pytest node id.

    Returns None when the id does not look like a Python test (for example a Jest title).
    """
    classname, _, name = test_id.rpartition("::")
    if not classname or not re.fullmatch(r"[A-Za-z_]\w*(\.\w+)*", classname):
        return None
    parts = classname.split(".")
    split = next((i for i, p in enumerate(parts) if p[:1].isupper()), len(parts))
    module_parts = parts[:split]
    last = module_parts[-1] if module_parts else ""
    if not (last.startswith("test_") or last.endswith("_test") or last == "tests"):
        return None
    return "::".join(["/".join(module_parts) + ".py"] + parts[split:] + [name])


def format_quarantine(ids: List[str], fmt: str = "txt") -> str:
    if fmt == "json":
        return json.dumps(ids, indent=2) + "\n"
    if fmt == "pytest":
        nodes = [pytest_node(i) for i in ids]
        return "".join(f"--deselect={n}\n" for n in nodes if n)
    return "".join(f"{i}\n" for i in ids)
