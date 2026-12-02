"""Optionally download JUnit artifacts from recent GitHub Actions runs.

The calls are deliberately light: a small default run limit, a pause between
requests, a stop when the rate limit runs low, and runs that were already
downloaded are skipped.
"""

from __future__ import annotations

import fnmatch
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .errors import FetchError

API = "https://api.github.com"
MAX_ARTIFACT_BYTES = 50 * 1024 * 1024
MAX_XML_BYTES = 20 * 1024 * 1024
MAX_XML_FILES = 200
LOW_RATE_LIMIT = 10


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:  # noqa: D401
        return None


class Client:
    """A tiny GitHub REST client. ``opener`` is replaceable so tests never touch the network."""

    def __init__(
        self,
        token: str,
        opener: Optional[Callable[[urllib.request.Request], Any]] = None,
        pause: float = 0.3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.token = token
        self.pause = pause
        self._sleep = sleep
        self._opener = opener or urllib.request.build_opener(_NoRedirect).open
        self.remaining: Optional[int] = None
        self.requests = 0

    def _open(self, url: str, auth: bool = True) -> Tuple[bytes, Dict[str, str]]:
        request = urllib.request.Request(url)
        request.add_header("Accept", "application/vnd.github+json")
        request.add_header("X-GitHub-Api-Version", "2022-11-28")
        request.add_header("User-Agent", "flakeprobe")
        if auth and self.token:
            request.add_header("Authorization", f"Bearer {self.token}")
        if self.requests:
            self._sleep(self.pause)
        self.requests += 1
        try:
            with self._opener(request) as response:
                headers = {k.lower(): v for k, v in response.headers.items()}
                return response.read(MAX_ARTIFACT_BYTES + 1), headers
        except urllib.error.HTTPError as exc:
            headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
            if exc.code in (301, 302, 303, 307, 308) and headers.get("location"):
                return b"", headers
            if exc.code in (401, 403, 404):
                hint = " (check GITHUB_TOKEN and the repository name)"
                if exc.code == 403 and headers.get("x-ratelimit-remaining") == "0":
                    hint = " (rate limit reached; try again later)"
                raise FetchError(f"GitHub returned {exc.code} for {_safe(url)}{hint}") from exc
            raise FetchError(f"GitHub returned {exc.code} for {_safe(url)}") from exc
        except urllib.error.URLError as exc:
            raise FetchError(f"could not reach GitHub ({exc.reason})") from exc

    def get_json(self, path: str) -> Any:
        data, headers = self._open(API + path)
        remaining = headers.get("x-ratelimit-remaining")
        if remaining is not None and remaining.isdigit():
            self.remaining = int(remaining)
        try:
            return json.loads(data.decode("utf-8"))
        except ValueError as exc:
            raise FetchError(f"unexpected response for {path}") from exc

    def download(self, url: str) -> bytes:
        data, headers = self._open(url)
        location = headers.get("location")
        if not data and location:
            # The signed storage URL must not receive the GitHub token.
            data, _ = self._open(location, auth=False)
        if len(data) > MAX_ARTIFACT_BYTES:
            raise FetchError("artifact is larger than the 50 MB limit")
        return data

    @property
    def low_on_budget(self) -> bool:
        return self.remaining is not None and self.remaining < LOW_RATE_LIMIT


def _safe(url: str) -> str:
    return urllib.parse.urlsplit(url).path


def extract_xml(archive: bytes, dest: Path) -> List[Path]:
    """Write ``*.xml`` members of a zip into ``dest``, ignoring anything unsafe or oversized."""
    written: List[Path] = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(archive))
    except zipfile.BadZipFile as exc:
        raise FetchError("artifact is not a zip file") from exc
    with zf:
        for info in zf.infolist():
            if info.is_dir() or not info.filename.lower().endswith(".xml"):
                continue
            if len(written) >= MAX_XML_FILES or info.file_size > MAX_XML_BYTES:
                continue
            parts = [
                p for p in Path(info.filename.replace("\\", "/")).parts if p not in ("..", "/")
            ]
            if not parts:
                continue
            target = dest.joinpath(*parts)
            if dest.resolve() not in target.resolve().parents:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(info))
            written.append(target)
    return written


def fetch_artifacts(
    client: Client,
    repo: str,
    out_dir: Path,
    workflow: Optional[str] = None,
    branch: Optional[str] = None,
    limit: int = 20,
    name_pattern: str = "*",
    log: Callable[[str], None] = lambda _msg: None,
) -> List[Path]:
    """Download matching artifacts for the newest completed runs into ``out_dir/<run>/``."""
    if "/" not in repo or repo.count("/") != 1:
        raise FetchError("repository must look like owner/name")
    limit = max(1, min(limit, 100))
    query = {"per_page": str(limit), "status": "completed"}
    if branch:
        query["branch"] = branch
    base = f"/repos/{repo}/actions"
    if workflow:
        runs_path = f"{base}/workflows/{urllib.parse.quote(workflow, safe='')}/runs"
    else:
        runs_path = f"{base}/runs"
    data = client.get_json(f"{runs_path}?{urllib.parse.urlencode(query)}")
    runs = (data or {}).get("workflow_runs", [])[:limit]
    log(f"found {len(runs)} completed run(s)")
    written: List[Path] = []
    for run in runs:
        run_id = str(run["id"])
        attempt = run.get("run_attempt") or 1
        folder = out_dir / (f"run-{run_id}" if attempt == 1 else f"run-{run_id}-{attempt}")
        if (folder / "meta.json").exists():
            log(f"run {run_id}: already downloaded")
            continue
        if client.low_on_budget:
            log("stopping early: GitHub rate limit is nearly used up")
            break
        listing = client.get_json(f"{base}/runs/{run_id}/artifacts?per_page=100")
        wanted = [
            a
            for a in (listing or {}).get("artifacts", [])
            if not a.get("expired") and fnmatch.fnmatch(a.get("name", ""), name_pattern)
        ]
        run_files: List[Path] = []
        for artifact in wanted:
            safe_name = "".join(c if c.isalnum() or c in "-_." else "_" for c in artifact["name"])
            run_files += extract_xml(
                client.download(artifact["archive_download_url"]), folder / safe_name
            )
        if not run_files:
            log(f"run {run_id}: no matching XML artifacts")
            continue
        meta = {
            "run_id": run_id,
            "run_attempt": attempt,
            "sha": run.get("head_sha"),
            "branch": run.get("head_branch"),
            "timestamp": run.get("run_started_at") or run.get("created_at"),
            "conclusion": run.get("conclusion"),
        }
        # The sidecar sits next to every report, and its top-level copy marks the run as done.
        for directory in {f.parent for f in run_files} | {folder}:
            (directory / "meta.json").write_text(
                json.dumps(meta, indent=2) + "\n", encoding="utf-8"
            )
        log(f"run {run_id}: {len(run_files)} report file(s)")
        written += run_files
    return written
