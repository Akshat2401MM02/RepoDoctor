"""Runtime configuration, read from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    # Where run workspaces, reports and patches are written.
    runs_dir: Path = field(default_factory=lambda: Path(os.getenv("REPODOCTOR_RUNS_DIR", "./runs")).resolve())
    # "docker" (isolated containers, recommended) or "local" (venv on host, dev only).
    sandbox: str = field(default_factory=lambda: os.getenv("REPODOCTOR_SANDBOX", "auto"))
    max_iterations: int = field(default_factory=lambda: int(os.getenv("REPODOCTOR_MAX_ITERATIONS", "8")))
    command_timeout: int = field(default_factory=lambda: int(os.getenv("REPODOCTOR_COMMAND_TIMEOUT", "600")))
    start_probe_seconds: float = field(default_factory=lambda: float(os.getenv("REPODOCTOR_START_PROBE_SECONDS", "4")))
    # Extra time a server that is still alive gets to answer HTTP (fresh venvs start slowly, e.g. under antivirus).
    # A crashed or answering server ends the probe at once, so only slow starts pay for it.
    start_probe_grace_seconds: float = field(default_factory=lambda: float(os.getenv("REPODOCTOR_START_PROBE_GRACE_SECONDS", "30")))
    # Docker sandbox limits
    docker_memory: str = field(default_factory=lambda: os.getenv("REPODOCTOR_DOCKER_MEMORY", "2g"))
    docker_cpus: str = field(default_factory=lambda: os.getenv("REPODOCTOR_DOCKER_CPUS", "2"))
    docker_network: str = field(default_factory=lambda: os.getenv("REPODOCTOR_DOCKER_NETWORK", "bridge"))
    # Full python:X.Y images include a C compiler, which packages without prebuilt wheels need (a developer
    # machine has one too). Slim images are ~6x smaller but make such repos look broken when they are not.
    docker_slim: bool = field(default_factory=lambda: _bool("REPODOCTOR_DOCKER_SLIM", False))
    default_python: str = field(default_factory=lambda: os.getenv("REPODOCTOR_DEFAULT_PYTHON", "3.12"))
    # LLM fallback planner (optional). Rule-based repair works without it.
    llm_provider: str = field(default_factory=lambda: os.getenv("REPODOCTOR_LLM_PROVIDER", "anthropic"))
    llm_model: str = field(default_factory=lambda: os.getenv("REPODOCTOR_LLM_MODEL", "claude-sonnet-5-5"))
    llm_enabled: bool = field(default_factory=lambda: _bool("REPODOCTOR_USE_LLM", True))
    # Persistence / queue
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", "sqlite:///./repodoctor.db"))
    redis_url: str | None = field(default_factory=lambda: os.getenv("REDIS_URL") or None)

    @property
    def llm_api_key(self) -> str | None:
        if self.llm_provider == "openai":
            return os.getenv("OPENAI_API_KEY")
        return os.getenv("ANTHROPIC_API_KEY")

    @property
    def llm_available(self) -> bool:
        return self.llm_enabled and bool(self.llm_api_key)


settings = Settings()

BENCHMARK_FIXTURES = (Path(__file__).resolve().parents[2] / "benchmarks" / "fixtures")
