"""Predictor entry point that runs inside the nsjail sandbox.

Auto-detects mode at startup: cloudpickle.loads(contestant_output) succeeds
and yields a callable -> model mode; otherwise -> passthrough (each
exchange returns the raw bytes verbatim). The detection runs inside the
sandbox so a malicious pickle never executes in the proxy.
"""

import logging
import pathlib
import sys
import time

import cloudpickle

WORKDIR = pathlib.Path("workdir")
POLL_S = 0.001

logging.basicConfig(
    level=logging.INFO,
    format="[sandbox] %(asctime)s %(levelname)s %(message)s",
    handlers=[logging.StreamHandler(sys.stderr)],
)
logger = logging.getLogger("sandbox_main")


def _load_contestant() -> tuple[bytes, "object | None"]:
    raw = pathlib.Path("contestant_output").read_bytes()
    try:
        obj = cloudpickle.loads(raw)
    except Exception as exc:  # noqa: BLE001
        logger.info("contestant_output is not a cloudpickle (%s); passthrough mode", exc)
        return raw, None

    if not callable(obj):
        logger.info("cloudpickle decoded but result is not callable; passthrough mode")
        return raw, None

    logger.info("cloudpickle loaded a callable %s; model mode", type(obj).__name__)
    return raw, obj


def _wait_for_request() -> bool:
    done = WORKDIR / "done.signal"
    request = WORKDIR / "in.ready"
    while True:
        if done.exists():
            return False
        if request.exists():
            return True
        time.sleep(POLL_S)


def _handle_request(callable_obj, raw_bytes: bytes) -> None:
    data = (WORKDIR / "in").read_bytes()
    (WORKDIR / "in.ready").unlink()

    if callable_obj is not None:
        response = callable_obj(data)
        if not isinstance(response, (bytes, bytearray)):
            raise TypeError(
                f"contestant callable returned {type(response).__name__}; expected bytes"
            )
    else:
        response = raw_bytes

    (WORKDIR / "out").write_bytes(response)
    del response
    (WORKDIR / "out.ready").touch()


_IPC_FILES = ("in", "in.ready", "out", "out.ready", "done.signal")


def _wipe_ipc() -> None:
    for name in _IPC_FILES:
        try:
            (WORKDIR / name).unlink()
        except FileNotFoundError:
            pass


def main() -> None:
    _wipe_ipc()
    raw_bytes, callable_obj = _load_contestant()

    while _wait_for_request():
        try:
            _handle_request(callable_obj, raw_bytes)
        except Exception:
            # Don't write out.ready: the scorer's exchange() will time out
            # and surface a clean failure on the proxy side.
            logger.exception("predictor failed handling a request; exiting")
            raise

    logger.info("done.signal received; exiting cleanly")


if __name__ == "__main__":
    main()
