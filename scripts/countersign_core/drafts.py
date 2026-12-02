"""Drafted metrics: load the semantic layer, check a draft, save, apply or reject it.

Everything here is plain checking and file handling with no AI in it. The drafting itself (gathering
evidence, asking a model, filtering what it sees) stays in scripts/draft_metric.py, which goes through
the AI gateway. This module must never import the gateway, so the review app can use it without
loading anything that reaches a model. scripts/check_ai_safety.py enforces that.

The MCP server may use the check, stamp and save functions (process_draft), but never apply_draft or
reject_draft: only a person applies or rejects a draft. check_ai_safety.py enforces that too.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import shutil
from pathlib import Path

import yaml

from .identity import Identity, IdentitySource, acting
from .project import Project
from .sensitivity import sensitivity_of

FACT_MODEL = "fct_independent_expenditures"
GOVERNANCE_FIELDS = ("owner", "drafted_by", "drafted_model")   # Countersign sets these, never the AI
# Signature fields: the old in-file signature, and the signer role. Only the sign-off ledger records these,
# so a draft never carries them: a submitted draft that has one fails its check, and stamping removes it.
SIGNATURE_FIELDS = ("certified", "certified_by", "certified_on", "signer_role")
METRIC_TYPES = {"simple", "ratio", "derived", "cumulative"}
SIMPLE_AGGS = {"sum", "count", "count_distinct", "average", "min", "max", "median", "sum_boolean", "percentile"}
SQL_WORDS = {
    "case", "when", "then", "else", "end", "and", "or", "not", "null", "is", "in", "between", "like",
    "ilike", "cast", "as", "decimal", "integer", "bigint", "varchar", "date", "true", "false", "coalesce",
    "nullif", "abs", "round", "extract", "year", "month", "day", "interval", "lower", "upper", "trim",
}
DIMENSION_REF = re.compile(r"""Dimension\(\s*['"]([a-z0-9_]+__[a-z0-9_]+)['"]""")
TIME_REF = re.compile(r"""TimeDimension\(\s*['"]([a-z0-9_]+__[a-z0-9_]+)['"]""")
DRAFT_NAME = re.compile(r"[a-z][a-z0-9_]*")


class DraftError(ValueError):
    pass


def _project(project: Project | None) -> Project:
    return project or Project()


# ---------------------------------------------------------------- the semantic layer

def load_layer(project: Project | None = None) -> dict:
    project = _project(project)
    if not project.manifest.exists():
        raise DraftError("No manifest found. Run `dbt parse` inside fec_semantic first.")
    manifest = json.loads(project.manifest.read_text(encoding="utf-8"))
    fact_doc = yaml.safe_load(project.fact_yaml.read_text(encoding="utf-8"))
    fact = next(m for m in fact_doc["models"] if m["name"] == FACT_MODEL)
    nodes_by_name = {n["name"]: n for n in manifest["nodes"].values() if n["resource_type"] in ("model", "seed")}

    dimensions = {}
    for sm in manifest["semantic_models"].values():
        primary = next((e["name"] for e in sm["entities"] if e.get("type") == "primary"), None)
        model_id = next((n for n in sm["depends_on"]["nodes"] if n.startswith("model.")), None)
        node = manifest["nodes"].get(model_id, {})
        for d in sm["dimensions"]:
            column = (node.get("columns") or {}).get(d["name"])
            dimensions[f"{primary}__{d['name']}"] = {
                "description": (d.get("description") or "").strip(),
                "sensitivity": sensitivity_of(node, column),
                "model": node.get("name"),
            }

    fact_node = nodes_by_name.get(FACT_MODEL, {})
    if project.profile.exists():
        profile = json.loads(project.profile.read_text(encoding="utf-8"))
        columns = {c["name"]: c for c in profile["columns"]}
    else:
        columns = {name: {"name": name, "type": "unknown"} for name in fact_node.get("columns", {})}
    for name, col in columns.items():
        col["sensitivity"] = sensitivity_of(fact_node, (fact_node.get("columns") or {}).get(name))

    return {
        "manifest": manifest,
        "nodes_by_name": nodes_by_name,
        "fact": fact,
        "fact_node": fact_node,
        "metrics": {m["name"]: m for m in fact.get("metrics", [])},
        "dimensions": dimensions,
        "columns": columns,
        "tests": sorted(n["name"] for n in manifest["nodes"].values() if n["resource_type"] == "test"),
        "rubric": yaml.safe_load(project.rubric.read_text(encoding="utf-8")).get("metrics", {}),
    }


# ---------------------------------------------------------------- checking a draft

def extract_metric(text: str) -> dict:
    block = re.search(r"```(?:yaml|yml)?\s*\n(.*?)```", text, re.DOTALL)
    raw = block.group(1) if block else text
    try:
        parsed = yaml.safe_load(raw)
    except yaml.YAMLError as e:
        raise DraftError(f"The draft is not valid YAML:\n{e}\n\n{raw[:1500]}")
    if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
        parsed = parsed[0]
    if not isinstance(parsed, dict) or "name" not in parsed:
        raise DraftError(f"The draft is not a single metric:\n{raw[:1500]}")
    return parsed


def check_evidence(metric: dict, evidence: dict[str, dict] | None) -> list[str]:
    """Every draft must cite supplied evidence. evidence=None means re-checking a saved draft."""
    errors = []
    meta = (metric.get("config") or {}).get("meta") or {}
    items = meta.get("evidence") or []
    if not isinstance(items, list) or not items:
        return ["config.meta.evidence must cite at least one source"]
    for item in items:
        if not isinstance(item, dict) or not item.get("id") or not item.get("used_for"):
            errors.append(f"evidence item {item!r} needs both id and used_for")
            continue
        if evidence is not None and item["id"] not in evidence:
            errors.append(f"evidence cites {item['id']!r}, which was not supplied (no invented sources)")
        if evidence is None and not item.get("excerpt"):
            errors.append(f"evidence {item['id']!r} has no excerpt; draft it again rather than editing sources by hand")
    if not isinstance(meta.get("conflicts", []), list):
        errors.append("config.meta.conflicts must be a list (empty if there are none)")
    return errors


def check_metric(metric: dict, layer: dict) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    name = str(metric.get("name", ""))
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        errors.append(f"name {name!r} must be snake_case")
    if name in layer["metrics"]:
        errors.append(f"a metric named {name!r} already exists")
    if not metric.get("label"):
        errors.append("label is missing")
    if len(str(metric.get("description", "")).strip()) < 60:
        errors.append("description is shorter than 60 characters")

    mtype = metric.get("type")
    if mtype not in METRIC_TYPES:
        errors.append(f"type must be one of {sorted(METRIC_TYPES)} (got {mtype!r})")
    if mtype == "simple":
        if metric.get("agg") not in SIMPLE_AGGS:
            errors.append(f"agg must be one of {sorted(SIMPLE_AGGS)} (got {metric.get('agg')!r})")
        expr = str(metric.get("expr", ""))
        if not expr:
            errors.append("a simple metric needs expr")
        stripped = re.sub(r"'[^']*'", "", expr)
        unknown = sorted({t for t in re.findall(r"[a-z_][a-z0-9_]*", stripped.lower())
                          if t not in layer["columns"] and t not in SQL_WORDS})
        if unknown:
            warnings.append(f"expr mentions names that are not fact columns: {unknown}")
    if mtype == "ratio":
        for side in ("numerator", "denominator"):
            ref = metric.get(side)
            ref_name = ref.get("name") if isinstance(ref, dict) else ref
            if ref_name not in layer["metrics"]:
                errors.append(f"{side} {ref_name!r} is not an existing metric")

    filters = []

    def collect(value):
        if isinstance(value, str):
            filters.append(value)
        elif isinstance(value, list):
            for v in value:
                collect(v)
        elif isinstance(value, dict):
            collect(value.get("filter"))
    collect(metric.get("filter"))
    for side in ("numerator", "denominator"):
        if isinstance(metric.get(side), dict):
            collect(metric[side])
    for f in filters:
        for ref in DIMENSION_REF.findall(f):
            if ref not in layer["dimensions"]:
                errors.append(f"filter uses unknown dimension {ref!r}")
        for ref in TIME_REF.findall(f):
            if not ref.startswith("metric_time__") and ref not in layer["dimensions"]:
                warnings.append(f"filter uses time dimension {ref!r}; check it exists")

    meta = (metric.get("config") or {}).get("meta") or {}
    for field in ("source_model", "source_data", "source_url", "known_limitations"):
        if not meta.get(field):
            errors.append(f"config.meta.{field} is missing")
    tests = meta.get("tests") or []
    if not tests:
        errors.append("config.meta.tests needs at least one test")
    missing = [t for t in tests if t not in layer["tests"]]
    if missing:
        errors.append(f"config.meta.tests lists tests that do not exist: {missing}")
    return errors, warnings


def stamp_governance(metric: dict, layer: dict, drafted_by: str, model: str,
                     evidence: dict[str, dict] | None = None) -> dict:
    """Countersign, not the AI, decides the governance fields and copies in the cited text."""
    meta = metric.setdefault("config", {}).setdefault("meta", {})
    if evidence is not None:
        stamped_items = []
        for item in meta.get("evidence") or []:
            if isinstance(item, dict) and item.get("id") in evidence:
                source = evidence[item["id"]]
                stamped_items.append({
                    "id": item["id"],
                    "used_for": item.get("used_for"),
                    "kind": source["kind"],
                    "location": source["location"],
                    "excerpt": source["text"][:300],
                })
            else:
                stamped_items.append(item)
        meta["evidence"] = stamped_items
        meta.setdefault("conflicts", [])
    for field in GOVERNANCE_FIELDS + SIGNATURE_FIELDS:
        meta.pop(field, None)
    for holder in (metric, metric.get("meta")):      # wherever else a draft might put a signature or role
        if isinstance(holder, dict):
            for field in SIGNATURE_FIELDS:
                holder.pop(field, None)
    owner = layer["fact"].get("config", {}).get("meta", {}).get("owner")
    stamped = {"owner": owner, "drafted_by": drafted_by, "drafted_model": model}
    metric["config"]["meta"] = {**stamped, **meta}
    return metric


def signed_metric_names(project: Project | None = None) -> set[str] | None:
    """Metrics signed in the ledger, as of the last governance check (governance/report.json).

    Read from the report rather than the ledger so drafting code never loads the signing code. None when
    there is no report yet.
    """
    report = _project(project).governance_dir / "report.json"
    if not report.exists():
        return None
    data = json.loads(report.read_text(encoding="utf-8"))
    return {m["metric"] for m in data.get("metrics", []) if m.get("certified")}


def signature_field_errors(metric: dict) -> list[str]:
    """Drafts never carry signature fields or a signer role: only the sign-off ledger records those."""
    holders = [(metric.get("config") or {}).get("meta"), metric.get("meta"), metric]
    found = sorted({f for h in holders if isinstance(h, dict) for f in SIGNATURE_FIELDS if f in h})
    if not found:
        return []
    return [f"remove {', '.join(found)}: signatures and signer roles live only in the sign-off ledger, "
            f"so a draft never carries them"]


def check_draft(text: str, project: Project | None = None, layer: dict | None = None) -> dict:
    """Check a saved or edited draft the way apply_draft will. Never raises for a bad draft."""
    try:
        metric = extract_metric(text)
    except DraftError as e:
        return {"metric": None, "errors": [str(e)], "warnings": [], "conflicts": []}
    layer = layer if layer is not None else load_layer(project)
    errors, warnings = check_metric(metric, layer)
    errors += check_evidence(metric, None)
    errors += signature_field_errors(metric)
    meta = (metric.get("config") or {}).get("meta") or {}
    conflicts = meta.get("conflicts") or []
    return {"metric": metric, "errors": errors, "warnings": warnings,
            "conflicts": conflicts if isinstance(conflicts, list) else [conflicts]}


# ---------------------------------------------------------------- writing YAML in the project's style

class FoldedDumper(yaml.SafeDumper):
    pass


def _str_representer(dumper, value):
    style = ">" if len(value) > 80 and " " in value and "{{" not in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


FoldedDumper.add_representer(str, _str_representer)


def metric_to_yaml(metric: dict) -> str:
    return yaml.dump([metric], Dumper=FoldedDumper, sort_keys=False, width=100, allow_unicode=False)


# ---------------------------------------------------------------- draft files and the draft log

def log_draft_event(entry: dict, project: Project | None = None) -> None:
    log = _project(project).draft_log
    log.parent.mkdir(exist_ok=True)
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, default=str) + "\n")


def _draft_path(name: str, project: Project) -> Path:
    """A draft by bare name (drafts/<name>.yml), refusing anything that could point outside drafts/."""
    if not DRAFT_NAME.fullmatch(name or ""):
        raise DraftError(f"{name!r} is not a draft name (use the metric name, in snake_case)")
    return project.drafts_dir / f"{name}.yml"


def _resolve(name_or_path: str, project: Project) -> Path:
    """A bare draft name, or a path to a draft file (relative to the project root), as the CLI takes."""
    if DRAFT_NAME.fullmatch(name_or_path or ""):
        return _draft_path(name_or_path, project)
    path = Path(name_or_path)
    return path if path.is_absolute() else project.root / path


def list_drafts(project: Project | None = None) -> list[str]:
    """Names of drafts waiting for review (rejected drafts are not listed)."""
    folder = _project(project).drafts_dir
    return sorted(p.stem for p in folder.glob("*.yml") if p.is_file()) if folder.exists() else []


def load_draft(name: str, project: Project | None = None) -> str:
    path = _draft_path(name, _project(project))
    if not path.exists():
        raise DraftError(f"No draft named {name!r}")
    return path.read_text(encoding="utf-8")


def save_draft(name: str, text: str, project: Project | None = None) -> str:
    """Save an edited draft over drafts/<name>.yml. Returns its path relative to the project root."""
    project = _project(project)
    path = _draft_path(name, project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return project.rel(path)


def process_draft(text: str, request: str, layer: dict, evidence: dict[str, dict],
                  drafted_by: str, model: str, project: Project | None = None) -> dict:
    """Check, stamp, save and log a draft. Shared by the command line and the MCP server."""
    project = _project(project)
    metric = extract_metric(text)
    errors, warnings = check_metric(metric, layer)
    errors += check_evidence(metric, evidence)
    errors += signature_field_errors(metric)    # reject: the drafter tried to set a signature or role...
    metric = stamp_governance(metric, layer, drafted_by, model, evidence)   # ...and strip: never saved
    conflicts = metric["config"]["meta"].get("conflicts") or []

    project.drafts_dir.mkdir(exist_ok=True)
    draft_path = project.drafts_dir / f"{metric['name']}.yml"
    rel = project.rel(draft_path)
    header = (
        f"# DRAFT, not part of the semantic layer until applied. Review every line before applying.\n"
        f"# Request: {request}\n"
        f"# Drafted by {drafted_by} ({model}) on {dt.date.today()}\n"
        f"# Check result: {'PASS' if not errors else 'FAIL'}"
        + "".join(f"\n#   CONFLICT for the owner to resolve: {c}" for c in conflicts)
        + "".join(f"\n#   error: {e}" for e in errors)
        + "".join(f"\n#   warning: {w}" for w in warnings)
        + f"\n# Apply with: python scripts/draft_metric.py apply {rel}\n"
    )
    draft_path.write_text(header + metric_to_yaml(metric), encoding="utf-8")
    log_draft_event({
        "at": dt.datetime.now().isoformat(timespec="seconds"), "request": request,
        "drafted_by": drafted_by, "model": model, "metric": metric.get("name"),
        "passed_checks": not errors, "evidence_released": sorted(evidence),
        "evidence_cited": [i.get("id") for i in metric["config"]["meta"].get("evidence", []) if isinstance(i, dict)],
        "conflicts": conflicts, "errors": errors, "warnings": warnings, "draft_file": rel, "response": text,
    }, project)
    return {"metric": metric, "errors": errors, "warnings": warnings, "conflicts": conflicts, "draft_file": rel}


# ---------------------------------------------------------------- a person's decisions: apply or reject

def apply_draft(name_or_path: str, project: Project | None = None) -> str:
    """Add a checked draft to the fact model's YAML, unsigned. Only a person calls this; signing comes after
    a dbt build, through the sign-off ledger."""
    project = _project(project)
    path = _resolve(name_or_path, project)
    metric = extract_metric(path.read_text(encoding="utf-8"))
    layer = load_layer(project)
    errors, warnings = check_metric(metric, layer)
    errors += check_evidence(metric, None)
    errors += signature_field_errors(metric)
    if errors:
        raise DraftError("Not applied:\n" + "\n".join(f"  - {e}" for e in errors))

    fact_yaml = project.fact_yaml
    original = fact_yaml.read_text(encoding="utf-8")
    backup = fact_yaml.with_suffix(".yml.bak")
    shutil.copyfile(fact_yaml, backup)
    block = "\n".join(("      " + line) if line else "" for line in metric_to_yaml(metric).splitlines())
    fact_yaml.write_text(original.rstrip("\n") + "\n\n" + block + "\n", encoding="utf-8")
    reloaded = yaml.safe_load(fact_yaml.read_text(encoding="utf-8"))
    fact = next(m for m in reloaded["models"] if m["name"] == FACT_MODEL)
    if metric["name"] not in {m["name"] for m in fact.get("metrics", [])}:
        shutil.copyfile(backup, fact_yaml)
        raise DraftError("Could not place the metric correctly, so the file was restored. Add it by hand under metrics:.")
    backup.unlink()
    notes = "".join(f"\nWARNING: {w}" for w in warnings)
    conflicts = ((metric.get("config") or {}).get("meta") or {}).get("conflicts") or []
    notes += "".join(f"\nCONFLICT for the owner to resolve before signing: {c}" for c in conflicts)
    return f"Added {metric['name']} to {project.rel(fact_yaml)} (unsigned).{notes}"


def reject_draft(name: str, reason: str, project: Project | None = None, *,
                 identity: Identity | None = None, source: IdentitySource | None = None) -> str:
    """Move a draft to drafts/rejected/ and record who rejected it and why. Only a person calls this.

    Who comes from the identity source (identity.py), never from typed text: it must be a listed person
    with an allowed role, the same rule as signing (R-021). There is no "who" argument; identity and
    source are for tests only. The draft log line records the signer ID, role and the source's ledger
    fields (git name and git email today).

    Returns the new path relative to the project root. An earlier rejected draft of the same name is
    kept: the new one gets a timestamp in its file name.
    """
    project = _project(project)
    reason = (reason or "").strip()
    if not reason:
        raise DraftError("Give a reason for rejecting the draft")
    path = _draft_path(name, project)
    if not path.exists():
        raise DraftError(f"No draft named {name!r}")
    who = acting(project, identity=identity, source=source)
    if not who.ok:
        raise DraftError("Not rejected: " + "; ".join(who.problems))
    fields = who.entry_fields()
    project.rejected_dir.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now()
    target = project.rejected_dir / path.name
    if target.exists():
        target = project.rejected_dir / f"{name}.{now.strftime('%Y%m%dT%H%M%S')}.yml"
    n = 1
    while target.exists():
        n += 1
        target = project.rejected_dir / f"{name}.{now.strftime('%Y%m%dT%H%M%S')}-{n}.yml"
    shutil.move(str(path), str(target))
    rel = project.rel(target)
    log_draft_event({
        "at": now.isoformat(timespec="seconds"), "event": "rejected", "metric": name,
        "draft_file": project.rel(path), "moved_to": rel, "reason": reason, "rejected_by": fields.pop("signer"),
        **fields,
    }, project)
    return rel
