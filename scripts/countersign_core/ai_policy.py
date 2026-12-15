"""The one policy the AI gateway applies, built from two files (enterprise step 8, R-091, R-033).

    governance/ai_policy.yml      the gateway's mechanics: allow-list, detectors and exceptions, block on
                                  detection, audit log, MCP sources. Every key required; no other key allowed
    governance/organization.yml   the sensitivity block: ceilings, what unclassified content and typed text
                                  count as, public-only providers, sample-value levels (countersign_core/settings.py
                                  holds their rules and safe floors)

load_policy() joins them into one flat dict with today's key names, so the gateway, the MCP server, draft_metric.py
and the safety checks all read the same policy, and its fingerprint (policy_sha256 in the audit log) covers both
files. A sensitivity key written in ai_policy.yml as well stops with the reason: nothing picks one of the two.
Nothing falls back to a default. This is the only code that reads ai_policy.yml (a safety check enforces it).

Plain YAML reading only: no network, no Streamlit, nothing from the AI side.
"""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any

import yaml

from . import settings as org
from .project import Project

# The mechanics keys, each required in ai_policy.yml.
MECHANICS_KEYS = ("allowed_kinds", "detectors", "detector_exceptions", "on_detection", "audit_log",
                  "log_full_prompt", "mcp_sources", "expression_text")

# expression_text (C6): what is removed from a formula (DAX) before it may be sent as kind "expression". Comments are
# always removed; there is no value that keeps them.
STRIP_LITERALS = "strip_literals_and_comments"
STRIP_COMMENTS = "strip_comments"
EXPRESSION_TEXT_CHOICES = (STRIP_LITERALS, STRIP_COMMENTS)


def _where(project: Project, path: Path) -> str:
    try:
        return project.rel(path)
    except ValueError:
        return Path(path).as_posix()


def mechanics_problems(data: Any, duplicates: list[str], project: Project) -> list[str]:
    """Every problem in ai_policy.yml's parsed contents. An empty list means it is valid and complete."""
    settings_file = project.rel(project.settings)
    if not isinstance(data, dict):
        return duplicates + [f"the file: must be a map of policy keys, found {org._kind(data)}"]
    problems = list(duplicates)
    for key in data:
        if key in org.SENSITIVITY_KEYS:
            problems.append(f"{key}: is set here and in {settings_file} (sensitivity.{key}). It belongs only in "
                            f"{settings_file}; remove it from this file")
        elif key not in MECHANICS_KEYS:
            close = difflib.get_close_matches(str(key), MECHANICS_KEYS, n=1)
            hint = f" (did you mean {close[0]}?)" if close else ""
            name = key if isinstance(key, str) and org._WORD.fullmatch(key) else "(name not shown)"
            problems.append(f"{name}: unknown key{hint}")
    for key in MECHANICS_KEYS:
        if key not in data:
            problems.append(f"{key}: missing")
    if "on_detection" in data and data["on_detection"] != "block":
        problems.append("on_detection: only block is supported; silently removing text could hide a "
                        "classification mistake")
    if "detectors" in data and (not isinstance(data["detectors"], dict) or not data["detectors"]):
        problems.append("detectors: must list at least one detector")
    if "audit_log" in data and (not isinstance(data["audit_log"], str) or not data["audit_log"].strip()):
        problems.append("audit_log: must be the path of the audit log; every exchange is logged")
    if "log_full_prompt" in data and not isinstance(data["log_full_prompt"], bool):
        problems.append(f"log_full_prompt: must be true or false, found {org._kind(data['log_full_prompt'])}")
    if "allowed_kinds" in data and (not isinstance(data["allowed_kinds"], list)
                                    or not all(isinstance(k, str) for k in data["allowed_kinds"])):
        problems.append("allowed_kinds: must be a list of content kinds")
    if "detector_exceptions" in data and not isinstance(data["detector_exceptions"], list):
        problems.append("detector_exceptions: must be a list of patterns ([] for none)")
    if "mcp_sources" in data and not isinstance(data["mcp_sources"], dict):
        problems.append("mcp_sources: must be a map ({} for none)")
    if "expression_text" in data and data["expression_text"] not in EXPRESSION_TEXT_CHOICES:
        problems.append(f"expression_text: must be {' or '.join(EXPRESSION_TEXT_CHOICES)}; comments in a formula are "
                        f"always removed, so nothing keeps them")
    return problems


def load_mechanics(project: Project, path: Path | None = None) -> dict:
    """ai_policy.yml (or a test copy at path), checked. Raises SettingsError."""
    path = Path(path) if path is not None else project.ai_policy
    where = _where(project, path)
    if not path.exists():
        raise org.SettingsError(where, [f"{where} is missing"])
    try:
        data, duplicates = org._read(path)
    except yaml.YAMLError as e:
        raise org.SettingsError(where, [f"not valid YAML: {e}"]) from None
    problems = mechanics_problems(data, duplicates, project)
    if problems:
        raise org.SettingsError(where, problems)
    return data


def load_sensitivity(project: Project) -> dict:
    """The sensitivity block of organization.yml, every key and floor checked. Raises SettingsError."""
    return dict(org.load_setting(project, "sensitivity"))


def load_policy(project: Project | None = None, mechanics_path: Path | None = None) -> dict:
    """The combined policy: ai_policy.yml's mechanics plus organization.yml's sensitivity block, under today's
    flat key names. Raises SettingsError listing the problems in whichever file has them."""
    project = project or Project()
    mechanics = load_mechanics(project, mechanics_path)
    sensitivity = load_sensitivity(project)
    return {**mechanics, **sensitivity}
