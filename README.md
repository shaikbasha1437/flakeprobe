# Flakeprobe

[![PyPI](https://img.shields.io/pypi/v/flakeprobe)](https://pypi.org/project/flakeprobe/)

Find flaky tests in the JUnit XML reports your CI already produces.

Flakeprobe reads reports from many CI runs, groups them by commit, and ranks the tests that pass and fail without a code change. It understands the XML written by pytest, Playwright, Jest and Maven Surefire, runs with no dependencies beyond Python's standard library, and can write a terminal table, JSON, a Markdown summary for `$GITHUB_STEP_SUMMARY`, a self-contained HTML report and a quarantine list.

[Try the in-browser demo](https://shaikbasha1437.github.io/flakeprobe/) · [Sample reports](examples/runs)

## Install

Python 3.9 or newer is required.

```sh
pip install flakeprobe
```

To install from the repository instead:

```sh
pip install git+https://github.com/shaikbasha1437/flakeprobe.git
```

From a checkout:

```sh
pip install -e ".[test]"
```

## Quick start

The repository ships ten sample reports from ten CI runs on four commits:

```sh
flakeprobe analyze examples/runs
```

```
20 tests across 10 runs and 4 commits: 5 flaky, 1 suspect, 1 failing, 13 stable

#  VERDICT  SCORE  RUNS  FAIL  RETRY  FLIPS  TEST
1  flaky    33     10    2     0      4      tests.test_checkout.TestCart::test_apply_coupon
2  flaky    33     10    2     0      4      tests.test_login::test_redirect_after_login
3  flaky    12     10    0     1      0      chromium › checkout.spec.ts::pays with a saved card
4  flaky    12     10    0     1      0      com.example.shop.OrderServiceTest::shouldCreateOrderWi…
5  flaky    12     10    0     1      0      tests.test_reports::test_export_waits_for_job
6  suspect  10     10    6     0      3      tests.api.test_search::test_results_sorted_by_relevance
```

Write every output at once and fail the build when more than two flaky tests are new:

```sh
flakeprobe analyze reports/ \
  --json flaky.json --markdown flaky.md --html flaky.html \
  --quarantine quarantine.txt \
  --baseline known-flaky.txt --max-new-flaky 2
```

## How a test is judged

Each CI run is one report file (or several files that share a run id, such as test shards). For every test, the final result of each run is compared with the others.

| Verdict | Meaning |
| --- | --- |
| `flaky` | The test passed and failed on the same commit across runs, or failed and then passed on a retry inside one run. |
| `suspect` | The test changed result at least `--min-flips` times (default 2) between consecutive runs, but never on one commit and never on a retry. |
| `failing` | The test failed in its latest run without any of the evidence above. This is usually a real regression. |
| `stable` | None of the above. Skipped results are ignored. |

Only `flaky` tests count toward `--max-new-flaky` and the default quarantine list; add `--include-suspects` to quarantine suspects too.

The score runs from 0 to 100 and ranks tests inside a verdict: 40% is the share of repeated commits with mixed results, 30% is the retry-pass rate (full weight when one run in four needed a retry), and 30% is the flip rate between consecutive runs (used once a test has at least three runs).

Runs are ordered by timestamp when every run has one, otherwise by numeric run id, otherwise in the order the files were found.

### What counts as a retry

- Maven Surefire: `flakyFailure` and `flakyError` children mean earlier attempts failed and the last attempt passed; `rerunFailure` and `rerunError` mean reruns failed too.
- Playwright and others: the same test written more than once in a file is treated as ordered attempts. A failure followed by a pass is a pass on retry.

## Commit and run metadata

Flakeprobe looks for the commit SHA, run id, branch and start time in this order, and the first source that has a value wins:

1. `--sha` and `--run-id` on the command line (they apply to every file you pass, so use them for a single run).
2. A sidecar `<report>.xml.meta.json` next to the file, or a `meta.json` in the same folder: `{"sha": "...", "run_id": "...", "run_attempt": 2, "branch": "...", "timestamp": "..."}`.
3. `<property>` elements in the XML named `sha`, `commit`, `run_id`, `branch` and similar (a `flakeprobe.` prefix is accepted). Many runners can add these; pytest's `record_testsuite_property` fixture writes them into the report.

Without a SHA, the commit-based evidence is skipped and the pass-on-retry and flip checks still apply.

## Command line

| Command | What it does |
| --- | --- |
| `flakeprobe analyze PATH...` | Read files, folders (searched for `*.xml`) or globs and print a ranking. |
| `--format table\|json\|markdown\|html\|none` | What to print on standard output. |
| `--json FILE`, `--markdown FILE`, `--html FILE` | Also write that report to a file. |
| `--github-summary` | Append the Markdown summary to `$GITHUB_STEP_SUMMARY`. |
| `--quarantine FILE` | Write flaky test ids. `--quarantine-format` is `txt` (one id per line), `json`, or `pytest` (see below). |
| `--baseline FILE` | Known flaky tests: a flakeprobe JSON report or a text file of ids. |
| `--max-new-flaky N` | Exit with status 1 when more than N flaky tests are missing from the baseline. |
| `--min-flips N`, `--top N`, `--strict` | Suspect threshold, rows shown, and stop on the first unreadable file. |
| `flakeprobe fetch OWNER/NAME` | Download JUnit artifacts from recent GitHub Actions runs. |

Exit status is 0 on success, 1 when the `--max-new-flaky` threshold is exceeded, and 2 for unreadable input or bad options.

### Quarantine for pytest

`--quarantine-format pytest` writes one `--deselect=` line per flaky test, in a form that pytest 8.2 or newer accepts as an arguments file:

```sh
flakeprobe analyze reports/ --quarantine quarantine.args --quarantine-format pytest
pytest @quarantine.args
```

JUnit ids are converted to pytest node ids by a best-effort rule (`tests.test_a.TestCls::test_x` becomes `tests/test_a.py::TestCls::test_x`). Ids that do not look like Python tests, such as Jest titles or Java classes, are left out and reported on standard error. The plain `txt` format keeps every id exactly as the report wrote it.

## Pulling reports from GitHub Actions

```sh
export GITHUB_TOKEN=...   # a token that can read Actions artifacts for the repository
flakeprobe fetch owner/repo --workflow ci.yml --branch main --artifact-name 'junit-*' -o runs/
flakeprobe analyze runs/
```

`fetch` is optional and is designed to be light on the API: it looks at the newest 20 completed runs by default (at most 100), pauses between requests, stops early when the rate limit gets low, skips runs it already downloaded, and sends the token only to `api.github.com`, never to the storage host that serves the zip. Each run gets a `meta.json` with its commit SHA, run id, attempt, branch and start time, which `analyze` picks up automatically. Your CI job needs to upload the JUnit XML as an artifact, for example with `actions/upload-artifact`.

## GitHub Action

Use it from another repository after your tests have written JUnit XML (for example into a `reports/` folder, collected from earlier runs with `fetch` or from a cache):

```yaml
- uses: shaikbasha1437/flakeprobe@main
  with:
    paths: |
      reports/
    baseline: known-flaky.txt
    max-new-flaky: "0"
```

The action installs flakeprobe from its own checkout (no package registry needed), appends a Markdown summary to the job summary, and exposes `flaky-count`, `suspect-count`, `new-flaky-count` and `json-file` as outputs. Other inputs: `sha`, `min-flips`, `top`, `step-summary`, `json-file`, `html-file`, `quarantine-file`, `quarantine-format`. The runner needs Python 3.9 or newer, which the GitHub-hosted Ubuntu images have.

## Python API

```python
from flakeprobe import analyze_reports, read_reports

reports, warnings = read_reports(["reports/"])
analysis = analyze_reports(reports)
for test in analysis.by_verdict("flaky"):
    print(test.test_id, test.score, test.reasons)
```

## Demo page

The `docs/` folder is a static page deployed to GitHub Pages. It contains a browser port of the same analysis; the test suite runs both against the sample reports and requires matching results. After changing `examples/runs`, regenerate the embedded samples with `python scripts/build_samples.py`.

## Development

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e ".[test]"
ruff check src tests && ruff format --check src tests
pytest --cov
```

The test suite includes a hygiene check that scans the repository for secrets and wording that must not be published. The demo parity tests need Node.js and are skipped without it.

## License

MIT. See [LICENSE](LICENSE).
