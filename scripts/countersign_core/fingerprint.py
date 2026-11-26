"""Fingerprints: a SHA-256 of an item's definition in a fixed, sorted form.

Comments, spacing around text, key order and line endings never change a fingerprint; any change
to what the item says or does does. Signature fields are removed before hashing (see items.py),
so signing an item never changes the thing that was signed.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json


def _normalize(value):
    if isinstance(value, dict):
        return {str(k): _normalize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize(v) for v in value]
    if isinstance(value, str):
        return value.replace("\r\n", "\n").strip()
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return value


def canonical(value) -> str:
    return json.dumps(_normalize(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def fingerprint(value) -> str:
    return sha256_text(canonical(value))


def code_fingerprint(text: str) -> str:
    """Fingerprint of a code file: line endings and trailing blank space at the end do not count."""
    return sha256_text(text.replace("\r\n", "\n").rstrip() + "\n")
