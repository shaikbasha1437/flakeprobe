# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-02

### Added

- First release of `flakeprobe`, a flaky test detector for JUnit XML reports.
- Reader for the JUnit XML written by pytest, Playwright, Jest and Maven Surefire,
  including Surefire `flakyFailure` and `rerunFailure` elements and repeated
  `testcase` entries that some runners use for retries.
- Commit SHA, run id, branch and timestamp from `<property>` elements, a
  `<report>.meta.json` or folder-level `meta.json` sidecar, or the `--sha` and
  `--run-id` options.
- Verdicts per test: flaky (passed and failed on the same commit, or passed on
  retry), suspect (changes result across runs without direct evidence), failing
  and stable, with a 0 to 100 score, flip rate and pass-on-retry counts.
- `flakeprobe analyze` with a terminal table, JSON, Markdown (including
  `--github-summary`) and a self-contained HTML report.
- Quarantine list output as plain ids, pytest `--deselect` lines or JSON.
- `--baseline` and `--max-new-flaky` to fail a build only when new flaky tests appear.
- `flakeprobe fetch` to download JUnit artifacts from recent GitHub Actions runs,
  with a small default run limit, pauses between requests, a stop when the rate
  limit runs low and no repeat downloads.
- A composite GitHub Action in `action.yml`.
- A static GitHub Pages demo that analyzes pasted or dropped reports in the browser.
