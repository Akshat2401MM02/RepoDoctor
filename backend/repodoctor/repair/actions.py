"""Declarative file edits + a guarded executor.

Every repair (rule-based or LLM-proposed) is expressed as data before it
touches the workspace, so it can be policy-checked, fingerprinted (to avoid
retry loops), shown in the UI and replayed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..analysis.import_map import normalize
from ..analysis.manifests import parse_requirement
from ..models import ActionOutcome, RepairAction
from ..sandbox.base import Sandbox

PROTECTED = [
    re.compile(r"(^|/)tests?/"), re.compile(r"(^|/)test_[^/]*\.py$"), re.compile(r"_test\.py$"),
    re.compile(r"(^|/)conftest\.py$"), re.compile(r"^\.git(/|$)"), re.compile(r"^\.github/"),
    re.compile(r"\.(spec|test)\.[jt]sx?$"), re.compile(r"(^|/)__tests__/"),
]
COMMAND_ALLOWLIST = [
    re.compile(r"^python -m pip install [\w.\-=<>!~\[\], ]+$"),
    re.compile(r"^npm install( [@\w./\-^~]+)*( --save| --save-dev| --no-audit| --no-fund)*$"),
    re.compile(r"^alembic upgrade head$"),
    re.compile(r"^python [\w./-]+\.py( [\w./:=-]+)*$"),
    re.compile(r"^python -m [\w.]+( [\w./:=-]+)*$"),
]


class PolicyViolation(Exception):
    pass


def check_path(ws: Path, rel: str) -> Path:
    rel = (rel or "").replace("\\", "/")  # "tests\\test_x.py" must not slip past the test guard
    if not rel or re.match(r"^[A-Za-z]:", rel) or rel.startswith("/") or ".." in Path(rel).parts:
        raise PolicyViolation(f"path '{rel}' escapes the workspace")
    for pat in PROTECTED:
        if pat.search(rel):
            raise PolicyViolation(
                f"refusing to modify '{rel}': tests and CI are evidence, not something the agent may edit")
    return ws / rel


def check_command(cmd: str) -> None:
    if not any(p.match(cmd.strip()) for p in COMMAND_ALLOWLIST):
        raise PolicyViolation(f"command not in allowlist: {cmd}")


def validate(action: RepairAction, ws: Path) -> None:
    for e in action.file_edits:
        check_path(ws, e["path"])
    for c in action.commands:
        check_command(c)


# ----------------------------------------------------------------- edit ops
def _add_requirement(path: Path, package: str, spec: str = "") -> None:
    line = f"{package}{spec}"
    if path.name == "pyproject.toml":
        text = path.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"(^dependencies\s*=\s*\[)(.*?)(\])", text, re.S | re.M)
        poetry = re.search(r"^\[tool\.poetry\.dependencies\]\s*\n", text, re.M)
        if not m and poetry:
            pspec = spec.lstrip("=") if spec.startswith("==") else (spec or "*")
            entry = f'{package} = "{pspec}"\n'
            path.write_text(text[: poetry.end()] + entry + text[poetry.end():], encoding="utf-8")
            return
        if not m:
            raise ValueError("pyproject.toml has no [project] dependencies array")
        body = m.group(2).rstrip()
        sep = "" if not body.strip() else ("," if not body.strip().endswith(",") else "")
        new_body = f'{body}{sep}\n    "{line}",\n'
        path.write_text(text[: m.start(2)] + new_body + text[m.end(2):], encoding="utf-8")
        return
    existing = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    path.write_text(existing + line + "\n", encoding="utf-8")


def _set_requirement(path: Path, package: str, spec: str | None) -> bool:
    """Rewrite (or remove, if spec is None) the requirement for `package`. Returns True if found."""
    text = path.read_text(encoding="utf-8", errors="replace")
    found = False
    if path.name == "pyproject.toml":
        def repl(m: re.Match) -> str:
            nonlocal found
            parsed = parse_requirement(m.group(2))
            if parsed and normalize(parsed[0]) == normalize(package):
                found = True
                return "" if spec is None else f'{m.group(1)}{parsed[0]}{spec}{m.group(3)}'
            return m.group(0)
        text = re.sub(r'(["\'])([^"\']+)(["\'])', repl, text)
        if not found:  # Poetry: `name = "^1.2"` or `name = { version = "^1.2", extras = [...] }`
            def poetry_repl(m: re.Match) -> str:
                nonlocal found
                if normalize(m.group(1)) != normalize(package):
                    return m.group(0)
                found = True
                version = "*" if spec is None else spec.removeprefix("==")
                if m.group(2).startswith("{"):
                    return f'{m.group(1)} = ' + re.sub(r'version\s*=\s*"[^"]*"', f'version = "{version}"', m.group(2))
                return f'{m.group(1)} = "{version}"'
            text = re.sub(r'^([A-Za-z0-9][\w.-]*)\s*=\s*("[^"\n]*"|\{[^}\n]*\})', poetry_repl, text, flags=re.M)
        path.write_text(text, encoding="utf-8")
        return found
    out = []
    for raw in text.splitlines():
        parsed = parse_requirement(raw)
        if parsed and normalize(parsed[0]) == normalize(package):
            found = True
            if spec is None:
                out.append(f"{parsed[0]}  # repodoctor: unpinned ({parsed[1]} was unsatisfiable)")
            else:
                out.append(f"{parsed[0]}{spec}")
        else:
            out.append(raw)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return found


def apply_edit(ws: Path, edit: dict) -> None:
    path = check_path(ws, edit["path"])
    op = edit["op"]
    if op == "add_requirement":
        _add_requirement(path, edit["package"], edit.get("spec", ""))
    elif op == "set_requirement":
        if not _set_requirement(path, edit["package"], edit.get("spec")):
            raise ValueError(f"{edit['package']} not found in {edit['path']}")
    elif op == "write":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(edit["content"], encoding="utf-8")
    elif op == "append":
        prev = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
        if prev and not prev.endswith("\n"):
            prev += "\n"
        path.write_text(prev + edit["content"], encoding="utf-8")
    elif op == "replace_text":
        text = path.read_text(encoding="utf-8", errors="replace")
        if edit["old"] not in text:
            raise ValueError(f"text to replace not found in {edit['path']}")
        path.write_text(text.replace(edit["old"], edit["new"], 1 if not edit.get("all") else -1), encoding="utf-8")
    elif op == "replace_in_line":
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        i = int(edit["line"]) - 1
        if edit["old"] not in lines[i]:
            raise ValueError(f"'{edit['old']}' not on line {edit['line']} of {edit['path']}")
        lines[i] = lines[i].replace(edit["old"], edit["new"])
        path.write_text("".join(lines), encoding="utf-8")
    else:
        raise ValueError(f"unknown edit op {op}")


@dataclass
class Executor:
    sandbox: Sandbox

    @property
    def ws(self) -> Path:
        return self.sandbox.workspace

    def apply(self, action: RepairAction) -> ActionOutcome:
        try:
            validate(action, self.ws)
        except PolicyViolation as exc:
            return ActionOutcome(action=action, applied=False, error=f"policy: {exc}")
        logs = []
        try:
            for edit in action.file_edits:
                apply_edit(self.ws, edit)
            if action.sandbox_changes.get("python") and hasattr(self.sandbox, "switch_python"):
                res = self.sandbox.switch_python(action.sandbox_changes["python"])
                logs.append(res.as_log())
                if not res.ok:
                    return ActionOutcome(action=action, applied=False, error="could not switch interpreter", command_logs=logs)
            for cmd in action.commands:
                res = self.sandbox.run(cmd, timeout=600)
                logs.append(res.as_log())
                if not res.ok:
                    return ActionOutcome(action=action, applied=False, command_logs=logs,
                                         error=f"`{cmd}` exited {res.exit_code}: {res.tail(6)}")
        except Exception as exc:
            return ActionOutcome(action=action, applied=False, error=str(exc), command_logs=logs)
        return ActionOutcome(action=action, applied=True, command_logs=logs)
