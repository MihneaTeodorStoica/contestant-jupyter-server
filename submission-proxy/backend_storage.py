"""Backend HTTP client for task files.

Replaces the previous direct-S3 download path. Files are pulled from the
competition backend's task-file endpoint
(``GET /organization/.../competition/.../task/.../file?filecategory=...``)
authenticated as the contestant (auth headers passed through) plus the
session-whitelist bypass key, which the backend treats as a
privilege-escalation key for ``test_data`` and ``pre_judging_script`` while
the competition is live.
"""

import logging
import os
import tempfile
from pathlib import Path
from typing import Mapping, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

_DOWNLOAD_CHUNK_BYTES = 1 << 16
_BYPASS_KEY_HEADER = "X-Session-Whitelist-Bypass-Key"
# Cloudflare's bot-rule on the demo backend rejects requests whose User-Agent
# starts with ``Python-urllib`` (error 1010). Override with the same UA family
# Tornado uses for the submission-forward path, which is already allowlisted.
_USER_AGENT = "nitro-submission-proxy/1.0"


class BackendTaskFileStore:
    """Downloads task files from the competition backend by file category."""

    def __init__(self, judge_base_url: str, bypass_key: Optional[str]) -> None:
        self._base_url = judge_base_url.rstrip("/")
        self._bypass_key = bypass_key

    def download_to(
        self,
        org_slug: str,
        comp_slug: str,
        task_id: str,
        file_category: str,
        destination: Path,
        auth_headers: Optional[Mapping[str, str]] = None,
    ) -> None:
        """Download the file with ``file_category`` to ``destination`` atomically.

        Writes to a sibling temp file and renames on success so a partial
        download never leaves a half-written file at ``destination``.

        Raises:
            FileNotFoundError: backend returned 404 (no such file/category).
            Exception: any other HTTP/transport error.
        """
        url = self._build_url(org_slug, comp_slug, task_id, file_category)
        request = Request(url, method="GET")
        request.add_header("User-Agent", _USER_AGENT)
        if auth_headers:
            for name, value in auth_headers.items():
                request.add_header(name, value)
        if self._bypass_key:
            request.add_header(_BYPASS_KEY_HEADER, self._bypass_key)

        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)[1])

        bytes_written = 0
        content_type = ""
        status = -1
        try:
            with urlopen(request) as response:
                status = response.status
                content_type = response.headers.get("Content-Type", "")
                with open(tmp, "wb") as fh:
                    while True:
                        chunk = response.read(_DOWNLOAD_CHUNK_BYTES)
                        if not chunk:
                            break
                        fh.write(chunk)
                        bytes_written += len(chunk)
        except HTTPError as exc:
            tmp.unlink(missing_ok=True)
            if exc.code == 404:
                raise FileNotFoundError(f"Task file not found: {url}") from exc
            raise Exception(f"Failed to download {url}: HTTP {exc.code} {exc.reason}") from exc
        except URLError as exc:
            tmp.unlink(missing_ok=True)
            raise Exception(f"Failed to download {url}: {exc.reason}") from exc
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

        os.replace(tmp, destination)
        logger.info(
            "Downloaded %s/%s/%s/%s -> %s (status=%d, content-type=%r, %d bytes)",
            org_slug, comp_slug, task_id, file_category, destination,
            status, content_type, bytes_written,
        )

    def _build_url(self, org_slug: str, comp_slug: str, task_id: str, file_category: str) -> str:
        path = (
            f"/organization/{quote(org_slug, safe='')}"
            f"/competition/{quote(comp_slug, safe='')}"
            f"/task/{quote(task_id, safe='')}/file"
        )
        query = urlencode({"file_category": file_category})
        return f"{self._base_url}{path}?{query}"
