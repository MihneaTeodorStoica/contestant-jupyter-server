"""On-disk cache for per-task files fetched from the competition backend.

Cached files at ``<root>/<task_id>/<filename>`` survive across requests so a
50 MB train_data isn't re-downloaded per submission. There's no out-of-band
invalidation: in production the operator restarts the container to force a
refresh after backend contents change.

For tests we set ``PROXY_DISABLE_CACHE=1`` so that re-using task ids across
runs (with different files in the backend) doesn't serve stale content.
"""

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

from backend_storage import BackendTaskFileStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TaskContext:
    org_slug: str
    comp_slug: str
    task_id: str


class TaskFileCache:
    def __init__(
        self,
        root: Path,
        store: BackendTaskFileStore,
        *,
        bypass_cache: bool = False,
    ) -> None:
        self._root = root
        self._store = store
        self._bypass_cache = bypass_cache
        self._root.mkdir(parents=True, exist_ok=True)

    def path_for(self, ctx: TaskContext, filename: str) -> Path:
        return self._root / ctx.task_id / filename

    def get(
        self,
        ctx: TaskContext,
        filename: str,
        auth_headers: Optional[Mapping[str, str]] = None,
    ) -> Optional[Path]:
        final = self.path_for(ctx, filename)

        if final.exists():
            if not self._bypass_cache:
                logger.debug("Cache hit: %s", final)
                return final
            try:
                final.chmod(0o600)
                final.unlink()
            except OSError:
                pass

        try:
            self._store.download_to(
                ctx.org_slug,
                ctx.comp_slug,
                ctx.task_id,
                filename,
                final,
                auth_headers=auth_headers,
            )
        except FileNotFoundError:
            logger.info("Task file not present in backend: %s/%s/%s/%s",
                        ctx.org_slug, ctx.comp_slug, ctx.task_id, filename)
            return None

        os.chmod(final, 0o444)
        logger.info("Fetched %s for task %s", filename, ctx.task_id)
        return final
