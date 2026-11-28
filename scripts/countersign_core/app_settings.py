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
}
LAUNCHER_FLAGS = ("--server.address 127.0.0.1", "--browser.gatherUsageStats false", "--server.headless true")
APP_DIR = "review_app"
AI_SIDE = {"ai_gateway", "draft_metric", "mcp_server"}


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
