"""Who is signing: the git identity on this machine must match the signer named on the command.

governance/signers.yml maps each signer ID (the name used in owner fields) to the git user.name and
user.email that person signs from, and their role. All three are recorded in every new ledger entry.

Roles: the file's allowed_roles lists which roles this organization lets sign, from ledger.ROLES
(Business Analyst, Business Owner, Product Owner). A signer with no role, or a role that isn't
allowed, can't sign. There is no default role.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass

import yaml

from .ledger import ROLES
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


def _signers_doc(project: Project) -> dict | None:
    if not project.signers.exists():
        return None
    return yaml.safe_load(project.signers.read_text(encoding="utf-8")) or {}


def load_signers(project: Project) -> dict[str, dict]:
    return (_signers_doc(project) or {}).get("signers") or {}


def allowed_roles(project: Project) -> list[str]:
    roles = (_signers_doc(project) or {}).get("allowed_roles")
    return [str(r) for r in roles] if isinstance(roles, list) else []


def signer_role(project: Project, signer: str) -> str | None:
    role = (load_signers(project).get(signer) or {}).get("role")
    return str(role) if role else None


def role_problems(project: Project, signer: str, typed_role: str | None = None) -> list[str]:
    """Why this signer can't sign in their role. Empty means the role is allowed."""
    where = project.rel(project.signers)
    doc = _signers_doc(project)
    if doc is None:
        return [f"{where} is missing, so nobody can sign"]
    problems = []
    allowed = allowed_roles(project)
    if not allowed:
        problems.append(f"{where} has no allowed_roles, so no role may sign")
    unknown = [r for r in allowed if r not in ROLES]
    if unknown:
        problems.append(f"allowed_roles in {where} lists {', '.join(map(repr, unknown))}; "
                        f"only {', '.join(ROLES)} can sign")
    if typed_role is not None and typed_role not in ROLES:
        problems.append(f"role {typed_role!r} is not one of {', '.join(ROLES)}")
    if signer not in load_signers(project):
        return problems                       # identity_problems reports an unlisted signer
    role = signer_role(project, signer)
    if role is None:
        problems.append(f"{signer} has no role in {where}; there is no default role")
        return problems
    if role not in ROLES:
        problems.append(f"{signer}'s role {role!r} is not one of {', '.join(ROLES)}")
    elif role not in allowed:
        problems.append(f"{signer}'s role {role} is not in allowed_roles in {where}")
    if typed_role is not None and typed_role != role:
        problems.append(f"the role given ({typed_role}) does not match {signer}'s role in {where} ({role})")
    return problems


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
