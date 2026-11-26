"""Who is signing: the git identity on this machine must match the signer named on the command.

governance/signers.yml maps each signer ID (the name used in owner fields) to the git user.name and
user.email that person signs from. Both are recorded in every ledger entry.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass

import yaml

from .project import Project


@dataclass(frozen=True)
class GitIdentity:
    name: str
    email: str


def git_identity(project: Project) -> GitIdentity:
    def get(key: str) -> str:
        result = subprocess.run(["git", "config", key], cwd=project.root, capture_output=True, text=True)
        return result.stdout.strip()
    return GitIdentity(get("user.name"), get("user.email"))


def load_signers(project: Project) -> dict[str, dict]:
    if not project.signers.exists():
        return {}
    return (yaml.safe_load(project.signers.read_text(encoding="utf-8")) or {}).get("signers") or {}


def identity_problems(project: Project, signer: str, identity: GitIdentity) -> list[str]:
    signers = load_signers(project)
    if signer not in signers:
        return [f"{signer!r} is not listed in {project.rel(project.signers)}"]
    expected = signers[signer]
    problems = []
    if not identity.name or not identity.email:
        problems.append("git user.name and user.email must both be set on this machine")
    if identity.name != str(expected.get("name", "")):
        problems.append(f"git user.name is {identity.name!r}, but {signer} signs as {expected.get('name')!r}")
    if identity.email.lower() != str(expected.get("email", "")).lower():
        problems.append(f"git user.email does not match the email listed for {signer}")
    return problems
