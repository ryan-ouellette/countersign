"""The AI gateway: the only way anything in Countersign reaches an AI model.

Every request is assembled from labelled pieces of content (Item), and the gateway applies one policy before
anything leaves this machine. countersign_core/ai_policy.py builds it from two files: the mechanics in
governance/ai_policy.yml (allow-list, detectors, block on detection, audit log) and the sensitivity block in
governance/organization.yml (ceilings, what unclassified content and typed text count as, public-only providers,
sample-value levels). The sensitivity half always comes from this repository's organization.yml, like the
provider list. Its floors are enforced twice: by the settings rules, and again here (no ceiling above
confidential, gemini always public, the lowest ceiling that applies wins, sample values for public columns only):

    0. Providers        only providers listed in adapters.ai_providers in governance/organization.yml may be
                        called (R-030). Read from this repository's file on every call; refused calls are
                        logged as blocked_provider. An empty list means no provider may be called. It covers
                        the models Countersign calls itself, not agents that call Countersign over MCP
    1. Allow-list       only approved kinds of content (definitions, descriptions, evidence...)
    2. Classification   nothing above the audience's ceiling; unclassified counts as at least confidential
    3. Detectors        patterns such as SSNs, emails, phone and card numbers block the request
    4. Block or pass    detections stop the request and say where the text came from
    5. Audit log        every request and every refusal is written to the audit log

The model's answer is checked by the same detectors on the way back. Model connections live only
in this file; scripts/check_ai_safety.py fails if any other file tries to reach a model directly.

Offline mode (countersign_core.runtime.offline: on in CI, or with COUNTERSIGN_OFFLINE=1) refuses every
real model call and never reads .env. A test stand-in model (responder) still works.

Tests try other provider lists with stand_in_providers, a code argument that only works together with a
stand-in model. A gateway with a stand-in can't reach a model at all (send() asks the stand-in, list_models()
refuses), so a looser list given that way never lets a real call through. No environment variable, path or
setting can change the list the gateway reads.
"""

from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_POLICY = PROJECT_ROOT / "governance" / "ai_policy.yml"


@dataclass
class Item:
    """One piece of content that may be sent to a model."""
    kind: str                    # one of the policy's allowed_kinds (or something the policy refuses)
    text: str
    source: str                  # where it came from, e.g. dbt:fct_x.amount, ref:file.md#3, mcp:catalog/...
    sensitivity: str | None      # public, internal, confidential, restricted, or None when unclassified
    label: str = ""              # section heading used when the prompt is assembled


class GatewayBlocked(Exception):
    def __init__(self, message: str, findings: list[dict]):
        super().__init__(message)
        self.findings = findings


class ProviderRefused(GatewayBlocked):
    """A provider that isn't built or isn't allowed in organization.yml. Nothing was sent."""

    def __init__(self, message: str, provider: str, reason: str, allowed: list[str] | None):
        super().__init__(message, [])
        self.provider, self.reason, self.allowed = provider, reason, allowed


class RateLimited(GatewayBlocked):
    """The provider answered HTTP 429: its rate limit was reached. Logged as rate_limited; the caller decides whether to
    stop, and keeps what it already has."""


class Unavailable(SystemExit):
    """The provider was busy (HTTP 503) or didn't answer in time. Worth another try, so send() tries again before it gives
    up. Left uncaught it ends a script with its message, like every other failed call."""


RETRY_WAITS = (15, 30, 60)          # seconds before each new try after Unavailable; a rate limit (429) is never retried


SETTING = "adapters.ai_providers"
_NAME_SHAPE = re.compile(r"[a-z][a-z0-9_]{0,31}")


def _shown(name: str) -> str:
    """A provider name as it may appear in a message: never a value that could be a key or an endpoint."""
    return f'"{name}"' if isinstance(name, str) and _NAME_SHAPE.fullmatch(name.lower()) else "(value not shown)"


# ---------------------------------------------------------------- classification helpers

# sensitivity_of and sensitivity_of_document live in the core (plain lookups, no network) so the
# drafting core can classify content without importing the gateway. Re-exported here unchanged.
from countersign_core.sensitivity import sensitivity_of, sensitivity_of_document  # noqa: E402,F401
from countersign_core import runtime  # noqa: E402
from countersign_core import settings as org_settings  # noqa: E402  (plain YAML, no network)
from countersign_core.project import Project  # noqa: E402
from countersign_core.ai_policy import load_policy  # noqa: E402  (plain YAML, no network)

LEVELS = list(org_settings.LEVELS)
SettingsError = org_settings.SettingsError        # re-exported: the MCP server imports nothing else from the core


def offline_message() -> str:
    return (f"Offline mode: real model calls are switched off (turned on by {runtime.offline_reason()}). "
            "CI never calls a model; unset COUNTERSIGN_OFFLINE to draft with a real model on your machine.")


# ---------------------------------------------------------------- detectors

def _luhn_ok(digits: str) -> bool:
    total, parity = 0, len(digits) % 2
    for i, ch in enumerate(digits):
        d = int(ch)
        if i % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _mask(value: str) -> str:
    keep = value[-2:]
    return re.sub(r"[A-Za-z0-9]", "*", value[:-2]) + keep


# ---------------------------------------------------------------- the gateway

class Gateway:
    def __init__(self, policy_path: Path = DEFAULT_POLICY, env: dict | None = None,
                 responder: Callable[[str, str, str], str] | None = None, *,
                 stand_in_providers: list[str] | None = None):
        if stand_in_providers is not None and responder is None:
            raise ValueError("stand_in_providers only works with a stand-in model (responder): a gateway that "
                             "can reach a real model always reads adapters.ai_providers from organization.yml")
        # Mechanics from policy_path (tests pass a copy), sensitivity from this repository's organization.yml.
        # Raises SettingsError, listing every problem, if either is missing or invalid: nothing falls back.
        self.policy = load_policy(Project(PROJECT_ROOT), Path(policy_path))
        self.env = env if env is not None else load_env()
        self.responder = responder          # tests only: replaces the network call
        self.sleep = time.sleep             # replaced in tests
        self._stand_in_providers = None if stand_in_providers is None else list(stand_in_providers)
        self.log_path = PROJECT_ROOT / self.policy["audit_log"]

    # ---- which providers may be called (R-030)
    def allowed_providers(self) -> list[str]:
        """adapters.ai_providers, read fresh from this repository's organization.yml on every call.

        Raises SettingsError if the file or the key is missing or invalid: nothing falls back to "all".
        Only a gateway with a stand-in model may be given another list (stand_in_providers), checked by the
        same rule as the file.
        """
        if self._stand_in_providers is not None:
            problems = org_settings.value_problems(SETTING, self._stand_in_providers)
            if problems:
                raise org_settings.SettingsError("stand_in_providers", problems)
            return list(self._stand_in_providers)
        return list(org_settings.load_setting(Project(PROJECT_ROOT), SETTING))

    def check_provider(self, provider: str, purpose: str, *, model_levels: dict[str, str] | None = None) -> list[str]:
        """Refuse, and log, a provider that isn't built or isn't allowed. Sends nothing.

        The first thing send() and list_models() do. draft_metric.py calls it too, before gathering evidence,
        so the person gets the message straight away. Returns the allowed list it checked against.
        """
        allowed: list[str] | None = None
        levels = _model_levels(model_levels)
        where = f"governance/organization.yml ({SETTING})"
        if provider not in PROVIDERS:
            close = [c for c in difflib.get_close_matches(str(provider).lower(), list(PROVIDERS), n=1)]
            hint = f" (did you mean {close[0]}?)" if close and _NAME_SHAPE.fullmatch(str(provider).lower()) else ""
            reason, message = "unknown", (f"{_shown(provider)} isn't a provider Countersign knows. "
                                          f"Built: {', '.join(sorted(PROVIDERS))}{hint}.")
        else:
            try:
                allowed = self.allowed_providers()
            except org_settings.SettingsError as e:
                self._refusal(provider, purpose, "settings_invalid", None, e.problems[0] if e.problems else str(e),
                              levels)
                raise ProviderRefused(f"{e}\nNo AI provider can be used until this is fixed.",
                                      provider, "settings_invalid", None) from None
            if provider in allowed:
                return allowed
            if not allowed:
                built = sorted(PROVIDERS)
                reason, message = "none_allowed", (
                    f"No AI provider is allowed. An admin can add one in {where}: "
                    f"{', '.join(built[:-1])} or {built[-1]}.")
            else:
                reason, message = "not_allowed", (
                    f"{provider} isn't an allowed AI provider here.\n"
                    f"Allowed in {where}: {', '.join(allowed)}.\nAn admin can add {provider} there.")
        self._refusal(provider, purpose, reason, allowed, None, levels)
        raise ProviderRefused(message, provider, reason, allowed)

    def _refusal(self, provider: str, purpose: str, reason: str, allowed: list[str] | None,
                 problem: str | None = None, levels: dict | None = None) -> None:
        entry = {"at": dt.datetime.now().isoformat(timespec="seconds"), "purpose": purpose,
                 "provider": provider if provider in PROVIDERS or _shown(provider) != "(value not shown)"
                 else "(value not shown)", **(levels or {}),
                 "items_sent": 0, "decision": "blocked_provider", "refused_because": reason}
        if allowed is not None:
            entry["providers_allowed"] = allowed
        if problem is not None:
            entry["settings_problem"] = problem
        self._log(entry)

    # ---- policy checks
    def _level(self, sensitivity: str | None) -> str:
        level = str(sensitivity or self.policy["unclassified_as"]).lower()
        if level not in LEVELS:
            return "restricted"
        if not sensitivity and LEVELS.index(level) < LEVELS.index(org_settings.UNCLASSIFIED_FLOOR):
            return org_settings.UNCLASSIFIED_FLOOR          # backstop: unclassified is never below confidential
        return level

    def _ceiling(self, audience: str) -> str:
        """Highest sensitivity that may reach this audience (a model provider or an MCP agent).

        The audience's own ceiling if it has one, otherwise max_sensitivity_sent. Then the lowest that applies
        wins: a public-only provider (gemini always) gets public, and nothing is ever above confidential. An
        unknown level counts as public. The settings rules refuse a file that tries otherwise; this is the backstop.
        """
        per_audience = self.policy["audience_ceilings"]
        ceiling = per_audience[audience] if audience in per_audience else self.policy["max_sensitivity_sent"]
        caps = [ceiling if ceiling in LEVELS else "public", org_settings.HIGHEST_CEILING]
        if audience in set(self.policy["public_only_providers"]) | set(org_settings.ALWAYS_PUBLIC_ONLY):
            caps.append("public")
        return min(caps, key=LEVELS.index)

    def typed_text_level(self) -> str:
        """The level given to what a person types (a request, --context). No fallback: the policy is complete."""
        return self.policy["user_input_as"]

    def prepare(self, provider: str, items: list[Item]) -> tuple[list[Item], list[dict]]:
        allowed = set(self.policy["allowed_kinds"])
        ceiling = LEVELS.index(self._ceiling(provider))
        sample_ok = set(self.policy["sample_values_allowed_for"]) & set(org_settings.SAMPLE_VALUE_LEVELS)
        sent, withheld = [], []
        for item in items:
            level = self._level(item.sensitivity)
            reason = None
            if item.kind not in allowed:
                reason = f"kind '{item.kind}' is not on the allow-list"
            elif LEVELS.index(level) > ceiling:
                reason = (f"sensitivity '{level}'" + (" (unclassified)" if not item.sensitivity else "")
                          + f" is above what may be sent to {provider} ('{LEVELS[ceiling]}')")
            elif item.kind == "sample_values" and level not in sample_ok:
                reason = f"sample values are not allowed for '{level}' columns"
            if reason:
                withheld.append({"source": item.source, "kind": item.kind, "sensitivity": level, "reason": reason})
            else:
                sent.append(item)
        return sent, withheld

    def detect(self, text: str) -> list[dict]:
        exceptions = [re.compile(p) for p in self.policy["detector_exceptions"]]
        findings = []
        for name, pattern in self.policy["detectors"].items():
            if pattern == "luhn":
                # not part of a longer number or a decimal, but a sentence may end right after it
                for m in re.finditer(r"(?<!\w)(?<!\d[.,])(?:\d[ -]?){12,18}\d(?!\w|[.,]\d)", text):
                    digits = re.sub(r"\D", "", m.group())
                    if 13 <= len(digits) <= 19 and _luhn_ok(digits):
                        findings.append({"detector": name, "match": _mask(m.group()), "start": m.start(), "end": m.end()})
                continue
            for m in re.finditer(pattern, text):
                context = text[max(0, m.start() - 40): m.end() + 40]
                if any(e.search(context) for e in exceptions):
                    continue
                findings.append({"detector": name, "match": _mask(m.group()), "start": m.start(), "end": m.end()})
        return findings

    @staticmethod
    def assemble(items: list[Item]) -> str:
        parts, current = [], None
        for item in items:
            if item.label and item.label != current:
                parts.append(f"\n## {item.label}")
                current = item.label
            parts.append(item.text)
        return "\n".join(parts).strip() + "\n"

    # ---- the one way out
    # model_levels: the Power BI model a request is about and its level, {model key: level} (C6). It is only recorded, on
    # every audit line the request writes; each piece's own level decides what is sent.
    def send(self, provider: str, system: str, items: list[Item], purpose: str, *,
             model_levels: dict[str, str] | None = None) -> tuple[str, str]:
        allowed = self.check_provider(provider, purpose, model_levels=model_levels)   # always first, stand-in or not
        levels = _model_levels(model_levels)
        if self.responder is None and runtime.offline():
            self._log({"at": dt.datetime.now().isoformat(timespec="seconds"), "purpose": purpose,
                       "provider": provider, "model": self._model_name(provider), **levels, "items_sent": 0,
                       "decision": "blocked_offline", "offline_by": runtime.offline_reason(),
                       "providers_allowed": allowed})
            raise GatewayBlocked(offline_message(), [])
        sent, withheld = self.prepare(provider, items)
        prompt = self.assemble(sent)
        model = self._model_name(provider)
        entry = {
            "at": dt.datetime.now().isoformat(timespec="seconds"),
            "purpose": purpose,
            "provider": provider,
            "model": model,
            **levels,
            "policy_sha256": hashlib.sha256(json.dumps(self.policy, sort_keys=True).encode()).hexdigest()[:16],
            "items_sent": len(sent),
            "sent_by_kind": _count(i.kind for i in sent),
            "sent_by_sensitivity": _count(self._level(i.sensitivity) for i in sent),
            "sent_by_source_type": _count(i.source.split(":")[0] for i in sent),
            "withheld": withheld,
            "prompt_sha256": hashlib.sha256((system + prompt).encode()).hexdigest(),
            "providers_allowed": allowed,
        }

        findings = [{**f, "found_in": "instructions"} for f in self.detect(system)]
        for item in sent:
            findings += [{**f, "found_in": item.source} for f in self.detect(item.text)]
        if findings:
            entry.update(decision="blocked_request", findings=_public_findings(findings))
            self._log(entry)
            raise GatewayBlocked("Request blocked: sensitive-looking content was found before sending.", findings)

        if self.policy["log_full_prompt"]:
            entry["prompt"] = prompt
        try:
            for attempt in range(1, len(RETRY_WAITS) + 2):
                if attempt > 1:
                    entry["attempts"] = attempt          # how many times the content was sent, when more than once
                try:
                    if self.responder is not None:
                        text = self.responder(system, prompt, model)
                    else:
                        text, model = PROVIDERS[provider](self.env, system, prompt)
                    break
                except Unavailable as e:
                    self._wait_or_stop(e, attempt)
            entry["model"] = model
        except RateLimited:                        # the request went out, so it is logged like any other
            entry["decision"] = "rate_limited"
            self._log(entry)
            raise
        except (Exception, SystemExit):            # no key, a refused key, no connection, no answer: logged too
            entry["decision"] = "call_failed"
            self._log(entry)
            raise

        out_findings = self.detect(text)
        entry["response_sha256"] = hashlib.sha256(text.encode()).hexdigest()
        entry["response_chars"] = len(text)
        if out_findings:
            entry.update(decision="blocked_response", findings=_public_findings(out_findings))
            self._log(entry)
            raise GatewayBlocked("The model's answer contained sensitive-looking content and was discarded.", out_findings)

        entry["decision"] = "sent"
        self._log(entry)
        return text, model

    def _wait_or_stop(self, e: Unavailable, attempt: int) -> None:
        """After a try that found the provider unavailable: wait before the next one, or stop after the last. Sends nothing;
        only send() makes a call."""
        if attempt > len(RETRY_WAITS):
            raise Unavailable(f"{e} Tried {attempt} times. Try again later.") from None
        wait = RETRY_WAITS[attempt - 1]
        print(f"  {e} Trying again in {wait} seconds ({attempt} of {len(RETRY_WAITS)}).", file=sys.stderr, flush=True)
        self.sleep(wait)

    # ---- the other way out: answers to an agent that called Countersign (the MCP server)
    def release(self, audience: str, items: list[Item], purpose: str) -> tuple[list[Item], list[dict]]:
        """Filter content Countersign is about to hand to an agent.

        Same allow-list, sensitivity ceiling and detectors as send(). The difference: one bad item does not
        sink the whole answer. An item with sensitive-looking content is withheld (never redacted) and
        logged, and the agent gets the rest along with a list of what was withheld and why.
        """
        sent, withheld = self.prepare(audience, items)
        released, findings = [], []
        for item in sent:
            found = [{**f, "found_in": item.source} for f in self.detect(item.text)]
            if found:
                findings += found
                withheld.append({"source": item.source, "kind": item.kind, "sensitivity": self._level(item.sensitivity),
                                 "reason": "detector " + ", ".join(sorted({f['detector'] for f in found}))
                                           + " found sensitive-looking content"})
            else:
                released.append(item)
        entry = {
            "at": dt.datetime.now().isoformat(timespec="seconds"),
            "purpose": purpose,
            "provider": audience,
            "model": "mcp-client",
            "policy_sha256": hashlib.sha256(json.dumps(self.policy, sort_keys=True).encode()).hexdigest()[:16],
            "items_sent": len(released),
            "sent_by_kind": _count(i.kind for i in released),
            "sent_by_sensitivity": _count(self._level(i.sensitivity) for i in released),
            "sent_by_source_type": _count(i.source.split(":")[0] for i in released),
            "withheld": withheld,
            "decision": "released" if not findings else "released_with_items_blocked",
        }
        if findings:
            entry["findings"] = _public_findings(findings)
        self._log(entry)
        return released, withheld

    def check_inbound(self, text: str, source: str, purpose: str, audience: str = "mcp_agent") -> list[dict]:
        """Scan content an agent sends in (for example a submitted draft) before Countersign stores it."""
        findings = [{**f, "found_in": source} for f in self.detect(text)]
        self._log({
            "at": dt.datetime.now().isoformat(timespec="seconds"), "purpose": purpose, "provider": audience,
            "model": "mcp-client", "direction": "inbound", "chars": len(text),
            "decision": "accepted" if not findings else "blocked_inbound",
            **({"findings": _public_findings(findings)} if findings else {}),
        })
        return findings

    def list_models(self, provider: str = "gemini") -> list[str]:
        self.check_provider(provider, "list_models")
        if provider != "gemini":
            raise GatewayBlocked("Listing models is only supported for gemini.", [])
        if self.responder is not None:
            raise GatewayBlocked("A gateway with a stand-in model never reaches the network.", [])
        if runtime.offline():
            raise GatewayBlocked(offline_message(), [])
        key = self.env.get("GEMINI_API_KEY")
        if not key:
            sys.exit("No GEMINI_API_KEY in .env.")
        result = _http_json("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200", None,
                            {"x-goog-api-key": key})
        return [m["name"].removeprefix("models/") for m in result.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])]

    def _model_name(self, provider: str) -> str:
        return {
            "gemini": self.env.get("GEMINI_MODEL", "gemini-flash-latest"),
            "ollama": self.env.get("OLLAMA_MODEL", ""),
            "claude": self.env.get("ANTHROPIC_MODEL", "claude-sonnet-5-5"),
        }.get(provider, provider)

    def _log(self, entry: dict) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")


def _model_levels(levels: dict[str, str] | None) -> dict:
    """{"model_levels": {model key: level}} for an audit line, or nothing for a request not about a Power BI model."""
    if levels is None:
        return {}
    if not levels or any(level not in LEVELS for level in levels.values()):
        raise ValueError(f"model_levels must give each model one of {', '.join(LEVELS)}")
    return {"model_levels": dict(levels)}


def _count(values) -> dict:
    counts: dict[str, int] = {}
    for key in values:
        counts[key or "none"] = counts.get(key or "none", 0) + 1
    return counts


def _public_findings(findings: list[dict]) -> list[dict]:
    return [{k: v for k, v in f.items() if k in ("detector", "match", "found_in")} for f in findings]


# ---------------------------------------------------------------- settings and model connections

OFFLINE_ENV_PREFIXES = ("COUNTERSIGN_", "FEC_")


def load_env() -> dict:
    """Read KEY=VALUE lines from .env without printing them anywhere.

    Offline, .env is never opened and provider variables (keys, models, hosts) are ignored even when they
    are set in the environment: only COUNTERSIGN_* and FEC_* variables are returned.
    """
    if runtime.offline():
        return {k: v for k, v in os.environ.items() if k.startswith(OFFLINE_ENV_PREFIXES)}
    values = {}
    env_file = PROJECT_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"').strip("'")
    for key, value in os.environ.items():
        if key.startswith(("GEMINI_", "OLLAMA_", "ANTHROPIC_", "COUNTERSIGN_", "FEC_")):
            values[key] = value
    return values


def _provider_message(raw: str, headers: dict) -> str:
    """What a provider says went wrong, on one line and in full: error.message (Gemini, Claude) or error (Ollama). Any
    other answer, such as a web page, is cut at 500 characters. A key never shows."""
    try:
        found = json.loads(raw)
        found = found[0] if isinstance(found, list) else found
        found = found["error"]
        text = found["message"] if isinstance(found, dict) else found
    except (ValueError, LookupError, TypeError):
        text = None
    if not isinstance(text, str) or not text.strip():
        text = raw[:500]
    for name, value in headers.items():
        if "key" in name.lower() and value:
            text = text.replace(value, "(key not shown)")
    return " ".join(text.split()) or "no reason given"


def _sentence(text: str) -> str:
    return text if text.endswith((".", "!", "?")) else text + "."


def _http_json(url: str, body: dict | None, headers: dict, timeout: int = 180) -> dict:
    if runtime.offline():          # second lock: refuse even if a future code path skips send()
        raise GatewayBlocked(offline_message(), [])
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers},
                                     method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", errors="replace")
        except (OSError, http.client.HTTPException):
            raw = ""
        detail = _provider_message(raw, headers)
        if e.code == 503:
            raise Unavailable(_sentence(f"The provider is busy or down (HTTP 503): {detail}")) from None
        if e.code == 429:
            raise RateLimited("The model's free-tier limit was reached (HTTP 429). Wait a minute, or until tomorrow for "
                              "daily limits.", [])
        if e.code in (401, 403):
            sys.exit(f"The API key was rejected (HTTP {e.code}). Check the key in your .env file.\n{detail}")
        if e.code == 404:
            sys.exit(f"Model not found (HTTP 404). Run `python scripts/draft_metric.py models` to see valid names.\n{detail}")
        sys.exit(f"Request failed (HTTP {e.code}): {detail}")
    except (OSError, http.client.HTTPException) as e:      # URLError is an OSError; a read timeout comes on its own
        reason, host = getattr(e, "reason", None) or e, url.split("/")[2]
        if isinstance(reason, TimeoutError):
            raise Unavailable(f"No answer from {host} within {timeout} seconds.") from None
        sys.exit(f"Could not reach {host}, or it broke off: {reason}")


def _call_gemini(env: dict, system: str, prompt: str) -> tuple[str, str]:
    key = env.get("GEMINI_API_KEY")
    if not key:
        sys.exit("No GEMINI_API_KEY in .env. Create a free key at https://aistudio.google.com and add it.")
    model = env.get("GEMINI_MODEL", "gemini-flash-latest")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}]}
    result = _http_json(url, body, {"x-goog-api-key": key})
    candidates = result.get("candidates") or []
    if not candidates:
        sys.exit(f"Gemini returned no answer: {json.dumps(result.get('promptFeedback', result))[:500]}")
    parts = candidates[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts if not p.get("thought")), model


def _call_ollama(env: dict, system: str, prompt: str) -> tuple[str, str]:
    model = env.get("OLLAMA_MODEL")
    if not model:
        sys.exit("Set OLLAMA_MODEL in .env to a model you have pulled, for example with `ollama pull <model>`.")
    host = env.get("OLLAMA_HOST", "http://localhost:11434")
    body = {"model": model, "system": system, "prompt": prompt, "stream": False, "options": {"temperature": 0.2}}
    return _http_json(f"{host}/api/generate", body, {}, timeout=900).get("response", ""), model


def _call_claude(env: dict, system: str, prompt: str) -> tuple[str, str]:
    key = env.get("ANTHROPIC_API_KEY")
    if not key:
        sys.exit("No ANTHROPIC_API_KEY in .env.")
    model = env.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    body = {"model": model, "max_tokens": 8000, "system": system, "messages": [{"role": "user", "content": prompt}]}
    result = _http_json("https://api.anthropic.com/v1/messages", body,
                        {"x-api-key": key, "anthropic-version": "2023-06-01"})
    return "".join(b.get("text", "") for b in result.get("content", []) if b.get("type") == "text"), model


PROVIDERS = {"gemini": _call_gemini, "ollama": _call_ollama, "claude": _call_claude}
