"""S3 storage access.

Wraps the boto3 client and exposes a single function that streams an object
to a destination path. Streaming (rather than reading into memory) keeps large
test/train data files off the heap; the destination path is the only artefact.
"""

import logging
import os
import tempfile
from pathlib import Path
from typing import Optional

import boto3
from botocore.client import Config

from secrets_loader import load_secret

logger = logging.getLogger(__name__)


class S3Settings:
    """Read-once view of the env-derived S3 configuration.

    Held as a class rather than a free function so callers can construct one
    instance and reuse the resulting client for the lifetime of the process.
    """

    def __init__(self) -> None:
        self.endpoint_url: str = os.environ.get("S3_URL", "").rstrip("/")
        self.bucket: str = os.environ.get("S3_BUCKET", "")
        self.access_key_id: str = os.environ.get("S3_ACCESS_KEY_ID", "")
        self.secret_access_key: str = load_secret(
            "S3_ACCESS_KEY_FILE", "S3_SECRET_ACCESS_KEY"
        ) or ""

        if not self.bucket:
            raise ValueError("S3_BUCKET must be set")


class S3ObjectStore:
    """Downloads task files from S3 by ``(org, comp, task_id, filename)`` key."""

    def __init__(self, settings: Optional[S3Settings] = None) -> None:
        self._settings = settings or S3Settings()
        self._client = boto3.client(
            "s3",
            endpoint_url=self._settings.endpoint_url,
            aws_access_key_id=self._settings.access_key_id,
            aws_secret_access_key=self._settings.secret_access_key,
            config=Config(signature_version="s3v4"),
            region_name="auto",
        )

    def build_key(self, org_slug: str, comp_slug: str, task_id: str, filename: str) -> str:
        """Return the canonical S3 key for a task file."""
        return f"{org_slug}/{comp_slug}/{task_id}/{filename}"

    def download_to(self, key: str, destination: Path) -> None:
        """Download ``key`` to ``destination`` atomically.

        Writes to a sibling temp file in ``destination.parent`` and renames into
        place on success. A partial download never produces a half-written file
        at ``destination``.

        Raises:
            FileNotFoundError: ``key`` does not exist in the bucket.
            Exception: any other S3 error, with key context attached.
        """
        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)[1])

        try:
            self._client.download_file(self._settings.bucket, key, str(tmp))
        except self._client.exceptions.NoSuchKey:
            tmp.unlink(missing_ok=True)
            raise FileNotFoundError(f"S3 object not found: {key}")
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            # boto3 raises ClientError for 404 in many configurations rather than NoSuchKey.
            if _is_not_found(exc):
                raise FileNotFoundError(f"S3 object not found: {key}") from exc
            raise Exception(f"Failed to download {key} from S3: {exc}") from exc

        os.replace(tmp, destination)
        logger.info("Downloaded %s from S3 to %s", key, destination)


def _is_not_found(exc: Exception) -> bool:
    """True if ``exc`` represents an S3 404 / missing key.

    botocore raises ``ClientError`` for missing keys with the HTTP status
    encoded in ``exc.response``; we look at both the error code and the raw
    status because different S3-compatible backends populate one or the other.
    """
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return False

    error_code = response.get("Error", {}).get("Code")
    if error_code in ("NoSuchKey", "404", "NotFound"):
        return True

    status_code = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return status_code == 404
