"""Where Countersign is running: on a person's machine, or in CI.

One definition, used by the AI gateway (offline mode) and by dbt_state (stand-in build results), so the
two can never disagree about what "in CI" means.

    in_ci()              GitHub Actions sets CI=true; Azure DevOps Pipelines sets TF_BUILD=True
    offline()            the gateway refuses every real model call and never reads .env. CI always turns it
                         on, and COUNTERSIGN_OFFLINE=1 turns it on anywhere. In CI it can't be turned off.
    stand_ins_allowed()  labelled stand-in dbt build results may be made and read (tests/support.py, in
                         temporary test projects only). Needs both CI and an explicit COUNTERSIGN_OFFLINE=1.
"""

from __future__ import annotations

import os

OFFLINE_VARIABLE = "COUNTERSIGN_OFFLINE"
CI_VARIABLES = ("CI", "TF_BUILD")
_TRUE = {"1", "true", "yes", "on"}


def _set(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _TRUE


def in_ci() -> bool:
    return any(_set(name) for name in CI_VARIABLES)


def offline() -> bool:
    return in_ci() or _set(OFFLINE_VARIABLE)


def offline_reason() -> str:
    """Which variable turned offline mode on, for error messages."""
    on = [name for name in (*CI_VARIABLES, OFFLINE_VARIABLE) if _set(name)]
    return ", ".join(on) if on else "nothing (offline mode is off)"


def stand_ins_allowed() -> bool:
    return in_ci() and _set(OFFLINE_VARIABLE)
