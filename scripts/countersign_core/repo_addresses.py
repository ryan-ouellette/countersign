"""Which email addresses may be written in the repository (step 2b of docs/plans/enterprise.md, with the owner's
answer to Connectors question 1 on 2026-12-03).

    1. A listed signer's address (governance/signers.yml) may appear anywhere: the ledger and signers.yml
       hold it.
    2. An address on a reserved example domain (example.com, example.org, example.net, or any domain ending
       in .example) may appear only in files under fixtures/ and tests/: made-up people in the fixture tenant
       and in tests.
    3. Every other address is refused everywhere: a real-domain address even under fixtures/ and tests/, and
       a reserved-domain address anywhere else.

A problem names the file and line, never the address (a CI log on a public repository is public).

    is_reserved(domain)                    a reserved example domain
    address_problems(rel, text, allowed)   the problems in one file's text
    repo_files(project)                    tracked files plus untracked ones git doesn't ignore
    repo_problems(project)                 every problem in the repository
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import yaml

from .project import Project

RESERVED_DOMAINS = ("example.com", "example.org", "example.net")
RESERVED_SUFFIX = ".example"
EXAMPLE_FOLDERS = ("fixtures/", "tests/")
EMAIL_SHAPED = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def is_reserved(domain: str) -> bool:
    domain = domain.lower().rstrip(".")
    return domain in RESERVED_DOMAINS or domain.endswith(RESERVED_SUFFIX)


def signer_addresses(project: Project) -> set[str]:
    data = yaml.safe_load(project.signers.read_text(encoding="utf-8")) or {}
    return {str(s.get("email", "")).lower() for s in (data.get("signers") or {}).values()
            if isinstance(s, dict) and s.get("email")}


def address_problems(rel: str, text: str, allowed: set[str]) -> list[str]:
    in_examples = rel.startswith(EXAMPLE_FOLDERS)
    problems = []
    for number, line in enumerate(text.splitlines(), 1):
        for match in EMAIL_SHAPED.finditer(line):
            address = match.group(0).rstrip(".").lower()
            if address in allowed:
                continue
            domain = address.rsplit("@", 1)[1]
            if is_reserved(domain):
                if not in_examples:
                    problems.append(f"{rel}:{number}: a reserved example address outside fixtures/ and tests/")
            else:
                problems.append(f"{rel}:{number}: an email address that isn't a listed signer's"
                                + (" (only reserved example domains are allowed here)" if in_examples else ""))
    return problems


def repo_files(project: Project) -> list[str]:
    run = subprocess.run(["git", "-C", str(project.root), "ls-files", "--cached", "--others", "--exclude-standard"],
                         capture_output=True, text=True, timeout=60, check=True)
    return sorted({line.strip() for line in run.stdout.splitlines() if line.strip()})


def repo_problems(project: Project) -> list[str]:
    allowed = signer_addresses(project)
    problems = []
    for rel in repo_files(project):
        path: Path = project.root / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue                       # binary files hold no addresses we write
        problems += address_problems(rel, text, allowed)
    return problems
