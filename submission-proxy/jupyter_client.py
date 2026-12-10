"""Async client for the Jupyter Server REST API used by the proxy.

The proxy talks to Jupyter for two distinct purposes:

* Fetching submitted notebook/output files referenced by the contestant's
  submission payload.
* Deleting all kernels before running the prejudging script so any VRAM held
  by the contestant's session is reclaimed.

Authentication is cookie-based (the same cookie the contestant's browser
sent), so callers pass the raw ``Cookie`` header through to each method.
"""

import asyncio
import json
import logging
import time
from http.cookies import SimpleCookie
from typing import List, Optional
from urllib.parse import quote

from tornado import httpclient

logger = logging.getLogger(__name__)

# 1GB request timeout matches the proxy's incoming body size limit.
DEFAULT_FILE_TIMEOUT_S = 120.0
DEFAULT_API_TIMEOUT_S = 10.0


class JupyterAuthError(Exception):
    """Raised when Jupyter responds with a redirect to login (auth failed)."""


class JupyterClient:
    """Thin wrapper around the Jupyter REST API.

    A new instance is normally created per request because the cookie is
    request-scoped. The underlying ``AsyncHTTPClient`` is a process-wide
    singleton inside Tornado, so there is no per-instance cost beyond holding
    a string.
    """

    _JUDGE_CONFIG_TIMEOUT_S = 30.0

    def __init__(self, base_url: str, cookie_header: str) -> None:
        self._base_url = base_url.rstrip("/") + "/"
        self._cookie_header = cookie_header
        self._http = httpclient.AsyncHTTPClient()

    # ------------------------------------------------------------------ files

    async def fetch_file(self, file_path: str) -> bytes:
        """Fetch the bytes of a file from the contestant's Jupyter workspace.

        Raises:
            ValueError: ``file_path`` is absolute or contains ``..``.
            JupyterAuthError: Jupyter redirected us to the login page.
            Exception: Any other transport or HTTP error.
        """
        # Jupyter normalizes ``..`` server-side, but the proxy should reject
        # traversal attempts up-front rather than trust the downstream.
        if file_path.startswith("/") or ".." in file_path.split("/"):
            raise ValueError(f"Refusing to fetch unsafe path: {file_path!r}")

        url = f"{self._base_url}files/{quote(file_path)}"
        logger.info("Fetching file from Jupyter: %s", file_path)
        try:
            response = await self._http.fetch(httpclient.HTTPRequest(
                url=url,
                method="GET",
                headers=self._auth_headers(),
                validate_cert=False,
                follow_redirects=False,
                request_timeout=DEFAULT_FILE_TIMEOUT_S,
            ))
        except httpclient.HTTPError as e:
            if e.code == 302:
                raise JupyterAuthError(
                    f"Failed to fetch '{file_path}' from Jupyter: redirected to login"
                ) from e
            raise Exception(
                f"Failed to fetch '{file_path}' from Jupyter (HTTP {e.code}): {e.message}"
            ) from e
        except Exception as e:
            raise Exception(
                f"Failed to fetch '{file_path}' from Jupyter: {e}"
            ) from e

        logger.info("Fetched %d bytes from Jupyter (%s)", len(response.body), file_path)
        return response.body

    async def fetch_judge_access_token(self) -> str:
        url = f"{self._base_url}judge-config"
        response = await self._http.fetch(httpclient.HTTPRequest(
            url=url,
            method="GET",
            headers=self._auth_headers(),
            validate_cert=False,
            follow_redirects=False,
            request_timeout=self._JUDGE_CONFIG_TIMEOUT_S,
        ))
        judge_config_text = response.body.decode("utf-8")
        judge_config = json.loads(judge_config_text)
        access_token = judge_config["accessToken"]
        if not access_token:
            raise JupyterAuthError("Jupyter has no logged-in contestant for this request")
        return access_token

    # ------------------------------------------------------------------ kernels

    async def list_kernel_ids(self) -> List[str]:
        """Return all kernel ids known to the Jupyter server.

        Returns an empty list on transport or auth failure (cleanup is
        best-effort and should never block submission).
        """
        url = f"{self._base_url}api/kernels"
        try:
            response = await self._http.fetch(httpclient.HTTPRequest(
                url=url,
                method="GET",
                headers=self._auth_headers(),
                validate_cert=False,
                follow_redirects=False,
                request_timeout=DEFAULT_API_TIMEOUT_S,
            ))
        except Exception as e:
            logger.warning("Failed to list Jupyter kernels: %s", e)
            return []

        try:
            payload = json.loads(response.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            logger.warning("Could not parse kernels list from Jupyter: %s", e)
            return []

        return [entry["id"] for entry in payload if isinstance(entry, dict) and "id" in entry]

    async def delete_kernel(self, kernel_id: str) -> bool:
        """Delete a single kernel. Returns True on success."""
        url = f"{self._base_url}api/kernels/{quote(kernel_id)}"
        try:
            await self._http.fetch(httpclient.HTTPRequest(
                url=url,
                method="DELETE",
                headers=self._auth_headers(state_changing=True),
                validate_cert=False,
                follow_redirects=False,
                request_timeout=DEFAULT_API_TIMEOUT_S,
                allow_nonstandard_methods=True,
            ))
            return True
        except Exception as e:
            logger.warning("Failed to delete kernel %s: %s", kernel_id, e)
            return False

    async def delete_all_kernels(self) -> int:
        """Delete every kernel the server knows about.

        Returns the number of kernels successfully deleted. Failures are
        logged and do not propagate; cleanup is best-effort.
        """
        kernel_ids = await self.list_kernel_ids()
        if not kernel_ids:
            return 0

        deleted = 0
        for kernel_id in kernel_ids:
            if await self.delete_kernel(kernel_id):
                deleted += 1
        logger.info("Deleted %d/%d Jupyter kernel(s)", deleted, len(kernel_ids))
        return deleted

    async def wait_for_kernels_empty(
        self,
        timeout_s: float,
        poll_interval_s: float = 0.25,
    ) -> bool:
        """Poll ``GET /api/kernels`` until empty or ``timeout_s`` elapses.

        DELETE returns 204 as soon as Jupyter accepts the shutdown request,
        but the kernel process — and its CUDA context — may live for several
        seconds afterward. Call this between ``delete_all_kernels`` and any
        GPU-sensitive work (e.g. VRAM drain checks) so we observe an actually
        empty kernel list before measuring.
        """
        deadline = time.monotonic() + timeout_s
        while True:
            kernel_ids = await self.list_kernel_ids()
            if not kernel_ids:
                return True
            if time.monotonic() >= deadline:
                logger.warning(
                    "Kernel shutdown timeout: %d kernel(s) still alive after %.1fs",
                    len(kernel_ids), timeout_s,
                )
                return False
            await asyncio.sleep(poll_interval_s)

    # ------------------------------------------------------------------ helpers

    def _auth_headers(self, *, state_changing: bool = False) -> dict:
        headers: dict = {}
        if self._cookie_header:
            headers["Cookie"] = self._cookie_header
        # Jupyter's tornado handlers reject state-changing requests (DELETE/POST/PUT)
        # without an _xsrf token. The browser sets _xsrf as a cookie; we echo it back
        # as X-XSRFToken so check_xsrf_cookie() accepts the request.
        if state_changing:
            xsrf = self._extract_xsrf()
            if xsrf:
                headers["X-XSRFToken"] = xsrf
        return headers

    def _extract_xsrf(self) -> Optional[str]:
        if not self._cookie_header:
            return None
        jar = SimpleCookie()
        try:
            jar.load(self._cookie_header)
        except Exception:  # noqa: BLE001 — malformed cookie header shouldn't crash cleanup
            return None
        morsel = jar.get("_xsrf")
        return morsel.value if morsel else None


def from_request_headers(base_url: str, request_headers) -> Optional[JupyterClient]:
    """Build a JupyterClient using the ``Cookie`` header of the active request.

    Returns ``None`` if no base URL is configured, signalling that callers
    should skip Jupyter interaction entirely.
    """
    if not base_url:
        return None
    cookie = request_headers.get("Cookie", "") if request_headers else ""
    return JupyterClient(base_url, cookie)
