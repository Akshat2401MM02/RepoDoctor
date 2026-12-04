"""Local sandbox: a fresh virtualenv per run, outside the workspace.

Development / CI fallback only. It isolates Python packages but NOT the
filesystem or network - use the Docker sandbox for untrusted repositories.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .base import CommandResult, Sandbox

IS_WINDOWS = os.name == "nt"
SECRET_RE = re.compile(r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL|AUTH|COOKIE|SESSION", re.I)
SAFE_ENV_KEYS = {
                 # Windows needs these for Python, pip and sockets to work at all
                 "SYSTEMROOT", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE",
                 "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "HOMEDRIVE", "HOMEPATH", "NUMBER_OF_PROCESSORS",
                 "PROCESSOR_ARCHITECTURE","HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
                 "PIP_CERT", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy",
                 "no_proxy", "NODE_EXTRA_CA_CERTS", "PIP_INDEX_URL", "UV_INDEX_URL", "npm_config_cafile"}


def exact_version(spec: str | None) -> str | None:
    """"3.10" for "3.10", "3.10.4" or "==3.10.*"; None for ranges such as ">=3.8"."""
    m = re.fullmatch(r"\s*(?:==\s*)?(\d+\.\d+)(?:\.(?:\d+|\*))?\s*", spec or "")
    return m.group(1) if m else None


def find_interpreter(version: str) -> str | None:
    """Path of a locally installed Python X.Y: `pythonX.Y` on PATH, or the `py` launcher on Windows."""
    if not re.fullmatch(r"\d+\.\d+", version):
        return None
    if f"{sys.version_info[0]}.{sys.version_info[1]}" == version:
        return sys.executable
    if IS_WINDOWS:
        if not shutil.which("py"):
            return None
        try:
            proc = subprocess.run(["py", f"-{version}", "-c", "import sys; print(sys.executable)"],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return (proc.stdout.strip() or None) if proc.returncode == 0 else None
    return shutil.which(f"python{version}")


@dataclass
class LocalSandbox(Sandbox):
    kind: str = "local"

    def __post_init__(self) -> None:
        self.venv = self.workspace.parent / f".rd-venv-{self.workspace.name}"
        self.base_python = sys.executable
        self._version: str | None = None

    @property
    def bindir(self) -> Path:
        return self.venv / ("Scripts" if IS_WINDOWS else "bin")

    @property
    def python(self) -> str:
        return str(self.bindir / ("python.exe" if IS_WINDOWS else "python"))

    def quote(self, arg: str) -> str:
        return subprocess.list2cmdline([arg]) if IS_WINDOWS else super().quote(arg)

    def _base_env(self) -> dict[str, str]:
        # Never leak the host's secrets (API keys, tokens) into untrusted code.
        if IS_WINDOWS:
            # Windows networking/DNS breaks if system variables are stripped, and the full set
            # is hard to enumerate, so inherit everything except anything that looks like a secret.
            env = {k: v for k, v in os.environ.items() if not SECRET_RE.search(k)}
        else:
            env = {k: v for k, v in os.environ.items() if k in SAFE_ENV_KEYS}
        env["PATH"] = f"{self.bindir}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}"
        env["VIRTUAL_ENV"] = str(self.venv)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
        env["PIP_NO_INPUT"] = "1"
        env["npm_config_update_notifier"] = "false"
        return env

    def setup(self) -> CommandResult:
        if self.venv.exists():
            shutil.rmtree(self.venv)
        # Honour an exact interpreter request (.python-version, or a switch_python repair) when that
        # Python is installed locally; otherwise run the host interpreter and say so.
        wanted = exact_version(self.python_version)
        self.base_python = (find_interpreter(wanted) if wanted else None) or sys.executable
        self._version = None
        result = self._exec(f"{self.quote(self.base_python)} -m venv {self.quote(str(self.venv))}", 300, {})
        if result.ok:
            # Test harness tooling is provided by RepoDoctor, never attributed to the repo.
            result = self._exec("python -m pip install -q pytest", 600, {})
        have = self.interpreter_version()
        if wanted and have != wanted:
            result.stderr += (f"\n[repodoctor] note: repo requests Python {wanted}, which is not installed locally; "
                              f"the local sandbox runs {have}. Install Python {wanted} or use the Docker sandbox.")
        return result

    def interpreter_version(self) -> str | None:
        if self._version is None:
            self._version = super().interpreter_version()
        return self._version

    def can_switch_python(self, version: str) -> bool:
        return find_interpreter(version) is not None

    def switch_python(self, version: str) -> CommandResult:
        """Rebuild the venv on another locally installed interpreter (used by the python-version repair)."""
        if not self.can_switch_python(version):
            return CommandResult(f"switch to python {version}", 1, "", f"Python {version} is not installed locally")
        self.python_version = version
        return self.setup()

    def _exec(self, command: str, timeout: int, env: dict[str, str]) -> CommandResult:
        full_env = self._base_env()
        full_env.update(env)
        try:
            proc = subprocess.run(
                command, shell=True, cwd=self.workspace, env=full_env, capture_output=True,
                text=True, timeout=timeout, errors="replace",
            )
            return CommandResult(command, proc.returncode, proc.stdout[-200_000:], proc.stderr[-200_000:])
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            err = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            return CommandResult(command, 124, out, err + f"\n[repodoctor] timed out after {timeout}s", timed_out=True)

    def teardown(self) -> None:
        shutil.rmtree(self.venv, ignore_errors=True)

    def describe(self) -> str:
        return f"local venv (python {self.interpreter_version() or sys.version.split()[0]})"


def which(binary: str) -> bool:
    return shutil.which(binary) is not None


def workspace_path(p: Path) -> Path:
    return p.resolve()
