"""A stand-in AI for the Power BI drafter's tests (Connectors C6): reads the items asked for from the prompt's headings
and answers with made-up descriptions. No model is called and nothing leaves the machine."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from tests.support import MODEL_FIXTURE_REL, ROOT

from ai_gateway import Gateway, RateLimited
from countersign_core import settings_edit
from countersign_core.project import Project

REASON = "Made-up sales data with no real customers in it"
GOOD = ("What this item records for each made-up sales order in the model, in plain words, leaving out orders that were "
        "cancelled before they shipped.")


class StandIn:
    """answers: item key -> fields that replace the default entry's, or None to leave the item out.
    raw: the whole answer instead. limit_at: the request number (from 1) that gets an HTTP 429."""

    def __init__(self, answers: dict | None = None, raw: str | None = None, limit_at: int | None = None,
                 extra: list[dict] | None = None):
        self.answers, self.raw, self.limit_at, self.extra = answers or {}, raw, limit_at, extra or []
        self.prompts: list[str] = []
        self.asked: list[list[str]] = []

    def __call__(self, system: str, prompt: str, model: str) -> str:
        self.prompts.append(system + prompt)
        keys = list(dict.fromkeys(re.findall(r"^## Item (pbi:.+)$", prompt, re.MULTILINE)))
        self.asked.append(keys)
        if self.limit_at == len(self.prompts):
            raise RateLimited("HTTP 429", [])
        if self.raw is not None:
            return self.raw
        released = evidence_ids(prompt)
        entries = []
        for key in keys:
            if key in self.answers and self.answers[key] is None:
                continue
            column = key.split(":")[-1].lower()
            own = [e for e in released if e.startswith("dbt:") and e.lower().endswith("." + column)]
            entry = {"item": key, "description": GOOD, "best_guess": not own,
                     "evidence": [{"id": own[0], "used_for": "what it holds"}] if own else [], "conflicts": []}
            entries.append({**entry, **self.answers.get(key, {})})
        return "```yaml\n" + yaml.safe_dump(entries + self.extra, sort_keys=False, allow_unicode=True) + "```"


def evidence_ids(prompt: str) -> list[str]:
    """The evidence IDs a prompt offers."""
    return re.findall(r"^\[((?:catalog|dbt|pbi|ref):[^\]]+)\] ", prompt, re.MULTILINE)


def gateway_for(folder: Path, responder) -> Gateway:
    """The real gateway and policy with a stand-in model, its audit log in a temporary folder."""
    policy = yaml.safe_load((ROOT / "governance" / "ai_policy.yml").read_text(encoding="utf-8"))
    policy["audit_log"] = str(folder / "audit.jsonl")
    path = folder / "test_ai_policy.yml"
    path.write_text(yaml.safe_dump(policy), encoding="utf-8")
    gateway = Gateway(policy_path=path, env={}, responder=responder)
    gateway.sleep = lambda seconds: None               # a test never waits for a retry
    return gateway


def use_contoso(project: Project, sensitivity: str | None = "internal") -> None:
    """The made-up model at a level, with no dbt evidence (its tables trace to no dbt model)."""
    entry = {"folder": MODEL_FIXTURE_REL}
    if sensitivity:
        entry |= {"sensitivity": sensitivity, "lowered_because": REASON}
    settings_edit.set_value(project.settings, "model_source.folders", [entry])
    settings_edit.set_value(project.settings, "model_drafting.evidence.dbt", "off")
