"""The demo policy and what the gateway did with it, recorded from the gateway before step 8 (commit 228a8dc).

The safety checks and tests compare today's gateway against these, so moving the sensitivity settings into
organization.yml (or any later change) can't quietly change what reaches a model or an agent. A deliberate
policy change updates the pin here in the same commit (the owner's answer Q5, 2026-12-03).

Plain data: no network, nothing from the AI side.
"""

from __future__ import annotations

# policy_sha256 of the demo's combined policy (the audit log's fingerprint).
DEMO_POLICY_SHA = "86981843dfb0b0b4"

# The demo's sensitivity values, as they were in ai_policy.yml before the move.
DEMO_SENSITIVITY = {
    "max_sensitivity_sent": "internal",
    "unclassified_as": "confidential",
    "user_input_as": "public",
    "sample_values_allowed_for": ["public"],
    "public_only_providers": ["gemini"],
    "audience_ceilings": {"mcp_agent": "internal"},
}

# A fixed set of pieces: (kind, sensitivity). None means unclassified. Each piece's source is "kind:level".
PIECES = [
    ("instruction", "public"), ("request", "public"), ("request", "internal"),
    ("definition", "public"), ("definition", "internal"),
    ("description", "public"), ("description", "internal"), ("description", "confidential"),
    ("description", "restricted"), ("description", None),
    ("evidence", "public"), ("evidence", "internal"), ("evidence", None),
    ("test_name", "public"), ("status", "internal"),
    ("sample_values", "public"), ("sample_values", "internal"), ("other_kind", "public"),
]


def source(kind: str, level: str | None) -> str:
    return f"{kind}:{level or 'unclassified'}"


_INTERNAL_SENT = ["instruction:public", "request:public", "request:internal", "definition:public",
                  "definition:internal", "description:public", "description:internal", "evidence:public",
                  "evidence:internal", "test_name:public", "status:internal"]
_INTERNAL_WITHHELD = ["description:confidential", "description:restricted", "description:unclassified",
                      "evidence:unclassified", "sample_values:public", "sample_values:internal", "other_kind:public"]

# Per audience: the effective ceiling, and the sources sent and withheld, in order.
BASELINE = {
    "claude": {"ceiling": "internal", "sent": _INTERNAL_SENT, "withheld": _INTERNAL_WITHHELD},
    "gemini": {"ceiling": "public",
               "sent": ["instruction:public", "request:public", "definition:public", "description:public",
                        "evidence:public", "test_name:public"],
               "withheld": ["request:internal", "definition:internal", "description:internal",
                            "description:confidential", "description:restricted", "description:unclassified",
                            "evidence:internal", "evidence:unclassified", "status:internal", "sample_values:public",
                            "sample_values:internal", "other_kind:public"]},
    "ollama": {"ceiling": "internal", "sent": _INTERNAL_SENT, "withheld": _INTERNAL_WITHHELD},
    "mcp_agent": {"ceiling": "internal", "sent": _INTERNAL_SENT, "withheld": _INTERNAL_WITHHELD},
}
