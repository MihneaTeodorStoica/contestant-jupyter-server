from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

logger = logging.getLogger(__name__)


SANDBOX_BINARY = "nsjail"
PREDICTOR_FILENAME = "sandbox_main.py"
PREDICTOR_HOST_PATH = Path(__file__).parent / PREDICTOR_FILENAME

SANDBOX_ROOT = "/sandbox"
SANDBOX_WORKDIR = f"{SANDBOX_ROOT}/workdir"
SANDBOX_CONTESTANT_OUTPUT = f"{SANDBOX_ROOT}/contestant_output"
SANDBOX_TRAIN_DATA = f"{SANDBOX_ROOT}/train_data"
SANDBOX_TEST_DATA = f"{SANDBOX_ROOT}/test_data"
SANDBOX_PREDICTOR = f"{SANDBOX_ROOT}/{PREDICTOR_FILENAME}"

SANDBOX_UID = 99999
SANDBOX_GID = 99999

_RUNTIME_BINDS_RO = (
    "/usr",
    "/lib",
    "/lib64",
    "/etc/ssl/certs",
    # Bind-mount the host /proc rather than letting nsjail mount a fresh
    # procfs. Docker's overmounts on /proc (e.g. nvidia driver tmpfs at
    # /proc/driver/nvidia/params) prevent nsjail's mount() from
    # succeeding. The bind sidesteps that, and the kernel still enforces
    # PID-namespace filtering on the bind-mounted /proc — verified
    # empirically: a contestant in a fresh PID namespace only sees its
    # own PIDs (1, helpers, self) and cannot read `environ` of any of
    # them due to UID-based access control inside the user namespace.
    "/proc",
    # Character devices needed by anything that touches a CSPRNG at import
    # or unpickle time (cloudpickle.loads in particular uses ``secrets``
    # which opens /dev/urandom). Without these, ``cloudpickle.loads`` of
    # the contestant's submission raises ``RuntimeError: Unable to open
    # /dev/urandom`` and ``sandbox_main`` silently falls back to passthrough
    # — echoing the submission bytes for every exchange and producing an
    # all-zero submission.csv. /dev/null + /dev/zero are bound too because
    # plenty of library code assumes they exist and the surface area is
    # negligible.
    "/dev/urandom",
    "/dev/random",
    "/dev/null",
    "/dev/zero",
)


@dataclass(frozen=True)
class SandboxLimits:
    # Disabled: RLIMIT_AS caps *virtual* address space, which bears almost no
    # relation to real memory use, so it was never actually enforcing the
    # memory bound this comment used to claim. Measured on a contestant node,
    # a cv2-based submission reserves ~15.3 GB of VA at cloudpickle.loads()
    # while holding only ~44 MB RSS. The reservation also scales with host
    # core count (OpenCV/BLAS size thread-local arenas per CPU), so the old
    # 12 GB cap fit a 16-core dev box but not the 96-core contestant nodes —
    # cv2's native module loader does not check the failed mmap and derefs it,
    # killing the interpreter with SIGSEGV before any traceback is printed.
    # Real memory is bounded by the proxy container's cgroup limit instead
    # (see docker-compose.yml / contestant-compose.yml.j2).
    #
    # memory_gb: int = 12
    nproc: int = 64
    fsize_gb: int = 5


@dataclass(frozen=True)
class SandboxPaths:
    workdir: Path
    contestant_output: Path
    train_data: Path | None = None
    test_data: Path | None = None
    extra_ro: Sequence[Path] = field(default_factory=tuple)


class SandboxStartupError(RuntimeError):
    pass


def _gpu_device_nodes() -> list[Path]:
    dev = Path("/dev")
    if not dev.exists():
        return []
    return sorted(p for p in dev.iterdir() if p.name.startswith("nvidia"))


def _build_argv(paths: SandboxPaths, limits: SandboxLimits) -> list[str]:
    # Resolve to an absolute path so the subprocess can launch with
    # ``env={}`` — without PATH set, exec(2) won't search and the bare
    # name "nsjail" raises FileNotFoundError.
    nsjail_path = shutil.which(SANDBOX_BINARY)
    if nsjail_path is None:
        raise SandboxStartupError(
            f"{SANDBOX_BINARY} not found on PATH; install it in the proxy image"
        )
    if not PREDICTOR_HOST_PATH.exists():
        raise SandboxStartupError(
            f"predictor entry point missing at {PREDICTOR_HOST_PATH}"
        )

    # nsjail 3.6 enables every namespace (incl. cgroup) by default and only
    # exposes --disable_clone_new* opt-outs. We disable cgroup because
    # CLONE_NEWCGROUP is rejected by the docker host seccomp profile here;
    # the rest stay on.
    argv: list[str] = [
        nsjail_path,
        "--mode", "o",
        "--quiet",
        "--disable_clone_newcgroup",
        "--disable_proc",
        "--user", str(SANDBOX_UID),
        "--group", str(SANDBOX_GID),
        "--env", "PATH=/usr/local/bin:/usr/bin:/bin",
        "--env", f"HOME={SANDBOX_ROOT}",
        "--env", "PYTHONDONTWRITEBYTECODE=1",
        "--cwd", SANDBOX_ROOT,
        # "max" (= inherit the hard limit, i.e. unlimited here) rather than
        # omitting the flag: nsjail's own default is 4 GB, which would segfault
        # cv2 submissions even harder than the old 12 GB. See SandboxLimits.
        "--rlimit_as", "max",
        "--rlimit_nproc", str(limits.nproc),
        "--rlimit_fsize", str(limits.fsize_gb * 1024),
        "--rlimit_cpu", "soft",
        "--rlimit_nofile", "1024",
    ]

    for path in _RUNTIME_BINDS_RO:
        if Path(path).exists():
            argv += ["--bindmount_ro", f"{path}:{path}"]

    for node in _gpu_device_nodes():
        argv += ["--bindmount_ro", f"{node}:{node}"]

    argv += ["--bindmount_ro", f"{paths.contestant_output}:{SANDBOX_CONTESTANT_OUTPUT}"]
    if paths.train_data is not None:
        argv += ["--bindmount_ro", f"{paths.train_data}:{SANDBOX_TRAIN_DATA}"]
    if paths.test_data is not None:
        argv += ["--bindmount_ro", f"{paths.test_data}:{SANDBOX_TEST_DATA}"]
    for extra in paths.extra_ro:
        argv += ["--bindmount_ro", f"{extra}:{SANDBOX_ROOT}/{extra.name}"]

    argv += ["--bindmount_ro", f"{PREDICTOR_HOST_PATH}:{SANDBOX_PREDICTOR}"]
    argv += ["--bindmount", f"{paths.workdir}:{SANDBOX_WORKDIR}"]
    argv += ["--", "/usr/local/bin/python3", "-u", SANDBOX_PREDICTOR]
    return argv


def start_predictor(
    paths: SandboxPaths,
    *,
    limits: SandboxLimits | None = None,
    log_dir: Path | None = None,
) -> subprocess.Popen:
    limits = limits or SandboxLimits()
    argv = _build_argv(paths, limits)

    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        stdout = open(log_dir / "sandbox.stdout.log", "wb")
        stderr = open(log_dir / "sandbox.stderr.log", "wb")
    else:
        stdout = subprocess.DEVNULL
        stderr = subprocess.DEVNULL

    logger.info("Starting nsjail predictor: %s", " ".join(argv))
    return subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        env={},
        start_new_session=True,
        close_fds=True,
    )
