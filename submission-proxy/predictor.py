"""Scorer-side helper. Imported by ``pre_judging_script`` from the workdir.

Every file op uses ``O_NOFOLLOW`` and ``os.lstat`` because the contestant's
sandboxed code shares this workdir (rw bind-mount). A symlink they plant at
``out -> /home/proxy/.aws/credentials`` would otherwise be followed by the
host-side scorer and exfiltrate proxy secrets via submission.csv.
"""

import atexit
import logging
import os
import pathlib
import stat
import time

WORKDIR = pathlib.Path(".")
POLL_S = 0.001
EXCHANGE_TIMEOUT_S = 60.0

logger = logging.getLogger(__name__)


_IPC_FILES = ("in", "in.ready", "out", "out.ready")


def _wipe_ipc() -> None:
    for name in _IPC_FILES:
        try:
            os.unlink(str(WORKDIR / name))
        except FileNotFoundError:
            pass


_wipe_ipc()


def _open_write_nofollow(name: str) -> int:
    return os.open(
        str(WORKDIR / name),
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
        0o600,
    )


def _open_read_nofollow(name: str) -> int:
    return os.open(str(WORKDIR / name), os.O_RDONLY | os.O_NOFOLLOW)


def _safe_write(name: str, data: bytes) -> None:
    fd = _open_write_nofollow(name)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
    finally:
        os.close(fd)


def _safe_read(name: str) -> bytes:
    fd = _open_read_nofollow(name)
    try:
        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _touch_safe(name: str) -> None:
    os.close(_open_write_nofollow(name))


def _is_regular_file(name: str) -> bool:
    try:
        st = os.lstat(str(WORKDIR / name))
    except FileNotFoundError:
        return False
    return stat.S_ISREG(st.st_mode)


def _unlink_safe(name: str) -> None:
    try:
        os.unlink(str(WORKDIR / name))
    except FileNotFoundError:
        pass


def exchange(data: bytes) -> bytes:
    _safe_write("in", data)
    _touch_safe("in.ready")

    deadline = time.monotonic() + EXCHANGE_TIMEOUT_S
    while not _is_regular_file("out.ready"):
        if time.monotonic() > deadline:
            raise RuntimeError(
                f"predictor sandbox did not respond within {EXCHANGE_TIMEOUT_S:.0f}s"
            )
        time.sleep(POLL_S)

    if not _is_regular_file("out"):
        raise RuntimeError("predictor produced a non-regular 'out' (symlink rejected)")

    result = _safe_read("out")
    _unlink_safe("out.ready")
    return result


def done() -> None:
    try:
        _touch_safe("done.signal")
    except OSError as exc:
        logger.debug("done() failed to write done.signal (%s); proxy will reap", exc)


atexit.register(done)
