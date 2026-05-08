from __future__ import annotations

import asyncio
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional

import sandbox
import vram
from jupyter_client import JupyterClient
from task_files import TaskContext, TaskFileCache

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PrejudgingSettings:
    script_timeout_s: int = 120
    submission_size_limit_bytes: int = int(5e7)
    contestant_output_filename: str = "contestant_output"
    submission_filename: str = "submission.csv"
    test_data_filename: str = "test_data"
    train_data_filename: str = "train_data"
    prejudging_script_filename: str = "pre_judging_script"
    predictor_helper_filename: str = "predictor.py"

    vram_drain_threshold_mb: int = 256
    vram_drain_timeout_s: float = 5.0

    sandbox_kill_grace_s: float = 2.0


@dataclass
class PrejudgingResult:
    success: bool
    submission_bytes: Optional[bytes] = None
    script_output: str = ""
    error_message: Optional[str] = None
    script_was_run: bool = False
    extra_log: list = field(default_factory=list)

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

    def resolve(
        self,
        task: TaskContext,
        auth_headers: Optional[Mapping[str, str]] = None,
    ) -> TaskScripts:
        scorer = self._cache.get(
            task, self._settings.prejudging_script_filename, auth_headers=auth_headers,
        )
        return TaskScripts(scorer_path=scorer)


class Prejudger:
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

    async def run(
        self,
        contestant_output: bytes,
        task: TaskContext,
        jupyter: Optional[JupyterClient],
        auth_headers: Optional[Mapping[str, str]] = None,
    ) -> PrejudgingResult:
        await self._reset_jupyter_state(jupyter)

        scripts = self._resolver.resolve(task, auth_headers=auth_headers)
        if scripts.scorer_path is None:
            logger.info("No scorer for task %s; passing submission through", task.task_id)
            return PrejudgingResult.passthrough()

        test_data = self._cache.get(task, self._settings.test_data_filename, auth_headers=auth_headers)
        train_data = self._cache.get(task, self._settings.train_data_filename, auth_headers=auth_headers)

        return await asyncio.get_event_loop().run_in_executor(
            None,
            self._run_sandboxed_sync,
            contestant_output,
            scripts.scorer_path,
            test_data,
            train_data,
            task,
        )

    async def _reset_jupyter_state(self, jupyter: Optional[JupyterClient]) -> None:
        if jupyter is None:
            return
        try:
            await jupyter.delete_all_kernels()
        except Exception as e:  # noqa: BLE001 — cleanup must never fail submission
            logger.warning("Kernel cleanup failed; continuing: %s", e)

        await vram.wait_for_drain(
            threshold_mb=self._settings.vram_drain_threshold_mb,
            timeout_s=self._settings.vram_drain_timeout_s,
        )

    def _run_sandboxed_sync(
        self,
        contestant_output: bytes,
        scorer_path: Path,
        test_data: Optional[Path],
        train_data: Optional[Path],
        task: TaskContext,
    ) -> PrejudgingResult:
        with _RequestBundle() as bundle:
            self._stage_inputs(bundle, contestant_output, scorer_path, test_data, train_data)
            return self._execute(bundle, task)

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

    def _execute(self, bundle: "_RequestBundle", task: TaskContext) -> PrejudgingResult:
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

        try:
            return self._run_scorer(bundle, task)
        finally:
            self._reap_sandbox(sandbox_proc)

    def _run_scorer(self, bundle: "_RequestBundle", task: TaskContext) -> PrejudgingResult:
        s = self._settings

        try:
            # ``sys.executable`` is absolute so we can keep ``env`` minimal
            # (no PATH = no judge token leaking to the scorer).
            #
            # PYTHONPATH must point at the workdir explicitly: the scorer is
            # symlinked from the file cache, and CPython sets sys.path[0] from
            # realpath(argv[0]) — that resolves to the cache, not the workdir,
            # so the workdir-symlinked predictor.py would be unimportable
            # without this.
            completed = subprocess.run(
                [sys.executable, s.prejudging_script_filename],
                cwd=str(bundle.workdir),
                capture_output=True,
                timeout=s.script_timeout_s,
                env={
                    "PYTHONPATH": str(bundle.workdir.resolve()),
                    "PREDICTOR_IPC_DIR": str(bundle.ipc_dir.resolve()),
                },
            )
        except subprocess.TimeoutExpired as e:
            stdout = (e.stdout or b"").decode("utf-8", errors="replace")
            stderr = (e.stderr or b"").decode("utf-8", errors="replace")
            logger.warning("Scorer timed out for task %s; stderr=%r", task.task_id, stderr)
            return PrejudgingResult(
                success=False,
                script_output=stdout,
                error_message=f"Prejudging script timed out after {s.script_timeout_s}s",
                script_was_run=True,
            )

        stdout = completed.stdout.decode("utf-8", errors="replace") if completed.stdout else ""
        stderr = completed.stderr.decode("utf-8", errors="replace") if completed.stderr else ""

        if stderr:
            logger.info("Scorer stderr for task %s:\n%s", task.task_id, stderr)

        if completed.returncode != 0:
            logger.error(
                "Scorer for task %s exited with code %d", task.task_id, completed.returncode
            )
            combined = stdout
            if stderr:
                combined = f"{stdout}\n--- stderr ---\n{stderr}" if stdout else stderr
            return PrejudgingResult(
                success=False,
                script_output=combined,
                error_message=f"Prejudging script failed with exit code {completed.returncode}",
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
            logger.warning("Sandbox %d ignored SIGKILL", proc.pid)

    @staticmethod
    def _symlink_target(link: Path) -> Optional[Path]:
        if not link.is_symlink():
            return None
        target = Path(os.readlink(link))
        if not target.is_absolute():
            target = (link.parent / target).resolve()
        return target if target.exists() else None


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

    def __enter__(self) -> "_RequestBundle":
        self._root = Path(tempfile.mkdtemp(prefix="prejudging-"))
        self.workdir.mkdir()
        self.ipc_dir.mkdir()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._root is None:
            return
        try:
            shutil.rmtree(self._root, ignore_errors=False)
        except Exception as e:  # noqa: BLE001 — cleanup is best-effort
            logger.warning("Failed to clean up bundle %s: %s", self._root, e)
