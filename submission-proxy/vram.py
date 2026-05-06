"""GPU VRAM observation helpers backed by ``nvidia-smi``.

VRAM allocations are owned by CUDA contexts, which are owned by processes.
The driver has no API for "free another process's allocations", so the only
way to reclaim VRAM held by a contestant kernel is to terminate the kernel
and wait for the OS to reclaim its CUDA context. This module provides the
*observation* side of that flow: callers (in :mod:`prejudging`) terminate
kernels via the Jupyter API, then call :func:`wait_for_drain` here to confirm
that VRAM has actually returned to the free pool before launching the
prejudging script.

If ``nvidia-smi`` is missing or fails (no GPU on this host, broken driver),
:func:`wait_for_drain` returns ``True`` immediately so callers do not block.
"""

import asyncio
import logging
import shutil
import subprocess
from dataclasses import dataclass
from typing import List, Optional

logger = logging.getLogger(__name__)

NVIDIA_SMI_TIMEOUT_S = 5.0


@dataclass(frozen=True)
class VramSample:
    """VRAM usage in MB for each visible GPU at a point in time."""

    per_gpu_used_mb: List[int]

    @property
    def max_used_mb(self) -> int:
        return max(self.per_gpu_used_mb) if self.per_gpu_used_mb else 0

    @property
    def total_used_mb(self) -> int:
        return sum(self.per_gpu_used_mb)


def sample_used_mb() -> Optional[VramSample]:
    """Return current VRAM usage per GPU, or ``None`` if nvidia-smi is unavailable.

    ``None`` indicates the host has no functioning NVIDIA stack; callers should
    treat that as "drain already complete" rather than as an error.
    """
    if shutil.which("nvidia-smi") is None:
        return None

    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=NVIDIA_SMI_TIMEOUT_S,
            check=True,
        )
    except (subprocess.SubprocessError, FileNotFoundError) as e:
        logger.debug("nvidia-smi failed: %s", e)
        return None

    used = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            used.append(int(line))
        except ValueError:
            logger.debug("Unparseable nvidia-smi line: %r", line)

    if not used:
        return None

    return VramSample(per_gpu_used_mb=used)


async def wait_for_drain(
    threshold_mb: int = 256,
    timeout_s: float = 5.0,
    poll_interval_s: float = 0.25,
) -> bool:
    """Poll until per-GPU VRAM usage drops below ``threshold_mb``.

    Args:
        threshold_mb: Per-GPU "drained" threshold; usage at or below this is
            considered acceptable for launching the prejudging script.
        timeout_s: Hard ceiling on how long to wait. The function returns
            ``False`` on timeout but the caller should still proceed with
            prejudging — a stuck driver is not a reason to fail submission.
        poll_interval_s: Time between polls.

    Returns:
        ``True`` if VRAM drained (or nvidia-smi is unavailable). ``False`` if
        the timeout elapsed first.
    """
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout_s

    while True:
        sample = sample_used_mb()
        if sample is None:
            return True
        if sample.max_used_mb <= threshold_mb:
            logger.info(
                "VRAM drained: max=%d MB across %d GPU(s) (threshold %d MB)",
                sample.max_used_mb, len(sample.per_gpu_used_mb), threshold_mb,
            )
            return True

        if loop.time() >= deadline:
            logger.warning(
                "VRAM drain timeout: max=%d MB still in use after %.1fs (threshold %d MB)",
                sample.max_used_mb, timeout_s, threshold_mb,
            )
            return False

        await asyncio.sleep(poll_interval_s)
