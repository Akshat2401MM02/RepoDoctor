from __future__ import annotations

from pathlib import Path

from ..config import settings
from .base import CommandResult, Sandbox
from .docker_sandbox import DockerSandbox, docker_available
from .local_sandbox import LocalSandbox


def make_sandbox(workspace: Path, python_version: str | None = None, mode: str | None = None,
                 needs_node: bool = False, project_dir: str = "") -> Sandbox:
    mode = mode or settings.sandbox
    if mode == "auto":
        mode = "docker" if docker_available() else "local"
    if mode == "docker":
        return DockerSandbox(workspace=workspace, python_version=python_version, needs_node=needs_node,
                             project_dir=project_dir)
    return LocalSandbox(workspace=workspace, python_version=python_version, project_dir=project_dir)


__all__ = ["CommandResult", "Sandbox", "DockerSandbox", "LocalSandbox", "make_sandbox", "docker_available"]
