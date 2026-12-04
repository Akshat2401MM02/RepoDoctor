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


@dataclass
class LocalSandbox(Sandbox):
    kind: str = "local"

    def __post_init__(self) -> None:
        self.venv = self.workspace.parent / f".rd-venv-{self.workspace.name}"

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
        result = self._exec(f"{self.quote(sys.executable)} -m venv {self.quote(str(self.venv))}", 300, {})
        if result.ok:
            # Test harness tooling is provided by RepoDoctor, never attributed to the repo.
            result = self._exec("python -m pip install -q pytest", 600, {})
        if self.python_version and not sys.version.startswith(self.python_version.rstrip("x.*")):
            result.stderr += (f"\n[repodoctor] note: repo requests Python {self.python_version}, local sandbox "
                              f"runs {sys.version.split()[0]}; use the Docker sandbox to switch interpreters.")
        return result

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
        return f"local venv (python {sys.version.split()[0]})"


def which(binary: str) -> bool:
    return shutil.which(binary) is not None


def workspace_path(p: Path) -> Path:
    return p.resolve()
