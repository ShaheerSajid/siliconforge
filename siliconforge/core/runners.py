"""Execution backends: launch a generated run and track its state.

The runner is generic — *how* a tool is invoked comes from the tool's ``launch:``
data (:class:`~siliconforge.core.models.LaunchSpec`). :class:`LocalRunner` runs a
subprocess; :class:`LSFRunner` submits via ``bsub`` (finished/tested on Linux).
No tool- or scheduler-specific knowledge leaks into the engine.
"""

from __future__ import annotations

import re
import shlex
import subprocess
import time
from abc import ABC, abstractmethod
from pathlib import Path

from .errors import RunError
from .models import EnvConfig, ExecState, LaunchSpec, LSFConfig
from .util import now_iso as _now

LOG_NAME = "log.txt"
_TERMINAL = ("succeeded", "failed")


def _pid_alive(pid: int) -> bool:
    """Is a process with this pid still running? (signal 0 probe, POSIX)"""
    import os

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by someone else
    return True


def build_launch_command(launch: LaunchSpec, script_name: str) -> list[str]:
    """Turn launch-as-data into a command, substituting ``{script}``."""
    return [launch.executable] + [a.replace("{script}", script_name) for a in launch.args]


def _shell_wrap(cmd: list[str], setup: list[str]) -> list[str]:
    """If site setup lines exist, wrap the command in ``bash -lc`` (POSIX)."""
    if not setup:
        return cmd
    inner = " && ".join(list(setup) + [shlex.join(cmd)])
    return ["bash", "-lc", inner]


def _hit_error_pattern(log_path: Path, patterns: list[str]) -> bool:
    """Scan the log in chunks — EDA logs reach GBs, never slurp them whole."""
    if not patterns or not log_path.is_file():
        return False
    compiled = [re.compile(p, re.MULTILINE) for p in patterns]
    carry = ""
    with open(log_path, errors="replace") as fh:
        while True:
            chunk = fh.read(1 << 20)  # 1 MiB
            if not chunk:
                return False
            # Overlap on the last partial line so a match can't straddle chunks.
            text = carry + chunk
            if any(rx.search(text) for rx in compiled):
                return True
            carry = text[text.rfind("\n") + 1 :][-4096:]


class Runner(ABC):
    """Backend interface. ``submit`` starts the run; ``poll`` refreshes state."""

    name: str

    @abstractmethod
    def submit(
        self,
        run_dir: Path,
        cmd: list[str],
        launch: LaunchSpec,
        env: EnvConfig,
        run_id: str,
        lsf: LSFConfig | None = None,
    ) -> ExecState: ...

    @abstractmethod
    def poll(self, run_dir: Path, state: ExecState, launch: LaunchSpec) -> ExecState: ...

    def wait(
        self,
        run_dir: Path,
        state: ExecState,
        launch: LaunchSpec,
        timeout: float | None = None,
        interval: float = 1.0,
    ) -> ExecState:
        started = time.monotonic()
        while state.status not in _TERMINAL:
            if timeout is not None and time.monotonic() - started > timeout:
                raise RunError(f"run {run_dir} timed out after {timeout}s")
            time.sleep(interval)
            state = self.poll(run_dir, state, launch)
        return state


class LocalRunner(Runner):
    """Run the tool as a local subprocess in the run directory."""

    name = "local"
    _procs: dict[str, subprocess.Popen] = {}  # keyed by resolved run dir

    def _build_argv(self, run_dir: Path, cmd: list[str], env: EnvConfig) -> list[str]:
        """The concrete process to launch — subclasses wrap this (e.g. docker)."""
        return _shell_wrap(cmd, env.setup)

    def submit(self, run_dir, cmd, launch, env, run_id, lsf=None) -> ExecState:
        run_dir = Path(run_dir)
        argv = self._build_argv(run_dir, cmd, env)
        log_fh = open(run_dir / LOG_NAME, "w")
        try:
            # The child inherits the fd; close our copy right after Popen.
            proc = subprocess.Popen(  # noqa: S603
                argv, cwd=str(run_dir), stdout=log_fh, stderr=subprocess.STDOUT
            )
        except OSError as e:
            # Missing executable etc. -> a readable failed state, not a traceback.
            log_fh.write(f"launch failed: {e}\n")
            log_fh.close()
            return ExecState(
                backend=self.name, status="failed", command=shlex.join(argv),
                host="localhost", submitted_at=_now(), started_at=_now(),
                finished_at=_now(), exit_code=127, log=LOG_NAME,
            )
        log_fh.close()
        self._procs[str(run_dir.resolve())] = proc
        return ExecState(
            backend=self.name, status="running", command=shlex.join(argv),
            host="localhost", pid=proc.pid,
            submitted_at=_now(), started_at=_now(), log=LOG_NAME,
        )

    def poll(self, run_dir, state, launch) -> ExecState:
        run_dir = Path(run_dir)
        proc = self._procs.get(str(run_dir.resolve()))
        if proc is None:
            # Not tracked in THIS process (server/CLI restarted). If we recorded
            # a pid and it is gone, the run is orphaned — settle it from the log
            # rather than showing "running" forever. (pid-reuse would only delay
            # settling until the reused pid exits; states never regress.)
            if state.pid is not None and not _pid_alive(state.pid):
                state.finished_at = _now()
                ok = not _hit_error_pattern(run_dir / LOG_NAME, launch.error_patterns)
                # Exit code is unknowable after a restart; classify by the log.
                state.status = "succeeded" if ok else "failed"
                state.exit_code = None
            return state
        rc = proc.poll()
        if rc is None:
            state.status = "running"
            return state
        state.exit_code = rc
        state.finished_at = _now()
        ok = rc in launch.success_exit_codes and not _hit_error_pattern(
            run_dir / LOG_NAME, launch.error_patterns
        )
        state.status = "succeeded" if ok else "failed"
        self._procs.pop(str(run_dir.resolve()), None)
        return state


class DockerRunner(LocalRunner):
    """Run the tool inside a container via ``docker exec`` (``env.docker``).

    Reuses LocalRunner's subprocess tracking: the local process we Popen *is* the
    ``docker exec``, so its exit code and lifetime mirror the tool's. The run dir
    is bind-mounted 1:1 into the container, so its host path is valid as ``-w``.
    """

    name = "docker"
    _procs: dict[str, subprocess.Popen] = {}  # own registry, keyed by resolved run dir

    def _build_argv(self, run_dir: Path, cmd: list[str], env: EnvConfig) -> list[str]:
        if env.docker is None:
            raise RunError(
                "backend 'docker' needs environment.docker.container in design.yaml"
            )
        d = env.docker
        # Setup lines (e.g. 'source /root/.cshrc') then the tool, in one shell -c.
        # '&&' (not ';'): a broken setup must fail the run, not silently run the
        # tool in a half-configured env — same contract as Local/LSF.
        inner = " && ".join(list(env.setup) + [shlex.join(cmd)])
        return [
            "docker", "exec", "-w", str(run_dir.resolve()),
            *d.exec_flags, d.container, d.shell, "-c", inner,
        ]


class LSFRunner(Runner):
    """Submit via ``bsub`` and track with ``bjobs`` (Linux). Finished on Linux."""

    name = "lsf"

    def submit(self, run_dir, cmd, launch, env, run_id, lsf=None) -> ExecState:
        run_dir = Path(run_dir)
        lsf = lsf or LSFConfig()
        inner = " && ".join(
            list(env.setup)
            + [f"cd {shlex.quote(str(run_dir.resolve()))}", shlex.join(cmd)]
        )
        # Absolute -o: LSF resolves a relative path against the exec host's CWD
        # (typically $HOME), not our 'cd <run_dir>' inside the job body — the log
        # would land elsewhere and the error-pattern check would see nothing.
        bsub = ["bsub", "-J", run_id, "-o", str(run_dir.resolve() / LOG_NAME)]
        if lsf.queue:
            bsub += ["-q", lsf.queue]
        if lsf.cores:
            bsub += ["-n", str(lsf.cores)]
        if lsf.resource:
            bsub += ["-R", lsf.resource]
        if lsf.project:
            bsub += ["-P", lsf.project]
        bsub += list(lsf.extra)
        bsub += ["bash", "-lc", inner]
        out = subprocess.run(  # noqa: S603
            bsub, cwd=str(run_dir), capture_output=True, text=True
        )
        m = re.search(r"Job <(\d+)>", out.stdout)
        if not m:
            raise RunError(f"bsub did not return a job id:\n{out.stdout}\n{out.stderr}")
        return ExecState(
            backend="lsf", status="submitted", command=shlex.join(bsub),
            job_id=m.group(1), submitted_at=_now(), log=LOG_NAME,
        )

    def poll(self, run_dir, state, launch) -> ExecState:
        if not state.job_id:
            return state
        out = subprocess.run(  # noqa: S603
            ["bjobs", "-o", "stat exit_code exec_host", "-noheader", state.job_id],
            capture_output=True, text=True,
        )
        fields = out.stdout.split()
        stat = fields[0] if fields else ""
        if not fields or "not found" in out.stdout + out.stderr:
            # Job aged out of bjobs history — never leave the run pinned at
            # submitted/running. Settle it from the log like an orphaned local run.
            state.finished_at = _now()
            ok = (Path(run_dir) / LOG_NAME).is_file() and not _hit_error_pattern(
                Path(run_dir) / LOG_NAME, launch.error_patterns
            )
            state.status = "succeeded" if ok else "failed"
            return state
        if stat in ("PEND", "PROV", "WAIT"):
            state.status = "submitted"
        elif stat in ("RUN",):
            state.status = "running"
            if len(fields) >= 3 and fields[2] != "-":
                state.host = fields[2]
        elif stat in ("DONE", "EXIT"):
            state.finished_at = _now()
            rc = 0 if stat == "DONE" else (int(fields[1]) if len(fields) >= 2 and fields[1].isdigit() else 1)
            state.exit_code = rc
            ok = stat == "DONE" and not _hit_error_pattern(
                Path(run_dir) / LOG_NAME, launch.error_patterns
            )
            state.status = "succeeded" if ok else "failed"
        return state


_RUNNERS: dict[str, Runner] = {
    "local": LocalRunner(),
    "lsf": LSFRunner(),
    "docker": DockerRunner(),
}


def get_runner(backend: str) -> Runner:
    if backend not in _RUNNERS:
        raise RunError(f"unknown backend '{backend}' (have: {', '.join(_RUNNERS)})")
    return _RUNNERS[backend]
