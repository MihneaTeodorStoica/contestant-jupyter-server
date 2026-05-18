"""Predictor entry point that runs inside the nsjail sandbox.

Auto-detects mode at startup: cloudpickle.loads(contestant_output) succeeds
and yields a callable -> model mode; otherwise -> passthrough (each
exchange returns the raw bytes verbatim). The detection runs inside the
sandbox so a malicious pickle never executes in the proxy.
"""

import io
import logging
import pathlib
import sys
import time

import cloudpickle
import numpy as np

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
        # Passthrough silently echoes ``raw`` for every exchange. For a
        # prejudging run that's a catastrophic outcome (scorer gets the
        # contestant's submission.pkl bytes back instead of model output,
        # decode raises, scorer writes zeros, contestant gets a useless
        # all-zero CSV). Scream so operators see this in proxy logs.
        logger.warning(
            "PASSTHROUGH MODE: cloudpickle.loads failed (%s: %s). "
            "Every exchange will echo the raw submission bytes — the scorer "
            "will see undecodable pickle blobs and write zeros for every row. "
            "Fix the underlying load failure (often: missing /dev/urandom, "
            "missing import, torch version mismatch).",
            type(exc).__name__, exc,
        )
        return raw, None

    if not callable(obj):
        logger.warning(
            "PASSTHROUGH MODE: cloudpickle decoded but result is not callable "
            "(got %s). Every exchange will echo raw submission bytes.",
            type(obj).__name__,
        )
        return raw, None

    logger.info("cloudpickle loaded a callable %s; model mode", type(obj).__name__)
    return raw, obj


_RESPONSE_LOG_EVERY = 100  # log first call + every Nth after that
_response_count = 0


def _log_response(response: bytes) -> None:
    """Log a one-line summary of a contestant response.

    Logs the first call and every ``_RESPONSE_LOG_EVERY`` after that, so the
    output is bounded but still covers all three subtasks across a typical
    scorer run. Goal: spot "everyone gets identical zeros" early — if min/max
    of a returned ndarray are tiny we know the model collapsed, vs. an IPC
    issue where the response bytes would look wrong (zero-length, missing
    NumPy magic header, undecodable, etc.).
    """
    global _response_count
    _response_count += 1
    if _response_count != 1 and _response_count % _RESPONSE_LOG_EVERY != 0:
        return

    size = len(response)
    head = response[:16].hex()
    # Only attempt np.load if the bytes look like an actual NumPy file. With
    # allow_pickle=True, np.load on a non-NumPy blob silently falls back to
    # pickle.load — which executes the pickle's __reduce__ code, can trigger
    # C-level crashes on partially-reconstructable torch tensors, and is a
    # generally bad idea inside a diagnostic logger.
    if response[:6] != b"\x93NUMPY":
        logger.info(
            "response #%d: %d bytes, head=%s, <not NumPy magic — skipped decode>",
            _response_count, size, head,
        )
        return

    summary = ""
    try:
        decoded = np.load(io.BytesIO(response), allow_pickle=True).item()
    except Exception as e:  # noqa: BLE001
        logger.info(
            "response #%d: %d bytes, head=%s, <decode failed: %s: %s>",
            _response_count, size, head, type(e).__name__, e,
        )
        return

    if isinstance(decoded, dict):
        parts = []
        for k, v in decoded.items():
            if isinstance(v, np.ndarray):
                parts.append(
                    f"{k!r}=ndarray(shape={v.shape}, dtype={v.dtype}, "
                    f"min={float(v.min()):.4g}, max={float(v.max()):.4g}, "
                    f"mean={float(v.mean()):.4g})"
                )
            else:
                parts.append(f"{k!r}={v!r}")
        summary = ", ".join(parts)
    else:
        summary = repr(decoded)

    logger.info(
        "response #%d: %d bytes, head=%s, content={%s}",
        _response_count, size, head, summary,
    )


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

    _log_response(response)
    (WORKDIR / "out").write_bytes(response)
    del response
    (WORKDIR / "out.ready").touch()


def main() -> None:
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
