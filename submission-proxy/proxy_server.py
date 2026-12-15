"""Submission proxy server.

Forwards requests from the contestant's Jupyter extension to the judge API.
Submission requests (``POST /task/<task_id>/submit``) are intercepted, run
through the prejudging flow (kernel teardown, VRAM drain, script execution)
and the resulting ``submission.csv`` replaces the contestant's raw output
before the request is forwarded.

This module owns only the HTTP edges; everything else lives in dedicated
modules (:mod:`prejudging`, :mod:`task_files`, :mod:`jupyter_client`, …).

Environment variables:

- ``JUDGE_BASE_URL`` — backend judge API base URL; also used for fetching
  task files (test_data, train_data, pre_judging_script).
- ``ORGANIZATION_SLUG`` — organisation identifier.
- ``COMPETITION_SLUG`` — competition identifier.
- ``JUPYTER_BASE_URL`` — base URL of the contestant's Jupyter Server.
- ``PROXY_PORT`` — port to listen on (default ``9000``).
- ``PROXY_CACHE_ROOT`` — path for cached task files (default
  ``/var/cache/proxy``).
- ``PROXY_PREJUDGING_TIMEOUT_S`` — wall-clock timeout for a single
  prejudging script run (default ``300``).
- ``SESSION_WHITELIST_BYPASS_KEY``: bypass key sent as the
  ``X-Session-Whitelist-Bypass-Key`` header on the proxy's own task-file
  reads (test_data, train_data, pre_judging_script) only. Forwarded requests
  never carry it. The scorer and the sandbox run without capabilities, so
  neither can read it from the proxy's ``/proc/<pid>/environ``.

Forwarded requests carry the contestant's device ID in ``x-nitro-device-id``,
read from the judge's ``Device`` cookie. A client-sent ``x-nitro-device-id``
is dropped, and so is the client's ``Cookie`` header.

A submit that passed a pre-judging script carries the SHA-256 of that script
in ``x-nitro-pre-judging-script-sha256``. The judge refuses a submit to a task
with a pre-judging script without it. A client-sent
``x-nitro-pre-judging-script-sha256`` is dropped.
"""

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple
from urllib.parse import unquote, urlparse

from tornado import httpclient, ioloop, web

import multipart
from backend_storage import BackendTaskFileStore, TaskFileRefusedError
from jupyter_client import JupyterClient, from_request_headers
from prejudging import Prejudger, PrejudgingResult, PrejudgingSettings, TaskScriptResolver
from task_files import TaskContext, TaskFileCache

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)

MAX_BODY_BYTES = int(1e9)                       # 1 GB — matches submission upload limit
MAX_SOURCE_CODE_BYTES = int(100e3)              # 100 KB cap on the contestant's source
DEFAULT_CACHE_ROOT = Path("/var/cache/proxy")
PREDICTOR_HELPER_PATH = Path(__file__).parent / "predictor.py"

# Tornado's AsyncHTTPClient defaults (20s/20s) are fine for small API calls but
# too short for task-file downloads (test_data, train_data, ...) proxied
# unchanged through _proxy_unchanged, where the judge backend can legitimately
# take longer to generate/stream a large file. Mirrors the timeouts
# backend_storage.py already uses for its own (internal, prejudging-only)
# file-fetch path.
_PROXY_REQUEST_TIMEOUT_S = 120.0
_PROXY_CONNECT_TIMEOUT_S = 20.0
_TASK_FILE_CONTENT_TIMEOUT_S = 3600.0
_TASK_FILE_CONTENT_MAX_BYTES = int(100e9)

SUBMIT_TASK_PATH_RE = re.compile(r"/task/([^/]+)/submit")

DEVICE_COOKIE_NAME = "Device"
DEVICE_ID_HEADER = "x-nitro-device-id"
PRE_JUDGING_SCRIPT_HASH_HEADER = "x-nitro-pre-judging-script-sha256"
ANTI_CHEAT_STATUSES = (480, 481, 483)


class AppState:
    """Process-wide singletons configured at startup.

    Held as class-level attributes on the handler for backward compatibility
    with the previous layout. ``main()`` populates them; handlers consume
    them.
    """

    cache: Optional[TaskFileCache] = None
    prejudger: Optional[Prejudger] = None


# ============================================================================
# In-flight submission registry (single slot — one contestant per proxy)
# ============================================================================
#
# Cancel-submission and auto-cancel-on-new-submit both reduce to: SIGKILL any
# live scorer/sandbox Popens to unblock the prejudging executor thread, then
# cancel the wrapping asyncio task. The submit handler registers itself here
# on entry (cancelling any prior occupant first) and deregisters on exit.


@dataclass
class RunningSubmission:
    task: asyncio.Task
    live_popens: list  # populated by Prejudger as scorer/sandbox start
    started_at: float


_current: Optional[RunningSubmission] = None
_current_lock: Optional[asyncio.Lock] = None  # initialised in main() once the loop exists


def _get_current_lock() -> asyncio.Lock:
    global _current_lock
    if _current_lock is None:
        _current_lock = asyncio.Lock()
    return _current_lock


def _sigkill_popens(popens: list, *, reason: str) -> None:
    """SIGKILL every tracked Popen so its executor thread can return.

    The proxy registers scorer/sandbox handles into a per-request list as
    they start; this helper is the single place that drains it.
    """
    for proc in list(popens):
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to SIGKILL pid %s during %s: %s", proc.pid, reason, e)


async def _cancel_running(rs: RunningSubmission) -> None:
    """Tear down an in-flight submission.

    SIGKILLs all tracked subprocesses (forces the executor thread's blocking
    Popen.communicate to return immediately), cancels the wrapping task, and
    waits for unwind. Always succeeds — failures are logged and swallowed
    so a stuck submission can't block a new one indefinitely.
    """
    _sigkill_popens(rs.live_popens, reason="cancel")
    rs.task.cancel()
    try:
        await asyncio.wait_for(asyncio.shield(rs.task), timeout=5.0)
    except (asyncio.CancelledError, asyncio.TimeoutError):
        pass
    except Exception as e:  # noqa: BLE001 — task raised some other error while unwinding
        logger.info("Cancelled submission unwound with exception: %s", e)


async def _cancel_current_if_any() -> None:
    """Cancel whatever is currently running. Called by Cancel button and by
    new submits (auto-cancel-on-new-submit). Must be invoked under
    ``_get_current_lock()``."""
    global _current
    rs = _current
    if rs is None or rs.task.done():
        _current = None
        return
    logger.info("Cancelling in-flight submission (running for %.1fs)",
                time.monotonic() - rs.started_at)
    await _cancel_running(rs)
    _current = None


# ============================================================================
# HTTP handlers
# ============================================================================


class CorsHandler(web.RequestHandler):
    """Base handler that emits permissive CORS headers and OPTIONS responses."""

    def set_default_headers(self) -> None:
        # Browsers reject ``Allow-Origin: *`` together with
        # ``Allow-Credentials: true``; the extension's fetch uses
        # ``credentials: 'include'`` so we must echo the request's Origin back
        # (or fall back to wildcard with credentials disabled for non-browser
        # callers that omit Origin).
        origin = self.request.headers.get("Origin")
        if origin:
            self.set_header("Access-Control-Allow-Origin", origin)
            self.set_header("Access-Control-Allow-Credentials", "true")
            self.set_header("Vary", "Origin")
        else:
            self.set_header("Access-Control-Allow-Origin", "*")
        self.set_header(
            "Access-Control-Allow-Methods",
            "GET, POST, PUT, DELETE, PATCH, OPTIONS",
        )
        self.set_header(
            "Access-Control-Allow-Headers",
            "Authorization, Content-Type, X-XSRFToken",
        )
        self.set_header("Access-Control-Max-Age", "86400")

    async def options(self, *_args) -> None:
        self.set_status(204)
        self.finish()


class HealthHandler(CorsHandler):
    """Liveness endpoint."""

    def get(self) -> None:
        self.set_header("Content-Type", "application/json")
        self.write('{"status": "healthy"}')


class CancelSubmissionHandler(CorsHandler):
    """Tear down any in-flight submission and leave the proxy ready for the
    next one. Idempotent — returns 200 whether or not anything was running.
    """

    async def post(self) -> None:
        async with _get_current_lock():
            had_running = _current is not None and not _current.task.done()
            await _cancel_current_if_any()
        self.set_header("Content-Type", "application/json")
        self.write(json.dumps({"cancelled": had_running}))


class SubmissionStatusHandler(CorsHandler):
    def get(self) -> None:
        running = _current is not None and not _current.task.done()
        self.set_header("Content-Type", "application/json")
        self.write(json.dumps({"running": running}))


class GenericProxyHandler(CorsHandler):
    """Catch-all proxy for every non-health route.

    Submit requests get the prejudging treatment; everything else is forwarded
    verbatim to the judge.
    """

    PATH_TRANSFORMS = {
        "/tasks": "/organization/{org}/competition/{comp}/tasks",
    }

    # ------------------------------------------------------------------ verbs

    async def get(self, path: str = "") -> None:
        await self._forward(path)

    async def post(self, path: str = "") -> None:
        await self._forward(path)

    async def put(self, path: str = "") -> None:
        await self._forward(path)

    async def delete(self, path: str = "") -> None:
        await self._forward(path)

    async def patch(self, path: str = "") -> None:
        await self._forward(path)

    # ------------------------------------------------------------------ flow

    async def _forward(self, path: str) -> None:
        path = path if path.startswith("/") else "/" + path

        if SUBMIT_TASK_PATH_RE.search(path):
            await self._handle_submit(path)
        else:
            await self._proxy_unchanged(path, self.request.body, content_type=None)

    async def _handle_submit(self, path: str) -> None:
        """Apply prejudging then forward, or return an error response on failure.

        Claims the single in-flight slot at entry — auto-cancelling any prior
        submission so a fresh submit (from another tab, retry, etc.) gets a
        clean proxy. A POST to ``/cancel-submission`` triggers the same
        teardown via :func:`_cancel_current_if_any`.
        """
        global _current

        if AppState.prejudger is not None and AppState.prejudger.is_degraded():
            self._write_json_error(
                503,
                "This proxy host is currently recovering from a stuck prior "
                "submission. Please retry shortly; if the error persists, "
                "contact an organizer.",
            )
            return

        live_popens: list = []
        rs = RunningSubmission(
            task=asyncio.current_task(),
            live_popens=live_popens,
            started_at=time.monotonic(),
        )
        async with _get_current_lock():
            await _cancel_current_if_any()
            _current = rs

        budget = (
            AppState.prejudger.wall_clock_budget_s
            if AppState.prejudger is not None else 600.0
        )
        try:
            await asyncio.wait_for(self._do_submit(path, live_popens), timeout=budget)
        except asyncio.TimeoutError:
            # Wall-clock fired. The inner coroutine was cancelled by wait_for,
            # but any Popen still holds an executor thread blocked in wait().
            # SIGKILL them so the thread can unwind; the task itself is us, so
            # we don't call _cancel_running (which would cancel the caller).
            logger.warning(
                "Submission exceeded proxy wall-clock budget of %.0fs", budget,
            )
            _sigkill_popens(live_popens, reason="wall-clock-timeout")
            try:
                self._write_json_error(
                    504,
                    f"Submission exceeded the {budget:.0f}s host budget.",
                )
            except Exception:
                pass
            return
        except asyncio.CancelledError:
            # Cancelled via /cancel-submission or by a newer submit. The
            # subprocesses we owned have already been SIGKILLed and the
            # _RequestBundle tempdir cleaned up by its context manager.
            logger.info("Submission cancelled mid-flight")
            try:
                self._write_json_error(499, "Submission cancelled")
            except Exception:
                pass
            return
        finally:
            if _current is rs:
                _current = None

    async def _do_submit(self, path: str, live_popens: list) -> None:
        """The actual submit pipeline. Separated so :meth:`_handle_submit`
        can wrap it with the registry/cancel machinery."""
        try:
            new_body, prejudging_result = await self._prepare_submit(path, live_popens)
        except _SubmitPreparationError as e:
            self._write_json_error(400, e.message, e.script_output)
            return
        except asyncio.CancelledError:
            raise
        except TaskFileRefusedError as e:
            logger.error("The judge refused a task-file read (%s): %r", e.status, e.body)
            self._relay_task_file_refusal(e)
            return
        except Exception as e:
            logger.error("Prejudging failed unexpectedly: %s", e, exc_info=True)
            self._write_json_error(502, f"Prejudging failed: {e}")
            return

        if not prejudging_result.success:
            self._write_json_error(
                400,
                prejudging_result.error_message or "Prejudging script failed",
                prejudging_result.script_output,
            )
            return

        jupyter = self._build_jupyter_client()
        try:
            access_token = await jupyter.fetch_judge_access_token()
        except Exception as e:
            logger.error("Could not get the judge token from Jupyter before the forward: %s", e)
            self._write_json_error(
                502,
                f"Could not get the judge token from Jupyter: {e}",
                prejudging_result.script_output,
            )
            return

        await self._proxy_unchanged(
            path,
            new_body,
            content_type=multipart.CONTENT_TYPE,
            inject_script_output=prejudging_result.script_output,
            access_token=access_token,
            pre_judging_script_sha256=prejudging_result.pre_judging_script_sha256,
        )

    async def _prepare_submit(
        self,
        path: str,
        live_popens: list,
    ) -> Tuple[bytes, PrejudgingResult]:
        """Run prejudging and return ``(forwarded_body, result)``.

        Raises :class:`_SubmitPreparationError` if the request itself is
        malformed (bad JSON, missing fields, oversized source code, …).
        ``live_popens`` is the cancellation registry's tracking list,
        threaded through to :meth:`Prejudger.run`.
        """
        try:
            payload = json.loads(self.request.body.decode("utf-8"))
            source_path = payload["sourceCodePath"]
            output_path = payload["outputPath"]
        except (KeyError, ValueError, UnicodeDecodeError) as e:
            raise _SubmitPreparationError(f"Invalid submission payload: {e}")

        jupyter = self._build_jupyter_client()
        if jupyter is None:
            raise _SubmitPreparationError("JUPYTER_BASE_URL is not configured")

        try:
            source_content = await jupyter.fetch_file(source_path)
            output_content = await jupyter.fetch_file(output_path)
        except Exception as e:
            raise _SubmitPreparationError(str(e))

        if len(source_content) > MAX_SOURCE_CODE_BYTES:
            raise _SubmitPreparationError(
                f"Source code file '{source_path}' is too large "
                f"({len(source_content) / 1e3:.1f} KB; limit "
                f"{MAX_SOURCE_CODE_BYTES / 1e3:.0f} KB)."
            )

        files = {
            "sourceCode": [{
                "filename": Path(source_path).name,
                "content_type": "application/octet-stream",
                "body": source_content,
            }],
            "output": [{
                "filename": Path(output_path).name,
                "content_type": "application/octet-stream",
                "body": output_content,
            }],
        }
        arguments: dict = {}
        if payload.get("note"):
            arguments["note"] = [payload["note"].encode("utf-8")]

        task_id = self._extract_task_id(path)
        if task_id is None:
            logger.warning("Could not extract task id from %s; forwarding without prejudging", path)
            return multipart.build_body(files, arguments), PrejudgingResult.passthrough()

        task = TaskContext(
            org_slug=os.environ.get("ORGANIZATION_SLUG", ""),
            comp_slug=os.environ.get("COMPETITION_SLUG", ""),
            task_id=task_id,
        )

        result = await AppState.prejudger.run(
            output_content,
            task,
            jupyter,
            live_popens=live_popens,
        )

        if result.success and result.submission_bytes is not None:
            files["output"] = [{
                "filename": "submission.csv",
                "content_type": "text/csv",
                "body": result.submission_bytes,
            }]
            # Log head + tail of what gets shipped to the judge so format
            # mismatches between scorer output and judge parser are visible
            # without spelunking into the bundle tempdir mid-run.
            _log_submission_preview(result.submission_bytes, task.task_id)

        return multipart.build_body(files, arguments), result

    async def _proxy_unchanged(
        self,
        path: str,
        body: bytes,
        content_type: Optional[str],
        inject_script_output: str = "",
        access_token: Optional[str] = None,
        pre_judging_script_sha256: Optional[str] = None,
    ) -> None:
        """Forward ``body`` to the judge, optionally injecting prejudging output."""
        url = self._build_target_url(path)
        headers = self._build_forwarding_headers(content_type, access_token, pre_judging_script_sha256)

        try:
            response = await httpclient.AsyncHTTPClient().fetch(httpclient.HTTPRequest(
                url=url,
                method=self.request.method,
                headers=headers,
                body=body if body else None,
                validate_cert=False,
                allow_nonstandard_methods=True,
                request_timeout=_PROXY_REQUEST_TIMEOUT_S,
                connect_timeout=_PROXY_CONNECT_TIMEOUT_S,
            ))
            self._relay_response(
                status=response.code,
                response_headers=response.headers,
                response_body=response.body,
                inject_script_output=inject_script_output,
            )
        except httpclient.HTTPError as e:
            logger.error("Judge API returned error %s: %s", e.code, e.message)
            self._relay_error(e, inject_script_output)
        except Exception as e:
            logger.error("Unexpected error forwarding to judge: %s", e, exc_info=True)
            self._write_json_error(500, str(e), inject_script_output)

    # ---------------------------------------------------------------- helpers

    def _build_target_url(self, path: str) -> str:
        org_slug = os.environ.get("ORGANIZATION_SLUG", "")
        comp_slug = os.environ.get("COMPETITION_SLUG", "")
        base_url = os.environ.get("JUDGE_BASE_URL", "").rstrip("/")

        if path in self.PATH_TRANSFORMS:
            transformed = self.PATH_TRANSFORMS[path].format(org=org_slug, comp=comp_slug)
        elif path.startswith("/task/"):
            transformed = f"/organization/{org_slug}/competition/{comp_slug}{path}"
        else:
            transformed = path

        url = f"{base_url}{transformed}"
        if self.request.query:
            url = f"{url}?{self.request.query}"
        return url

    def _build_jupyter_client(self) -> Optional[JupyterClient]:
        jupyter_base_url = os.environ.get("JUPYTER_BASE_URL", "")
        return from_request_headers(jupyter_base_url, self.request.headers)

    def _build_forwarding_headers(
        self,
        content_type: Optional[str],
        access_token: Optional[str],
        pre_judging_script_sha256: Optional[str] = None,
    ) -> dict:
        headers = {}
        for name, value in self.request.headers.get_all():
            if name.lower() in ("host", "content-length", "cookie", DEVICE_ID_HEADER, PRE_JUDGING_SCRIPT_HASH_HEADER):
                continue
            headers[name] = value
        if content_type:
            headers["Content-Type"] = content_type
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        device_id = self._read_device_id()
        if device_id:
            headers[DEVICE_ID_HEADER] = device_id
        if pre_judging_script_sha256:
            headers[PRE_JUDGING_SCRIPT_HASH_HEADER] = pre_judging_script_sha256
        return headers

    def _read_device_id(self) -> Optional[str]:
        device_cookie = self.get_cookie(DEVICE_COOKIE_NAME)
        if device_cookie is None:
            return None
        return _decode_device_cookie(device_cookie)

    def _relay_response(
        self,
        status: int,
        response_headers,
        response_body: bytes,
        inject_script_output: str,
    ) -> None:
        body = response_body
        if inject_script_output:
            body = _inject_script_output(body, inject_script_output)
        self.set_status(status)
        _copy_response_headers(self, response_headers, recompute_length=bool(inject_script_output), body=body)
        if body:
            self.write(body)

    def _relay_error(self, exc: httpclient.HTTPError, inject_script_output: str) -> None:
        if exc.code in ANTI_CHEAT_STATUSES:
            judge_body = exc.response.body if exc.response else b""
            logger.warning("Judge refused the request for anti-cheat (%s): %r", exc.code, judge_body)
            self._write_json_error(exc.code, _build_anti_cheat_message(), inject_script_output)
            return

        self.set_status(exc.code if exc.code else 500)

        if exc.response and exc.response.body:
            body = exc.response.body
            if inject_script_output:
                body = _inject_script_output(body, inject_script_output)
            _copy_response_headers(
                self,
                exc.response.headers,
                recompute_length=bool(inject_script_output),
                body=body,
            )
            self.write(body)
            return

        if exc.code == 304:
            # 304 must not have a body.
            return

        self._write_json_error(
            exc.code or 500,
            exc.message or "Request failed",
            inject_script_output,
        )

    def _relay_task_file_refusal(self, refusal: TaskFileRefusedError) -> None:
        if refusal.status in ANTI_CHEAT_STATUSES:
            self._write_json_error(refusal.status, _build_anti_cheat_message())
            return
        if not refusal.body:
            self._write_json_error(refusal.status, "The judge refused to send the task's files.")
            return
        self.set_status(refusal.status)
        if refusal.content_type:
            self.set_header("Content-Type", refusal.content_type)
        self.write(refusal.body)

    def _write_json_error(self, status: int, message: str, script_output: str = "") -> None:
        self.set_status(status)
        payload = {"error": message}
        if script_output:
            payload["prejudgingScriptOutput"] = script_output
        body = json.dumps(payload).encode("utf-8")
        self.set_header("Content-Type", "application/json")
        self.set_header("Content-Length", str(len(body)))
        self.write(body)

    @staticmethod
    def _extract_task_id(path: str) -> Optional[str]:
        match = SUBMIT_TASK_PATH_RE.search(path)
        return match.group(1) if match else None


class TaskFileContentHandler(GenericProxyHandler):
    SUPPORTED_METHODS = ("GET", "OPTIONS")

    async def get(self, task_id: str) -> None:
        location_url = self._build_target_url(f"/task/{task_id}/url")
        headers = self._build_forwarding_headers(None, None)
        try:
            location_response = await httpclient.AsyncHTTPClient().fetch(httpclient.HTTPRequest(
                url=location_url,
                method="GET",
                headers=headers,
                validate_cert=False,
                request_timeout=_PROXY_REQUEST_TIMEOUT_S,
                connect_timeout=_PROXY_CONNECT_TIMEOUT_S,
            ))
        except httpclient.HTTPError as e:
            logger.error("Judge refused the task-file URL (%s): %s", e.code, e.message)
            self._relay_error(e, "")
            return

        file_location = json.loads(location_response.body)
        content_disposition = file_location.get("contentDisposition")
        if content_disposition:
            self.set_header("Content-Disposition", content_disposition)
        self.set_header("Content-Type", "application/octet-stream")

        storage_answered_ok = False

        def read_status_line(header_line: str) -> None:
            nonlocal storage_answered_ok
            if header_line.startswith("HTTP/"):
                status_code = header_line.split()[1]
                storage_answered_ok = status_code == "200"

        def relay_chunk(chunk: bytes) -> None:
            if storage_answered_ok:
                self.write(chunk)
                self.flush()

        storage_client = httpclient.AsyncHTTPClient(force_instance=True, max_body_size=_TASK_FILE_CONTENT_MAX_BYTES)
        try:
            await storage_client.fetch(httpclient.HTTPRequest(
                url=file_location["url"],
                method="GET",
                request_timeout=_TASK_FILE_CONTENT_TIMEOUT_S,
                connect_timeout=_PROXY_CONNECT_TIMEOUT_S,
                header_callback=read_status_line,
                streaming_callback=relay_chunk,
            ))
        except httpclient.HTTPError as e:
            logger.error("The object storage refused the task file (%s): %s", e.code, e.message)
            self.clear_header("Content-Disposition")
            self._write_json_error(502, "The task file could not be read from the storage.")
        finally:
            storage_client.close()


# ============================================================================
# Internal helpers
# ============================================================================


class _SubmitPreparationError(Exception):
    """Raised when we cannot even attempt prejudging (bad payload, etc.)."""

    def __init__(self, message: str, script_output: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.script_output = script_output


def _decode_device_cookie(device_cookie: str) -> Optional[str]:
    cookie_base64 = unquote(device_cookie)
    try:
        cookie_json = base64.b64decode(cookie_base64, validate=True).decode("utf-8")
        device_id = json.loads(cookie_json)
    except ValueError:
        return None
    if not isinstance(device_id, str):
        return None
    return device_id


def _build_anti_cheat_message() -> str:
    judge_url = urlparse(os.environ.get("JUDGE_BASE_URL", ""))
    judge_origin = f"{judge_url.scheme}://{judge_url.netloc}"
    return (
        f"Nitro Judge refused this request because of its anti-cheat checks. Open {judge_origin} "
        "in this browser, follow the steps there, then reload this page."
    )


def _log_submission_preview(body: bytes, task_id: str, head: int = 600, tail: int = 600) -> None:
    """Log the first/last bytes of the submission.csv being shipped to the judge.

    For format-mismatch debugging: lets you see the header row + the first
    rows of each subtask and the final rows, without dumping a 2 MB file
    into the log.
    """
    size = len(body)
    if size <= head + tail:
        logger.info(
            "submission.csv for task %s (%d bytes total):\n%s",
            task_id, size, body.decode("utf-8", errors="replace"),
        )
        return
    head_str = body[:head].decode("utf-8", errors="replace")
    tail_str = body[-tail:].decode("utf-8", errors="replace")
    logger.info(
        "submission.csv for task %s (%d bytes; head %d B + tail %d B):\n"
        "--- head ---\n%s\n--- [omitted %d bytes] ---\n%s",
        task_id, size, head, tail, head_str, size - head - tail, tail_str,
    )


def _inject_script_output(body, script_output: str) -> bytes:
    """If ``body`` is a JSON object, inject ``prejudgingScriptOutput`` into it."""
    if not script_output:
        return body if isinstance(body, (bytes, bytearray)) else body.encode("utf-8")

    try:
        body_str = body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body
        data = json.loads(body_str)
    except (ValueError, UnicodeDecodeError):
        return body if isinstance(body, (bytes, bytearray)) else body.encode("utf-8")

    if not isinstance(data, dict):
        return body if isinstance(body, (bytes, bytearray)) else body.encode("utf-8")

    data["prejudgingScriptOutput"] = script_output
    return json.dumps(data).encode("utf-8")


def _copy_response_headers(handler, source_headers, recompute_length: bool, body: bytes) -> None:
    """Copy headers from ``source_headers`` onto ``handler``.

    Strips ``Transfer-Encoding`` and ``Content-Encoding`` (Tornado writes its
    own). If ``recompute_length`` is True, the original ``Content-Length`` is
    dropped and replaced with the actual length of ``body``.
    """
    for name, value in source_headers.get_all():
        lower = name.lower()
        if lower in ("transfer-encoding", "content-encoding"):
            continue
        if recompute_length and lower == "content-length":
            continue
        handler.set_header(name, value)
    if recompute_length:
        handler.set_header("Content-Length", str(len(body)))


# ============================================================================
# App wiring
# ============================================================================


REQUIRED_ENV_VARS = (
    "JUDGE_BASE_URL",
    "ORGANIZATION_SLUG",
    "COMPETITION_SLUG",
    "JUPYTER_BASE_URL",
)


def validate_environment() -> None:
    missing = [v for v in REQUIRED_ENV_VARS if not os.environ.get(v)]
    if missing:
        raise ValueError(f"Missing required environment variables: {', '.join(missing)}")


def make_app() -> web.Application:
    return web.Application(
        [
            (r"/health", HealthHandler),
            (r"/cancel-submission", CancelSubmissionHandler),
            (r"/submission-status", SubmissionStatusHandler),
            (r"/task/([^/]+)/file-content", TaskFileContentHandler),
            (r"/(.*)", GenericProxyHandler),
        ],
        max_body_size=MAX_BODY_BYTES,
        max_buffer_size=MAX_BODY_BYTES,
    )


def _sweep_stale_prejudging_tempdirs() -> None:
    """Remove ``prejudging-*`` tempdirs left over from a prior proxy run.

    Each in-flight submission gets a ``tempfile.mkdtemp(prefix="prejudging-")``
    that the request cleans up on exit. If the proxy was killed mid-flight,
    those directories survive — on a tmpfs ``/tmp`` they cost RAM until the
    next reboot. Only one proxy instance owns this prefix at a time, so
    blanket-removing them on startup is safe.
    """
    tmp_root = Path(tempfile.gettempdir())
    removed = 0
    for stale in tmp_root.glob("prejudging-*"):
        try:
            shutil.rmtree(stale, ignore_errors=False)
            removed += 1
        except Exception as e:  # noqa: BLE001 — cleanup is best-effort
            logger.warning("Could not remove stale tempdir %s: %s", stale, e)
    if removed:
        logger.info("Removed %d stale prejudging tempdir(s) at startup", removed)


def _build_app_state() -> AppState:
    _sweep_stale_prejudging_tempdirs()
    cache_root = Path(os.environ.get("PROXY_CACHE_ROOT", str(DEFAULT_CACHE_ROOT)))
    bypass_cache = os.environ.get("PROXY_DISABLE_CACHE", "1").lower() in ("1", "true", "yes")
    session_bypass_key = os.environ.get("SESSION_WHITELIST_BYPASS_KEY", "")
    logger.info("Session bypass key loaded: %s", "yes" if session_bypass_key else "no")
    store = BackendTaskFileStore(
        judge_base_url=os.environ.get("JUDGE_BASE_URL", ""),
        bypass_key=session_bypass_key,
    )
    AppState.cache = TaskFileCache(
        root=cache_root,
        store=store,
        bypass_cache=bypass_cache,
    )
    settings = PrejudgingSettings(
        script_timeout_s=int(os.environ.get(
            "PROXY_PREJUDGING_TIMEOUT_S",
            PrejudgingSettings.script_timeout_s,
        )),
    )
    AppState.prejudger = Prejudger(
        cache=AppState.cache,
        resolver=TaskScriptResolver(cache=AppState.cache, settings=settings),
        predictor_helper_path=PREDICTOR_HELPER_PATH,
        settings=settings,
    )
    return AppState


def main() -> None:
    try:
        validate_environment()
    except ValueError as e:
        logger.critical("Environment validation failed: %s", e)
        sys.exit(1)

    httpclient.AsyncHTTPClient.configure(
        "tornado.simple_httpclient.SimpleAsyncHTTPClient",
        max_body_size=MAX_BODY_BYTES,
    )
    logger.info("Configured AsyncHTTPClient with max_body_size=%d", MAX_BODY_BYTES)

    _build_app_state()

    port = int(os.environ.get("PROXY_PORT", 9000))
    app = make_app()
    app.listen(port)

    logger.info("Submission proxy listening on port %d", port)
    logger.info("Forwarding to: %s", os.environ.get("JUDGE_BASE_URL"))
    logger.info("Organization: %s", os.environ.get("ORGANIZATION_SLUG"))
    logger.info("Competition: %s", os.environ.get("COMPETITION_SLUG"))
    logger.info("Cache root: %s", os.environ.get("PROXY_CACHE_ROOT", str(DEFAULT_CACHE_ROOT)))

    ioloop.IOLoop.current().start()


if __name__ == "__main__":
    main()
