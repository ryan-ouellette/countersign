"""Checks that keep the review app local: its Streamlit settings, and which code may import Streamlit.

Shared by scripts/check_ai_safety.py and the unit tests. Plain file reading only: nothing here imports
Streamlit, so the core stays free of it.

    settings_problems(project)        .streamlit/config.toml (and run_app.ps1, once it exists) keep the app
                                      on 127.0.0.1, headless, with usage statistics off and CORS and XSRF on
    import_problems(scripts_dir)      only scripts/review_app/ imports Streamlit, countersign_core never does,
                                      and the app imports nothing from the AI side
"""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

from .project import Project

REQUIRED = {                                   # (section, option) -> required value
    ("server", "address"): "127.0.0.1",
    ("server", "headless"): True,
    ("server", "enableCORS"): True,
    ("server", "enableXsrfProtection"): True,
    ("browser", "gatherUsageStats"): False,
    ("client", "toolbarMode"): "minimal",      # no Deploy button: the app is never published
}
LAUNCHER_FLAGS = ("--server.address 127.0.0.1", "--browser.gatherUsageStats false", "--server.headless true",
                  "--client.toolbarMode minimal")
APP_DIR = "review_app"
AI_SIDE = {"ai_gateway", "draft_catalog", "draft_metric", "draft_model", "mcp_server"}


def config_path(project: Project) -> Path:
    return project.root / ".streamlit" / "config.toml"


def launcher_path(project: Project) -> Path:
    return project.root / "run_app.ps1"


def settings_problems(project: Project | None = None) -> list[str]:
    project = project or Project()
    path = config_path(project)
    if not path.exists():
        return [f"{project.rel(path)} is missing"]
    try:
        config = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        return [f"{project.rel(path)} is not valid TOML: {e}"]
    problems = []
    for (section, option), wanted in REQUIRED.items():
        value = (config.get(section) or {}).get(option, "(not set)")
        if value != wanted:
            problems.append(f"{section}.{option} is {value!r}, must be {wanted!r}")
    launcher = launcher_path(project)
    if launcher.exists():
        text = " ".join(launcher.read_text(encoding="utf-8").split())
        problems += [f"{project.rel(launcher)} does not pass {flag}" for flag in LAUNCHER_FLAGS if flag not in text]
    return problems


READ_ONLY_FILES = ("review_app/app.py", "review_app/status.py", "countersign_core/status.py")
WRITE_NAMES = {"commit", "commit_batch", "write_plan", "sign_reviewed", "revoke", "apply_draft", "reject_draft", "reject_powerbi_draft", "recheck", "save_draft", "process_draft",
               "backfill", "write_snapshot", "log_draft_event", "run_build",
               "write_text", "write_bytes", "unlink", "rmdir", "mkdir", "rename", "touch", "rmtree", "move"}
WRITE_MODULES = {"subprocess", "shutil"}


def write_problems(path: Path) -> list[str]:
    """Anything in this file that could sign, reject, apply, run a program or change a file."""
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Name) and node.id in WRITE_NAMES:
            found.append(f"line {node.lineno}: {node.id}")
        elif isinstance(node, ast.Attribute) and (node.attr in WRITE_NAMES or
                                                  (node.attr == "append" and getattr(node.value, "id", "") == "ledger")):
            found.append(f"line {node.lineno}: .{node.attr}")
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] + ([node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
            found += [f"line {node.lineno}: imports {n}" for n in names
                      if n.split(".")[0] in WRITE_MODULES or n.split(".")[-1] in WRITE_NAMES]
        elif isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "open":
            mode = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "mode"), None)
            if not (isinstance(mode, ast.Constant) and isinstance(mode.value, str) and not set(mode.value) & set("wax+")):
                if mode is not None:
                    found.append(f"line {node.lineno}: open() with a write mode")
    return found


def read_only_problems(scripts_dir: Path) -> list[str]:
    problems = []
    for rel in READ_ONLY_FILES:
        path = scripts_dir / rel
        if not path.exists():
            problems.append(f"{rel} is missing")
            continue
        problems += [f"{rel} {p}" for p in write_problems(path)]
    return problems


def _imports(path: Path) -> list[str]:
    names = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.append(node.module)
    return names


def import_problems(scripts_dir: Path) -> list[str]:
    problems = []
    for path in sorted(scripts_dir.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(scripts_dir).as_posix()
        in_app = rel.startswith(f"{APP_DIR}/")
        for name in _imports(path):
            top = name.split(".")[0]
            if top == "streamlit" and not in_app:
                problems.append(f"{rel} imports {name}; only scripts/{APP_DIR}/ may import Streamlit")
            if in_app and top in AI_SIDE:
                problems.append(f"{rel} imports {name}; the review app must not load the AI side")
    return problems
