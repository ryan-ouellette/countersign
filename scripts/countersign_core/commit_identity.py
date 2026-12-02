"""The commit identity guard: every commit in this repo carries the identity of a signer listed in signers.yml.

Step 2b of docs/plans/enterprise.md. The guard knows only what is allowed: the name and email of each
signer in governance/signers.yml, read at run time. It never names any other address, and when something
fails it says which commit, tag or setting is wrong and what is allowed, never the wrong value itself,
because a CI log on a public repository is public. Emails are compared ignoring case.

Which list a commit is checked against: signers.yml as it was in the commit's parent (any parent, for a
merge). Today's list is used only when no parent has a signers.yml, such as the root commit. So removing a
signer never fails their old commits, and a commit can't approve itself by adding its own email.

    allow_list(project)               today's (name, email) pairs, from the git identity source's people()
    would_commit_problems(project)    layer 1: the identity git would use for the next commit
    hooks_path_problem(project)       layer 1 on a person's machine: the pre-push hook is turned on
    check_history(project, revs)      layers 2 and 4: every commit reachable from HEAD (or each rev),
                                      and every annotated tag's tagger
    configure(project, signer)        layer 3: the repo-level identity, useConfigOnly and core.hooksPath

Plain git commands only: no network, no user interface. Nothing here prints; callers show the results.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field

import yaml

from .identity import GitSigners
from .project import Project

SIGNERS_PATH = "governance/signers.yml"     # as git names it, inside any commit
HOOKS_PATH = ".githooks"
SETUP_HINT = "run setup.ps1 (it sets this repo's identity from governance/signers.yml)"
_IDENT = re.compile(r"^(?P<name>.*) <(?P<email>[^<>]*)> \d+ [+-]\d{4}$")


class CommitIdentityError(RuntimeError):
    """configure could not run; the message says why and never contains an address that isn't listed."""


@dataclass
class HistoryResult:
    commits: int = 0
    tags: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


# ---------------------------------------------------------------- git

def _git(project: Project, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=project.root, capture_output=True, text=True, encoding="utf-8",
                          input=stdin, timeout=60)


def _git_out(project: Project, *args: str) -> str:
    run = _git(project, *args)
    if run.returncode != 0:
        raise CommitIdentityError(f"git {args[0]} failed (exit code {run.returncode})")
    return run.stdout


# ---------------------------------------------------------------- the allow-list

def _pairs(signers: dict) -> frozenset[tuple[str, str]]:
    return frozenset((str(e.get("name", "")), str(e.get("email", "")).lower())
                     for e in (signers or {}).values() if isinstance(e, dict) and e.get("email"))


def _today(project: Project) -> dict[str, dict]:
    """Today's people, from the git identity source. Always git, whatever adapters.identity says: commits
    are git's."""
    return {s.id: {"name": s.name, "email": s.email} for s in GitSigners(project).people().values()}


def allow_list(project: Project) -> frozenset[tuple[str, str]]:
    """Today's allowed (name, lower-case email) pairs: exactly the signers in governance/signers.yml."""
    return _pairs(_today(project))


def _pairs_from_text(text: str) -> frozenset[tuple[str, str]]:
    try:
        doc = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return frozenset()                    # an unreadable old list allows nobody
    return _pairs(doc.get("signers") if isinstance(doc, dict) else {})


class _Lists:
    """signers.yml as it was in any commit, read with git cat-file (writes nothing), cached by file ID."""

    def __init__(self, project: Project):
        self.project = project
        self.blob_of: dict[str, str | None] = {}
        self.by_blob: dict[str, frozenset[tuple[str, str]]] = {}

    def load(self, commits: list[str]) -> None:
        wanted = [c for c in dict.fromkeys(commits) if c not in self.blob_of]
        if not wanted:
            return
        run = _git(self.project, "cat-file", "--batch-check=%(objectname) %(objecttype)",
                   stdin="".join(f"{c}:{SIGNERS_PATH}\n" for c in wanted))
        lines = run.stdout.splitlines()
        if run.returncode != 0 or len(lines) != len(wanted):
            raise CommitIdentityError("git cat-file could not read signers.yml from the history")
        for commit, line in zip(wanted, lines):
            parts = line.split()
            self.blob_of[commit] = parts[0] if len(parts) == 2 and parts[1] == "blob" else None

    def of(self, commit: str) -> frozenset[tuple[str, str]] | None:
        """The list in this commit, or None when it has no signers.yml."""
        self.load([commit])
        blob = self.blob_of[commit]
        if blob is None:
            return None
        if blob not in self.by_blob:
            self.by_blob[blob] = _pairs_from_text(_git_out(self.project, "cat-file", "blob", blob))
        return self.by_blob[blob]


def _emails(pairs: frozenset[tuple[str, str]]) -> set[str]:
    return {email for _, email in pairs}


# ---------------------------------------------------------------- layer 1: the next commit

def _head(project: Project) -> str | None:
    run = _git(project, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    return run.stdout.strip() if run.returncode == 0 else None


def next_commit_list(project: Project) -> frozenset[tuple[str, str]]:
    """The list the next commit is checked against: HEAD's signers.yml, or today's if HEAD has none."""
    head = _head(project)
    listed = _Lists(project).of(head) if head else None
    return listed if listed is not None else allow_list(project)


def would_commit_problems(project: Project) -> list[str]:
    """Layer 1: the author and committer git would use for the next commit must both be a listed signer.

    Uses `git var`, so environment overrides such as GIT_AUTHOR_EMAIL and conditional includes count.
    """
    allowed = next_commit_list(project)
    names = sorted(name for name, _ in allowed)
    problems = []
    for role, variable in (("author", "GIT_AUTHOR_IDENT"), ("committer", "GIT_COMMITTER_IDENT")):
        run = _git(project, "var", variable)
        match = _IDENT.match(run.stdout.strip()) if run.returncode == 0 else None
        if match is None:
            problems.append(f"git has no {role} identity for this repo; {SETUP_HINT}")
            continue
        name, email = match["name"], match["email"].lower()
        if (name, email) in allowed:
            continue
        if email not in _emails(allowed):
            problems.append(f"the next commit's {role} email is not one listed in {SIGNERS_PATH}; {SETUP_HINT}")
        else:
            problems.append(f"the next commit's {role} name does not match the name listed with that email in "
                            f"{SIGNERS_PATH} (allowed: {', '.join(names) or 'nobody'}); {SETUP_HINT}")
    return problems


def hooks_path_problem(project: Project) -> str | None:
    value = _git(project, "config", "--local", "--get", "core.hooksPath").stdout.strip()
    if value == HOOKS_PATH:
        return None
    return f"core.hooksPath is not {HOOKS_PATH}, so the pre-push hook is off; {SETUP_HINT}"


# ---------------------------------------------------------------- layers 2 and 4: the history

def check_history(project: Project, revs: list[str] | None = None) -> HistoryResult:
    """Every commit reachable from HEAD (or from each rev) and every annotated tag, against its parent's list."""
    result = HistoryResult()
    if _git(project, "rev-parse", "--is-shallow-repository").stdout.strip() == "true":
        result.problems.append("history is incomplete (shallow clone); fetch the full history "
                               "(git fetch --unshallow, or fetch-depth: 0 in CI)")
        return result
    if not revs:
        if _head(project) is None:
            return result                     # no commits yet
        revs = ["HEAD"]
    for rev in revs:
        if _git(project, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}").returncode != 0:
            result.problems.append(f"{rev} is not a commit in this repository")
    if result.problems:
        return result

    # Raw emails (%ae, %ce), with the mailmap off, so a .mailmap can't disguise one.
    log = _git_out(project, "-c", "log.mailmap=false", "log", "--no-use-mailmap",
                   "--format=%H%x1f%P%x1f%ae%x1f%ce", *revs, "--")
    commits = [line.split("\x1f") for line in log.splitlines() if line]
    lists = _Lists(project)
    lists.load([p for _, parents, _, _ in commits for p in parents.split()])
    today = allow_list(project)
    for sha, parents, author, committer in commits:
        result.commits += 1
        parent_lists = [lists.of(p) for p in parents.split()]
        parent_lists = [listed for listed in parent_lists if listed is not None]
        allowed = set().union(*map(_emails, parent_lists)) if parent_lists else _emails(today)
        source = "its parent" if parent_lists else "today (no parent has one)"
        for role, email in (("author", author), ("committer", committer)):
            if email.lower() not in allowed:
                result.problems.append(f"commit {sha[:12]}: {role} email is not listed in {SIGNERS_PATH} "
                                       f"as of {source}")

    tags = _git_out(project, "for-each-ref", "refs/tags",
                    "--format=%(objecttype)%1f%(refname:short)%1f%(taggeremail)%1f%(*objectname)%1f%(*objecttype)")
    for line in tags.splitlines():
        kind, name, email, target, target_type = (line.split("\x1f") + [""] * 5)[:5]
        if kind != "tag":
            continue                          # a lightweight tag has no tagger
        result.tags += 1
        listed = lists.of(target) if target and target_type == "commit" else None
        allowed = _emails(listed if listed is not None else today)
        if email.strip("<>").lower() not in allowed:
            result.problems.append(f"tag {name}: tagger email is not listed in {SIGNERS_PATH} "
                                   f"as of the commit it tags")
    return result


# ---------------------------------------------------------------- layer 3: configure

def configure(project: Project, signer: str | None = None) -> list[str]:
    """Set this repo's own identity from signers.yml, plus useConfigOnly and core.hooksPath. Returns what it did.

    Writes only .git/config (git config --local), never the global config. Safe to run again.
    """
    signers = _today(project)
    ids = sorted(signers)
    if not ids:
        raise CommitIdentityError(f"{SIGNERS_PATH} lists no signers, so there is no identity to set")
    if signer is None:
        if len(ids) != 1:
            raise CommitIdentityError(f"{SIGNERS_PATH} lists {len(ids)} signers; pick one with -Signer "
                                      f"(--signer): {', '.join(ids)}")
        signer = ids[0]
    if signer not in signers:
        raise CommitIdentityError(f"{signer!r} is not listed in {SIGNERS_PATH}; signers: {', '.join(ids)}")
    entry = signers[signer]
    name, email = str(entry.get("name") or ""), str(entry.get("email") or "")
    if not name or not email:
        raise CommitIdentityError(f"{signer} needs both a name and an email in {SIGNERS_PATH}")

    old_email = _git(project, "config", "--local", "--get", "user.email").stdout.strip()
    settings = [("user.name", name), ("user.email", email), ("user.useConfigOnly", "true"),
                ("core.hooksPath", HOOKS_PATH)]
    for key, value in settings:
        _git_out(project, "config", "--local", key, value)
    done = [f"{key} = {value}" for key, value in settings]
    if old_email and old_email.lower() != email.lower():
        done.append("replaced a different repo-level user.email")
    return done
