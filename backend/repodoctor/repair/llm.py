"""LLM fallback planner.

Only consulted for diagnoses no deterministic rule can handle (code defects,
unusual crashes). The model never touches the workspace directly: it returns
declarative actions in a strict JSON schema, which go through the same
policy checks as rule-based repairs (no test edits, command allowlist,
no path escapes) before anything is applied.
"""
from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path
from typing import Protocol

from ..config import settings
from ..models import Diagnosis, RepairAction, RepoProfile
from .actions import PolicyViolation, validate

SYSTEM_PROMPT = """You are the repair planner inside RepoDoctor, an agent that makes a cloned repository runnable.
You receive a failing verification check, its log, typed diagnoses and relevant source files.
Propose the SMALLEST change that fixes the root cause. Rules you must follow:
- Never edit tests, conftest.py, CI config, or weaken assertions. Tests are the evidence of correctness.
- Prefer fixing configuration/dependencies; edit application source only for genuine code defects.
- Commands must be one of: `python -m pip install <pkgs>`, `npm install <pkgs> --save`, `alembic upgrade head`,
  `python <script>.py`, `python -m <module> ...`.
- If you cannot identify a safe fix, set "give_up": true and explain.
Respond with ONLY a JSON object:
{"analysis": "<root cause in one or two sentences>",
 "give_up": false,
 "actions": [{"kind": "edit_source|add_dependency|configure|run_command",
              "title": "<short imperative>", "rationale": "<why this fixes it>",
              "file_edits": [{"op": "replace_text", "path": "<repo-relative>", "old": "<exact existing text>", "new": "<replacement>"}
                             | {"op": "add_requirement", "path": "requirements.txt", "package": "<name>", "spec": ""}
                             | {"op": "append", "path": "<file>", "content": "<text>"}],
              "commands": []}]}"""


class LLMClient(Protocol):
    def complete(self, system: str, user: str) -> str: ...


class AnthropicClient:
    def __init__(self, api_key: str, model: str):
        self.api_key, self.model = api_key, model

    def complete(self, system: str, user: str) -> str:
        body = json.dumps({"model": self.model, "max_tokens": 4096, "system": system,
                           "messages": [{"role": "user", "content": user}]}).encode()
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
            "x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.loads(r.read())
        return "".join(b.get("text", "") for b in data.get("content", []))


class OpenAIClient:
    def __init__(self, api_key: str, model: str, base_url: str = "https://api.openai.com/v1"):
        self.api_key, self.model, self.base_url = api_key, model, base_url

    def complete(self, system: str, user: str) -> str:
        body = json.dumps({"model": self.model, "response_format": {"type": "json_object"},
                           "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}).encode()
        req = urllib.request.Request(f"{self.base_url}/chat/completions", data=body, headers={
            "authorization": f"Bearer {self.api_key}", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.loads(r.read())
        return data["choices"][0]["message"]["content"]


def default_client() -> LLMClient | None:
    if not settings.llm_available:
        return None
    if settings.llm_provider == "openai":
        return OpenAIClient(settings.llm_api_key, settings.llm_model)
    return AnthropicClient(settings.llm_api_key, settings.llm_model)


def _relevant_files(ws: Path, diagnoses: list[Diagnosis], limit: int = 4) -> dict[str, str]:
    paths: list[str] = []
    blob = "\n".join(d.evidence for d in diagnoses)
    for m in re.finditer(r'File "([^"]+\.py)"', blob):
        p = m.group(1)
        for prefix in (str(ws) + "/", str(ws) + "\\", "/workspace/"):
            p = p.replace("\\", "/") if prefix == "/workspace/" else p
            p = p.removeprefix(prefix)
        if not p.startswith("/") and "site-packages" not in p:
            paths.append(p)
    for m in re.finditer(r"([\w/.-]+\.py)(?::\d+|::)", blob):
        paths.append(m.group(1))
    files: dict[str, str] = {}
    for p in dict.fromkeys(paths):
        fp = ws / p
        if fp.is_file() and len(files) < limit:
            files[p] = fp.read_text(encoding="utf-8", errors="replace")[:8000]
    # Code under test is usually what a failing test imports.
    for rel in list(files):
        if "test" in rel:
            for imp in re.findall(r"^(?:from|import) ([\w.]+)", files[rel], re.M):
                cand = ws / (imp.replace(".", "/") + ".py")
                if cand.is_file() and len(files) < limit:
                    files.setdefault(cand.relative_to(ws).as_posix(), cand.read_text(encoding="utf-8", errors="replace")[:8000])
    for manifest in ("requirements.txt", "pyproject.toml", "package.json"):
        if (ws / manifest).is_file() and len(files) < limit + 2:
            files[manifest] = (ws / manifest).read_text(encoding="utf-8", errors="replace")[:3000]
    return files


def _extract_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("model returned no JSON")
    return json.loads(m.group(0))


class LLMPlanner:
    def __init__(self, client: LLMClient | None = None):
        self.client = client if client is not None else default_client()
        self.calls = 0

    @property
    def available(self) -> bool:
        return self.client is not None

    def plan(self, ws: Path, profile: RepoProfile, diagnoses: list[Diagnosis], check_log: str,
             history: list[str]) -> tuple[list[RepairAction], str]:
        if not self.client:
            return [], "LLM planner not configured"
        files = _relevant_files(ws, diagnoses)
        user = json.dumps({
            "repository": {"name": profile.name, "ecosystems": profile.ecosystems,
                           "python_requires": profile.python_requires, "entrypoints": profile.entrypoints,
                           "declared_deps": profile.declared_deps},
            "diagnoses": [d.model_dump(mode="json", exclude={"evidence"}) for d in diagnoses],
            "failing_log_tail": check_log[-6000:],
            "already_attempted": history[-10:],
            "files": files,
        }, indent=1)
        self.calls += 1
        try:
            raw = self.client.complete(SYSTEM_PROMPT, user)
            data = _extract_json(raw)
        except Exception as exc:
            return [], f"LLM call failed: {exc}"
        if data.get("give_up"):
            return [], f"LLM declined: {data.get('analysis', '')}"
        actions = []
        for a in data.get("actions", [])[:3]:
            action = RepairAction(
                kind=f"llm_{a.get('kind', 'edit')}", title=a.get("title", "LLM proposed fix"),
                rationale=f"{data.get('analysis', '')} {a.get('rationale', '')}".strip(), source="llm",
                file_edits=a.get("file_edits", []), commands=a.get("commands", []), confidence=0.6,
                diagnosis=diagnoses[0].key if diagnoses else None)
            try:
                validate(action, ws)
            except PolicyViolation as exc:
                return [], f"LLM proposal rejected by policy: {exc}"
            actions.append(action)
        return actions, data.get("analysis", "")
