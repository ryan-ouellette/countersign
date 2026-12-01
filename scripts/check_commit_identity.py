"""The commit identity guard: every commit carries the email of a signer listed in governance/signers.yml.

    --history             check every commit reachable from HEAD, and every annotated tag (layer 2). Each
                          commit is checked against signers.yml as it was in its parent; today's list only
                          when no parent has one. Run by run_pipeline.ps1, by CI and by the pre-push hook.
    --history --rev SHA   check what is reachable from SHA instead of HEAD (repeatable). The pre-push hook
                          passes each commit being pushed; CI passes a pull request's head commit.
    --configure           set this repo's own user.name and user.email from signers.yml, plus
                          user.useConfigOnly = true and core.hooksPath = .githooks (layer 3). Run by
                          setup.ps1. With several signers, pick one with --signer ID.

A failure names the commit, tag or setting and what is wrong, never the address itself, and exits with
code 1. See step 2b of docs/plans/enterprise.md.

Usage (from the project root):
    python scripts/check_commit_identity.py --history
    python scripts/check_commit_identity.py --configure [--signer ID]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from countersign_core.commit_identity import (  # noqa: E402
    SIGNERS_PATH, CommitIdentityError, check_history, configure)
from countersign_core.project import Project  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check or set this repo's commit identity.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--history", action="store_true", help="check every commit and annotated tag")
    mode.add_argument("--configure", action="store_true", help="set the repo-level identity from signers.yml")
    parser.add_argument("--rev", action="append", default=[], help="with --history: check from this commit")
    parser.add_argument("--signer", help="with --configure: the signer ID to commit as")
    args = parser.parse_args(argv)
    if args.rev and not args.history:
        parser.error("--rev goes with --history")
    if args.signer and not args.configure:
        parser.error("--signer goes with --configure")

    project = Project()
    if args.configure:
        try:
            done = configure(project, args.signer)
        except CommitIdentityError as e:
            print(f"Commit identity not set: {e}")
            return 1
        print("Set this repo's commit identity (.git/config only; the global config is untouched):")
        print("\n".join(f"  {line}" for line in done))
        return 0

    try:
        result = check_history(project, args.rev or None)
    except CommitIdentityError as e:
        print(f"Commit identity check failed: {e}")
        return 1
    where = ", ".join(r[:12] for r in args.rev) if args.rev else "HEAD"
    if not result.ok:
        print(f"Commit identity check failed ({len(result.problems)} problem(s), checking from {where}):")
        print("\n".join(f"  - {p}" for p in result.problems))
        print(f"Only the emails listed in {SIGNERS_PATH} may author, commit or tag. Fix the commits "
              f"(for example, git commit --amend --reset-author after running setup.ps1) before pushing.")
        return 1
    print(f"Commit identity: {result.commits} commit(s) from {where} and {result.tags} annotated tag(s) checked; "
          f"every author, committer and tagger email is listed in {SIGNERS_PATH} as of its parent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
