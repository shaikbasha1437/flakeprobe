"""Command line interface: ``flakeprobe analyze`` and ``flakeprobe fetch``."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from . import __version__, report
from .analyze import analyze_reports
from .baseline import load_baseline, new_flaky_tests
from .errors import FlakeprobeError
from .github import Client, fetch_artifacts
from .junit import read_reports


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flakeprobe",
        description="Find flaky tests in JUnit XML reports collected from many CI runs.",
    )
    parser.add_argument("--version", action="version", version=f"flakeprobe {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    a = sub.add_parser(
        "analyze",
        help="rank flaky tests from JUnit XML files",
        description="Read JUnit XML reports from files, folders or globs and rank flaky tests.",
    )
    a.add_argument("paths", nargs="+", help="report files, folders (searched for *.xml) or globs")
    a.add_argument("--sha", help="commit SHA to attach to every report that has none of its own")
    a.add_argument(
        "--run-id", help="run id for the given report(s); files sharing it merge into one run"
    )
    a.add_argument(
        "--format",
        choices=["table", "json", "markdown", "html", "none"],
        default="table",
        help="what to print on standard output (default: table)",
    )
    a.add_argument("--json", metavar="FILE", help="also write the JSON report to FILE")
    a.add_argument("--markdown", metavar="FILE", help="also write a Markdown summary to FILE")
    a.add_argument("--html", metavar="FILE", help="also write a self-contained HTML report to FILE")
    a.add_argument(
        "--github-summary",
        action="store_true",
        help="append the Markdown summary to the file named by $GITHUB_STEP_SUMMARY",
    )
    a.add_argument("--quarantine", metavar="FILE", help="write the flaky test ids to FILE")
    a.add_argument(
        "--quarantine-format",
        choices=["txt", "pytest", "json"],
        default="txt",
        help="txt: one id per line; pytest: --deselect lines for 'pytest @FILE'; json: a list",
    )
    a.add_argument(
        "--include-suspects",
        action="store_true",
        help="also quarantine tests that only flip between runs without direct evidence",
    )
    a.add_argument("--baseline", metavar="FILE", help="known flaky tests (JSON report or id list)")
    a.add_argument(
        "--max-new-flaky",
        type=int,
        metavar="N",
        help="exit with status 1 when more than N flaky tests are not in the baseline",
    )
    a.add_argument(
        "--min-flips",
        type=int,
        default=2,
        help="result changes needed to call a test a suspect (default: 2)",
    )
    a.add_argument(
        "--top", type=int, default=20, help="rows in the table and Markdown (default: 20)"
    )
    a.add_argument(
        "--strict",
        action="store_true",
        help="stop at the first file that is not valid JUnit XML instead of skipping it",
    )

    f = sub.add_parser(
        "fetch",
        help="download JUnit artifacts from recent GitHub Actions runs",
        description=(
            "Download XML artifacts from recent completed runs of a repository. "
            "Reads a token from GITHUB_TOKEN or GH_TOKEN. Makes a few requests per run, "
            "pauses between them and skips runs that were already downloaded."
        ),
    )
    f.add_argument("repo", help="owner/name")
    f.add_argument(
        "-o", "--out", default="flakeprobe-runs", help="folder to write (default: flakeprobe-runs)"
    )
    f.add_argument("--workflow", help="workflow file name or id, e.g. ci.yml")
    f.add_argument("--branch", help="only runs on this branch")
    f.add_argument(
        "--limit", type=int, default=20, help="newest runs to look at (default: 20, max: 100)"
    )
    f.add_argument("--artifact-name", default="*", help="glob for artifact names, e.g. 'junit-*'")
    return parser


def _write(path: str, text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _run_analyze(args: argparse.Namespace) -> int:
    reports, warnings = read_reports(
        args.paths, sha=args.sha, run_id=args.run_id, skip_invalid=not args.strict
    )
    for warning in warnings:
        print(f"warning: skipped {warning}", file=sys.stderr)
    analysis = analyze_reports(reports, min_flips=max(1, args.min_flips))
    analysis.warnings = warnings

    known = load_baseline(args.baseline) if args.baseline else set()
    new_ids = new_flaky_tests(analysis, known)
    tracking = args.baseline is not None or args.max_new_flaky is not None
    new_set = set(new_ids) if tracking else None
    new_list = new_ids if tracking else None

    if args.format == "table":
        sys.stdout.write(report.to_table(analysis, top=args.top))
        if tracking:
            print(f"new flaky tests: {len(new_ids)}")
    elif args.format == "json":
        sys.stdout.write(report.to_json(analysis, new_list))
    elif args.format == "markdown":
        sys.stdout.write(report.to_markdown(analysis, top=args.top, new_flaky=new_set))
    elif args.format == "html":
        sys.stdout.write(report.to_html(analysis, new_flaky=new_set))

    if args.json:
        _write(args.json, report.to_json(analysis, new_list))
    if args.markdown or args.github_summary:
        markdown = report.to_markdown(analysis, top=args.top, new_flaky=new_set)
        if args.markdown:
            _write(args.markdown, markdown)
        summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
        if args.github_summary and summary_path:
            with open(summary_path, "a", encoding="utf-8") as handle:
                handle.write(markdown + "\n")
        elif args.github_summary:
            print("warning: GITHUB_STEP_SUMMARY is not set; summary not written", file=sys.stderr)
    if args.html:
        _write(args.html, report.to_html(analysis, new_flaky=new_set))
    if args.quarantine:
        ids = report.quarantine_ids(analysis, include_suspects=args.include_suspects)
        _write(args.quarantine, report.format_quarantine(ids, args.quarantine_format))
        if args.quarantine_format == "pytest":
            skipped = sum(1 for i in ids if report.pytest_node(i) is None)
            if skipped:
                print(
                    f"warning: {skipped} id(s) do not look like pytest tests and were left out "
                    "of the pytest file",
                    file=sys.stderr,
                )

    if args.max_new_flaky is not None and len(new_ids) > args.max_new_flaky:
        print(
            f"error: {len(new_ids)} new flaky test(s), more than the allowed {args.max_new_flaky}",
            file=sys.stderr,
        )
        return 1
    return 0


def _run_fetch(args: argparse.Namespace) -> int:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if not token:
        raise FlakeprobeError("set GITHUB_TOKEN (or GH_TOKEN) to download Actions artifacts")
    client = Client(token)
    files = fetch_artifacts(
        client,
        args.repo,
        Path(args.out),
        workflow=args.workflow,
        branch=args.branch,
        limit=args.limit,
        name_pattern=args.artifact_name,
        log=lambda msg: print(msg, file=sys.stderr),
    )
    print(
        f"downloaded {len(files)} report file(s) into {args.out} using {client.requests} requests"
    )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.command == "analyze":
            return _run_analyze(args)
        return _run_fetch(args)
    except FlakeprobeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def run() -> None:  # pragma: no cover
    raise SystemExit(main())


__all__: List[str] = ["main"]
