"""How sensitive a piece of the semantic layer is, read from its own metadata.

Plain lookups with no network and no policy: the AI gateway (scripts/ai_gateway.py) applies the policy
to these levels, and the drafting core uses them to label what it loads. Kept here so the core can
classify things without importing the gateway.
"""

from __future__ import annotations

import re


def _meta(obj: dict) -> dict:
    return {**(obj.get("meta") or {}), **((obj.get("config") or {}).get("meta") or {})}


def sensitivity_of(node: dict | None, column: dict | None = None) -> str | None:
    """Column level overrides model or source level. Returns None when nothing is classified."""
    for obj in (column, node):
        if obj:
            level = _meta(obj).get("sensitivity")
            if level:
                return str(level).lower()
    if node and node.get("resource_type") == "source":
        level = (node.get("source_meta") or {}).get("sensitivity")
        if level:
            return str(level).lower()
    return None


def sensitivity_of_document(text: str) -> str | None:
    """Reference documents declare their level on a line like 'Sensitivity: public' near the top."""
    for line in text.splitlines()[:10]:
        match = re.match(r"\s*sensitivity\s*:\s*([a-z]+)", line, re.IGNORECASE)
        if match:
            return match.group(1).lower()
    return None
