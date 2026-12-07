"""Sandbox abstraction: everything the agent executes goes through here."""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class CommandResult:
    command: str
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    duration_s: float = 0.0
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out

    @property
    def output(self) -> str:
        return (self.stdout + ("\n" if self.stdout and self.stderr else "") + self.stderr).strip()

    def tail(self, lines: int = 60) -> str:
        return "\n".join(self.output.splitlines()[-lines:])

    def as_log(self) -> dict:
        return {"command": self.command, "exit_code": self.exit_code, "duration_s": round(self.duration_s, 2),
                "timed_out": self.timed_out, "output_tail": self.tail(40)}


def load_dotenv(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        env[key.strip()] = value.strip().strip("'\"")
    return env


@dataclass
class Sandbox(ABC):
    """A disposable execution environment bound to a workspace directory on the host."""

    workspace: Path
    python_version: str | None = None
    history: list[CommandResult] = field(default_factory=list)
    kind: str = "abstract"
    project_dir: str = ""   # the Python project's folder inside the workspace ("" = the root), e.g. "backend"

    # The repo's own .env (if any) is injected the way docker-compose `env_file` would. Projects that
    # derive their version from git tags also get a pretend version, since workspaces carry no history.
    def runtime_env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        from ..analysis.manifests import vcs_version_env

        project = self.workspace / self.project_dir
        env = vcs_version_env(project)
        env.update(load_dotenv(self.workspace / ".env"))
        if self.project_dir:
            env.update(load_dotenv(project / ".env"))  # what the app itself reads when started from its folder
        env.update(extra or {})
        return env

    def in_project(self, command: str) -> str:
        """Run `command` from the Python project's folder (where its own imports and .env resolve)."""
        return f"cd {self.quote(self.project_dir)} && {command}" if self.project_dir else command

    @abstractmethod
    def setup(self) -> CommandResult: ...

    @abstractmethod
    def _exec(self, command: str, timeout: int, env: dict[str, str]) -> CommandResult: ...

    def run(self, command: str, timeout: int = 600, env: dict[str, str] | None = None) -> CommandResult:
        start = time.monotonic()
        result = self._exec(command, timeout, self.runtime_env(env))
        result.duration_s = time.monotonic() - start
        self.history.append(result)
        return result

    @abstractmethod
    def teardown(self) -> None: ...

    @property
    @abstractmethod
    def python(self) -> str:
        """Python executable inside the sandbox."""

    @property
    def workdir(self) -> str:
        """Path of the workspace as seen from inside the sandbox."""
        return str(self.workspace)

    def describe(self) -> str:
        return self.kind

    def interpreter_version(self) -> str | None:
        """"X.Y" of the Python the sandbox actually runs, or None if it cannot be determined."""
        res = self._exec('python -c "import sys; print(sys.version_info[0], sys.version_info[1])"', 60, {})
        parts = res.stdout.split()
        return ".".join(parts[:2]) if res.ok and len(parts) >= 2 else None

    def can_switch_python(self, version: str) -> bool:
        """Whether switch_python(version) can succeed (sandboxes without switching say no)."""
        return False

    def quote(self, arg: str) -> str:
        """Quote one argument for the sandbox's shell (POSIX sh unless overridden)."""
        import shlex

        return shlex.quote(arg)
