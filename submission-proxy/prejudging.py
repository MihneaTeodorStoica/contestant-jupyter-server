from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import sandbox
import vram
from jupyter_client import JupyterClient
from task_files import TaskContext, TaskFileCache

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PrejudgingSettings:
    script_timeout_s: int = 300
    submission_size_limit_bytes: int = int(5e7)
    contestant_output_filename: str = "contestant_output"
    submission_filename: str = "submission.csv"
    test_data_filename: str = "test_data"
    train_data_filename: str = "train_data"
    prejudging_script_filename: str = "pre_judging_script"
    predictor_helper_filename: str = "predictor.py"

    vram_drain_threshold_mb: int = 256
    vram_drain_timeout_s: float = 30.0
    kernel_shutdown_timeout_s: float = 10.0

    sandbox_kill_grace_s: float = 2.0

    # Slack on top of script_timeout_s for the proxy-layer wall-clock budget
    # (file fetches, kernel teardown, VRAM drain, sandbox start, bundle io).
    proxy_staging_slack_s: float = 90.0


@dataclass
class PrejudgingResult:
    success: bool
    submission_bytes: Optional[bytes] = None
    script_output: str = ""
    error_message: Optional[str] = None
    script_was_run: bool = False
    extra_log: list = field(default_factory=list)
    pre_judging_script_sha256: Optional[str] = None

    @classmethod
    def passthrough(cls) -> "PrejudgingResult":
        return cls(success=True, submission_bytes=None, script_was_run=False)


@dataclass(frozen=True)
class TaskScripts:
    scorer_path: Optional[Path]


class TaskScriptResolver:
    def __init__(self, cache: TaskFileCache, settings: PrejudgingSettings) -> None:
        self._cache = cache
        self._settings = settings

    async def resolve(self, task: TaskContext) -> TaskScripts:
        scorer = await self._cache.get(task, self._settings.prejudging_script_filename)
        return TaskScripts(scorer_path=scorer)


class Prejudger:
    _DROP_ALL_CAPABILITIES_PREFIX = (
        "setpriv",
        "--bounding-set=-all",
        "--inh-caps=-all",
        "--no-new-privs",
        "--",
    )

    def __init__(
        self,
        cache: TaskFileCache,
        resolver: TaskScriptResolver,
        predictor_helper_path: Path,
        settings: Optional[PrejudgingSettings] = None,
        sandbox_limits: Optional[sandbox.SandboxLimits] = None,
    ) -> None:
        self._cache = cache
        self._resolver = resolver
        self._predictor_helper_path = predictor_helper_path
        self._settings = settings or PrejudgingSettings()
        self._sandbox_limits = sandbox_limits or sandbox.SandboxLimits()
        # PIDs of sandbox processes that ignored SIGKILL — typically D-state
        # tasks pinned in the nvidia driver. They still hold VRAM/CPU, so we
        # refuse new submissions until the kernel finally lets them die.
        # Written from executor threads, read from the event loop, so guarded
        # by a lock.
        self._zombie_pids: set[int] = set()
        self._zombie_lock = threading.Lock()

    @property
    def wall_clock_budget_s(self) -> float:
        """Total time the proxy should give a single submission end-to-end."""
        return self._settings.script_timeout_s + self._settings.proxy_staging_slack_s

    def is_degraded(self) -> bool:
        """True iff a prior sandbox is still pinned despite SIGKILL.

        Self-healing: every call sweeps tracked PIDs via ``kill(pid, 0)`` and
        drops any that have finally died, so the flag clears on its own once
        the kernel releases the zombies. Operator action (reboot) is only
        needed if the wedge persists indefinitely.
        """
        with self._zombie_lock:
            still_alive = {pid for pid in self._zombie_pids if _pid_alive(pid)}
            self._zombie_pids = still_alive
            return bool(still_alive)

    async def run(
        self,
        contestant_output: bytes,
        task: TaskContext,
        jupyter: Optional[JupyterClient],
        live_popens: Optional[list[subprocess.Popen]] = None,
    ) -> PrejudgingResult:
        """Run prejudging.

        ``live_popens`` is an external list onto which the sandbox and scorer
        Popen handles are appended as they start. The proxy's cancellation
        path SIGKILLs every entry to unblock the executor thread; pass
        ``None`` if cancellation isn't needed.
        """
        # Downloads run on Tornado's AsyncHTTPClient so cancellation
        # propagates to the socket — no thread-pool exhaustion when a
        # contestant cancels and re-submits repeatedly.
        scripts = await self._resolver.resolve(task)
        if scripts.scorer_path is None:
            logger.info("No scorer for task %s; passing submission through", task.task_id)
            return PrejudgingResult.passthrough()

        reset_failure = await self._reset_jupyter_state(jupyter)
        if reset_failure is not None:
            return reset_failure

        test_data = await self._cache.get(task, self._settings.test_data_filename)
        train_data = await self._cache.get(task, self._settings.train_data_filename)

        # The scorer subprocess is genuinely blocking, but its cancellation
        # path SIGKILLs the Popen via ``live_popens`` so the executor thread
        # is released promptly and does not leak.
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None,
            self._run_sandboxed_sync,
            contestant_output,
            scripts.scorer_path,
            test_data,
            train_data,
            task,
            live_popens,
        )
        scorer_bytes = scripts.scorer_path.read_bytes()
        result.pre_judging_script_sha256 = hashlib.sha256(scorer_bytes).hexdigest()
        return result

    async def _reset_jupyter_state(
        self, jupyter: Optional[JupyterClient],
    ) -> Optional[PrejudgingResult]:
        """Tear down the prior kernel and wait for its CUDA context to free.

        Returns ``None`` on success. Returns a failed ``PrejudgingResult`` if
        the GPU is still occupied past ``vram_drain_timeout_s`` — proceeding
        in that state has historically meant a half-loaded GPU and a wedged
        scorer 10 minutes later, so failing fast with a clear contestant-
        facing message is the right call.
        """
        if jupyter is None:
            return None
        try:
            await jupyter.delete_all_kernels()
        except Exception as e:  # noqa: BLE001 — cleanup must never fail submission
            logger.warning("Kernel cleanup failed; continuing: %s", e)

        # Wait for the kernel processes to actually exit before measuring VRAM;
        # otherwise the drain check races their teardown.
        try:
            await jupyter.wait_for_kernels_empty(
                timeout_s=self._settings.kernel_shutdown_timeout_s,
            )
        except Exception as e:  # noqa: BLE001 — same best-effort posture
            logger.warning("Kernel shutdown wait failed; continuing: %s", e)

        drained = await vram.wait_for_drain(
            threshold_mb=self._settings.vram_drain_threshold_mb,
            timeout_s=self._settings.vram_drain_timeout_s,
        )
        if not drained:
            return PrejudgingResult(
                success=False,
                error_message=(
                    "GPU memory from a prior session did not free within "
                    f"{self._settings.vram_drain_timeout_s:.0f}s. "
                    "Please retry in a moment; if it persists, contact an organizer."
                ),
                script_was_run=False,
            )
        return None

    def _run_sandboxed_sync(
        self,
        contestant_output: bytes,
        scorer_path: Path,
        test_data: Optional[Path],
        train_data: Optional[Path],
        task: TaskContext,
        live_popens: Optional[list[subprocess.Popen]],
    ) -> PrejudgingResult:
        with _RequestBundle() as bundle:
            self._stage_inputs(bundle, contestant_output, scorer_path, test_data, train_data)
            return self._execute(bundle, task, live_popens)

    def _stage_inputs(
        self,
        bundle: "_RequestBundle",
        contestant_output: bytes,
        scorer_path: Path,
        test_data: Optional[Path],
        train_data: Optional[Path],
    ) -> None:
        s = self._settings
        bundle.contestant_output_path.write_bytes(contestant_output)

        os.symlink(scorer_path, bundle.workdir / s.prejudging_script_filename)
        os.symlink(self._predictor_helper_path, bundle.workdir / s.predictor_helper_filename)

        for source, name in (
            (test_data, s.test_data_filename),
            (train_data, s.train_data_filename),
        ):
            if source is not None:
                os.symlink(source, bundle.workdir / name)

    def _execute(
        self,
        bundle: "_RequestBundle",
        task: TaskContext,
        live_popens: Optional[list[subprocess.Popen]],
    ) -> PrejudgingResult:
        s = self._settings
        logger.info("Starting sandbox + scorer for task %s", task.task_id)

        paths = sandbox.SandboxPaths(
            workdir=bundle.ipc_dir,
            contestant_output=bundle.contestant_output_path,
            train_data=self._symlink_target(bundle.workdir / s.train_data_filename),
            test_data=self._symlink_target(bundle.workdir / s.test_data_filename),
        )

        try:
            sandbox_proc = sandbox.start_predictor(
                paths,
                limits=self._sandbox_limits,
                log_dir=bundle.sandbox_log_dir,
            )
        except sandbox.SandboxStartupError as exc:
            logger.error("Failed to start sandbox: %s", exc)
            return PrejudgingResult(
                success=False,
                error_message=f"Failed to start sandbox: {exc}",
                script_was_run=False,
            )

        if live_popens is not None:
            live_popens.append(sandbox_proc)

        try:
            return self._run_scorer(bundle, task, sandbox_proc, live_popens)
        finally:
            self._reap_sandbox(sandbox_proc)
            self._log_sandbox_stderr_tail(bundle, task)

    def _run_scorer(
        self,
        bundle: "_RequestBundle",
        task: TaskContext,
        sandbox_proc: subprocess.Popen,
        live_popens: Optional[list[subprocess.Popen]],
    ) -> PrejudgingResult:
        s = self._settings

        # ``sys.executable`` is absolute so we can keep ``env`` minimal
        # (no PATH = no judge token leaking to the scorer).
        #
        # PYTHONPATH must point at the workdir explicitly: the scorer is
        # symlinked from the file cache, and CPython sets sys.path[0] from
        # realpath(argv[0]) — that resolves to the cache, not the workdir,
        # so the workdir-symlinked predictor.py would be unimportable
        # without this.
        #
        # stdout/stderr go to files, not pipes: a PIPE-backed scorer that
        # prints more than the ~64 KB pipe buffer total will block on write
        # because nothing drains the pipe until communicate() at exit, which
        # manifests as a clean script_timeout_s hang. Files have no such
        # ceiling.
        #
        # ``start_new_session=True`` puts the scorer in its own process group so
        # the proxy's cancel path (``os.killpg(os.getpgid(pid), SIGKILL)``)
        # targets only the scorer, not the proxy itself.
        stdout_path = bundle.scorer_log_dir / "scorer.stdout.log"
        stderr_path = bundle.scorer_log_dir / "scorer.stderr.log"
        stdout_file = open(stdout_path, "wb")
        stderr_file = open(stderr_path, "wb")
        scorer_argv = [
            *self._DROP_ALL_CAPABILITIES_PREFIX,
            sys.executable,
            s.prejudging_script_filename,
        ]
        try:
            scorer_proc = subprocess.Popen(
                scorer_argv,
                cwd=str(bundle.workdir),
                stdout=stdout_file,
                stderr=stderr_file,
                stdin=subprocess.DEVNULL,
                env={
                    "PYTHONPATH": str(bundle.workdir.resolve()),
                    "PREDICTOR_IPC_DIR": str(bundle.ipc_dir.resolve()),
                },
                start_new_session=True,
            )
            if live_popens is not None:
                live_popens.append(scorer_proc)

            # Watch both processes. If the sandbox crashes first the scorer
            # would otherwise spend EXCHANGE_TIMEOUT_S (60s) per remaining
            # exchange() call polling for an out.ready that will never appear
            # — a several-hundred-iteration scorer turns that into a multi-
            # minute hang. Detect a non-zero sandbox exit and short-circuit
            # with the sandbox's own stderr so the contestant sees the real
            # error.
            #
            # A *clean* sandbox exit (code 0) is normal: the scorer's
            # ``predictor.atexit`` fires ``done()`` on the way out, the
            # sandbox sees ``done.signal`` and exits — sometimes microseconds
            # before the scorer's interpreter finishes shutdown. Only flag
            # non-zero exits as crashes.
            timed_out = False
            sandbox_died = False
            sandbox_done = False
            deadline = time.monotonic() + s.script_timeout_s
            poll_s = 0.1
            while True:
                if scorer_proc.poll() is not None:
                    break
                if not sandbox_done and sandbox_proc.poll() is not None:
                    sandbox_done = True
                    if sandbox_proc.returncode != 0:
                        sandbox_died = True
                        scorer_proc.kill()
                        scorer_proc.wait()
                        break
                    # Clean exit via done.signal; keep waiting on the scorer.
                if time.monotonic() >= deadline:
                    timed_out = True
                    scorer_proc.kill()
                    scorer_proc.wait()
                    break
                time.sleep(poll_s)
            returncode = scorer_proc.returncode
        finally:
            stdout_file.close()
            stderr_file.close()

        stdout_b = stdout_path.read_bytes()
        stderr_b = stderr_path.read_bytes()

        if sandbox_died:
            stdout = stdout_b.decode("utf-8", errors="replace")
            sandbox_stderr = _read_sandbox_stderr(bundle)
            logger.warning(
                "Sandbox exited before scorer finished for task %s; sandbox stderr=%r",
                task.task_id, sandbox_stderr,
            )
            combined = stdout
            if sandbox_stderr:
                combined = (
                    f"{stdout}\n--- predictor stderr ---\n{sandbox_stderr}"
                    if stdout else sandbox_stderr
                )
            return PrejudgingResult(
                success=False,
                script_output=combined,
                error_message=(
                    f"Predictor sandbox exited (code {sandbox_proc.returncode}) "
                    "before the scorer finished — see predictor stderr for details."
                ),
                script_was_run=True,
            )

        if timed_out:
            stdout = stdout_b.decode("utf-8", errors="replace")
            stderr = stderr_b.decode("utf-8", errors="replace")
            logger.warning("Scorer timed out for task %s; stderr=%r", task.task_id, stderr)
            return PrejudgingResult(
                success=False,
                script_output=stdout,
                error_message=f"Prejudging script timed out after {s.script_timeout_s}s",
                script_was_run=True,
            )

        stdout = stdout_b.decode("utf-8", errors="replace") if stdout_b else ""
        stderr = stderr_b.decode("utf-8", errors="replace") if stderr_b else ""

        if stderr:
            logger.info("Scorer stderr for task %s:\n%s", task.task_id, stderr)

        if returncode != 0:
            logger.error(
                "Scorer for task %s exited with code %d", task.task_id, returncode
            )
            combined = stdout
            if stderr:
                combined = f"{stdout}\n--- stderr ---\n{stderr}" if stdout else stderr
            return PrejudgingResult(
                success=False,
                script_output=combined,
                error_message=f"Prejudging script failed with exit code {returncode}",
                script_was_run=True,
            )

        submission_path = bundle.workdir / s.submission_filename
        if not submission_path.exists():
            return PrejudgingResult(
                success=False,
                script_output=stdout,
                error_message=f"Prejudging script did not produce {s.submission_filename}",
                script_was_run=True,
            )

        submission_bytes = submission_path.read_bytes()
        if len(submission_bytes) > s.submission_size_limit_bytes:
            error = (
                f"Generated {s.submission_filename} is too large "
                f"({len(submission_bytes) / 1e6:.1f} MB; limit "
                f"{s.submission_size_limit_bytes / 1e6:.0f} MB)."
            )
            return PrejudgingResult(
                success=False,
                script_output=stdout + ("\n\n" + error if stdout else error),
                error_message=error,
                script_was_run=True,
            )

        logger.info(
            "Scorer for task %s produced %d-byte submission",
            task.task_id, len(submission_bytes),
        )
        return PrejudgingResult(
            success=True,
            submission_bytes=submission_bytes,
            script_output=stdout,
            script_was_run=True,
        )

    def _reap_sandbox(self, proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return

        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError) as exc:
            logger.debug("Sandbox already gone or unreapable: %s", exc)
            return

        try:
            proc.wait(timeout=self._settings.sandbox_kill_grace_s)
            return
        except subprocess.TimeoutExpired:
            pass

        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            return
        try:
            proc.wait(timeout=self._settings.sandbox_kill_grace_s)
        except subprocess.TimeoutExpired:
            logger.warning(
                "Sandbox %d ignored SIGKILL; marking host degraded until it dies",
                proc.pid,
            )
            with self._zombie_lock:
                self._zombie_pids.add(proc.pid)

    def _log_sandbox_stderr_tail(
        self,
        bundle: "_RequestBundle",
        task: TaskContext,
        head_bytes: int = 4096,
        tail_bytes: int = 8192,
    ) -> None:
        """Emit a bounded head+tail of the sandbox's stderr to the proxy logger.

        sandbox.stderr.log lives inside the request bundle and is removed by
        ``_RequestBundle.__exit__``. Without this, WARNING/ERROR lines from
        sandbox_main (e.g. ``PASSTHROUGH MODE: ...``, emitted at startup) are
        invisible to operators on successful runs. A tail-only view is not
        enough because response-counter spam from a long scorer can push the
        startup banner out, so we always include the head as well.
        """
        path = bundle.sandbox_log_dir / "sandbox.stderr.log"
        try:
            data = path.read_bytes()
        except OSError:
            return
        if not data:
            return

        full_size = len(data)
        if full_size <= head_bytes + tail_bytes:
            text = data.decode("utf-8", errors="replace")
            logger.info("Sandbox stderr for task %s:\n%s", task.task_id, text)
            return

        head = data[:head_bytes].decode("utf-8", errors="replace")
        tail = data[-tail_bytes:].decode("utf-8", errors="replace")
        omitted = full_size - head_bytes - tail_bytes
        logger.info(
            "Sandbox stderr for task %s (head %d B + tail %d B; %d B omitted):\n"
            "%s\n--- [omitted %d bytes] ---\n%s",
            task.task_id, head_bytes, tail_bytes, omitted, head, omitted, tail,
        )

    @staticmethod
    def _symlink_target(link: Path) -> Optional[Path]:
        if not link.is_symlink():
            return None
        target = Path(os.readlink(link))
        if not target.is_absolute():
            target = (link.parent / target).resolve()
        return target if target.exists() else None


_SANDBOX_STDERR_MAX_LINES = 5
_SANDBOX_STDERR_MAX_LINE_LEN = 256


def _pid_alive(pid: int) -> bool:
    """Cheap liveness probe — signal 0 doesn't deliver but does permission/exist check."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Process exists; we just can't signal it. Still alive from our POV.
        return True
    return True


def _read_sandbox_stderr(bundle: "_RequestBundle") -> str:
    """Return a bounded tail of the sandbox's stderr suitable for the contestant.

    Sandbox stderr is contestant-controlled and the sandbox has test_data
    bind-mounted, so a malicious submission can ``sys.stderr.write`` arbitrary
    bytes to exfiltrate it. We cap at the last ``_SANDBOX_STDERR_MAX_LINES``
    non-empty lines and truncate each line to ``_SANDBOX_STDERR_MAX_LINE_LEN``
    chars so the channel is too narrow for meaningful exfil while still
    surfacing a traceback's filename / source line / exception class.
    """
    path = bundle.sandbox_log_dir / "sandbox.stderr.log"
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    tail = lines[-_SANDBOX_STDERR_MAX_LINES:]
    capped = [
        ln if len(ln) <= _SANDBOX_STDERR_MAX_LINE_LEN
        else ln[:_SANDBOX_STDERR_MAX_LINE_LEN] + "…"
        for ln in tail
    ]
    return "\n".join(capped)


class _RequestBundle:
    def __init__(self) -> None:
        self._root: Optional[Path] = None

    @property
    def root(self) -> Path:
        assert self._root is not None, "_RequestBundle used outside its context"
        return self._root

    @property
    def workdir(self) -> Path:
        return self.root / "workdir"

    @property
    def ipc_dir(self) -> Path:
        return self.root / "ipc"

    @property
    def contestant_output_path(self) -> Path:
        return self.root / "contestant_output"

    @property
    def sandbox_log_dir(self) -> Path:
        return self.root / "sandbox-logs"

    @property
    def scorer_log_dir(self) -> Path:
        return self.root / "scorer-logs"

    def __enter__(self) -> "_RequestBundle":
        self._root = Path(tempfile.mkdtemp(prefix="prejudging-"))
        self.workdir.mkdir()
        self.ipc_dir.mkdir()
        self.scorer_log_dir.mkdir()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._root is None:
            return
        try:
            shutil.rmtree(self._root, ignore_errors=False)
        except Exception as e:  # noqa: BLE001 — cleanup is best-effort
            logger.warning("Failed to clean up bundle %s: %s", self._root, e)
