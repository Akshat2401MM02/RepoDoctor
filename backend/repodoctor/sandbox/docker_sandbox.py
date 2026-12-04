"""Docker sandbox: each run gets its own container with CPU/memory limits,
dropped capabilities and no access to host secrets. The workspace is bind
mounted so RepoDoctor can diff the result on the host."""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import uuid
from dataclasses import dataclass

from ..config import settings
from .base import CommandResult, Sandbox

SUPPORTED_PYTHONS = ["3.8", "3.9", "3.10", "3.11", "3.12", "3.13"]


def resolve_python_image(requested: str | None, node: bool = False) -> str:
    """Pick the python:X.Y-slim image that best satisfies a version spec like '>=3.10,<3.12' or '3.9.18'."""
    version = settings.default_python
    if requested:
        exact = re.fullmatch(r"\s*(\d+\.\d+)(?:\.\d+)?\s*", requested)
        if exact:
            version = exact.group(1)
        else:
            try:
                from packaging.specifiers import SpecifierSet

                spec = SpecifierSet(requested.replace("^", ">=").replace("~", "~="))
                ok = [v for v in SUPPORTED_PYTHONS if spec.contains(v + ".0")]
                if ok:
                    version = ok[-1]
            except Exception:
                pass
    slim = "-slim" if settings.docker_slim else ""
    return f"nikolaik/python-nodejs:python{version}-nodejs20{slim}" if node else f"python:{version}{slim}"


CA_ENV_VARS = ("REPODOCTOR_CA_BUNDLE", "PIP_CERT", "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE")
CONTAINER_CA = "/etc/repodoctor/ca-bundle.crt"


def host_ca_bundle() -> str | None:
    """The CA bundle the host trusts for HTTPS, if one is configured (corporate / TLS-inspecting proxies)."""
    for var in CA_ENV_VARS:
        path = os.environ.get(var)
        if path and os.path.isfile(path):
            return path
    return None


def ca_args() -> list[str]:
    """Mount the host's CA bundle read-only so pip/npm in the container trust the same proxy CA.

    Certificates are public, so this does not break the no-host-secrets rule. Proxy URLs are deliberately
    not forwarded: they can carry credentials, and untrusted repository code runs in the container.
    """
    ca = host_ca_bundle()
    if not ca:
        return []
    args = ["-v", f"{ca}:{CONTAINER_CA}:ro"]
    for var in ("PIP_CERT", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS"):
        args += ["-e", f"{var}={CONTAINER_CA}"]
    return args


def docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=10).returncode == 0
    except Exception:
        return False


@dataclass
class DockerSandbox(Sandbox):
    kind: str = "docker"
    needs_node: bool = False

    def __post_init__(self) -> None:
        self.container = f"repodoctor-{uuid.uuid4().hex[:10]}"
        self.image = resolve_python_image(self.python_version, self.needs_node)

    @property
    def python(self) -> str:
        return "python"

    @property
    def workdir(self) -> str:
        return "/workspace"

    def setup(self) -> CommandResult:
        self.teardown()
        cmd = [
            "docker", "run", "-d", "--name", self.container,
            "--memory", settings.docker_memory, "--cpus", settings.docker_cpus,
            "--pids-limit", "512", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--network", settings.docker_network,
            "-v", f"{self.workspace}:/workspace", "-w", "/workspace",
            "-e", "PIP_DISABLE_PIP_VERSION_CHECK=1", "-e", "PYTHONDONTWRITEBYTECODE=1",
            *ca_args(),
            self.image, "sleep", "infinity",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        result = CommandResult(" ".join(cmd), proc.returncode, proc.stdout, proc.stderr)
        if result.ok:
            result = self._exec("python -m pip install -q pytest", 600, {})
        return result

    def can_switch_python(self, version: str) -> bool:
        return version in SUPPORTED_PYTHONS

    def switch_python(self, version: str) -> CommandResult:
        """Recreate the container on a different interpreter (used by the python-version repair)."""
        self.python_version = version
        self.image = resolve_python_image(version, self.needs_node)
        return self.setup()

    def _exec(self, command: str, timeout: int, env: dict[str, str]) -> CommandResult:
        args = ["docker", "exec"]
        for k, v in env.items():
            args += ["-e", f"{k}={v}"]
        args += [self.container, "sh", "-lc", f"timeout {int(timeout)} sh -c {shlex.quote(command)}"]
        try:
            proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout + 30, errors="replace")
            timed_out = proc.returncode == 124
            return CommandResult(command, proc.returncode, proc.stdout[-200_000:], proc.stderr[-200_000:], timed_out=timed_out)
        except subprocess.TimeoutExpired:
            return CommandResult(command, 124, "", f"[repodoctor] timed out after {timeout}s", timed_out=True)

    def teardown(self) -> None:
        subprocess.run(["docker", "rm", "-f", self.container], capture_output=True)

    def describe(self) -> str:
        return f"docker ({self.image})"
