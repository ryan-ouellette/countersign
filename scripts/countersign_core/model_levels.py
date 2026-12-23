"""How sensitive a Power BI model's metadata is, for AI drafting (Connectors C6, commit 1).

A model gets its level from its entry in model_source.folders (governance/organization.yml):

    - "fixtures/.../Contoso Sales.SemanticModel"     no level: unclassified, which counts as sensitivity.unclassified_as
    - folder: "powerbi/FEC.SemanticModel"
      sensitivity: public                           the level of the model's own metadata (names, types, folders,
                                                    format strings, descriptions, stripped DAX)
      lowered_because: "..."                        needed only when the level is below Countersign's suggestion
      owner: <signer ID>

Countersign suggests a level from lineage (principle 3, R-004): the highest level among the dbt models the model's
visible tables trace to (C5's link by name, the same sensitivity_of lookup the metric drafter uses). Every source of a
table counts, not only the first (L1): a table that merges or appends queries takes the highest level of them all. A
source that traces to no dbt model, or to an unclassified one, makes the suggestion at least unclassified_as, because
nothing says what that data is. Calculated tables and calculation groups are left out: their rows come from the model's
other tables. A level at or above the suggestion needs nothing; a level below it needs lowered_because (in this file-
based demo the commit that adds it, by a listed signer, is the admin's approval). Without it the whole model is not
checked for drafting, never quietly sent.

Floors no level can lift: a value an identity pattern matches, RLS filter text and role members stay restricted, and M
text, connection details, parameter values and entered data are never built into a request (countersign_core/
model_pieces.py). restricted is allowed as a level and means nothing from the model reaches AI.

Plain reading only: no network, nothing from the AI side (the core never imports the gateway).
"""

from __future__ import annotations

from dataclasses import dataclass

from . import settings as org
from .dbt_state import dbt_access
from .pbip_model import CALC_GROUP, CALCULATED_TABLE, Model, ReadPlan, Table
from .project import Project
from .rules import Access
from .sensitivity import sensitivity_of

LEVELS = org.LEVELS
DERIVED_TABLE_KINDS = (CALCULATED_TABLE, CALC_GROUP)     # rows come from the model's other tables


def _higher(a: str, b: str) -> str:
    return a if LEVELS.index(a) >= LEVELS.index(b) else b


@dataclass(frozen=True)
class Suggestion:
    level: str | None              # None: couldn't be worked out (problem says why)
    basis: str                     # what it was worked out from, safe to show
    problem: str | None = None


@dataclass(frozen=True)
class ModelLevel:
    configured: str                # the folder as configured
    level: str | None              # the level set in organization.yml; None: none set (unclassified)
    lowered_because: str | None
    owner: str | None
    unclassified_as: str
    suggestion: Suggestion
    problem: str | None = None     # set: nothing from this model is drafted (not checked), and why

    @property
    def piece_level(self) -> str | None:
        """The level every piece of the model's own metadata carries. None means unclassified (the gateway counts it as
        unclassified_as, never below confidential); a suggestion above that is used instead when no level is set."""
        if self.level is not None:
            return self.level
        s = self.suggestion.level
        if s is not None and LEVELS.index(s) > LEVELS.index(self.unclassified_as):
            return s
        return None

    @property
    def effective(self) -> str:
        """The level as the gateway will treat it."""
        return self.piece_level or self.unclassified_as

    @property
    def lowered(self) -> bool:
        s = self.suggestion.level
        return (self.level is not None and s is not None and LEVELS.index(self.level) < LEVELS.index(s))

    def where_from(self) -> str:
        if self.level is None:
            return "no level set: unclassified, counts as " + self.effective
        return "set in organization.yml" + (f"; lowered below the suggestion because: {self.lowered_because}"
                                            if self.lowered_because else "")


def dbt_models_by_name(manifest: dict) -> dict[str, dict]:
    """dbt model names and aliases (lowercased) -> the model's manifest node, as C5's link by name matches them."""
    found: dict[str, dict] = {}
    for node in manifest.get("nodes", {}).values():
        if node.get("resource_type") == "model":
            found[node["name"].lower()] = node
            if node.get("alias"):
                found[str(node["alias"]).lower()] = node
    return found


def _names(table: Table) -> list[str]:
    """Every name one of the table's sources could be linked to a dbt model by."""
    return list(dict.fromkeys([*table.source.link_names, *(o.link_name for o in table.origins if o.link_name)]))


def suggest(model: Model, dbt_nodes: dict[str, dict] | None, dbt_problem: str | None,
            unclassified_as: str) -> Suggestion:
    """Countersign's suggested level for a model's metadata, from the dbt models its tables trace to."""
    if model.problem:
        return Suggestion(None, "the model couldn't be read", f"the model couldn't be read: {model.problem}")
    tables = [t for t in model.tables if not t.hidden and t.kind not in DERIVED_TABLE_KINDS]
    if not tables:
        return Suggestion(unclassified_as, "no visible table with its own source, so nothing says what the data is")
    if dbt_nodes is None and any(_names(t) and not t.source_restricted for t in tables):
        return Suggestion(None, "its tables trace to sources Countersign can't look up",
                          f"Countersign's suggestion needs the dbt manifest: {dbt_problem}")
    level, linked, untraced, partly, unclassified, levels_seen = LEVELS[0], set(), 0, 0, 0, set()
    for t in tables:
        nodes = {} if t.source_restricted or not dbt_nodes else {
            dbt_nodes[n.lower()]["name"]: dbt_nodes[n.lower()] for n in _names(t) if n.lower() in dbt_nodes}
        if not nodes:
            untraced += 1
            level = _higher(level, unclassified_as)
            continue
        if any((o.link_name or "").lower() not in dbt_nodes for o in t.origins):
            partly += 1
            level = _higher(level, unclassified_as)
        without_level = False
        for name, node in nodes.items():
            linked.add(name)
            this = sensitivity_of(node)
            if this in LEVELS:
                levels_seen.add(this)
            else:
                without_level, this = True, unclassified_as
            level = _higher(level, this)
        unclassified += without_level
    parts = [f"{len(tables)} table{'s' if len(tables) != 1 else ''}"]
    if linked:
        parts.append(f"{len(linked)} dbt model{'s' if len(linked) != 1 else ''}"
                     + (f", all {next(iter(levels_seen))}" if len(levels_seen) == 1 and not unclassified else ""))
    if untraced:
        parts.append(f"{untraced} not traced to a dbt model")
    if partly:
        parts.append(f"{partly} with another source not traced to a dbt model")
    if unclassified:
        parts.append(f"{unclassified} traced to an unclassified dbt model")
    return Suggestion(level, ", ".join(parts))


def model_level(entry: dict, suggestion: Suggestion, unclassified_as: str) -> ModelLevel:
    """The level of one model, and whether it may be used. entry is settings.model_entry's map."""
    base = dict(configured=entry["folder"], level=entry.get("sensitivity"), lowered_because=entry.get("lowered_because"),
                owner=entry.get("owner"), unclassified_as=unclassified_as, suggestion=suggestion)
    level = base["level"]
    if level is None or level == "restricted":
        return ModelLevel(**base)
    if suggestion.level is None:
        if base["lowered_because"]:
            return ModelLevel(**base)
        return ModelLevel(**base, problem=f"the model's level {level} can't be compared with Countersign's suggestion: "
                                          f"{suggestion.problem}")
    if LEVELS.index(level) < LEVELS.index(suggestion.level) and not base["lowered_because"]:
        return ModelLevel(**base, problem=f"the model's level {level} is below Countersign's suggestion "
                                          f"{suggestion.level} ({suggestion.basis}): add lowered_because to the "
                                          f"model's entry in organization.yml, or raise the level")
    return ModelLevel(**base)


def levels(project: Project, plan: ReadPlan, models: dict[str, Model]) -> dict[str, ModelLevel]:
    """Every configured model's level, keyed by the folder as configured. models: the read models, by the same key."""
    unclassified_as = org.load_setting(project, "sensitivity.unclassified_as")
    access = dbt_access(project)
    dbt_nodes = dbt_models_by_name(access.manifest) if access.manifest is not None else None
    dbt_problem = None if dbt_nodes is not None else access.access.why_missing(Access.MANIFEST)
    found = {}
    for configured, _ in plan.folders:
        model = models[configured]
        entry = plan.entries.get(configured) or org.model_entry(configured)
        found[configured] = model_level(entry, suggest(model, dbt_nodes, dbt_problem, unclassified_as),
                                        unclassified_as)
    return found


# ---------------------------------------------------------------- who may receive a model's metadata

def ceiling(policy: dict, audience: str) -> str:
    """The highest level that may reach an audience under a policy: the same rule as the gateway's _ceiling (a test
    proves they agree for every audience). Kept here so the core can say who may draft without importing the gateway."""
    per_audience = policy["audience_ceilings"]
    level = per_audience[audience] if audience in per_audience else policy["max_sensitivity_sent"]
    caps = [level if level in LEVELS else "public", org.HIGHEST_CEILING]
    if audience in set(policy["public_only_providers"]) | set(org.ALWAYS_PUBLIC_ONLY):
        caps.append("public")
    return min(caps, key=LEVELS.index)


def may_receive(policy: dict, audience: str, level: ModelLevel) -> bool:
    """Whether the model's own metadata may reach this audience at all."""
    if level.problem or level.level == "restricted":
        return False
    return LEVELS.index(level.effective) <= LEVELS.index(ceiling(policy, audience))


NEVER_SENT = "Never sent: M, connections, parameters, RLS filters, role members, entered data, people"


def status_lines(project: Project) -> list[str]:
    """The Status screen's "AI drafting" lines: each model's level, where it comes from, the suggestion, and which
    allowed providers may receive its metadata. Raises SettingsError on a broken setting."""
    from .ai_policy import load_policy
    from .pbip_model import models_from_settings, read_model
    from .service_scan import identity_patterns_for
    plan = models_from_settings(project)
    if plan.problem:
        return [f"Not checked: {plan.problem}"]
    patterns = identity_patterns_for(project)
    models = {c: read_model(c, f, plan.max_bytes, patterns, ending_rule=plan.ending_rule) for c, f in plan.folders}
    policy = load_policy(project)
    providers = list(org.load_setting(project, "adapters.ai_providers"))
    lines = []
    for (configured, folder), lv in zip(plan.folders, levels(project, plan, models).values()):
        name = "(name not shown)" if patterns.found_in(folder.name) else folder.name
        where = lv.where_from()
        if lv.lowered_because and patterns.found_in(lv.lowered_because):
            where = "set in organization.yml; lowered below the suggestion (reason not shown: a person is inside it)"
        s = lv.suggestion
        suggestion = f"suggestion {s.level} ({s.basis})" if s.level else f"suggestion not checked: {s.problem}"
        head = f"{name}: level {lv.effective} ({where}); {suggestion}"
        if lv.problem:
            lines.append(f"{head}. Not checked for drafting: {lv.problem}")
            continue
        reach = [p for p in providers if may_receive(policy, p, lv)]
        if lv.level == "restricted":
            tail = "Nothing from this model reaches AI (restricted)"
        elif reach:
            tail = f"May draft with: {', '.join(reach)}. {NEVER_SENT}"
        elif providers:
            tail = "Nothing may be sent: above every allowed provider's ceiling"
        else:
            tail = "No AI provider is allowed (adapters.ai_providers)"
        lines.append(f"{head}. {tail}")
    return lines
