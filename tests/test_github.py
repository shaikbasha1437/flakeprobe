from __future__ import annotations

import io
import json
import urllib.error
import zipfile

import pytest

from flakeprobe.errors import FetchError
from flakeprobe.github import Client, extract_xml, fetch_artifacts

XML = b'<testsuite><testcase classname="m" name="a"/></testsuite>'


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


class FakeResponse:
    def __init__(self, body, headers=None):
        self._body = body
        self.headers = headers or {}

    def read(self, _n=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeGitHub:
    """Answers the three endpoints flakeprobe uses and records every request."""

    def __init__(self, runs, remaining="4000"):
        self.runs = runs
        self.remaining = remaining
        self.requests = []

    def __call__(self, request):
        url = request.full_url
        self.requests.append((url, request.get_header("Authorization")))
        headers = {"X-RateLimit-Remaining": self.remaining}
        if "/artifacts" in url:
            run_id = url.split("/runs/")[1].split("/")[0]
            body = {
                "artifacts": [
                    {
                        "name": "junit-results",
                        "archive_download_url": f"https://api.github.com/dl/{run_id}",
                    },
                    {"name": "coverage", "archive_download_url": "https://api.github.com/dl/cov"},
                    {"name": "junit-old", "expired": True, "archive_download_url": "x"},
                ]
            }
            return FakeResponse(json.dumps(body).encode(), headers)
        if "/dl/" in url:
            if url.startswith("https://api.github.com"):
                raise urllib.error.HTTPError(
                    url, 302, "found", {"Location": "https://storage.example/blob"}, None
                )
        if url.startswith("https://storage.example"):
            return FakeResponse(make_zip({"reports/junit.xml": XML, "notes.txt": b"x"}))
        return FakeResponse(json.dumps({"workflow_runs": self.runs}).encode(), headers)


RUNS = [
    {"id": 11, "run_attempt": 1, "head_sha": "a" * 40, "head_branch": "main",
     "run_started_at": "2026-11-01T00:00:00Z", "conclusion": "failure"},
    {"id": 12, "run_attempt": 2, "head_sha": "b" * 40, "head_branch": "main",
     "created_at": "2026-11-02T00:00:00Z", "conclusion": "success"},
]  # fmt: skip


def client_for(fake):
    return Client("secret-for-tests", opener=fake, pause=0, sleep=lambda _s: None)


def test_fetch_downloads_matching_artifacts_with_metadata(tmp_path):
    fake = FakeGitHub(RUNS)
    client = client_for(fake)
    files = fetch_artifacts(client, "o/r", tmp_path, workflow="ci.yml", branch="main",
                            limit=5, name_pattern="junit-*")  # fmt: skip
    assert len(files) == 2
    meta = json.loads((tmp_path / "run-11" / "meta.json").read_text())
    assert meta["sha"] == "a" * 40 and meta["run_id"] == "11"
    assert (tmp_path / "run-12-2").is_dir()
    first_url = fake.requests[0][0]
    assert "/workflows/ci.yml/runs" in first_url and "branch=main" in first_url
    assert "per_page=5" in first_url


def test_token_is_sent_to_api_but_not_to_storage(tmp_path):
    fake = FakeGitHub(RUNS[:1])
    fetch_artifacts(client_for(fake), "o/r", tmp_path, name_pattern="junit-*")
    for url, auth in fake.requests:
        if url.startswith("https://storage.example"):
            assert auth is None
        else:
            assert auth == "Bearer secret-for-tests"


def test_second_fetch_skips_downloaded_runs(tmp_path):
    fetch_artifacts(client_for(FakeGitHub(RUNS)), "o/r", tmp_path, name_pattern="junit-*")
    again = FakeGitHub(RUNS)
    messages = []
    assert fetch_artifacts(client_for(again), "o/r", tmp_path, name_pattern="junit-*",
                           log=messages.append) == []  # fmt: skip
    assert len(again.requests) == 1
    assert sum("already downloaded" in m for m in messages) == 2


def test_stops_when_rate_limit_is_low(tmp_path):
    fake = FakeGitHub(RUNS, remaining="3")
    messages = []
    files = fetch_artifacts(client_for(fake), "o/r", tmp_path, log=messages.append)
    assert files == []
    assert any("rate limit" in m for m in messages)
    assert len(fake.requests) == 1


def test_run_without_xml_artifacts_is_skipped(tmp_path):
    messages = []
    files = fetch_artifacts(client_for(FakeGitHub(RUNS)), "o/r", tmp_path,
                            name_pattern="nothing-*", log=messages.append)  # fmt: skip
    assert files == [] and any("no matching XML" in m for m in messages)


def test_bad_repo_name(tmp_path):
    with pytest.raises(FetchError):
        fetch_artifacts(client_for(FakeGitHub([])), "not-a-repo", tmp_path)


@pytest.mark.parametrize("code, text", [(404, "404"), (403, "403"), (500, "500")])
def test_http_errors_become_fetch_errors(tmp_path, code, text):
    def opener(request):
        raise urllib.error.HTTPError(request.full_url, code, "x", {}, None)

    with pytest.raises(FetchError, match=text):
        client_for(opener).get_json("/repos/o/r")


def test_rate_limited_message():
    def opener(request):
        raise urllib.error.HTTPError(
            request.full_url, 403, "x", {"X-RateLimit-Remaining": "0"}, None
        )

    with pytest.raises(FetchError, match="rate limit"):
        client_for(opener).get_json("/x")


def test_network_error_and_bad_json():
    def down(request):
        raise urllib.error.URLError("offline")

    with pytest.raises(FetchError, match="offline"):
        client_for(down).get_json("/x")
    with pytest.raises(FetchError, match="unexpected"):
        client_for(lambda r: FakeResponse(b"<html>")).get_json("/x")


def test_oversized_download_rejected():
    big = b"0" * (50 * 1024 * 1024 + 1)
    with pytest.raises(FetchError, match="50 MB"):
        client_for(lambda r: FakeResponse(big)).download("https://example.test/a")


def test_extract_ignores_traversal_and_non_xml(tmp_path):
    archive = make_zip({"../../evil.xml": XML, "ok/a.xml": XML, "b.txt": b"x", "/abs.xml": XML})
    written = extract_xml(archive, tmp_path / "out")
    names = sorted(p.name for p in written)
    assert "ok" not in names and not (tmp_path / "evil.xml").exists()
    assert (tmp_path / "out" / "ok" / "a.xml").exists()
    assert all((tmp_path / "out") in p.resolve().parents for p in written)


def test_extract_rejects_bad_zip(tmp_path):
    with pytest.raises(FetchError):
        extract_xml(b"not a zip", tmp_path)


def test_sidecars_written_by_fetch_feed_the_reader(tmp_path):
    from flakeprobe.junit import read_report

    fetch_artifacts(client_for(FakeGitHub(RUNS[:1])), "o/r", tmp_path, name_pattern="junit-*")
    report = read_report(tmp_path / "run-11" / "junit-results" / "reports" / "junit.xml")
    assert report.sha == "a" * 40 and report.run_id == "11" and report.branch == "main"
