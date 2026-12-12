"""Backend HTTP client for task files.

Replaces the previous direct-S3 download path. Files are pulled from the
competition backend's task-file endpoint
(``GET /organization/.../competition/.../task/.../file?filecategory=...``)
with the session-whitelist bypass key alone, without the contestant's token.
The backend lets that key read ``test_data``, ``train_data`` and
``pre_judging_script`` of its own competition while the competition is live.

Downloads run on Tornado's ``AsyncHTTPClient`` so that asyncio cancellation
propagates to the underlying socket: when a submission is cancelled, the
in-flight fetch is aborted instead of leaking a worker thread that keeps
downloading until the body is fully read.
"""

import asyncio
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urlencode, urlparse

from tornado import httpclient

logger = logging.getLogger(__name__)

_BYPASS_KEY_HEADER = "X-Session-Whitelist-Bypass-Key"
# Cloudflare's bot-rule on the demo backend rejects requests whose User-Agent
# starts with ``Python-urllib`` (error 1010). Override with the same UA family
# Tornado uses for the submission-forward path, which is already allowlisted.
_USER_AGENT = "nitro-submission-proxy/1.0"
_REQUEST_TIMEOUT_S = 120.0
_CONNECT_TIMEOUT_S = 20.0

# DIAGNOSTIC ONLY (remove once the stale-pooled-connection theory is
# confirmed or ruled out): last time a request to a given host *finished*
# (success or failure), via the process-wide AsyncHTTPClient singleton. A
# short gap before a failing request suggests it may have been handed a
# reused keep-alive connection the origin had already closed.
_last_request_finished_at: dict[str, float] = {}


class TaskFileRefusedError(Exception):
    """The backend answered a task-file read with an error status other than 404."""

    def __init__(self, status: int, body: bytes, content_type: str) -> None:
        super().__init__(f"The judge refused a task-file read with HTTP {status}")
        self.status = status
        self.body = body
        self.content_type = content_type


class BackendTaskFileStore:
    """Downloads task files from the competition backend by file category."""

    def __init__(self, judge_base_url: str, bypass_key: Optional[str]) -> None:
        self._base_url = judge_base_url.rstrip("/")
        self._bypass_key = bypass_key

    async def download_to(
        self,
        org_slug: str,
        comp_slug: str,
        task_id: str,
        file_category: str,
        destination: Path,
    ) -> None:
        """Download the file with ``file_category`` to ``destination`` atomically.

        Writes to a sibling temp file and renames on success so a partial
        download never leaves a half-written file at ``destination``. The
        temp file is unlinked on cancellation or error.

        Raises:
            FileNotFoundError: backend returned 404 (no such file/category).
            TaskFileRefusedError: backend returned another error status.
            asyncio.CancelledError: the caller's task was cancelled.
            Exception: any other HTTP/transport error.
        """
        url = self._build_url(org_slug, comp_slug, task_id, file_category)
        headers: dict = {"User-Agent": _USER_AGENT}
        if self._bypass_key:
            headers[_BYPASS_KEY_HEADER] = self._bypass_key

        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp_fd, tmp_name = tempfile.mkstemp(
            prefix=f".{destination.name}.", dir=destination.parent,
        )
        tmp = Path(tmp_name)

        # DIAGNOSTIC ONLY: see module docstring on _last_request_finished_at.
        host = urlparse(url).netloc
        request_started_at = time.monotonic()
        idle_gap_s = None
        if host in _last_request_finished_at:
            idle_gap_s = request_started_at - _last_request_finished_at[host]

        bytes_written = 0
        success = False
        try:
            with os.fdopen(tmp_fd, "wb") as fh:
                def on_chunk(chunk: bytes) -> None:
                    nonlocal bytes_written
                    fh.write(chunk)
                    bytes_written += len(chunk)

                try:
                    response = await httpclient.AsyncHTTPClient().fetch(
                        httpclient.HTTPRequest(
                            url=url,
                            method="GET",
                            headers=headers,
                            validate_cert=False,
                            follow_redirects=True,
                            request_timeout=_REQUEST_TIMEOUT_S,
                            connect_timeout=_CONNECT_TIMEOUT_S,
                            streaming_callback=on_chunk,
                        )
                    )
                except httpclient.HTTPError as exc:
                    logger.error(
                        "DIAG download failure: %s/%s/%s/%s host=%s idle_gap_s=%s "
                        "elapsed_s=%.2f bytes_before_failure=%d code=%s msg=%r",
                        org_slug, comp_slug, task_id, file_category, host,
                        f"{idle_gap_s:.2f}" if idle_gap_s is not None else "first-request",
                        time.monotonic() - request_started_at,
                        bytes_written, exc.code, exc.message,
                    )
                    if exc.code == 404:
                        raise FileNotFoundError(f"Task file not found: {url}") from exc
                    if exc.response is not None:
                        # workaround: with streaming_callback, Tornado sends the body of an error response to the callback, so it is in the temp file and not in exc.response.body
                        fh.flush()
                        judge_body = tmp.read_bytes()
                        content_type = exc.response.headers.get("Content-Type", "")
                        raise TaskFileRefusedError(exc.code, judge_body, content_type) from exc
                    msg = exc.message or "HTTP error"
                    raise Exception(
                        f"Failed to download {url}: HTTP {exc.code} {msg}"
                    ) from exc
                finally:
                    _last_request_finished_at[host] = time.monotonic()

            os.replace(tmp, destination)
            success = True
            content_type = response.headers.get("Content-Type", "")
            logger.info(
                "Downloaded %s/%s/%s/%s -> %s (status=%d, content-type=%r, %d bytes, idle_gap_s=%s)",
                org_slug, comp_slug, task_id, file_category, destination,
                response.code, content_type, bytes_written,
                f"{idle_gap_s:.2f}" if idle_gap_s is not None else "first-request",
            )
        except asyncio.CancelledError:
            logger.info(
                "Download cancelled mid-flight: %s/%s/%s/%s (%d bytes written)",
                org_slug, comp_slug, task_id, file_category, bytes_written,
            )
            raise
        finally:
            if not success:
                tmp.unlink(missing_ok=True)

    def _build_url(self, org_slug: str, comp_slug: str, task_id: str, file_category: str) -> str:
        path = (
            f"/organization/{quote(org_slug, safe='')}"
            f"/competition/{quote(comp_slug, safe='')}"
            f"/task/{quote(task_id, safe='')}/file"
        )
        query = urlencode({"file_category": file_category})
        return f"{self._base_url}{path}?{query}"
