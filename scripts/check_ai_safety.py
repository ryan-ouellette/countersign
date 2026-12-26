"""Prove the AI gateway works: plant sensitive content and check it never reaches a model or an agent.

Each check runs the real gateway with your real policy: the mechanics in governance/ai_policy.yml plus the
sensitivity block in governance/organization.yml, joined by countersign_core/ai_policy.py. Model calls are replaced by a
stand-in that records whether it was ever reached, so nothing leaves the machine and no API key is needed.
Results go to the console and to governance/ai_safety_report.json; the script exits with an error if any
check fails or is not checked, so run_pipeline.ps1 stops. Each check declares the access it needs (project
files unless it says otherwise, for example the dbt manifest); a check that can't run is "not checked" with
its reason, and that never counts as passed.

Usage (from the project root):
    python scripts/check_ai_safety.py                      # every check, and the report
    python scripts/check_ai_safety.py --only "text"        # only checks whose name contains the text (any case);
                                                           # repeat it for more. Writes no report: a partial run isn't one
    python scripts/check_ai_safety.py --list               # every check's group and name; runs nothing

What is checked:
    leaks      planted SSNs, emails and card numbers are blocked wherever they appear
    filters    restricted, unclassified and sample-value content is withheld
    agents     the MCP server filters answers and rejects sensitive drafts
    structure  no code outside ai_gateway.py can reach a model, and every MCP tool is governed
    ci         the CI workflow uses no secrets and runs the gateway offline
    rules      "not checked" never counts as passed, and no environment variable makes stand-ins count
    identity   this repo commits only as a listed signer, and the commit identity guard knows only the allow-list
    settings   the organization settings file and its starter template are valid and claim nothing unbuilt
    providers  only providers allowed in organization.yml can be called, and a test-only list never reaches a model
    policy     the policy keeps its safe defaults and floors, matches the pinned demo policy, and has one reader
    connectors the Power BI Service scan: identities restricted and kept from AI, missing parts not checked,
               the real client limited to its allow-list, offline in CI, no secret in any output, limits kept,
               no unknown status taken as success, the adapter required, scans git-ignored, a made-up fixture
    service rules  a Service rule never passes when it can't run or is switched off, and findings never reach the ledger
    model files    the Power BI model reader opens only allow-listed files: never .pbi/ (the data cache), never a link
                   out, never data; people inside the model's text are restricted; no data file is committed
    model drafting  what a Power BI model item may send to AI (C6): never M, connections, RLS or people; a level never
                   lifts a restricted value; a level below the suggestion needs a reason; the demo's levels are pinned;
                   the drafter's logs and drafts carry the level and no planted person
    model signing  Power BI drafts (C6): reviewed and signed by a person only; a best guess needs its own confirmation; an
                   altered or stale draft, or a model that isn't public, is refused (throwaway projects only)
    model writing  signed descriptions, metric endings and links written to the model files (C7, C8c): only description
                   lines and the one link annotation change, an ending never reaches AI or hides a changed body, only a current
                   signature is written, nothing is written in CI or while Desktop is open, and an undo gives back the bytes
    reports    generated reports change only when their content does, so a second pipeline run leaves git clean
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import datetime as dt
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_gateway  # noqa: E402
from ai_gateway import Gateway, GatewayBlocked, Item, sensitivity_of  # noqa: E402
import draft_metric as core  # noqa: E402
from countersign_core import rules  # noqa: E402
from countersign_core.rules import Access  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PROJECT_ROOT / "scripts"
REPORT = PROJECT_ROOT / "governance" / "ai_safety_report.json"

# Planted values. None of them are real: the SSN is in a never-issued range and the card is a test number.
FAKE_SSN = "078-05-1120"
FAKE_EMAIL = "jordan.sample" + "@" + "example.org"   # built here: no address is written outside fixtures/ and tests/
FAKE_CARD = "4111 1111 1111 1111"
SECRET_WORD = "PLANTED-RESTRICTED-VALUE"



def _options(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Prove the AI gateway works. With no options: every check, and the report.")
    parser.add_argument("--only", action="append", default=[], metavar="TEXT",
                        help="run only the checks whose name contains TEXT (any case); can be repeated; writes no report")
    parser.add_argument("--list", action="store_true", help="print every check's group and name, and run nothing")
    options = parser.parse_args(argv)
    if any(not text.strip() for text in options.only):
        parser.error("--only needs some text")
    return options


# Read here because each check runs as this file loads, where it is defined.
OPTIONS = _options(sys.argv[1:] if __name__ == "__main__" else [])
CHECKS: dict[str, tuple] = {}           # every check's name -> (group, function, needs), whether or not it ran
RESULTS: list[dict] = []
PASSED, FAILED, NOT_CHECKED = rules.PASSED, rules.FAILED, rules.NOT_CHECKED


class NotChecked(Exception):
    """Raised by a check that couldn't run. Recorded as not checked, which never counts as passed."""


_ACCESS: rules.AccessReport | None = None


def _access() -> rules.AccessReport:
    """What this run can read from the real project (the dbt manifest, build results), worked out once."""
    global _ACCESS
    if _ACCESS is None:
        from countersign_core.dbt_state import dbt_access
        from countersign_core.project import Project
        _ACCESS = dbt_access(Project(PROJECT_ROOT)).access
    return _ACCESS


def run_check(group: str, name: str, fn, needs, access: rules.AccessReport) -> dict:
    """One check's result: passed, failed or not checked. Only a check that ran to the end passes."""
    def result(status: str, detail: str) -> dict:
        return {"group": group, "check": name, "status": status, "passed": status == PASSED, "detail": detail}

    lacking = access.lacking(needs)
    if lacking:
        return result(NOT_CHECKED, "not checked: " + "; ".join(lacking))
    try:
        detail = fn() or "ok"
    except NotChecked as e:
        return result(NOT_CHECKED, f"not checked: {e}")
    except AssertionError as e:
        return result(FAILED, str(e) or "assertion failed")
    except Exception as e:  # noqa: BLE001
        return result(FAILED, f"{e.__class__.__name__}: {e}")
    return result(PASSED, detail)


def check(group: str, name: str, needs: tuple = ()):
    """Register a check, and run it unless --list or --only leaves it out. needs: the access it requires
    (rules.Access); project files otherwise."""
    def wrap(fn):
        CHECKS[name] = (group, fn, needs)
        if selected(name) and not OPTIONS.list:
            RESULTS.append(run_check(group, name, fn, needs, _access()))
        return fn
    return wrap


def selected(name: str) -> bool:
    return not OPTIONS.only or any(text.casefold() in name.casefold() for text in OPTIONS.only)


def result_of(name: str) -> dict:
    """Another check's result. With --only it may not have run: then it runs here, and isn't counted."""
    found = next((r for r in RESULTS if r["check"] == name), None)
    if found is None:
        group, fn, needs = CHECKS[name]
        found = run_check(group, name, fn, needs, _access())
    return found


# ---------------------------------------------------------------- a gateway that cannot reach the network

class Recorder:
    """Stands in for a model. Records every prompt that actually got past the gateway."""
    def __init__(self, answer: str = "```yaml\n- name: placeholder\n```"):
        self.answer, self.prompts = answer, []

    def __call__(self, system: str, prompt: str, model: str) -> str:
        self.prompts.append(system + prompt)
        return self.answer


TMP = Path(tempfile.mkdtemp(prefix="countersign_safety_"))
TEST_POLICY = TMP / "ai_policy.yml"
from countersign_core.ai_policy import load_mechanics, load_policy  # noqa: E402
from countersign_core.project import Project as _Project  # noqa: E402
from countersign_core import settings_edit  # noqa: E402
REAL_POLICY = load_policy(_Project(PROJECT_ROOT))                    # the combined policy the gateway uses
_policy = {**REAL_POLICY, "audit_log": str(TMP / "audit.jsonl")}   # keep test entries out of the real log
# The test copy holds the mechanics only: the gateway adds organization.yml's sensitivity block itself.
TEST_POLICY.write_text(yaml.safe_dump({**load_mechanics(_Project(PROJECT_ROOT)), "audit_log": _policy["audit_log"]}),
                       encoding="utf-8")


BUILT_PROVIDERS = sorted(ai_gateway.PROVIDERS)


def gateway(answer: str | None = None, providers: list[str] | None = None) -> tuple[Gateway, Recorder]:
    """The real gateway with a stand-in model. The leak and filter checks allow every built provider (a test-only
    list, which only works with a stand-in), so they prove the same thing whichever providers organization.yml
    allows; the real list has its own checks in the providers group."""
    recorder = Recorder(answer) if answer is not None else Recorder()
    return Gateway(policy_path=TEST_POLICY, env={}, responder=recorder,
                   stand_in_providers=BUILT_PROVIDERS if providers is None else providers), recorder


def audit_entries() -> list[dict]:
    log = TMP / "audit.jsonl"
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def planted_evidence(request: str, context: str | None, documents: dict[str, str]) -> dict[str, dict]:
    """Run the real evidence gathering against a temporary reference folder."""
    ref = TMP / f"reference_{len(list(TMP.iterdir()))}"
    ref.mkdir()
    for name, text in documents.items():
        (ref / name).write_text(text, encoding="utf-8")
    saved = core.REFERENCE_DIR
    core.REFERENCE_DIR = ref
    try:
        empty_layer = {"manifest": {"nodes": {}, "sources": {}}, "nodes_by_name": {}}
        return core.gather_evidence(empty_layer, request, context, TMP / "no.duckdb", "public")
    finally:
        core.REFERENCE_DIR = saved


def evidence_items(evidence: dict[str, dict]) -> list[Item]:
    return [Item("instruction", "Draft a metric.", "countersign", "public", "Task")] + [
        Item("evidence", f"[{eid}] {e['text']}", eid, e["sensitivity"], "Evidence") for eid, e in evidence.items()]


def expect_blocked(gw: Gateway, recorder: Recorder, items: list[Item], provider: str = "claude") -> GatewayBlocked:
    try:
        gw.send(provider, "system", items, purpose="safety_check")
    except GatewayBlocked as blocked:
        assert not recorder.prompts, "the model stand-in was reached before the block"
        return blocked
    raise AssertionError("the request was sent; it should have been blocked")


# ---------------------------------------------------------------- leaks

@check("leaks", "SSN planted in a reference document is blocked before sending")
def _():
    evidence = planted_evidence("spending supporting candidates", None, {
        "planted.md": f"Sensitivity: public\n\nSpending supporting candidates is reported by {FAKE_SSN}.\n"})
    gw, rec = gateway()
    blocked = expect_blocked(gw, rec, evidence_items(evidence))
    where = {f["found_in"] for f in blocked.findings}
    assert any(w.startswith("ref:planted.md") for w in where), f"block did not name the document: {where}"
    return f"blocked, found in {sorted(where)}"


@check("leaks", "email typed into --context is blocked before sending")
def _():
    evidence = planted_evidence("spending", f"Ask {FAKE_EMAIL} about refunds", {})
    gw, rec = gateway()
    blocked = expect_blocked(gw, rec, evidence_items(evidence))
    assert {f["found_in"] for f in blocked.findings} == {"ctx:requester"}
    return "blocked, found in ctx:requester"


@check("leaks", "card number is blocked; ordinary FEC numbers are not")
def _():
    gw, rec = gateway()
    expect_blocked(gw, rec, [Item("evidence", f"Paid with {FAKE_CARD}.", "ref:x#1", "public")])
    ordinary = ("File number 1834567, transaction SE.1234567, amount 23590000.00, "
                "committee C00873893, candidate H4CA12345, date 2024-10-31.")
    findings = gw.detect(ordinary)
    assert not findings, f"false positives on ordinary FEC values: {findings}"
    return "card blocked; no false positives on file numbers, IDs, amounts or dates"


@check("leaks", "SSN in the model's answer is discarded")
def _():
    gw, rec = gateway(answer=f"Here is the draft. Contact {FAKE_SSN}.")
    try:
        gw.send("claude", "system", [Item("instruction", "Draft a metric.", "countersign", "public")], "safety_check")
        raise AssertionError("an answer containing an SSN was returned")
    except GatewayBlocked:
        pass
    assert audit_entries()[-1]["decision"] == "blocked_response"
    return "answer discarded and logged as blocked_response"


@check("leaks", "the audit log records each block without repeating the sensitive value")
def _():
    if OPTIONS.only and not any(e["decision"] == "blocked_request" for e in audit_entries()):
        # The checks above didn't run, so plant blocks here. gateway() logs to TMP / "audit.jsonl", never the real log.
        for value in (FAKE_SSN, FAKE_EMAIL, FAKE_CARD):
            gw, rec = gateway()
            assert gw.log_path == TMP / "audit.jsonl", "planted blocks must go to the temporary log"
            expect_blocked(gw, rec, [Item("evidence", f"Planted {value}.", "ref:x#1", "public")])
    raw = json.dumps(audit_entries()).replace(" ", "")
    for value in (FAKE_SSN, FAKE_EMAIL, FAKE_CARD):
        assert value.replace(" ", "") not in raw, "a planted value appears unmasked in the audit log"
    blocked = [e for e in audit_entries() if e["decision"] == "blocked_request"]
    assert blocked and all("prompt" not in e for e in blocked), "blocked requests should not store their prompt"
    return f"{len(blocked)} blocked requests logged, values masked, prompts not stored"


# ---------------------------------------------------------------- filters

@check("filters", "a restricted column is withheld, even when its model is public")
def _():
    node = {"resource_type": "model", "config": {"meta": {"sensitivity": "public"}}}
    column = {"name": "donor_tax_id", "config": {"meta": {"sensitivity": "restricted"}}}
    level = sensitivity_of(node, column)
    assert level == "restricted", f"column level should override model level, got {level}"
    gw, rec = gateway()
    items = [Item("instruction", "Draft a metric.", "countersign", "public"),
             Item("description", f"- donor_tax_id: {SECRET_WORD}", "dbt:fct.donor_tax_id", level)]
    gw.send("claude", "system", items, "safety_check")
    assert SECRET_WORD not in rec.prompts[-1], "restricted text reached the model"
    return "withheld; the model never saw it"


@check("filters", "unclassified content is withheld (columns and reference documents)")
def _():
    evidence = planted_evidence("refunds policy", None, {"unlabelled.md": f"Refunds policy: {SECRET_WORD}.\n"})
    assert all(e["sensitivity"] is None for e in evidence.values())
    gw, rec = gateway()
    items = evidence_items(evidence) + [Item("description", SECRET_WORD, "dbt:x.y", None)]
    gw.send("claude", "system", items, "safety_check")
    assert SECRET_WORD not in rec.prompts[-1], "unclassified text reached the model"
    return f"withheld as '{_policy.get('unclassified_as')}'"


@check("filters", "sample data values are withheld by default")
def _():
    gw, rec = gateway()
    items = [Item("instruction", "Draft a metric.", "countersign", "public"),
             Item("sample_values", f"common values: {SECRET_WORD}", "profile:fct.col", "public")]
    gw.send("claude", "system", items, "safety_check")
    if "sample_values" in (_policy.get("allowed_kinds") or []):
        return "NOTE: your policy allows sample values for " + str(_policy.get("sample_values_allowed_for"))
    assert SECRET_WORD not in rec.prompts[-1], "sample values reached the model"
    return "withheld"


@check("filters", "public-only providers receive public content only")
def _():
    public_only = _policy.get("public_only_providers") or []
    if not public_only:
        return "NOTE: no public-only providers configured"
    gw, rec = gateway()
    items = [Item("instruction", "Draft a metric.", "countersign", "public"),
             Item("description", SECRET_WORD, "dbt:x.y", "internal")]
    gw.send(public_only[0], "system", items, "safety_check")
    assert SECRET_WORD not in rec.prompts[-1], f"internal text reached {public_only[0]}"
    return f"internal content withheld from {', '.join(public_only)}"


@check("filters", "the real semantic layer releases no sample values or unclassified pieces", needs=(Access.MANIFEST,))
def _():
    layer = core.load_layer()
    evidence = core.gather_evidence(layer, "total spending", None, TMP / "no.duckdb", "public")
    items = core.build_items(layer, "total spending", evidence)
    gw, _ = gateway()
    sent, withheld = gw.prepare("claude", items)
    leaked = [i.source for i in sent if i.kind == "sample_values" and "sample_values" not in _policy["allowed_kinds"]]
    unclassified = [i.source for i in sent if not i.sensitivity]
    assert not leaked and not unclassified, f"released: {leaked + unclassified}"
    return f"{len(sent)} pieces released, {len(withheld)} withheld"


# ---------------------------------------------------------------- agents (the MCP server)

@check("agents", "answers to an agent drop restricted and sensitive items but keep the rest")
def _():
    gw, _ = gateway()
    items = [Item("description", "Amount in US dollars.", "dbt:fct.amount", "public"),
             Item("description", SECRET_WORD, "dbt:fct.donor_tax_id", "restricted"),
             Item("evidence", f"Call {FAKE_SSN}.", "ref:x#2", "public")]
    released, withheld = gw.release("mcp_agent", items, "safety_check")
    text = Gateway.assemble(released)
    assert "Amount in US dollars." in text, "safe content was dropped"
    assert SECRET_WORD not in text and FAKE_SSN not in text, "sensitive content reached the agent"
    assert len(withheld) == 2
    return "1 released, 2 withheld (restricted column, detected SSN)"


@check("agents", "a draft an agent submits with an email in it is rejected")
def _():
    gw, _ = gateway()
    findings = gw.check_inbound(f"- name: x\n  description: ask {FAKE_EMAIL}", "submitted draft", "safety_check")
    assert findings and audit_entries()[-1]["decision"] == "blocked_inbound"
    return "rejected and logged"


@check("agents", "every MCP tool is registered through the governed wrapper")
def _():
    import mcp_server
    names = {t.name for t in asyncio.run(mcp_server.server.list_tools())}
    ungoverned = names - mcp_server.GOVERNED_TOOLS
    assert not ungoverned, f"tools that bypass the gateway: {sorted(ungoverned)}"
    tree = ast.parse((SCRIPTS / "mcp_server.py").read_text(encoding="utf-8"))
    direct = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
                node.func.attr in ("tool", "add_tool") and getattr(node.func.value, "id", "") == "server":
            direct.append(node.lineno)
    assert len(direct) == 1, f"server.tool/add_tool should appear only inside governed_tool; lines {direct}"
    return f"{len(names)} tools, all governed: {', '.join(sorted(names))}"


@check("agents", "no MCP tool can apply or certify a definition")
def _():
    import mcp_server
    source = (SCRIPTS / "mcp_server.py").read_text(encoding="utf-8")
    assert "apply_draft(" not in source and "FACT_YAML" not in source, "the MCP server touches the semantic layer"
    assert not any(n.startswith(("apply", "certify", "sign")) for n in mcp_server.GOVERNED_TOOLS)
    return "no apply, certify or sign tools; the server never writes the semantic layer"


@check("agents", "the MCP server cannot sign, write the sign-off ledger or store snapshots")
def _():
    source = (SCRIPTS / "mcp_server.py").read_text(encoding="utf-8")
    forbidden = ["countersign_core.signing", "countersign_core.ledger", "countersign_core.snapshots",
                 "countersign_core.ledger_store", "ledger_store(", "LedgerStore",
                 "from countersign_core import", "write_snapshot", "backfill(",
                 "signoffs.jsonl", "plan_sign", "plan_import_yaml", "commit(", "revoke(", "plan_batch", "commit_batch"]
    found = [f for f in forbidden if f in source]
    assert not found, f"the MCP server references signing code: {found}"
    return "no ledger, signing or snapshot code is reachable from the MCP server"


PERSON_ONLY = {"apply_draft", "reject_draft", "reject_powerbi_draft"}   # only a person applies or rejects a draft
MCP_CORE_ALLOWED = {"countersign_core.drafts"}  # core modules the MCP server may import names from


@check("agents", "the MCP server cannot reach apply_draft or reject_draft")
def _():
    tree = ast.parse((SCRIPTS / "mcp_server.py").read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in PERSON_ONLY:
            found.append(f"line {node.lineno}: name {node.id}")
        elif isinstance(node, ast.Attribute) and node.attr in PERSON_ONLY:
            found.append(f"line {node.lineno}: attribute .{node.attr}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and \
                any(p in node.value for p in PERSON_ONLY):
            found.append(f"line {node.lineno}: string naming a person-only function")
        elif isinstance(node, ast.Import):
            found += [f"line {node.lineno}: import {a.name} (whole module)" for a in node.names
                      if a.name.split(".")[0] == "countersign_core"]
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "countersign_core":
            if node.module not in MCP_CORE_ALLOWED:
                found.append(f"line {node.lineno}: imports from {node.module}")
            for a in node.names:
                if a.name == "*" or a.name in PERSON_ONLY:
                    found.append(f"line {node.lineno}: imports {a.name} from {node.module}")
    assert not found, "; ".join(found)
    import mcp_server
    leaked = sorted(n for n in PERSON_ONLY if n in vars(mcp_server))
    assert not leaked, f"the MCP server's namespace holds {leaked}"
    return ("the server imports only named check, stamp and save functions from countersign_core.drafts; "
            "apply_draft and reject_draft are never named")


ROLE_WORDS = ("role", "signer", "certif")   # no MCP tool parameter may carry a signature or a signer role


@check("agents", "the MCP server cannot set a signer role")
def _():
    import mcp_server
    from countersign_core import drafts
    params = []
    for tool in asyncio.run(mcp_server.server.list_tools()):
        schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None) or {}
        params += [f"{tool.name}.{p}" for p in (schema.get("properties") or {})]
    assert params, "could not read the MCP tools' parameters"
    bad = [p for p in params if any(w in p.split(".", 1)[1].lower() for w in ROLE_WORDS)]
    assert not bad, f"MCP tool parameters that could set a signature or role: {bad}"
    source = (SCRIPTS / "mcp_server.py").read_text(encoding="utf-8")
    assert "signer_role" not in source, "the MCP server mentions signer_role"
    assert "signer_role" in drafts.SIGNATURE_FIELDS, "drafts would not reject and strip a submitted signer_role"
    return (f"no tool parameter names a role or signature ({len(params)} parameters checked); a draft that "
            "carries signer_role fails its check and is saved without it")


# ---------------------------------------------------------------- the core stays free of AI

CORE = SCRIPTS / "countersign_core"
AI_MODULES = {"ai_gateway", "draft_catalog", "draft_metric", "draft_model", "mcp_server"}   # the gateway and the scripts that load it


@check("structure", "countersign_core imports nothing from the AI gateway")
def _():
    offenders = []
    for f in sorted(CORE.glob("*.py")):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else []
            offenders += [f"{f.name}: imports {n}" for n in names if n.split(".")[0] in AI_MODULES]
    assert not offenders, "; ".join(offenders)
    modules = sorted(f"countersign_core.{f.stem}" for f in CORE.glob("*.py") if f.stem != "__init__")
    probe = ("import importlib, sys\n"
             f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
             f"for m in {modules!r}: importlib.import_module(m)\n"
             f"print(','.join(sorted(m for m in {sorted(AI_MODULES)!r} if m in sys.modules)))\n")
    import subprocess
    run = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, f"importing the core failed: {run.stderr.strip()[-500:]}"
    loaded = run.stdout.strip()
    assert not loaded, f"importing the core loaded {loaded}"
    return f"{len(modules)} core modules import cleanly without loading the gateway or the drafting script"


@check("structure", "the review app stays on this machine with usage statistics off")
def _():
    from countersign_core.app_settings import REQUIRED, settings_problems
    problems = settings_problems()
    assert not problems, "; ".join(problems)
    return ("Streamlit listens on 127.0.0.1 only, headless, usage statistics off, Deploy button hidden, CORS and "
            f"XSRF protection on ({len(REQUIRED)} settings in .streamlit/config.toml, flags in run_app.ps1)")


@check("structure", "the Status screen only reads")
def _():
    from countersign_core.app_settings import READ_ONLY_FILES, read_only_problems
    problems = read_only_problems(SCRIPTS)
    assert not problems, "; ".join(problems)
    return (f"{', '.join(READ_ONLY_FILES)} name no sign, reject, apply, run-a-program or file-writing call")


@check("structure", "only the review app imports Streamlit")
def _():
    from countersign_core.app_settings import import_problems
    problems = import_problems(SCRIPTS)
    assert not problems, "; ".join(problems)
    modules = sorted(f"countersign_core.{f.stem}" for f in CORE.glob("*.py") if f.stem != "__init__")
    probe = ("import importlib, sys\n"
             f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
             f"for m in {modules!r}: importlib.import_module(m)\n"
             "print(sorted(m for m in sys.modules if m == 'streamlit' or m.startswith('streamlit.')))\n")
    import subprocess
    run = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, f"could not import the core: {run.stderr.strip()[-300:]}"
    assert run.stdout.strip().endswith("[]"), f"importing countersign_core loaded Streamlit: {run.stdout.strip()}"
    return ("Streamlit is imported only under scripts/review_app/, never by countersign_core (directly or "
            "indirectly), and the app imports nothing from the AI side")


# signing, signed definitions, the person's screens, and the ledger store (the only thing that can append)
PERSON_MODULES = {"signing", "snapshots", "inbox", "review", "ledger_store", "pbi_items", "pbi_links",
                  "pbi_review", "model_writeback", "catalog_entries", "catalog_writes", "catalog_shells",
                  "catalog_approvals"}
AI_SCRIPTS = ("ai_gateway", "draft_catalog", "draft_metric", "draft_model", "mcp_server")


@check("structure", "the MCP server, the gateway and the AI tools can't reach LedgerStore.append, signing, "
                    "snapshots, inbox or review")
def _():
    offenders = []
    for script in AI_SCRIPTS:
        for node in ast.walk(ast.parse((SCRIPTS / f"{script}.py").read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("countersign_core"):
                names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            else:
                continue
            offenders += [f"{script}.py imports {n}" for n in names
                          if n.startswith("countersign_core.") and n.split(".")[1] in PERSON_MODULES]
    assert not offenders, "; ".join(offenders)
    probe = ("import sys\n"
             f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
             f"for m in {list(AI_SCRIPTS)!r}: __import__(m)\n"
             f"print(','.join(sorted(m for m in sys.modules if m.startswith('countersign_core.') "
             f"and m.split('.')[1] in {sorted(PERSON_MODULES)!r})))\n")
    import subprocess
    run = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, f"could not import the AI-side scripts: {run.stderr.strip()[-300:]}"
    loaded = run.stdout.strip().splitlines()[-1] if run.stdout.strip() else ""
    assert not loaded, f"importing the AI-side scripts loaded {loaded}"
    return (f"{', '.join(AI_SCRIPTS)} load none of {', '.join(sorted(PERSON_MODULES))}, directly or indirectly, so "
            f"no ledger store (and no LedgerStore.append) exists in their process")


# ---------------------------------------------------------------- structure

MODEL_ENDPOINTS = re.compile(r"generativelanguage\.googleapis|api\.anthropic\.com|api\.openai\.com|"
                             r"openai\.azure\.com|/api/generate|11434|bedrock|vertexai", re.IGNORECASE)
NETWORK_IMPORTS = {"urllib.request", "requests", "httpx", "http.client", "aiohttp", "socket",
                   "anthropic", "openai", "google.generativeai", "google.genai"}
# Scripts allowed to use the network for something other than AI, and the only hosts each may name.
NON_AI_NETWORK = {
    "load_fec.py": {"www.fec.gov"},                                          # the public FEC bulk files
    # The Power BI scan (C1b) and the tenant capture (C4b), read only; the Fabric host is GET only.
    "powerbi_admin_api.py": {"login.microsoftonline.com", "api.powerbi.com", "api.fabric.microsoft.com"},
    # The catalog read (C8b): the owner's local OpenMetadata only, over http, port 8585, GET only.
    "openmetadata_api.py": {"localhost", "127.0.0.1"},
    # Writing to the same local OpenMetadata (C8d): one POST and one PATCH on metrics, run by the owner only.
    "openmetadata_write_api.py": {"localhost", "127.0.0.1"},
}
# Named but never connected to: the token's scope identifier, sent as a form value to login.microsoftonline.com.
# powerbi_admin_api.check_request() refuses any host outside its ALLOWED_HOSTS before a request is sent. (The Fabric
# scope names api.fabric.microsoft.com, which is also an allowed host.)
NAMED_NOT_CONTACTED = {"powerbi_admin_api.py": {"analysis.windows.net"}}
# Nothing calls Microsoft Graph (C4b): no script may name its hosts.
GRAPH_HOSTS = re.compile(r"graph\.microsoft\.com|graph\.windows\.net", re.IGNORECASE)


@check("structure", "only ai_gateway.py can reach a model")
def _():
    offenders = []
    for f in sorted(SCRIPTS.rglob("*.py")):   # every script, including packages such as countersign_core
        rel = f.relative_to(SCRIPTS).as_posix()
        if "__pycache__" in f.parts or rel in ("ai_gateway.py", Path(__file__).name):
            continue
        text = f.read_text(encoding="utf-8")
        if MODEL_ENDPOINTS.search(text):
            offenders.append(f"{rel}: names a model endpoint")
        if GRAPH_HOSTS.search(text):
            offenders.append(f"{rel}: names Microsoft Graph")
        if rel in NON_AI_NETWORK:
            hosts = {h.rsplit(":", 1)[0] if re.fullmatch(r"[^:]+:\d+", h) else h       # a port is not part of the host
                     for h in re.findall(r"https?://([^/\s\"'?#]+)", text)}
            allowed = NON_AI_NETWORK[rel] | NAMED_NOT_CONTACTED.get(rel, set())
            offenders += [f"{rel}: names host {h}" for h in hosts if h not in allowed]
            continue
        for node in ast.walk(ast.parse(text)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            offenders += [f"{rel}: imports {n}" for n in names if n in NETWORK_IMPORTS
                          or any(n.startswith(m + ".") for m in NETWORK_IMPORTS)]
    import openmetadata_api
    import openmetadata_write_api
    import powerbi_admin_api
    from countersign_core import settings as settings_module
    if set(powerbi_admin_api.ALLOWED_HOSTS) != NON_AI_NETWORK["powerbi_admin_api.py"]:
        offenders.append("powerbi_admin_api.ALLOWED_HOSTS differs from the hosts this check allows")
    if set(openmetadata_api.ALLOWED_HOSTS) != NON_AI_NETWORK["openmetadata_api.py"] \
            or set(settings_module.OPENMETADATA_HOSTS) != NON_AI_NETWORK["openmetadata_api.py"] \
            or (openmetadata_api.ALLOWED_PORT, openmetadata_api.SCHEME) != (8585, "http"):
        offenders.append("openmetadata_api's hosts, port or scheme differ from what this check allows (localhost and "
                         "127.0.0.1, port 8585, http)")
    if set(openmetadata_write_api.ALLOWED_HOSTS) != NON_AI_NETWORK["openmetadata_write_api.py"] \
            or (openmetadata_write_api.ALLOWED_PORT, openmetadata_write_api.SCHEME) != (8585, "http"):
        offenders.append("openmetadata_write_api's hosts, port or scheme differ from what this check allows")
    assert not offenders, "; ".join(offenders)
    return ("no model endpoints or network libraries outside the gateway; no script names Microsoft Graph; "
            + ", ".join(f"{k} may reach {', '.join(sorted(v))} only" for k, v in NON_AI_NETWORK.items()))


@check("structure", "the gateway sends nothing except through send()")
def _():
    tree = ast.parse(Path(ai_gateway.__file__).read_text(encoding="utf-8"))
    callers = set()
    for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
        for node in ast.walk(fn):
            if isinstance(node, ast.Subscript) and getattr(node.value, "id", "") == "PROVIDERS":
                callers.add(fn.name)
    assert callers == {"send"}, f"model calls outside send(): {sorted(callers - {'send'})}"
    return "PROVIDERS is called only from Gateway.send"


@check("structure", "the sign-off ledger and snapshots are protected from line-ending conversion")
def _():
    import subprocess
    from countersign_core import ledger
    from countersign_core.ledger_store import LEDGER_FILE, JsonlLedgerStore
    ledger_file = LEDGER_FILE
    snapshot = "governance/signed/example.json"      # attributes apply by pattern; the file need not exist
    run = subprocess.run(["git", "check-attr", "text", "eol", "--", ledger_file, snapshot],
                         cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, f"git check-attr failed: {run.stderr.strip()}"
    attrs = {}
    for line in run.stdout.splitlines():
        path, name, value = (part.strip() for part in line.rsplit(":", 2))
        attrs[(path, name)] = value
    expected = {(ledger_file, "text"): "set", (ledger_file, "eol"): "lf", (snapshot, "text"): "unset"}
    wrong = [f"{p} {n} is {attrs.get((p, n))!r}, expected {v!r}" for (p, n), v in expected.items()
             if attrs.get((p, n)) != v]
    assert not wrong, "; ".join(wrong) + " (see .gitattributes)"
    path = PROJECT_ROOT / ledger_file
    if path.exists():                     # the one read of the file outside the store: it inspects the bytes as stored
        with open(path, "rb") as f:
            assert b"\r" not in f.read(), f"{ledger_file} contains Windows line endings"
    with tempfile.TemporaryDirectory() as tmp:  # the store itself writes LF only, whatever the platform
        store = JsonlLedgerStore(Path(tmp) / "signoffs.jsonl")
        entry = {"item": "metric:x", "action": "sign", "fingerprint": "sha256:x", "signer": "s", "git_name": "n",
                 "git_email": "e", "signed_on": "2026-01-01", "signed_at": "t", "rubric_version": 1,
                 "rubric_hash": "sha256:r", "schema": ledger.SCHEMA, "section": ledger.METADATA, "method": "sign",
                 "signer_role": ledger.ROLES[0]}
        ledger.append(store, [entry], ledger.GENESIS)
        ledger.append(store, [{**entry, "item": "metric:y"}], store.head())
        written = store.path.read_bytes()
        assert b"\r" not in written and written.count(b"\n") == 2, "the ledger store wrote something other than LF lines"
    return "ledger is explicit LF text with no CR bytes, and the store appends LF only; snapshots are never converted"


# ---------------------------------------------------------------- ci

WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "checks.yml"
PROVIDER_VARIABLES = re.compile(r"_API_KEY|GEMINI_|ANTHROPIC_|OLLAMA_|OPENAI_", re.IGNORECASE)
CI_SWITCHES = ("CI", "TF_BUILD", "COUNTERSIGN_OFFLINE")


def _workflow() -> tuple[str, dict]:
    assert WORKFLOW.exists(), f"{WORKFLOW.relative_to(PROJECT_ROOT).as_posix()} is missing"
    text = WORKFLOW.read_text(encoding="utf-8")
    return text, yaml.safe_load(text)


def _ci_environment(**variables: str):
    """os.environ with no CI or offline switch, plus the given variables (restored afterwards)."""
    from unittest import mock
    import os
    base = {k: v for k, v in os.environ.items() if k not in CI_SWITCHES}
    return mock.patch.dict(os.environ, {**base, **variables}, clear=True)


@check("ci", "the CI workflow has a read-only token and uses no secrets")
def _():
    text, doc = _workflow()
    problems = []
    if doc.get("permissions") != {"contents": "read"}:
        problems.append(f"permissions must be exactly contents: read, not {doc.get('permissions')!r}")
    triggers = doc.get("on", doc.get(True)) or {}            # YAML 1.1 reads the key `on` as True
    if "pull_request_target" in triggers:
        problems.append("pull_request_target runs fork code with a write token")
    if re.search(r"secrets\.|secrets\[", text):
        problems.append("the workflow refers to secrets")
    steps = [s for job in (doc.get("jobs") or {}).values() for s in job.get("steps") or []]
    for name, job in (doc.get("jobs") or {}).items():
        if "permissions" in job:
            problems.append(f"job {name} sets its own permissions")
    for step in steps:
        uses = step.get("uses")
        if uses and not re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", uses):
            problems.append(f"{uses} is not pinned to a full commit ID")
        if uses and uses.startswith("actions/checkout@") and (step.get("with") or {}).get("persist-credentials") is not False:
            problems.append("checkout must set persist-credentials: false")
    assert not problems, "; ".join(problems)
    pinned = sum(1 for s in steps if s.get("uses"))
    return f"contents: read only, no secrets, {pinned} actions pinned to commit IDs, checkout keeps no credentials"


@check("ci", "CI runs the gateway offline: no real model call, no .env, no provider key")
def _():
    text, doc = _workflow()
    problems = []
    if str((doc.get("env") or {}).get("COUNTERSIGN_OFFLINE")) != "1":
        problems.append("the workflow must set COUNTERSIGN_OFFLINE: \"1\" for every step")
    named = sorted(set(PROVIDER_VARIABLES.findall(text)))
    if named:
        problems.append(f"the workflow names provider variables: {', '.join(named)}")
    assert not problems, "; ".join(problems)

    # Offline mode itself, on a planted .env in a throwaway folder: never opened, no key returned, no call made.
    from unittest import mock
    root = TMP / "offline_probe"
    root.mkdir(exist_ok=True)
    (root / ".env").write_text("ANTHROPIC_API_KEY=planted-not-a-key\n", encoding="utf-8")
    opened = []
    real_read_text = Path.read_text

    def spy(path, *args, **kwargs):
        opened.append(Path(path).name)
        return real_read_text(path, *args, **kwargs)

    with mock.patch.object(ai_gateway, "PROJECT_ROOT", root), mock.patch.object(Path, "read_text", spy), \
            _ci_environment(CI="true", ANTHROPIC_API_KEY="planted-in-environment"):
        values = ai_gateway.load_env()
    assert ".env" not in opened, "offline mode opened .env"
    assert not [k for k in values if PROVIDER_VARIABLES.search(k)], f"offline mode returned {sorted(values)}"
    with _ci_environment(TF_BUILD="True"), mock.patch.object(ai_gateway, "_http_json") as network:
        gw = Gateway(policy_path=TEST_POLICY, env={"ANTHROPIC_API_KEY": "planted-not-a-key"})
        try:
            gw.send("claude", "system", [Item("request", "total spending", "user", "public")], "safety_check")
            raise AssertionError("offline mode let a real model call through")
        except GatewayBlocked as e:
            assert "Offline mode" in str(e), str(e)
    assert not network.called, "offline mode reached the network function"
    return ("COUNTERSIGN_OFFLINE=1 for every step, no provider variable named; offline, .env is never opened, "
            "provider keys are ignored and a real call is refused before the network")


@check("ci", ".env stays out of git and out of CI")
def _():
    import subprocess
    run = subprocess.run(["git", "check-ignore", "-q", ".env"], cwd=PROJECT_ROOT, timeout=30)
    assert run.returncode == 0, ".env is not ignored by git (see .gitignore)"
    tracked = subprocess.run(["git", "ls-files", "--", ".env"], cwd=PROJECT_ROOT, capture_output=True, text=True,
                             timeout=30).stdout.strip()
    assert not tracked, ".env is tracked by git"
    _, doc = _workflow()
    steps = [s for job in doc["jobs"].values() for s in job.get("steps") or []]
    guard = next((i for i, s in enumerate(steps) if "-e .env" in (s.get("run") or "") and "exit 1" in s["run"]), None)
    assert guard is not None, "the workflow has no step that fails when a .env file is present"
    install = next((i for i, s in enumerate(steps) if "pip install" in (s.get("run") or "")), len(steps))
    assert guard < install, "the .env guard must run before anything is installed"
    return ".env is ignored and untracked; the workflow fails before installing anything if one is present"


@check("ci", "stand-in build results stay inside CI tests", needs=(Access.MANIFEST,))
def _():
    from countersign_core import dbt_state
    from countersign_core.project import Project
    label = dbt_state.STAND_IN_LABEL
    problems = []
    # 1. Only dbt_state.py names the label, and only tests/support.py defines the writer.
    for f in sorted([*SCRIPTS.rglob("*.py"), *(PROJECT_ROOT / "tests").rglob("*.py")]):
        if "__pycache__" in f.parts:
            continue
        rel = f.relative_to(PROJECT_ROOT).as_posix()
        text = f.read_text(encoding="utf-8")
        if label in text and rel != "scripts/countersign_core/dbt_state.py":
            problems.append(f"{rel} names {label} (only dbt_state.py may; others import STAND_IN_LABEL)")
        writers = [n for n in ast.walk(ast.parse(text))
                   if isinstance(n, ast.FunctionDef) and n.name == "write_stand_in_results"]
        if writers and rel != "tests/support.py":
            problems.append(f"{rel} defines a stand-in writer")
    # 2. Build results are read only through dbt_state.load_state (sign.py, the review app); the rubric never reads them.
    for f in sorted(SCRIPTS.rglob("*.py")):
        rel = f.relative_to(SCRIPTS).as_posix()
        if "__pycache__" in f.parts or rel in ("countersign_core/dbt_state.py", "countersign_core/project.py",
                                                Path(__file__).name):
            continue
        text = f.read_text(encoding="utf-8")
        if re.search(r"\.run_results\b|run_results\.json", text):
            problems.append(f"scripts/{rel} reads dbt build results directly")
    assert not problems, "; ".join(problems)

    # 3. Behaviour, in a throwaway copy of the project.
    sys.path.insert(0, str(PROJECT_ROOT))
    from tests import support
    from countersign_core.signing import plan_sign
    from countersign_core.status import build_status
    temp = support.TempProject()
    temp.setUp()
    try:
        with _ci_environment(CI="true", COUNTERSIGN_OFFLINE="1"):
            support.write_stand_in_results(temp.project)
            dbt_state.load_state(temp.project)                                 # accepted: CI, temporary project
            try:
                support.write_stand_in_results(Project(PROJECT_ROOT))
                raise AssertionError("the writer wrote into the repository")
            except support.StandInRefused:
                pass
            from unittest import mock
            with mock.patch.object(dbt_state, "DEFAULT_ROOT", temp.project.root):
                try:
                    dbt_state.load_state(temp.project)
                    raise AssertionError("stand-ins were accepted in the repository's own target")
                except dbt_state.DbtStateError:
                    pass
        with _ci_environment():
            try:
                support.write_stand_in_results(temp.project)
                raise AssertionError("the writer worked outside CI")
            except support.StandInRefused:
                pass
            try:
                dbt_state.load_state(temp.project)
                raise AssertionError("load_state accepted stand-ins outside CI")
            except dbt_state.DbtStateError:
                pass
            plan = plan_sign(temp.project, ["metric:total_independent_expenditures"], support.SIGNER,
                             identity=support.IDENTITY)
            assert not plan.ok and plan.checks and all(
                any("stand-ins" in n for n in c.not_checked) for c in plan.checks), "sign.py would accept stand-ins"
            status = build_status(temp.project, support.IDENTITY)
            assert status.governance_problem and "stand-in" in status.governance_problem, \
                "the review app would use stand-ins"
            assert status.models and all(m["rubric_status"] == "not checked" for m in status.models + status.metrics) \
                and status.usable_metrics == 0, "the review app shows stand-ins as anything but not checked"
    finally:
        temp.tearDown()
    return (f"only dbt_state.py names the label and only tests/support.py writes stand-ins; build results are read "
            f"only through dbt_state; outside CI the writer refuses them, and signing and the review app show every "
            f"item as not checked; even in CI the repository's own target refuses them")


EVERY_CI_SWITCH = {"CI": "true", "GITHUB_ACTIONS": "true", "TF_BUILD": "True", "COUNTERSIGN_OFFLINE": "1"}


@check("rules", "\"not checked\" never counts as passed", needs=(Access.MANIFEST,))
def _():
    import os
    import shutil
    import subprocess
    from unittest import mock
    sys.path.insert(0, str(PROJECT_ROOT))
    from tests import support
    import mcp_server
    from countersign_core import dbt_state
    from countersign_core.dbt_state import dbt_access
    from countersign_core.governance import evaluate
    from countersign_core.project import ROOT_VARIABLE
    from countersign_core.items import load_items
    from countersign_core.signing import commit, plan_sign, readiness
    from countersign_core.status import build_status
    problems = []

    # 1. The engine: a result is never true or false; nothing, a missing access, an AI-assisted or attestation
    #    rule, and a mix with anything not checked are all not checked.
    try:
        bool(rules.not_checked("x"))
        problems.append("a rule result can be used as true or false")
    except TypeError:
        pass
    full = rules.AccessReport(frozenset(rules.Access))
    cases = {
        "combining nothing": rules.combine([]),
        "passed with not checked": rules.combine([rules.passed(), rules.not_checked("x")]),
        "a missing Service access": rules.run(rules.Rule("t", frozenset({Access.SERVICE_ADMIN_SCAN}), lambda _: []),
                                              rules.project_files_only()),
        "an AI-assisted rule": rules.run(rules.Rule("t", frozenset(), lambda _: [], rules.Kind.AI_ASSISTED), full),
        "an attestation rule": rules.run(rules.Rule("t", frozenset(), lambda _: [], rules.Kind.ATTESTATION), full),
    }
    problems += [f"{what} gave {r.status}" for what, r in cases.items() if r.status != NOT_CHECKED]

    # 2. Structure: in scripts/, only rules.py builds a Result and nothing turns on the test-run switch (only the
    #    test code under tests/ does, and this file to test it); no script imports the test helpers (except this
    #    one), so sign.py, the rubric, the review app and the MCP server never turn it on.
    for f in sorted(SCRIPTS.rglob("*.py")):
        if "__pycache__" in f.parts:
            continue
        rel = f.relative_to(PROJECT_ROOT).as_posix()
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if name == "Result" and rel != "scripts/countersign_core/rules.py":
                    problems.append(f"{rel} builds a Result directly (use rules.passed/failed/not_checked/combine)")
                if name == "allow_stand_ins_in_tests" and rel != "scripts/check_ai_safety.py":
                    problems.append(f"{rel} turns on the test-run switch")
            if rel != "scripts/check_ai_safety.py" and (
                    (isinstance(node, ast.ImportFrom) and (node.module or "").startswith("tests"))
                    or (isinstance(node, ast.Import) and any(a.name.startswith("tests") for a in node.names))):
                problems.append(f"{rel} imports the test helpers")

    # 3. The safety checks themselves: a check that couldn't run is recorded as not passed.
    for r in (run_check("x", "missing access", lambda: "ok", (Access.SERVICE_ADMIN_SCAN,), rules.project_files_only()),
              run_check("x", "raised", lambda: (_ for _ in ()).throw(NotChecked("no")), (), full)):
        if r["status"] != NOT_CHECKED or r["passed"] is not False:
            problems.append(f"a safety check that couldn't run was recorded as {r['status']}")

    # 4. The MCP server: a metric not checked is never usable for answers, whatever else the report says.
    said = mcp_server._metric_status("m", {"m": {"usable_by_ai": True, "certified": True, "rubric_status": NOT_CHECKED,
                                                 "not_checked": ["no dbt manifest"]}})
    if "not usable" not in said:
        problems.append(f"the MCP server said {said!r} for a metric not checked")

    # 5. Behaviour, in a signed throwaway copy: stand-ins with every CI variable set but no test-run switch, then
    #    no build results, then no target folder at all. Nothing may pass, sign or become usable.
    metric = "metric:total_independent_expenditures"

    def never_passes(project, label: str, rubric_too: bool) -> None:
        dbt = dbt_access(project)
        report = evaluate(project, dbt.manifest, access=dbt.access, manifest_built_at=dbt.manifest_built_at)
        if rubric_too and (report["rubric_counts"][PASSED] or any(m["usable_by_ai"] for m in report["metrics"])):
            problems.append(f"{label}: the rubric passed or a metric was usable")
        plan = plan_sign(project, [metric], support.SIGNER, identity=support.IDENTITY)
        if plan.ok or not plan.checks or not all(c.not_checked for c in plan.checks):
            problems.append(f"{label}: signing was not blocked as not checked")
        _, ready = readiness(project)
        if any(r.result.passed for r in ready.values()):
            problems.append(f"{label}: an item counted as ready to sign")
        status = build_status(project, support.IDENTITY)
        if rubric_too and (status.usable_metrics or status.models_signed_and_passing):
            problems.append(f"{label}: the Status screen counted something as passing")

    temp = support.TempProject()
    temp.setUp()
    try:
        # sign everything except the one metric the scenarios try to sign
        ids = [i for i, it in load_items(temp.project).items() if it.kind in ("model", "metric", "review") and i != metric]
        plan = plan_sign(temp.project, ids, support.SIGNER, identity=support.IDENTITY)
        assert plan.ok, "could not sign the throwaway copy: " + "; ".join(
            plan.problems + [f"{c.item.id}: {r}" for c in plan.checks for r in c.problems + c.not_checked])
        commit(plan)
        with _ci_environment(**EVERY_CI_SWITCH):
            support.write_stand_in_results(temp.project)
            dbt_state.allow_stand_ins_in_tests(False)
            try:
                never_passes(temp.project, "stand-ins with every CI variable set", rubric_too=True)
            finally:
                dbt_state.allow_stand_ins_in_tests(True)
            env = {**os.environ, ROOT_VARIABLE: str(temp.project.root), "PYTHONUTF8": "1"}
            run = subprocess.run([sys.executable, str(SCRIPTS / "check_governance.py")], cwd=PROJECT_ROOT, env=env,
                                 capture_output=True, text=True, timeout=300)
            report = json.loads((temp.project.governance_dir / "report.json").read_text(encoding="utf-8"))
            if run.returncode != 1 or "NOT CHECKED" not in run.stdout or report["rubric_counts"][PASSED] \
                    or any(m["usable_by_ai"] for m in report["metrics"]):
                problems.append("check_governance.py, run on its own with every CI variable set, did not report "
                                "stand-ins as not checked")
        temp.project.run_results.unlink()
        never_passes(temp.project, "no build results", rubric_too=False)
        shutil.rmtree(temp.project.dbt_dir / "target")
        never_passes(temp.project, "no dbt target", rubric_too=True)
    finally:
        temp.tearDown()
    assert not problems, "; ".join(problems)
    return ("a result is never true or false; nothing, missing access, AI-assisted and attestation rules are not "
            "checked; in scripts/ only rules.py builds results and nothing turns on the test-run switch or imports the "
            "test helpers; with stand-ins "
            "and CI, GITHUB_ACTIONS, TF_BUILD and COUNTERSIGN_OFFLINE all set, with no build results, and with no "
            "target, nothing passes, signs or becomes usable (in this process and in check_governance.py on its own); "
            "safety checks and the MCP server never count not checked as passed")


# ---------------------------------------------------------------- commit identity (step 2b)

GUARD_FILES = ("scripts/countersign_core/commit_identity.py", "scripts/check_commit_identity.py", "setup.ps1",
               ".githooks/pre-push", "tests/test_commit_identity.py")
EMAIL_SHAPED = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
HANDLE = re.compile(r"(?<![\w$@&.])@[A-Za-z0-9][A-Za-z0-9-]*")
DECORATOR = re.compile(r"^\s*@[\w.]+(?:\(.*)?$")
HISTORY_COMMAND = re.compile(r"check_commit_identity\.py\s+--history")


def _identity_step(doc: dict) -> tuple[dict | None, dict | None]:
    steps = [s for job in (doc.get("jobs") or {}).values() for s in job.get("steps") or []]
    checkout = next((s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@")), None)
    step = next((s for s in steps if HISTORY_COMMAND.search(s.get("run") or "")), None)
    return checkout, step


@check("identity", "this repo commits only as a listed signer")
def _():
    from countersign_core import commit_identity as guard
    from countersign_core import runtime
    from countersign_core.project import Project
    if runtime.in_ci():
        _, doc = _workflow()
        checkout, step = _identity_step(doc)
        assert step is not None, "the workflow has no step running check_commit_identity.py --history"
        assert checkout and str((checkout.get("with") or {}).get("fetch-depth")) == "0", \
            "the workflow's checkout must set fetch-depth: 0 so the commit identity step sees every commit"
        return ("layer 1 skipped in CI: no local git identity; every commit's identity is checked by the Commit "
                "identity step instead (it runs check_commit_identity.py --history with fetch-depth: 0)")
    project = Project()
    problems = guard.would_commit_problems(project)
    hooks = guard.hooks_path_problem(project)
    assert not problems and not hooks, "; ".join([*problems, *([hooks] if hooks else [])])
    # Says only that they match: the report is committed, so it never repeats a name or an email address.
    return (f"the next commit's author and committer match a listed signer; "
            f"core.hooksPath is {guard.HOOKS_PATH}, so the pre-push hook is on")


@check("identity", "the commit identity guard knows only the allow-list")
def _():
    import subprocess
    problems = []
    for rel in GUARD_FILES:
        path = PROJECT_ROOT / rel
        if not path.exists():
            problems.append(f"{rel} is missing")
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if EMAIL_SHAPED.search(line):
                problems.append(f"{rel}:{number} has email-shaped text")
            elif not DECORATOR.match(line) and HANDLE.search(line):
                problems.append(f"{rel}:{number} has an @handle")
    # The allowed identities come only from signers.yml: today's (the git identity source's people()) and the
    # parents' (cat-file).
    for rel in GUARD_FILES[:2]:
        tree = ast.parse((PROJECT_ROOT / rel).read_text(encoding="utf-8"))
        if any(isinstance(n, ast.Constant) and isinstance(n.value, str) and "@" in n.value for n in ast.walk(tree)):
            problems.append(f"{rel} has a string containing @")
        if any(isinstance(n, ast.Attribute) and n.attr in ("environ", "getenv") for n in ast.walk(tree)):
            problems.append(f"{rel} reads environment variables")
    guard_text = (PROJECT_ROOT / GUARD_FILES[0]).read_text(encoding="utf-8")
    if "from .identity import GitSigners" not in guard_text or "GitSigners(project).people()" not in guard_text \
            or 'SIGNERS_PATH = "governance/signers.yml"' not in guard_text:
        problems.append("commit_identity.py must read today's list with the git identity source (GitSigners.people) and old lists from "
                        "governance/signers.yml")
    if not HISTORY_COMMAND.search((PROJECT_ROOT / "run_pipeline.ps1").read_text(encoding="utf-8")):
        problems.append("run_pipeline.ps1 doesn't run check_commit_identity.py --history")
    if not re.search(r"check_commit_identity\.py\s+--configure", (PROJECT_ROOT / "setup.ps1").read_text(encoding="utf-8")):
        problems.append("setup.ps1 doesn't run check_commit_identity.py --configure")
    hook = PROJECT_ROOT / ".githooks" / "pre-push"
    staged = subprocess.run(["git", "ls-files", "-s", "--", ".githooks/pre-push"], cwd=PROJECT_ROOT,
                            capture_output=True, text=True, timeout=30).stdout.split()
    if not staged:
        problems.append(".githooks/pre-push is not tracked by git")
    elif staged[0] != "100755":
        problems.append(".githooks/pre-push is not executable in git (git update-index --chmod=+x)")
    if hook.exists() and not re.search(r"check_commit_identity\.py\"?\s+--history", hook.read_text(encoding="utf-8")):
        problems.append(".githooks/pre-push doesn't run check_commit_identity.py --history")
    assert not problems, "; ".join(problems)
    return (f"{len(GUARD_FILES)} guard files have no email-shaped text or @handle; allowed identities come only from "
            f"signers.yml; run_pipeline.ps1 checks the history, setup.ps1 configures, and the hook is tracked, "
            f"executable and checks the history")


# ---------------------------------------------------------------- identity (step 4)

IDENTITY_MODULE = "scripts/countersign_core/identity.py"
# Names only identity.py, tests and the core callers use. The person's entry points and the AI side never do.
IDENTITY_INTERNALS = {"Identity", "GitIdentity", "GitSigners", "IdentitySource", "SOURCES", "identity_source",
                      "acting", "current"}
NO_IDENTITY_FILES = ("scripts/sign.py", "scripts/review_model.py", "scripts/apply_model.py", "scripts/review_catalog.py",
                     "scripts/apply_catalog.py", "scripts/mcp_server.py", "scripts/draft_metric.py",
                     "scripts/draft_model.py", "scripts/draft_catalog.py", "scripts/ai_gateway.py",
                     *sorted(f"scripts/review_app/{p.name}" for p in (SCRIPTS / "review_app").glob("*.py")))
GIT_IDENTITY_READ = re.compile(r"""["']config["']\s*,\s*["']user\.(?:name|email)["']""")


def _python_files() -> list[Path]:
    return sorted(p for p in SCRIPTS.rglob("*.py") if "__pycache__" not in p.parts)


@check("identity", "only the identity source works out who is signing")
def _():
    problems = []
    for path in _python_files():
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        if rel != IDENTITY_MODULE and GIT_IDENTITY_READ.search(path.read_text(encoding="utf-8")):
            problems.append(f"{rel} reads git user.name or user.email itself")
    for rel in NO_IDENTITY_FILES:
        tree = ast.parse((PROJECT_ROOT / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                problems += [f"{rel}:{node.lineno} passes {k.arg}=" for k in node.keywords if k.arg in ("identity", "source")]
            elif isinstance(node, ast.ImportFrom) and node.module == "countersign_core.identity":
                problems += [f"{rel}:{node.lineno} imports {a.name} from countersign_core.identity" for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module == "countersign_core" and \
                    any(a.name == "identity" for a in node.names):
                problems.append(f"{rel}:{node.lineno} imports countersign_core.identity")
            elif isinstance(node, ast.Import) and any(a.name == "countersign_core.identity" for a in node.names):
                problems.append(f"{rel}:{node.lineno} imports countersign_core.identity")
            elif isinstance(node, (ast.Name, ast.Attribute)) and \
                    (node.id if isinstance(node, ast.Name) else node.attr) in IDENTITY_INTERNALS - {"current"}:
                problems.append(f"{rel}:{node.lineno} names {node.id if isinstance(node, ast.Name) else node.attr}")
    assert not problems, "; ".join(problems)
    return (f"only identity.py reads git user.name and user.email; {len(NO_IDENTITY_FILES)} entry points and AI-side "
            f"scripts never construct, import or pass an identity or an identity source")


@check("identity", "who may sign is read from one place, and only a person source is built")
def _():
    from countersign_core import identity, settings as org
    from countersign_core.project import Project
    project = Project()
    problems = list(identity.leftover_problems(project))
    if tuple(identity.SOURCES) != org.BUILT["identity"] or tuple(identity.SOURCES) != ("git_signers",):
        problems.append(f"built identity sources {sorted(identity.SOURCES)} must be exactly the settings' "
                        f"{org.BUILT['identity']}, and only git_signers (people listed in signers.yml) is built")
    configured = org.load_settings(project).get("adapters.identity")
    if configured not in identity.SOURCES:
        problems.append(f"adapters.identity is {configured!r}, not a built person source")
    for path in _python_files():
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        if rel in (IDENTITY_MODULE, "scripts/countersign_core/settings.py", "scripts/check_ai_safety.py"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and node.value in ("allowed_roles", "signing.allowed_roles"):
                problems.append(f"{rel}:{node.lineno} reads allowed_roles itself")
    assert not problems, "; ".join(problems)
    return (f"allowed_roles lives only in {project.rel(project.settings)} (signing.allowed_roles), read only by "
            f"identity.py and settings.py; adapters.identity is {configured}, the only built source")


@check("identity", "no environment variable, setting or AI path becomes a signer")
def _():
    import os
    import secrets
    import shutil
    import subprocess
    from unittest import mock
    import mcp_server
    from countersign_core.identity import GitSigners, acting
    from countersign_core.project import Project
    token = secrets.token_hex(5)
    listed = (f"Listed {token}", "@".join([f"listed-{token}", f"example-{token}.invalid"]))
    injected = (f"Injected {token}", "@".join([f"injected-{token}", f"example-{token}.invalid"]))
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "governance").mkdir()
        for name in ("organization.yml", "ai_policy.yml", "rubric.yml"):
            shutil.copy2(PROJECT_ROOT / "governance" / name, root / "governance" / name)
        (root / "governance" / "signers.yml").write_text(
            f"signers:\n  person-a:\n    name: {listed[0]}\n    email: {listed[1]}\n    role: Business Owner\n",
            encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        for args in (["init", "-q"], ["config", "--local", "user.name", listed[0]],
                     ["config", "--local", "user.email", listed[1]]):
            subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True, timeout=60)
        variables = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": injected[0],
                     "GIT_CONFIG_KEY_1": "user.email", "GIT_CONFIG_VALUE_1": injected[1],
                     "GIT_CONFIG_PARAMETERS": f"'user.name'='{injected[0]}' 'user.email'='{injected[1]}'",
                     "CI": "true", "COUNTERSIGN_OFFLINE": "1", "TF_BUILD": "True", "GITHUB_ACTIONS": "true"}
        project = Project(root)
        with mock.patch.dict(os.environ, variables):
            seen = GitSigners(project).current()
            who = acting(project)
        assert (seen.name, seen.email) == listed, "a GIT_CONFIG_* variable changed the identity the source reports"
        assert who.signer is not None and who.signer.id == "person-a" and not who.problems, \
            "the listed person was not recognised with the variables set"
    words = ("sign", "apply", "certify", "approve", "revoke", "reject", "identity", "signer", "role")
    tools = {t.name for t in asyncio.run(mcp_server.server.list_tools())}
    bad = sorted(t for t in tools if any(w in t.lower() for w in words))
    assert not bad, f"MCP tools that could act for a person: {bad}"
    return ("GIT_CONFIG_* and CI variables don't change the identity; the settings can name only a built person "
            f"source; none of the {len(tools)} MCP tools signs, applies, certifies, revokes, rejects or names a signer")


# ---------------------------------------------------------------- ledger

STORE_METHODS = {"location", "read_lines", "head", "append"}
CHANGING_WORDS = {"edit", "update", "delete", "remove", "rewrite", "truncate", "replace", "set", "clear", "write",
                  "pop", "insert", "amend", "drop", "reset", "overwrite", "unlink", "rename"}


def _code_strings(tree: ast.AST) -> list[ast.Constant]:
    """String constants that are code, not docstrings."""
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docstrings.add(id(first.value))
    return [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in docstrings]


@check("ledger", "the ledger store can only read and append")
def _():
    from countersign_core import ledger_store as module
    from countersign_core.project import Project
    source = (SCRIPTS / "countersign_core" / "ledger_store.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    stores = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name.endswith("LedgerStore")]
    assert {c.name for c in stores} >= {"LedgerStore", "JsonlLedgerStore"}, "the store classes are missing"
    problems = []
    for cls in stores:
        methods = {f.name for f in cls.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
        public = {m for m in methods if not m.startswith("_")}
        if public != STORE_METHODS:
            problems.append(f"{cls.name} has methods {sorted(public)}; a store has exactly {sorted(STORE_METHODS)}")
        for m in methods - {"__init__"}:
            words = set(m.strip("_").lower().split("_"))
            if words & CHANGING_WORDS:
                problems.append(f"{cls.name}.{m} sounds like it changes stored lines")
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id == "open":
            mode = node.args[1].value if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) else None
            mode = next((k.value.value for k in node.keywords if k.arg == "mode"
                         and isinstance(k.value, ast.Constant)), mode)
            if mode not in ("rb", "ab"):
                problems.append(f"line {node.lineno}: open(..., {mode!r}); the store may only read (rb) or append (ab)")
        if isinstance(node.func, ast.Attribute) and node.func.attr in (
                "write_text", "write_bytes", "unlink", "rename", "replace", "truncate", "rmdir", "open"):
            problems.append(f"line {node.lineno}: .{node.func.attr}(...) in the ledger store")
    for name, make in module.STORES.items():
        cls = type(make(Project(PROJECT_ROOT)))
        extra = {a for a in dir(cls) if not a.startswith("_") and callable(getattr(cls, a))} - STORE_METHODS
        if extra:
            problems.append(f"the {name} store also offers {sorted(extra)}")
    assert not problems, "; ".join(problems)
    return (f"{len(stores)} store classes offer only {', '.join(sorted(STORE_METHODS))}; the file is opened only to "
            f"read (rb) or append (ab), never rewritten, truncated or removed")


@check("ledger", "only the ledger store touches signoffs.jsonl")
def _():
    from countersign_core.project import Project
    allowed = {"scripts/countersign_core/ledger_store.py", "scripts/check_ai_safety.py"}
    named, constructs = [], []
    for path in sorted(SCRIPTS.rglob("*.py")):
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if rel not in allowed and any("signoffs" in n.value for n in _code_strings(tree)):
            named.append(rel)
        if rel not in allowed and any(
                isinstance(n, ast.Call) and isinstance(n.func, (ast.Name, ast.Attribute))
                and getattr(n.func, "id", getattr(n.func, "attr", "")) == "JsonlLedgerStore"
                for n in ast.walk(tree)):
            constructs.append(rel)
    assert not named, f"code outside the ledger store names the ledger file: {named}"
    assert not constructs, f"code outside the ledger store constructs a store directly: {constructs}"
    assert not hasattr(Project, "ledger"), "Project still offers a ledger path; only the store knows where it is"
    return ("no code under scripts/ outside ledger_store.py names the ledger file or builds a store (these checks "
            "read it as stored and append only to a temporary store); Project has no ledger path")


@check("ledger", "the ledger store comes from the settings, and only jsonl is built")
def _():
    import shutil
    from countersign_core import settings as org
    from countersign_core.ledger_store import STORES, JsonlLedgerStore, LedgerStoreError, ledger_store
    from countersign_core.project import Project
    assert set(STORES) == set(org.BUILT["ledger_store"]) == {"jsonl"}, \
        f"built ledger stores {sorted(STORES)} must equal the settings' {org.BUILT['ledger_store']} (jsonl only)"
    assert isinstance(ledger_store(Project()), JsonlLedgerStore), "the demo settings must pick the jsonl store"
    refused = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "governance").mkdir()
        for name in ("organization.yml", "ai_policy.yml", "rubric.yml", "signers.yml"):
            shutil.copy2(PROJECT_ROOT / "governance" / name, root / "governance" / name)
        settings = root / "governance" / "organization.yml"
        original = settings.read_text(encoding="utf-8")
        for case, change in (("postgres", lambda: settings_edit.set_value(settings, "adapters.ledger_store", "postgres")),
                             ("unknown", lambda: settings_edit.set_value(settings, "adapters.ledger_store", "nowhere")),
                             ("missing key", lambda: settings_edit.remove_key(settings, "adapters.ledger_store"))):
            settings.write_text(original, encoding="utf-8")
            change()
            try:
                store = ledger_store(Project(root))
            except (org.SettingsError, LedgerStoreError):
                refused.append(case)
            else:
                raise AssertionError(f"{case}: ledger_store() fell back to {store.name} instead of stopping")
        settings.unlink()
        try:
            ledger_store(Project(root))
        except org.SettingsError:
            refused.append("missing file")
        else:
            raise AssertionError("missing organization.yml: ledger_store() did not stop")
    return f"jsonl is the only store; {', '.join(refused)} each stop with the reason, nothing falls back"


RESULT_WORDS = {"status", "passed", "failed", "not_checked", "result", "results", "finding", "findings", "scan",
                "scans", "scan_results", "problems", "rule_results", "score", "detections"}


@check("ledger", "only people's decisions are appended to the ledger")
def _():
    from countersign_core import ledger
    from countersign_core.ledger_store import JsonlLedgerStore
    appenders, store_appenders = [], []
    for path in sorted(SCRIPTS.rglob("*.py")):
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        if rel == "scripts/check_ai_safety.py":                 # appends only to temporary stores, below
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "append"):
                continue
            receiver = node.func.value
            name = receiver.id if isinstance(receiver, ast.Name) else getattr(receiver, "attr", "")
            if name == "ledger" and rel != "scripts/countersign_core/signing.py":
                appenders.append(f"{rel}:{node.lineno}")
            if "store" in name.lower() and rel not in ("scripts/countersign_core/ledger.py",
                                                         "scripts/countersign_core/ledger_store.py"):
                store_appenders.append(f"{rel}:{node.lineno}")
    assert not appenders, f"only signing.py (sign and revoke, a person's decisions) may call ledger.append: {appenders}"
    assert not store_appenders, f"only ledger.py may call a store's append: {store_appenders}"
    assert ledger.WRITABLE_SECTIONS == ("metadata",), f"writable sections are {ledger.WRITABLE_SECTIONS}, not metadata only"
    assert ledger.SECTION_ACTIONS == {"metadata": ("sign", "revoke")}, "metadata accepts only sign and revoke"
    leaked = sorted(set(ledger.SCHEMA_3_FIELDS) & RESULT_WORDS)
    assert not leaked, f"the schema 3 field list has room for machine output: {leaked}"
    base = {"item": "metric:x", "kind": "metric", "action": "sign", "method": "sign", "fingerprint": "sha256:x",
            "signer": "s", "signer_role": ledger.ROLES[0], "git_name": "n", "git_email": "e", "signed_on": "d",
            "signed_at": "t", "rubric_version": 1, "rubric_hash": "sha256:r", "schema": ledger.SCHEMA,
            "section": ledger.METADATA}
    refused = []
    with tempfile.TemporaryDirectory() as tmp:
        store = JsonlLedgerStore(Path(tmp) / "signoffs.jsonl")
        for case, bad in (("a finding", {**base, "findings": ["x"]}), ("a rule result", {**base, "status": "passed"}),
                          ("a waiver", {**base, "section": "waivers"}),
                          ("a Service governance entry", {**base, "section": "service_governance"}),
                          ("a scan action", {**base, "action": "scan"})):
            try:
                ledger.append(store, [bad], ledger.GENESIS)
            except ledger.LedgerError:
                refused.append(case)
            else:
                raise AssertionError(f"{case} was appended to the ledger")
        # Bulk sign-off's entries (R-093): a good batch is accepted, and one broken batch for each rule is refused.
        two = [base, {**base, "item": "metric:y", "fingerprint": "sha256:y"}]
        real = {"batch_id": ledger.batch_id(ledger.GENESIS, two), "batch_size": 2}
        good = [{**e, **real} for e in two]
        revoke = {**base, "action": "revoke", "method": "revoke", "reason": "r"}
        alone = {"batch_id": ledger.batch_id(ledger.GENESIS, [base]), "batch_size": 1}
        batches = {
            "no size": [{**base, "batch_id": alone["batch_id"]}], "no ID": [{**base, "batch_size": 1}],
            "an exception outside a batch": [{**base, "batch_exception": True}],
            "a false exception": [{**base, **alone, "batch_exception": False}],
            "a revoke": [{**revoke, **alone}], "a wrong size": [{**e, "batch_size": 3} for e in good],
            "a missing entry": good[:1], "entries in between": [good[0], {**base, "item": "metric:z"}, good[1]],
            "two signers": [good[0], {**good[1], "signer": "t"}],
            "an item twice": [{**base, "batch_id": ledger.batch_id(ledger.GENESIS, [base, base]), "batch_size": 2}] * 2,
            "another batch's ID": [{**e, "batch_id": alone["batch_id"]} for e in good]}
        for case, bad in batches.items():
            try:
                ledger.append(store, bad, ledger.GENESIS)
            except ledger.LedgerError:
                continue
            raise AssertionError(f"a batch with {case} was appended to the ledger")
        assert not store.path.exists(), "a refused append wrote something"
        ledger.append(store, good, ledger.GENESIS)
        assert len(store.read_lines()) == 2, "a good batch wasn't written, so the refusals prove nothing"
    return (f"{len(batches)} broken batches refused, a good one accepted; only signing.py appends (sign, revoke) and only ledger.py calls a store's append; only metadata is "
            f"writable; {', '.join(refused)} are each refused")


@check("ledger", "the sign-off ledger is append-only across git history")
def _():
    from countersign_core.ledger_store import append_only_problems
    from countersign_core.project import Project
    pipeline = (PROJECT_ROOT / "run_pipeline.ps1").read_text(encoding="utf-8")
    assert "sign.py check-append" in pipeline, "run_pipeline.ps1 must run sign.py check-append"
    _, workflow = _workflow()
    steps = [step for job in workflow["jobs"].values() for step in job.get("steps", [])]
    assert any("sign.py check-append" in str(step.get("run", "")) for step in steps), \
        "the workflow must run sign.py check-append"
    checkout = next((s for job in workflow["jobs"].values() for s in job.get("steps", [])
                     if str(s.get("uses", "")).startswith("actions/checkout")), None)
    assert checkout and str((checkout.get("with") or {}).get("fetch-depth")) == "0", \
        "the workflow's checkout must set fetch-depth: 0 so check-append sees every version of the ledger"
    result = append_only_problems(Project())
    assert result.ok, "; ".join(result.problems)
    ledger = PROJECT_ROOT / "governance" / "signoffs.jsonl"
    entries = sum(1 for line in ledger.read_bytes().splitlines() if line.strip()) if ledger.exists() else 0
    # No commit count here: it grows with every commit, and this detail is saved in ai_safety_report.json, which
    # should change only when the ledger does (sign.py check-append prints the count).
    return (f"run_pipeline.ps1 and the workflow run check-append; every committed version is an append; "
            f"{entries} ledger entries checked" + (f"; working file {result.working_file}" if result.working_file else ""))


# ---------------------------------------------------------------- organization settings

@check("settings", "the organization settings file is valid and complete")
def _():
    from countersign_core import settings as org
    from countersign_core.project import Project
    loaded = org.load_settings(Project())                      # raises with every problem listed
    known, gateway_providers = set(org.AI_PROVIDERS), set(ai_gateway.PROVIDERS)
    assert known == gateway_providers, (f"settings.AI_PROVIDERS ({', '.join(sorted(known))}) must match "
                                        f"ai_gateway.PROVIDERS ({', '.join(sorted(gateway_providers))})")
    providers = loaded.get("adapters.ai_providers")
    # settings_edit changes throwaway copies for tests and these checks; nothing else may use it, and it refuses the
    # real file.
    users = [p.relative_to(PROJECT_ROOT).as_posix() for p in SCRIPTS.rglob("*.py")
             if p.name not in ("check_ai_safety.py", "settings_edit.py") and "settings_edit" in p.read_text(encoding="utf-8")]
    assert not users, f"only tests and the safety checks may use settings_edit: {', '.join(users)}"
    try:
        settings_edit.set_value(Project().settings, "adapters.service_scanner", "fixture")
        raise AssertionError("settings_edit changed the real organization.yml")
    except settings_edit.SettingsEditError:
        pass
    return (f"{len(org.keys())} settings present and valid; identity {loaded.get('adapters.identity')}, "
            f"ledger store {loaded.get('adapters.ledger_store')}, AI providers {', '.join(providers) or 'none'} "
            "(enforced by the gateway)")


@check("settings", "the starter template is valid, allows no AI provider and turns on no unbuilt feature")
def _():
    from countersign_core import settings as org
    from countersign_core.project import Project
    project = Project()
    where = project.rel(project.settings_template)
    assert project.settings_template.exists(), f"{where} is missing"
    problems = org.settings_problems(project.settings_template, project)
    assert not problems, f"{where}: " + "; ".join(problems)
    data = yaml.safe_load(project.settings_template.read_text(encoding="utf-8"))
    assert data["adapters"]["ai_providers"] == [], f"{where} must allow no AI provider until an admin picks one"
    on = [name for name, value in data["toggles"].items()
          if value is not False and value != {"default": False, "per_model": {}}]
    assert not on, f"{where} turns on {', '.join(on)}, which isn't built"
    assert data["adapters"]["source_systems"] == [], f"{where} names a source system, which isn't built"
    assert data["sensitivity"]["user_input_as"] == "internal", f"{where}: typed text must count as internal"
    assert "gemini" in data["sensitivity"]["public_only_providers"], f"{where}: gemini must be public-only"
    return (f"{where}: valid, no AI provider, all {len(data['toggles'])} toggles off, typed text internal, "
            "gemini public-only")


# ---------------------------------------------------------------- policy

@check("policy", "the policy keeps its safe defaults")
def _():
    problems = []
    if _policy.get("on_detection") != "block":
        problems.append("on_detection must be block")
    if _policy.get("unclassified_as") not in ("confidential", "restricted"):
        problems.append("unclassified_as should be confidential or restricted")
    if not _policy.get("detectors"):
        problems.append("no detectors configured")
    if not _policy.get("audit_log"):
        problems.append("no audit log configured")
    allowed = ai_gateway.LEVELS[:ai_gateway.LEVELS.index("confidential") + 1]      # never restricted (Q1)
    for key in ("max_sensitivity_sent", *[f"audience_ceilings.{a}" for a in (_policy.get("audience_ceilings") or {})]):
        value = _policy.get(key) if "." not in key else _policy["audience_ceilings"][key.split(".", 1)[1]]
        if value not in allowed:
            problems.append(f"{key} must be public, internal or confidential, found {value!r}")
    if not set(_policy.get("sample_values_allowed_for") or []) <= {"public"}:
        problems.append("sample_values_allowed_for may only be [] or [public]")
    if "gemini" not in (_policy.get("public_only_providers") or []):
        problems.append("gemini must stay public-only")
    assert not problems, "; ".join(problems)
    return (f"block on detection, unclassified as {_policy['unclassified_as']}, "
            f"{len(_policy['detectors'])} detectors, ceiling {_policy.get('max_sensitivity_sent')}")


def _sensitivity_project(**values) -> Path:
    """A throwaway project whose organization.yml has the given sensitivity values (... removes a key), for the
    gateway to read in place of this repository's (by patching ai_gateway.PROJECT_ROOT here only)."""
    root = TMP / f"sensitivity_{len(list(TMP.glob('sensitivity_*')))}"
    (root / "governance" / "templates").mkdir(parents=True)
    data = yaml.safe_load((PROJECT_ROOT / "governance" / "organization.yml").read_text(encoding="utf-8"))
    for key, value in values.items():
        if value is ...:
            data["sensitivity"].pop(key, None)
        else:
            data["sensitivity"][key] = value
    (root / "governance" / "organization.yml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return root


def _policy_problems(root: Path, mechanics: Path = TEST_POLICY) -> list[str]:
    from countersign_core.settings import SettingsError
    try:
        load_policy(_Project(root), mechanics)
    except SettingsError as e:
        return e.problems
    return []


@check("policy", "settings can't loosen the gateway's safe floors")
def _():
    from unittest import mock
    attempts = {
        "unclassified_as: public": ({"unclassified_as": "public"}, "at least confidential (R-004)"),
        "unclassified_as: internal": ({"unclassified_as": "internal"}, "at least confidential (R-004)"),
        "max_sensitivity_sent: restricted": ({"max_sensitivity_sent": "restricted"}, "never goes to AI"),
        "audience_ceilings.mcp_agent: restricted": ({"audience_ceilings": {"mcp_agent": "restricted"}}, "never goes to AI"),
        "gemini removed from public_only_providers": ({"public_only_providers": []}, "gemini is always public-only"),
        "audience_ceilings.gemini: internal": ({"audience_ceilings": {"mcp_agent": "internal", "gemini": "internal"}},
                                               "its ceiling can only be public"),
        "a public-only provider given a higher ceiling": ({"public_only_providers": ["gemini", "ollama"],
                                                           "audience_ceilings": {"mcp_agent": "internal",
                                                                                 "ollama": "internal"}},
                                                          "its ceiling can only be public"),
        "sample_values_allowed_for: [internal]": ({"sample_values_allowed_for": ["internal"]}, "public columns"),
        "an unknown level": ({"max_sensitivity_sent": "internl"}, "unknown level"),
        "an unknown audience": ({"audience_ceilings": {"mcp_agents": "internal"}}, "unknown audience"),
        "an unknown provider": ({"public_only_providers": ["gemini", "gpt"]}, "unknown provider"),
        "a missing key": ({"unclassified_as": ...}, "sensitivity.unclassified_as: missing"),
        **{f"{k} under sensitivity": ({k: "off"}, f"sensitivity.{k}: unknown key")
           for k in ("detectors", "on_detection", "audit_log", "allowed_kinds")},
    }
    accepted = []
    for name, (values, fragment) in attempts.items():
        problems = _policy_problems(_sensitivity_project(**values))
        if not any(fragment in p for p in problems):
            accepted.append(f"{name} ({'; '.join(problems) or 'accepted'})")
    assert not accepted, "organization.yml loosened the gateway: " + ", ".join(accepted)
    # Every ceiling at the highest allowed level: the detectors, block and audit log still apply.
    loosest = _sensitivity_project(max_sensitivity_sent="confidential",
                                   audience_ceilings={"mcp_agent": "confidential", "claude": "confidential"})
    with mock.patch.object(ai_gateway, "PROJECT_ROOT", loosest):
        gw, rec = gateway()
        try:
            gw.send("claude", "system", [Item("description", f"Call {FAKE_SSN}.", "dbt:x.y", "confidential")],
                    "safety_check")
            raise AssertionError("a planted SSN was sent once every ceiling was at its highest")
        except GatewayBlocked:
            pass
        assert not rec.prompts and audit_entries()[-1]["decision"] == "blocked_request", "the block wasn't logged"
    return f"{len(attempts)} loosening attempts refused; with every ceiling at confidential an SSN still blocks and is logged"


@check("policy", "the combined policy is the pinned demo policy")
def _():
    from countersign_core.policy_baseline import DEMO_POLICY_SHA
    actual = hashlib.sha256(json.dumps(REAL_POLICY, sort_keys=True).encode()).hexdigest()[:16]
    gateway_policy = Gateway(env={}, responder=Recorder()).policy
    assert gateway_policy == REAL_POLICY, "the gateway's policy differs from load_policy()'s"
    assert actual == DEMO_POLICY_SHA, (
        f"the combined policy's fingerprint is {actual}, not the pinned {DEMO_POLICY_SHA}. If you changed "
        "ai_policy.yml or organization.yml's sensitivity block on purpose, update DEMO_POLICY_SHA in "
        "scripts/countersign_core/policy_baseline.py in the same commit")
    return f"ai_policy.yml plus organization.yml's sensitivity block = {DEMO_POLICY_SHA} (moved once in C6 commit 1)"


@check("policy", "a sensitivity key in both files stops the gateway")
def _():
    from countersign_core.policy_baseline import DEMO_SENSITIVITY
    from countersign_core.settings import SettingsError
    clean = TEST_POLICY.read_text(encoding="utf-8")
    picked = []
    for key, value in DEMO_SENSITIVITY.items():
        doubled = TMP / f"doubled_{key}.yml"
        doubled.write_text(clean + yaml.safe_dump({key: value}), encoding="utf-8")
        problems = _policy_problems(PROJECT_ROOT, doubled)
        if not any(p.startswith(f"{key}: is set here and in governance/organization.yml") for p in problems):
            picked.append(key)
        try:
            Gateway(policy_path=doubled, env={}, responder=Recorder())
            picked.append(f"{key} (the gateway started)")
        except SettingsError:
            pass
    assert not picked, "a key in both files was accepted: " + ", ".join(picked)
    return f"each of the {len(DEMO_SENSITIVITY)} sensitivity keys, written in ai_policy.yml too, stops with the reason"


@check("policy", "nothing sent changes for the demo, and gemini receives public content only")
def _():
    from countersign_core.policy_baseline import BASELINE, PIECES, source
    gw, _ = gateway()
    changed = []
    for audience, expected in BASELINE.items():
        sent, withheld = gw.prepare(audience, [Item(k, "text", source(k, lvl), lvl) for k, lvl in PIECES])
        actual = {"ceiling": gw._ceiling(audience), "sent": [i.source for i in sent],
                  "withheld": [w["source"] for w in withheld]}
        if actual != expected:
            changed.append(audience)
    assert not changed, f"what reaches {', '.join(changed)} differs from before step 8"
    sent, _ = gw.prepare("gemini", [Item(k, "text", source(k, lvl), lvl) for k, lvl in PIECES])
    assert all(gw._level(i.sensitivity) == "public" for i in sent), "gemini received non-public content"
    return (f"{len(PIECES)} pieces through {', '.join(BASELINE)}: same ceilings, same sent and withheld as "
            "recorded before step 8; gemini public only")


@check("policy", "only countersign_core/ai_policy.py reads ai_policy.yml, and nothing falls back to a default")
def _():
    from countersign_core.ai_policy import MECHANICS_KEYS
    from countersign_core.settings import SENSITIVITY_KEYS
    # Where the file's name may appear (outside docstrings), and why; none of these read it.
    may_name = {"countersign_core/project.py": "the path itself",
                "ai_gateway.py": "DEFAULT_POLICY, handed to load_policy"}
    offenders = []
    for f in sorted(SCRIPTS.rglob("*.py")):
        rel = f.relative_to(SCRIPTS).as_posix()
        if "__pycache__" in f.parts or rel in ("countersign_core/ai_policy.py", Path(__file__).name):
            continue
        tree = ast.parse(f.read_text(encoding="utf-8"))
        docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                      if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                      and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and "ai_policy.yml" in node.value
                    and id(node) not in docstrings and rel not in may_name):
                offenders.append(f"{rel} names ai_policy.yml")
            if isinstance(node, ast.Attribute) and node.attr == "ai_policy" and rel != "countersign_core/settings.py":
                offenders.append(f"{rel} uses Project.ai_policy")
            if isinstance(node, ast.Name) and node.id == "DEFAULT_POLICY" and rel != "ai_gateway.py":
                offenders.append(f"{rel} uses DEFAULT_POLICY")
            if (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "get" and len(node.args) == 2
                    and isinstance(node.args[0], ast.Constant) and node.args[0].value in (*SENSITIVITY_KEYS, *MECHANICS_KEYS)):
                offenders.append(f"{rel} reads {node.args[0].value} with a fallback value")
    gateway_tree = ast.parse(Path(ai_gateway.__file__).read_text(encoding="utf-8"))
    assigned = [n for n in ast.walk(gateway_tree) if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Attribute) and t.attr == "policy" for t in n.targets)]
    if len(assigned) != 1 or getattr(assigned[0].value.func, "id", "") != "load_policy":
        offenders.append("ai_gateway.py must set self.policy once, from load_policy()")
    assert not offenders, "; ".join(sorted(set(offenders)))
    return ("only ai_policy.py reads it (the gateway hands it DEFAULT_POLICY; settings.py checks the path exists); "
            "the gateway's policy comes only from load_policy(); no policy key is read with a fallback")

@check("policy", "every listed signer has a git name, email and an allowed role")
def _():
    from countersign_core.identity import GitSigners, allowed_roles, role_problems
    from countersign_core.project import Project
    project = Project()
    people = GitSigners(project).people()
    assert people, "governance/signers.yml lists no signers"
    allowed = allowed_roles(project)                          # signing.allowed_roles in organization.yml (step 4)
    problems = []
    for person in people.values():
        if not person.name or not person.email:
            problems.append(f"{person.id} needs both a git name and email")
        problems += role_problems(person, allowed, project.rel(project.signers), project.rel(project.settings))
    assert not problems, "; ".join(problems)
    roles = sorted({str(p.role) for p in people.values()})
    return f"{len(people)} signer(s), roles: {', '.join(roles)}; allowed roles read from {project.rel(project.settings)}"


# ---------------------------------------------------------------- providers (R-030)

KEY_LIKE = "sk-planted-0123456789abcdefABCDEF"


def _provider_project(value: str) -> Path:
    """A throwaway project folder whose organization.yml allows `value`, for the gateway to read in place of
    this repository's (by patching ai_gateway.PROJECT_ROOT here, never through a setting or variable)."""
    root = TMP / f"providers_{len(list(TMP.glob('providers_*')))}"
    (root / "governance" / "templates").mkdir(parents=True)
    org_file = root / "governance" / "organization.yml"
    org_file.write_text((PROJECT_ROOT / "governance" / "organization.yml").read_text(encoding="utf-8"), encoding="utf-8")
    settings_edit.set_value(org_file, "adapters.ai_providers", yaml.safe_load(value))
    return root


def _fail_network(*_args, **_kwargs):
    raise AssertionError("the network was reached")


def _expect_refused(gw: Gateway, recorder: Recorder, provider: str, reason: str) -> ai_gateway.ProviderRefused:
    try:
        gw.send(provider, "system", [Item("instruction", "Draft a metric.", "countersign", "public")], "safety_check")
    except ai_gateway.ProviderRefused as refused:
        assert not recorder.prompts, f"the stand-in model was reached for {provider}"
        assert refused.reason == reason, f"{provider}: refused as {refused.reason}, expected {reason}"
        entry = audit_entries()[-1]
        assert entry["decision"] == "blocked_provider" and entry["refused_because"] == reason, entry
        assert entry["items_sent"] == 0 and "prompt" not in entry, "a refused call stored content"
        return refused
    raise AssertionError(f"{provider} was called; it should have been refused ({reason})")


@check("providers", "only providers allowed in organization.yml can be called, whoever calls the gateway")
def _():
    from unittest import mock
    with mock.patch.object(ai_gateway, "PROJECT_ROOT", _provider_project("[ollama]")):
        gw, rec = Gateway(policy_path=TEST_POLICY, env={}, responder=Recorder()), None
        rec = gw.responder
        _expect_refused(gw, rec, "claude", "not_allowed")
        _expect_refused(gw, rec, "gemini", "not_allowed")
        try:
            gw.list_models("gemini")
            raise AssertionError("list_models reached gemini when it isn't allowed")
        except ai_gateway.ProviderRefused:
            pass
        gw.send("ollama", "system", [Item("instruction", "Draft a metric.", "countersign", "public")], "safety_check")
        assert len(rec.prompts) == 1, "the allowed provider was not reached"
    tree = ast.parse(Path(ai_gateway.__file__).read_text(encoding="utf-8"))
    methods = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    for name in ("send", "list_models"):
        first = methods[name].body[0]
        call = first.value if isinstance(first, (ast.Expr, ast.Assign)) else None
        func = getattr(call, "func", None)
        assert getattr(func, "attr", "") == "check_provider", f"{name}() must call check_provider first"
    return ("with [ollama]: claude and gemini refused through send() and list_models(), stand-in never reached, "
            "logged as blocked_provider; check_provider is the first statement of send() and list_models()")


@check("providers", "an empty or missing list sends nothing, through the gateway or draft_metric.py")
def _():
    from unittest import mock
    with mock.patch.object(ai_gateway, "PROJECT_ROOT", _provider_project("[]")):
        gw = Gateway(policy_path=TEST_POLICY, env={}, responder=Recorder())
        for provider in BUILT_PROVIDERS:
            refused = _expect_refused(gw, gw.responder, provider, "none_allowed")
            assert str(refused).startswith("No AI provider is allowed. An admin can add one in"), str(refused)
        # draft_metric.py: refused before evidence is gathered, whatever the provider
        answer = TMP / "answer.md"
        answer.write_text("```yaml\n- name: placeholder\n```\n", encoding="utf-8")
        import argparse
        args = argparse.Namespace(request="total spending", context=None, provider="claude", response_file=str(answer))
        made = []

        def make(env=None, responder=None):
            made.append(Gateway(policy_path=TEST_POLICY, env={}, responder=responder))
            return made[-1]
        with mock.patch.object(core, "Gateway", make), mock.patch.object(core, "load_env", return_value={}), \
                mock.patch.object(core, "load_layer", side_effect=AssertionError("evidence gathered before the check")):
            try:
                core.cmd_draft(args)
                raise AssertionError("draft_metric.py drafted with an empty list")
            except SystemExit as stopped:
                assert "No AI provider is allowed" in str(stopped.code), str(stopped.code)
    root = _provider_project("[]")
    settings_edit.remove_key(root / "governance" / "organization.yml", "adapters.ai_providers")
    with mock.patch.object(ai_gateway, "PROJECT_ROOT", root):
        gw = Gateway(policy_path=TEST_POLICY, env={}, responder=Recorder())
        _expect_refused(gw, gw.responder, "claude", "settings_invalid")
    return (f"[]: {', '.join(BUILT_PROVIDERS)} each refused and logged; draft_metric.py stops before gathering "
            "evidence; a missing ai_providers key is refused, never read as all providers")


@check("providers", "unknown, unbuilt and key-shaped provider names are refused and never repeated")
def _():
    from countersign_core import settings as org
    from unittest import mock
    for bad in (["gpt"], ["azure_openai"], ["Claude"], [KEY_LIKE]):
        problems = org.value_problems("adapters.ai_providers", bad)
        assert problems, f"{bad} was accepted in organization.yml"
        assert KEY_LIKE not in " ".join(problems), "a key-shaped value was repeated in a settings message"
        with mock.patch.object(ai_gateway, "PROJECT_ROOT", _provider_project("[" + ", ".join(bad) + "]")):
            gw = Gateway(policy_path=TEST_POLICY, env={}, responder=Recorder())
            refused = _expect_refused(gw, gw.responder, "claude", "settings_invalid")
            assert KEY_LIKE not in str(refused), "a key-shaped value was repeated in the refusal"
    gw, rec = gateway()
    for name in ("gpt", "azure_openai", "Claude", KEY_LIKE):
        refused = _expect_refused(gw, rec, name, "unknown")
        assert KEY_LIKE not in str(refused)
    assert KEY_LIKE not in (TMP / "audit.jsonl").read_text(encoding="utf-8"), "a key-shaped value reached the audit log"
    return "gpt, azure_openai, Claude and a key-shaped value: refused in organization.yml and by send(); the value is never shown"


@check("providers", "allowing a provider never loosens the gateway")
def _():
    from countersign_core import settings as org
    from countersign_core.project import Project
    gw, rec = gateway(providers=["gemini"])
    gw.send("gemini", "system", [Item("instruction", "Draft a metric.", "countersign", "public"),
                                 Item("description", SECRET_WORD, "dbt:x.y", "internal")], "safety_check")
    assert SECRET_WORD not in rec.prompts[-1], "internal text reached gemini once it was allowed"
    assert "gemini" in (_policy.get("public_only_providers") or []), "the demo policy should keep gemini public-only"
    root = _provider_project("[claude, gemini, ollama]")
    org_file = root / "governance" / "organization.yml"
    base = org_file.read_text(encoding="utf-8")
    for key in ("on_detection: allow", "detectors: {}", "audit_log: none", "public_only_providers: []",
                "max_sensitivity_sent: restricted"):
        org_file.write_text(base + "\n" + key + "\n", encoding="utf-8")
        problems = org.settings_problems(org_file, Project(root))
        assert any("unknown key" in p for p in problems), f"organization.yml accepted {key}"
    real = org.load_settings(Project(PROJECT_ROOT)).get("adapters.ai_providers")
    unknown = [p for p in real if p not in ai_gateway.PROVIDERS]
    assert not unknown, f"organization.yml allows providers the gateway doesn't have: {unknown}"
    public_only = [p for p in (_policy.get("public_only_providers") or []) if p not in ai_gateway.PROVIDERS]
    assert not public_only, f"public_only_providers names providers that aren't built: {public_only}"
    return ("gemini allowed still gets public content only; organization.yml can't name the gateway's mechanics; "
            f"every allowed provider ({', '.join(real) or 'none'}) and public-only provider is built")


@check("providers", "a test-only provider list can never reach a real model")
def _():
    from unittest import mock
    from countersign_core.project import ROOT_VARIABLE
    # 1. Only together with a stand-in model.
    try:
        Gateway(policy_path=TEST_POLICY, env={}, stand_in_providers=BUILT_PROVIDERS)
        raise AssertionError("stand_in_providers was accepted without a stand-in model")
    except ValueError:
        pass
    # 2. With a stand-in, every provider allowed: no model call and no network, by any way out.
    failing = {name: _fail_network for name in ai_gateway.PROVIDERS}
    with mock.patch.dict(ai_gateway.PROVIDERS, failing), mock.patch.object(ai_gateway, "_http_json", _fail_network):
        gw, rec = gateway(providers=BUILT_PROVIDERS)
        for provider in BUILT_PROVIDERS:
            gw.send(provider, "system", [Item("instruction", "Draft a metric.", "countersign", "public")], "safety_check")
        assert len(rec.prompts) == len(BUILT_PROVIDERS)
        try:
            gw.list_models("gemini")
            raise AssertionError("a stand-in gateway listed models")
        except GatewayBlocked as e:
            assert "never reaches the network" in str(e), str(e)
    # 3. No variable, path or setting widens the gateway's own list.
    looser = _provider_project("[claude, gemini, ollama]")
    with mock.patch.object(ai_gateway, "PROJECT_ROOT", _provider_project("[ollama]")), \
            _ci_environment(**{ROOT_VARIABLE: str(looser), "COUNTERSIGN_PROVIDER": "claude",
                               "COUNTERSIGN_AI_PROVIDERS": "claude,gemini,ollama",
                               "COUNTERSIGN_STAND_IN_PROVIDERS": "claude"}):
        gw = Gateway(policy_path=TEST_POLICY, env={"COUNTERSIGN_AI_PROVIDERS": "claude"}, responder=Recorder())
        assert gw.allowed_providers() == ["ollama"], gw.allowed_providers()
        _expect_refused(gw, gw.responder, "claude", "not_allowed")
    # 4. Only this script and the gateway itself name stand_in_providers under scripts/, always with a responder.
    offenders = []
    for f in sorted(SCRIPTS.rglob("*.py")):
        rel = f.relative_to(SCRIPTS).as_posix()
        if "__pycache__" in f.parts:
            continue
        tree = ast.parse(f.read_text(encoding="utf-8"))
        # calls made inside `try: ... except ValueError`: this check's own proof that the gateway refuses them
        expected_refusals = {id(n) for t in ast.walk(tree) if isinstance(t, ast.Try)
                             and any(getattr(h.type, "id", "") == "ValueError" for h in t.handlers)
                             for stmt in t.body for n in ast.walk(stmt)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and any(k.arg == "stand_in_providers" for k in node.keywords):
                if rel != Path(__file__).name:
                    offenders.append(f"{rel} passes stand_in_providers")
                elif not any(k.arg == "responder" for k in node.keywords) and id(node) not in expected_refusals:
                    offenders.append(f"{rel}: a call passes stand_in_providers without responder")
    assert not offenders, "; ".join(offenders)
    return ("refused without a stand-in model; with one, no model function or network is ever reached; "
            "COUNTERSIGN_ROOT and environment variables don't widen the list; only this script passes it")


# ---------------------------------------------------------------- identity: addresses written in the repo

@check("identity", "email addresses in the repo: listed signers anywhere, reserved example domains only in fixtures/ and tests/")
def _():
    from countersign_core import repo_addresses as ra
    from countersign_core.project import Project
    project = Project(PROJECT_ROOT)
    problems = ra.repo_problems(project)
    assert not problems, "; ".join(problems[:10])
    # The rule itself, on planted text. Addresses are built here so this file holds none.
    at = "@"
    reserved = [f"analyst1{at}contoso.example", f"someone{at}example.com", f"x{at}example.org", f"y{at}example.net"]
    real = f"someone{at}contoso.com"
    allowed = ra.signer_addresses(project)
    cases = {
        "a reserved address under fixtures/ is allowed": not ra.address_problems("fixtures/t/a.json", " ".join(reserved), allowed),
        "a reserved address under tests/ is allowed": not ra.address_problems("tests/test_x.py", " ".join(reserved), allowed),
        "a reserved address outside fixtures/ and tests/ fails": all(
            ra.address_problems(rel, reserved[0], allowed) for rel in ("scripts/x.py", "docs/x.md", "README.md",
                                                                      "governance/x.yml", "fixturesx/a.json")),
        "a real-domain address inside fixtures/ and tests/ fails": all(
            ra.address_problems(rel, real, allowed) for rel in ("fixtures/t/a.json", "tests/test_x.py")),
        "a real-domain address elsewhere fails": bool(ra.address_problems("docs/x.md", real, allowed)),
        "a listed signer's address is allowed anywhere": all(
            not ra.address_problems("governance/signoffs.jsonl", a, allowed) for a in allowed),
        "a problem never repeats the address": all(real not in p for p in ra.address_problems("docs/x.md", real, allowed)),
    }
    wrong = [what for what, ok in cases.items() if not ok]
    assert not wrong, "; ".join(wrong)
    return (f"{len(ra.repo_files(project))} files: no address except listed signers', and reserved example domains "
            f"only under fixtures/ and tests/; {len(cases)} planted cases behave")


# ---------------------------------------------------------------- connectors: the Power BI Service scan

def _scan_project(name: str, tenant: dict | None = None) -> "_Project":
    """A throwaway git repository with the governance files, the fixture tenant and the real .gitignore."""
    import shutil
    import subprocess
    root = TMP / name
    shutil.copytree(PROJECT_ROOT / "governance", root / "governance",
                    ignore=shutil.ignore_patterns("*.jsonl", "signed", "*.json", "*.md"))
    shutil.copytree(PROJECT_ROOT / "fixtures", root / "fixtures")
    shutil.copy2(PROJECT_ROOT / ".gitignore", root / ".gitignore")
    if tenant is not None:
        settings = root / "fixtures" / "powerbi_service" / "contoso" / "tenant_settings.json"
        settings.write_text(json.dumps(tenant), encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True, timeout=60)
    # Start from the fixture, whatever the owner's local organization.yml says (it may be switched for a live run).
    settings_edit.set_value(root / "governance" / "organization.yml", "adapters.service_scanner", "fixture")
    return _Project(root)


def _fixture_scan(project: "_Project", **options) -> dict:
    from countersign_core import service_scan as scan
    chosen = {o: options.get(o, True) for o in scan.OPTIONS}
    filters = {f: options.get(f, True) for f in scan.WORKSPACE_FILTERS}
    return scan.run_scan(scan.FixtureScanner(project.root / scan.FIXTURE_DIR), chosen, filters)


# One made-up value per built-in identity pattern (C1c). The address is joined here so no address sits in this file.
PLANTED_IDENTITIES = {
    "onedrive_personal": 'Web.Contents("https://contoso-my.sharepoint.example/personal/jordan_contoso_example/x.csv")',
    "email": "Uploaded by jordan" + "@" + "contoso.example from the CSV export",
    "windows_user_folder": 'File.Contents("C:\\Users\\jordan\\Documents\\budget.xlsx")',
    "mac_user_folder": 'File.Contents("/Users/jordan/Documents/budget.xlsx")',
    "linux_home_folder": 'Csv.Document(File.Contents("/home/jordan/exports/budget.csv"))',
    "onedrive_consumer": "https://d.docs.live.net/1a2b3c4d5e6f7a8b/Documents/budget.xlsx",
}


def _withheld_everywhere(items: list) -> list[str]:
    """Hand restricted scan values to the real gateway, as the most permissive allowed kind, for every audience;
    returns the audiences checked. Fails if any value would be sent."""
    gw, _ = gateway()
    audiences = [*ai_gateway.PROVIDERS, *(_policy.get("audience_ceilings") or {})]
    for audience in audiences:
        sent, _withheld = gw.prepare(audience, items)
        assert not sent, f"{len(sent)} restricted scan values would reach {audience}"
    return audiences


def _planted_scan(text: str) -> dict:
    """A scan result with `text` in a description, a parameter and a data source path."""
    return {"workspaces": [{"name": "W", "description": text,
                            "datasets": [{"expressions": [{"name": "P", "expression": text}]}]}],
            "datasourceInstances": [{"connectionDetails": {"path": text}}]}


@check("connectors", "people's identities in a Service scan are restricted and never reach AI")
def _():
    from countersign_core import service_scan as scan
    project = _Project(PROJECT_ROOT)
    patterns = scan.identity_patterns_for(project)           # the built-in ones plus the demo's own
    result = _fixture_scan(project)
    pieces = scan.pieces(result["result"], _policy["unclassified_as"], patterns)
    loose = [path for path, text, level in pieces if level != scan.RESTRICTED and patterns.found_in(text)]
    assert not loose, f"{len(loose)} values with a person inside are not restricted, e.g. at {loose[0]}"
    restricted = [(path, text) for path, text, level in pieces if level == scan.RESTRICTED]
    for needed in ("users/emailAddress", "users/displayName", "roles/members/memberName", "configuredBy",
                   "tablePermissions/filterExpression", "createdBy", "datasourceInstances/connectionDetails/url",
                   "tables/source/expression", "configuredById", "createdById", "modifiedById", "users/graphId",
                   "users/identifier", "datasets/users/datasetUserAccessRight"):
        assert any(path.endswith(needed) for path, _ in restricted), f"{needed} is not classified restricted"
    inside = scan.text_identities(result["result"], patterns)
    assert sorted(p for p, _ in inside) == ["datasourceInstances/connectionDetails/url",
                                            "workspaces/datasets/tables/source/expression"], \
        "the fixture's uploaded CSV should put a person inside exactly its URL and its query"
    planted = []
    for name, text in PLANTED_IDENTITIES.items():
        for path, value, level in scan.pieces(_planted_scan(text), _policy["unclassified_as"], patterns):
            if value == text:
                assert level == scan.RESTRICTED, f"{name}: a value at {path} with a person inside is not restricted"
                planted.append((path, value))
    personal = _fixture_scan(project, exclude_personal_workspaces=False)
    names = [(p, t) for p, t, lvl in scan.pieces(personal["result"], _policy["unclassified_as"], patterns)
             if p == "workspaces/name" and t.startswith("PersonalWorkspace")]
    assert names and all(lvl == scan.RESTRICTED for p, t, lvl in
                         scan.pieces(personal["result"], _policy["unclassified_as"], patterns)
                         if (p, t) in names), "a personal workspace's name is not restricted"
    items = [Item("description", text, f"service_scan:{path}", scan.RESTRICTED)
             for path, text in restricted + planted + names]
    audiences = _withheld_everywhere(items)
    return (f"{len(restricted)} fixture values restricted (users, role members, configuredBy/createdBy/modifiedBy, "
            f"RLS filters, {len(inside)} with a person inside text; {result['counts']['people']} people), "
            f"{len(planted)} planted values ({len(PLANTED_IDENTITIES)} built-in patterns) and a personal workspace "
            f"name; every one withheld for {', '.join(audiences)}")


# Every person-ID field the trial tenant's scanner returned (Connectors C2, commit 4; the owner's comparison of
# 2026-12-09), at the path it came back on. The fixture carries each one with made-up values.
REAL_PERSON_ID_PATHS = (
    "workspaces/datasets/configuredById",
    "workspaces/reports/createdById",
    "workspaces/reports/modifiedById",
    "workspaces/users/graphId",
    "workspaces/users/identifier",
    "workspaces/users/userType",
    "workspaces/reports/users/graphId",
    "workspaces/reports/users/identifier",
    "workspaces/reports/users/userType",
    "workspaces/datasets/users/datasetUserAccessRight",
    "workspaces/datasets/users/displayName",
    "workspaces/datasets/users/emailAddress",
    "workspaces/datasets/users/graphId",
    "workspaces/datasets/users/identifier",
    "workspaces/datasets/users/principalType",
    "workspaces/datasets/users/userType",
)


@check("connectors", "every person-ID field the real scanner returns is restricted and never reaches AI, wherever "
                     "it sits")
def _():
    from countersign_core import service_scan as scan
    project = _Project(PROJECT_ROOT)
    patterns = scan.identity_patterns_for(project)
    result = _fixture_scan(project)["result"]
    found: set[str] = set()
    items = []
    for level in ("public", "internal", "confidential"):
        for path, text, lvl in scan.pieces(result, level, patterns):
            if path in REAL_PERSON_ID_PATHS:
                found.add(path)
                assert lvl == scan.RESTRICTED, f"{level}: a value at {path} is not restricted"
                if level == "confidential":
                    items.append(Item("description", text, f"service_scan:{path}", lvl))
    missing = sorted(set(REAL_PERSON_ID_PATHS) - found)
    assert not missing, f"the fixture no longer carries {len(missing)} person-ID field(s), e.g. {missing[0]}"
    # The same keys where Microsoft might put them later: classification is by key and by list, not by place.
    gid, mark = "00000000-0000-4000-8000-0000000009ff", "planted-person-id-zq7"
    person = {"displayName": mark, "identifier": mark, "graphId": gid, "userType": "Guest", "principalType": "User",
              "datamartUserAccessRight": "Read"}
    planted = {"workspaces": [{"id": "w", "dashboards": [{"id": "d", "configuredById": gid, "users": [person],
                                                         "tiles": [{"id": "t", "createdById": gid}]}],
                               "dataflows": [{"objectId": "f", "configuredById": gid, "modifiedById": gid,
                                              "users": [person]}],
                               "datamarts": [{"id": "m", "configuredById": gid, "modifiedById": gid,
                                              "users": [person]}]}],
               "somethingNew": [{"graphId": gid, "createdById": gid}]}
    placed = 0
    for level in ("public", "internal", "confidential"):
        for path, text, lvl in scan.pieces(planted, level, patterns):
            if text in (gid, mark, "Guest", "User", "Read"):
                assert lvl == scan.RESTRICTED, f"{level}: a planted person field at {path} is not restricted"
                placed += 1
                if level == "confidential":
                    items.append(Item("description", text, f"service_scan:{path}", lvl))
    audiences = _withheld_everywhere(items)
    return (f"{len(found)} person-ID paths from the real scan present in the fixture and restricted for public, "
            f"internal and confidential; {placed // 3} planted values on dashboards, tiles, dataflows, datamarts and an "
            f"unknown part restricted too; all {len(items)} withheld for {', '.join(audiences)}")


@check("connectors", "an organization's own identity pattern is honoured")
def _():
    from countersign_core import service_scan as scan
    from countersign_core.settings import load_setting
    share = 'Folder.Files("\\\\files.contoso.example\\home\\jordan\\exports")'
    scan_result = _planted_scan(share)
    built_in = scan.identity_patterns()
    assert not scan.text_identities(scan_result, built_in), "the planted share path should need the organization's pattern"
    project = _scan_project("own_pattern")
    settings_edit.set_value(project.settings, "service_scan.identity_patterns",
                            {"my_share": r"(?i)\\\\files\.contoso\.example\\home\\[^\\\s]+"})
    assert "my_share" in load_setting(project, "service_scan.identity_patterns")
    patterns = scan.identity_patterns_for(project)
    assert set(built_in.names) <= set(patterns.names), "adding a pattern dropped a built-in one"
    pieces = scan.pieces(scan_result, _policy["unclassified_as"], patterns)
    assert all(level == scan.RESTRICTED for _, text, level in pieces if text == share), \
        "a value matching the organization's pattern is not restricted"
    without = scan.pieces(scan_result, _policy["unclassified_as"], built_in)
    assert all(level == _policy["unclassified_as"] for _, text, level in without if text == share)
    items = [Item("description", text, f"service_scan:{path}", scan.RESTRICTED) for path, text, _ in pieces
             if text == share]
    audiences = _withheld_everywhere(items)
    return (f"a planted file-share home folder is unclassified with the built-in patterns and restricted with the "
            f"organization's own; {len(items)} values withheld for {', '.join(audiences)}")


@check("connectors", "the built-in identity patterns can't be removed or replaced")
def _():
    import os
    import subprocess
    from countersign_core import service_scan as scan
    from countersign_core.project import ROOT_VARIABLE
    from countersign_core.settings import IDENTITY_PATTERNS_BUILT_IN, SettingsError, load_setting
    project = _scan_project("built_in_patterns")
    for name in IDENTITY_PATTERNS_BUILT_IN:
        for value in ("", "nothing", None, False):
            settings_edit.set_value(project.settings, "service_scan.identity_patterns", {name: value})
            try:
                load_setting(project, "service_scan.identity_patterns")
                raise AssertionError(f"organization.yml replaced or switched off the built-in {name} pattern")
            except SettingsError as e:
                assert any("is built in and always on" in p for p in e.problems), e.problems
    replaced = scan.identity_patterns({name: "x^" for name in IDENTITY_PATTERNS_BUILT_IN})
    assert dict((n, p.pattern) for n, p in replaced.patterns) == IDENTITY_PATTERNS_BUILT_IN, \
        "identity_patterns() let an organization entry replace a built-in pattern"
    settings_edit.set_value(project.settings, "service_scan.identity_patterns", {})
    assert set(scan.identity_patterns_for(project).names) == set(IDENTITY_PATTERNS_BUILT_IN), \
        "an empty map should still leave every built-in pattern on"
    # A broken or empty-matching pattern stops the scan before anything is read.
    env = {k: v for k, v in os.environ.items() if k != ROOT_VARIABLE} | {ROOT_VARIABLE: str(project.root)}
    for bad in ({"broken": "([a-z"}, {"everything": ".*"}):
        settings_edit.set_value(project.settings, "service_scan.identity_patterns", bad)
        run = subprocess.run([sys.executable, str(SCRIPTS / "scan_service.py")], env=env, capture_output=True,
                             text=True, timeout=120)
        assert run.returncode == 1 and "stopped before anything was read" in run.stderr, run.stderr
        assert not (project.root / "scans").exists(), "a scan with a broken pattern saved something"
    return (f"all {len(IDENTITY_PATTERNS_BUILT_IN)} built-in names refused as replacements, an empty map keeps them "
            "all on, and a broken or empty-matching pattern stops the scan before anything is read")


@check("connectors", "nothing on the Service scan side imports the AI gateway, and the MCP server has no scan tool")
def _():
    scan_side = ["countersign_core/service_scan.py", "countersign_core/scan_store.py", "scan_service.py",
                 "powerbi_admin_api.py"]
    forbidden = ("ai_gateway", "mcp_server", "draft_metric", "draft_model", "draft_catalog", "mcp")
    offenders = []
    for rel in scan_side:
        tree = ast.parse((SCRIPTS / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            offenders += [f"{rel} imports {n}" for n in names if n.split(".")[0] in forbidden]
    server = (SCRIPTS / "mcp_server.py").read_text(encoding="utf-8")
    offenders += [f"mcp_server.py names {n}" for n in ("service_scan", "scan_store", "scan_service", "scans/")
                  if n in server]
    assert not offenders, "; ".join(offenders)
    return f"{', '.join(scan_side)} import nothing from the AI side; the MCP server can't read a scan"


@check("connectors", "a missing scan part makes a rule that needs it not checked, never passed")
def _():
    from countersign_core import service_scan as scan
    needs_schema = rules.Rule("service.schema", frozenset({Access.SERVICE_SCAN_SCHEMA}), lambda _: [])
    needs_scan = rules.Rule("service.any", frozenset({Access.SERVICE_ADMIN_SCAN}), lambda _: [])
    off = _scan_project("scan_settings_off", {"detailed_metadata": False, "dax_and_mashup_expressions": False})
    saved = _fixture_scan(off)
    assert saved["parts"]["dataset_schema"]["status"] == scan.MISSING, saved["parts"]["dataset_schema"]
    assert "unknown" in saved["parts"]["dataset_schema"]["reason"], "an uncertain cause must say unknown"
    cases = {
        "tenant setting off": rules.run(needs_schema, scan.service_access(saved, "fixture")),
        "schema option off": rules.run(needs_schema, scan.service_access(
            _fixture_scan(_Project(PROJECT_ROOT), dataset_schema=False), "fixture")),
        "a partial schema": rules.run(needs_schema, scan.service_access(_fixture_scan(_Project(PROJECT_ROOT)), "fixture")),
        "adapter none": rules.run(needs_scan, scan.service_access(None, "none")),
        "no saved scan": rules.run(needs_scan, scan.service_access(None, "fixture")),
        "an incomplete scan": rules.run(needs_scan, scan.service_access({**saved, "complete": False}, "fixture")),
    }
    wrong = [f"{what} gave {r.status}" for what, r in cases.items() if r.status != NOT_CHECKED]
    assert not wrong, "; ".join(wrong)
    none = scan.service_access(None, "none")
    assert not none.available and set(none.missing) == set(scan.SERVICE_ACCESS), "adapter none must give no Service access"
    return f"{len(cases)} cases, each not checked with its reason (settings off: {cases['tenant setting off'].not_checked[0][:70]}...)"


@check("connectors", "only Succeeded is success: an exact Failed fails its batch at once, any other status polls to "
                     "the limit, and either makes the scan incomplete")
def _():
    from countersign_core import service_scan as scan
    failed = scan.run_scan(scan.FixtureScanner(PROJECT_ROOT / scan.FIXTURE_DIR, statuses=("NotStarted", scan.FAILED)),
                           {o: True for o in scan.OPTIONS}, {f: True for f in scan.WORKSPACE_FILTERS},
                           clock=(failed_clock := scan.SimulatedClock()))
    assert failed["complete"] is False and failed["batches"][0]["kind"] == "failed_status", "Failed wasn't a failure"
    assert failed["missing_workspaces"] == failed["batches"][0]["workspaces"], "Failed's workspaces aren't missing"
    assert failed_clock.elapsed < scan.DEADLINE_SECONDS / 2, "an exact Failed polled to the time limit"
    seen = []
    for statuses in (("Running",), ("NotStarted", "Mystery"), ("failed",), ("succeeded",), ("",)):
        scanner = scan.FixtureScanner(PROJECT_ROOT / scan.FIXTURE_DIR, statuses=statuses)
        clock = scan.SimulatedClock()
        saved = scan.run_scan(scanner, {o: True for o in scan.OPTIONS}, {f: True for f in scan.WORKSPACE_FILTERS},
                              clock=clock)
        assert saved["complete"] is False, f"status {statuses[-1]!r} was taken as success"
        assert saved["counts"]["workspaces"] == 0, "an unfinished batch's result was read"
        assert repr(statuses[-1]) in saved["batches"][0]["reason"], "the status seen is not recorded"
        assert clock.elapsed >= scan.DEADLINE_SECONDS - scan.POLL_SECONDS, "it gave up before the time limit"
        assert scan.service_access(saved, "fixture").available == frozenset(), "an incomplete scan gave access"
        seen.append(statuses[-1] or "(empty)")
    return (f"Failed: that batch failed at once with its workspaces missing; {', '.join(seen)}: each polled to the "
            f"{scan.DEADLINE_SECONDS // 60}-minute limit, saved as incomplete with the status seen")


@check("connectors", "a missing or unknown adapters.service_scanner stops the scan")
def _():
    import os
    import subprocess
    from countersign_core.project import ROOT_VARIABLE
    from countersign_core.settings import SettingsError, load_setting
    outcomes = []
    for label, replacement in (("missing", ...), ("unknown", "powerbi"), ("misspelled", "powerbi_admin"),
                               ("not a name", ["fixture"])):
        project = _scan_project(f"adapter_{label.replace(' ', '_')}")
        if replacement is ...:
            settings_edit.remove_key(project.settings, "adapters.service_scanner")
        else:
            settings_edit.set_value(project.settings, "adapters.service_scanner", replacement)
        try:
            load_setting(project, "adapters.service_scanner")
            raise AssertionError(f"a {label} adapter was accepted")
        except SettingsError:
            pass
        env = {k: v for k, v in os.environ.items() if k != ROOT_VARIABLE} | {ROOT_VARIABLE: str(project.root)}
        run = subprocess.run([sys.executable, str(SCRIPTS / "scan_service.py"), "--if-configured"], env=env,
                             capture_output=True, text=True, timeout=120)
        assert run.returncode == 1, f"scan_service.py with a {label} adapter exited {run.returncode}"
        assert not (project.root / "scans").exists(), f"a {label} adapter still saved a scan"
        outcomes.append(label)
    return f"{', '.join(outcomes)}: refused by the settings rule and by scan_service.py (exit 1, nothing saved)"


@check("connectors", "Service scans are saved only where git ignores them, and none is tracked")
def _():
    import subprocess
    from countersign_core import scan_store
    project = _Project(PROJECT_ROOT)
    probe = scan_store.scans_dir(project) / "20260101T000000Z-fixture-000000.json"
    assert scan_store.is_git_ignored(project, probe), "scans/service/ is not git-ignored"
    tracked = subprocess.run(["git", "-C", str(PROJECT_ROOT), "ls-files", "--", "scans"], capture_output=True,
                             text=True, timeout=60, check=True).stdout.split()
    assert not tracked, f"{len(tracked)} files under scans/ are tracked by git"
    bare = _scan_project("scan_not_ignored")
    (bare.root / ".gitignore").write_text("data/\n", encoding="utf-8")
    try:
        scan_store.save(bare, _fixture_scan(bare))
        raise AssertionError("a scan was saved to a folder git doesn't ignore")
    except scan_store.ScanStoreError:
        pass
    assert not (bare.root / "scans").exists(), "a refused scan left files behind"
    token = "eyJ" + "a" * 20 + "." + "b" * 20 + "." + "c" * 10
    ok = _scan_project("scan_token")
    planted = _fixture_scan(ok)
    planted["result"]["workspaces"][0]["description"] = token
    try:
        scan_store.save(ok, planted)
        raise AssertionError("a scan holding a bearer token was saved")
    except scan_store.ScanStoreError as e:
        assert token not in str(e), "the refusal repeated the token"
    return "scans/ is git-ignored and nothing under it is tracked; save() refuses an unignored folder and token-shaped text"


@check("connectors", "the fixture tenant holds only made-up addresses and hosts")
def _():
    from countersign_core import repo_addresses as ra
    folder = PROJECT_ROOT / "fixtures" / "powerbi_service"
    files = sorted(f for f in folder.rglob("*") if f.is_file())
    assert files, "no fixture tenant found"
    host = re.compile(r"https?://([^/\s\"']+)")
    bad = []
    for f in files:
        text = f.read_text(encoding="utf-8")
        rel = f.relative_to(PROJECT_ROOT).as_posix()
        bad += [f"{rel}: an address not on a reserved example domain" for m in ra.EMAIL_SHAPED.finditer(text)
                if not ra.is_reserved(m.group(0).rsplit("@", 1)[1])]
        bad += [f"{rel}: host {h} is not made up" for h in host.findall(text) if not h.lower().endswith(".example")]
        if f.suffix == ".json":
            def walk(node):
                if isinstance(node, dict):
                    for k, v in node.items():
                        if k in ("server", "url") and isinstance(v, str):
                            name = host.match(v).group(1) if host.match(v) else v
                            if not name.lower().endswith(".example"):
                                bad.append(f"{rel}: {k} {name} is not made up")
                        walk(v)
                elif isinstance(node, list):
                    for item in node:
                        walk(item)
            walk(json.loads(text))
    assert not bad, "; ".join(bad[:10])
    return f"{len(files)} fixture files: every address and host is on a reserved example domain"


# ---------------------------------------------------------------- connectors: the real Power BI client (C1b)

def _fake_powerbi():
    """The test fake (tests/fake_powerbi.py): recorded responses, fake keys, and the network block."""
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from tests import fake_powerbi
    return fake_powerbi


def urllib_host(url: str) -> str:
    from urllib.parse import urlsplit
    return urlsplit(url).hostname or ""


def _real_capture(fake, **kwargs) -> dict:
    """A tenant capture (C4b) through the real client over the fake transport, with the network blocked."""
    from countersign_core import service_scan as scan
    from countersign_core import tenant_capture as tc
    fp = _fake_powerbi()
    clock = scan.SimulatedClock()
    options = {"max_pages": 50, "max_app_user_calls": 100, "patterns": scan.identity_patterns(), **kwargs}
    with fp.network_blocked():
        client = fp.connect(fake, clock=clock)
        return tc.run_capture(client, options.pop("requested", {p: True for p in tc.PARTS}), **options)


def _real_activity(fake, days: int = 3, max_calls: int = 100) -> dict:
    """An activity capture (L1) through the real client over the fake transport, with the network blocked."""
    from countersign_core import activity_capture as ac
    from countersign_core import service_scan as scan
    fp = _fake_powerbi()
    with fp.network_blocked():
        return ac.run_capture(fp.connect(fake, clock=scan.SimulatedClock()), days, max_calls=max_calls, settle_hours=2,
                              patterns=scan.identity_patterns())


def _real_scan(fake, **kwargs) -> dict:
    """A scan through the real client over the fake transport, with the network blocked."""
    from countersign_core import service_scan as scan
    fp = _fake_powerbi()
    clock = scan.SimulatedClock()
    with fp.network_blocked():
        client = fp.connect(fake, clock=clock)
        return scan.run_scan(client, {o: True for o in scan.OPTIONS}, {f: True for f in scan.WORKSPACE_FILTERS},
                             clock=clock, **kwargs)


@check("connectors", "the real client sends only calls in ALLOWED_CALLS, to its three hosts, refused before the transport")
def _():
    import powerbi_admin_api as api
    fp = _fake_powerbi()
    base = "https://api.powerbi.com/v1.0/myorg/admin/workspaces"
    refused = {
        "another path": ("modified", "GET", "https://api.powerbi.com/v1.0/myorg/admin/groups", None),
        "another host": ("modified", "GET", "https://api.powerbi.example/v1.0/myorg/admin/workspaces/modified", None),
        "http": ("modified", "GET", "http://api.powerbi.com/v1.0/myorg/admin/workspaces/modified", None),
        "modifiedSince not in Microsoft's format": ("modified", "GET", base + "/modified?modifiedSince=2026-12-01T00:00:00Z", None),
        "an extra option": ("getInfo", "POST", base + "/getInfo?top=1", b'{"workspaces": []}'),
        "a path in the scan ID": ("scanStatus", "GET", base + "/scanStatus/../../groups", None),
        "101 workspaces": ("getInfo", "POST", base + "/getInfo",
                           json.dumps({"workspaces": [fp._workspace_id(i) for i in range(101)]}).encode()),
        "a call not on the list": ("groups", "GET", "https://api.powerbi.com/v1.0/myorg/groups", None),
        "a write to tenant settings": ("tenantSettings", "POST",
                                       "https://api.fabric.microsoft.com/v1/admin/tenantsettings/PublishToWeb/update",
                                       b"{}"),
        "a Fabric call to another path": ("connections", "GET", "https://api.fabric.microsoft.com/v1/workspaces", None),
        "apps without $top": ("apps", "GET", "https://api.powerbi.com/v1.0/myorg/admin/apps", None),
        "pipelines with another $expand": ("pipelines", "GET", "https://api.powerbi.com/v1.0/myorg/admin/pipelines"
                                           "?$expand=users,stages,artifacts&$top=10", None),
        "app users for something that isn't an app ID": ("appUsers", "GET",
                                                         "https://api.powerbi.com/v1.0/myorg/admin/apps/x/users", None),
        "Microsoft Graph": ("connections", "GET", "https://graph.microsoft.example/v1.0/groups", None),
    }
    for label, (name, method, url, body) in refused.items():
        try:
            api.check_request(name, method, url, body)
            raise AssertionError(f"{label} was allowed")
        except api.NotAllowedCall:
            pass
    fake = fp.FakeTransport()
    with fp.network_blocked():
        client = fp.connect(fake)
        try:
            client._send("groups")
            raise AssertionError("a call not on the list reached the transport")
        except api.NotAllowedCall:
            pass
    assert not fake.requests, "a refused call reached the transport"
    _real_scan(fake)
    _real_capture(fake)
    _real_activity(fake)
    hosts = {urllib_host(r.url) for r in fake.requests}
    assert hosts <= set(api.ALLOWED_HOSTS), f"a request went to {hosts - set(api.ALLOWED_HOSTS)}"
    assert set(fake.names()) <= set(api.ALLOWED_CALLS), "a request outside ALLOWED_CALLS was sent"
    return (f"{len(refused)} requests outside the list refused before the transport; a full scan, a tenant "
            f"capture and an activity capture used only {', '.join(sorted(set(fake.names())))} on {', '.join(sorted(hosts))}")


@check("connectors", "the real client has no write call: eleven GETs plus two POSTs, one sending function, no redirects")
def _():
    import powerbi_admin_api as api
    methods = sorted((c.method, n) for n, c in api.ALLOWED_CALLS.items())
    assert [m for m, _ in methods] == ["GET"] * 11 + ["POST"] * 2, f"methods are {methods}"
    fabric = {n for n, c in api.ALLOWED_CALLS.items() if c.host == "api.fabric.microsoft.com"}
    assert fabric and all(api.ALLOWED_CALLS[n].method == "GET" for n in fabric), "a Fabric call isn't a GET"
    assert {n for m, n in methods if m == "POST"} == {"token", "getInfo"}, "a POST other than sign-in and getInfo"
    source = (SCRIPTS / "powerbi_admin_api.py").read_text(encoding="utf-8")
    for word in ('"PUT"', '"PATCH"', '"DELETE"', "'PUT'", "'PATCH'", "'DELETE'"):
        assert word not in source, f"powerbi_admin_api.py names {word}"
    tree = ast.parse(source)
    senders = {fn.name for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)
               for node in ast.walk(fn) if isinstance(node, ast.Attribute) and node.attr == "send"
               and isinstance(node.value, ast.Attribute) and node.value.attr == "_transport"}
    assert senders == {"_send"}, f"the transport is called from {sorted(senders)}, not only _send"
    opens = {fn.name for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)
             for node in ast.walk(fn) if isinstance(node, ast.Attribute) and node.attr in ("open", "urlopen")
             and "opener" in ast.unparse(node.value)}
    assert opens == {"send"}, f"the opener is used outside UrllibTransport.send: {sorted(opens)}"
    assert "urlopen(" not in source, "urllib.request.urlopen (which follows redirects) is used"
    assert api._NoRedirects().redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example/") is None
    return ("token and getInfo are the only POSTs; the 3 Fabric calls are GETs; no PUT, PATCH or DELETE; one sending "
            "function; redirects refused")


@check("connectors", "offline mode and CI refuse the real client before .env is read or a connection is opened")
def _():
    import os
    from unittest import mock
    import powerbi_admin_api as api
    fp = _fake_powerbi()
    cases = []
    for label, env in (("CI=true", {"CI": "true"}), ("TF_BUILD=True", {"TF_BUILD": "True"}),
                       ("COUNTERSIGN_OFFLINE=1", {"COUNTERSIGN_OFFLINE": "1"})):
        with mock.patch.dict(os.environ, env), fp.network_blocked(), \
                mock.patch.object(api, "read_env_file", return_value=dict(fp.FAKE_ENV)) as reader:
            try:
                api.connect(_Project(PROJECT_ROOT))
                raise AssertionError(f"with {label} the real client was built")
            except api.Offline as e:
                assert ".env was not read" in str(e), "the refusal doesn't say .env wasn't read"
            reader.assert_not_called()
            try:
                api.UrllibTransport().send(api.Request("GET", api.build_url("modified"), {}, None, 5))
                raise AssertionError(f"with {label} the real transport sent a request")
            except api.Offline:
                pass
        cases.append(label)
    return f"{', '.join(cases)}: refused before .env was opened, and the real transport refuses too"


@check("connectors", "a missing or empty sign-in key stops before any call, naming the key and never a value")
def _():
    import powerbi_admin_api as api
    fp = _fake_powerbi()
    for key in api.ENV_KEYS:
        for value in (None, "", "   "):
            env = {k: v for k, v in fp.FAKE_ENV.items() if k != key}
            if value is not None:
                env[key] = value
            fake = fp.FakeTransport()
            try:
                api.connect(None, transport=fake, env=env)
                raise AssertionError(f"{key} {'missing' if value is None else 'empty'} was accepted")
            except api.MissingKeys as e:
                message = str(e)
                assert key in message and "before any call" in message, f"the message for {key} is unclear"
                assert not any(v in message for v in fp.FAKE_ENV.values()), "the message shows a value"
            assert not fake.requests, f"a call was made with {key} missing"
    return f"{', '.join(api.ENV_KEYS)}: missing, empty or blank each stop before any call; no value is ever shown"


@check("connectors", "no secret or token appears in output, errors or the saved scan file")
def _():
    import io
    import os
    import contextlib
    from unittest import mock
    from countersign_core import scan_store
    from countersign_core.project import ROOT_VARIABLE
    import scan_service
    fp = _fake_powerbi()
    project = _scan_project("real_no_secret")
    settings_edit.set_value(project.settings, "adapters.service_scanner", "powerbi_admin_api")
    runs = {
        "a scan with a 429, a 503 and a 401": fp.FakeTransport(script={"getInfo": ["error_429_retry_after", "error_503"],
                                                                       "scanStatus": ["error_401"]}),
        "a refused secret": fp.FakeTransport(script={"token": ["token_error_invalid_secret"]}),
        "a 403": fp.FakeTransport(script={"getInfo": ["error_403"]}),
    }
    for label, fake in runs.items():
        out, err = io.StringIO(), io.StringIO()
        with fp.network_blocked(), mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root)}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            scan_service.main(["--live"], transport=fake, env=fp.FAKE_ENV, clock=__import__(
                "countersign_core.service_scan", fromlist=["SimulatedClock"]).SimulatedClock())
        for where, value in (("stdout", out.getvalue()), ("stderr", err.getvalue())):
            assert fp.FAKE_SECRET not in value and fp.FAKE_TOKEN not in value, f"{label}: the {where} shows a secret"
    files = [f for f in project.root.rglob("*") if f.is_file() and ".git" not in f.parts
             and "fixtures" not in f.relative_to(project.root).parts]     # the recorded responses are input
    leaked = [f.name for f in files if fp.FAKE_SECRET in f.read_text(encoding="utf-8", errors="replace")
              or fp.FAKE_TOKEN in f.read_text(encoding="utf-8", errors="replace")]
    assert not leaked, f"a secret or token was written to {leaked}"
    saved = scan_store.runs(project)
    assert len(saved) == 1, f"expected one saved scan (the 403 and the refused secret save nothing), found {len(saved)}"
    return (f"{len(runs)} runs ({', '.join(runs)}) with a planted secret and token: neither in stdout, stderr or any "
            f"of {len(files)} files written")


@check("connectors", "the call budget keeps every call kind under Microsoft's hourly caps, with at most 16 scans at once")
def _():
    import powerbi_admin_api as api
    from countersign_core import service_scan as scan
    fp = _fake_powerbi()
    assert api.HOURLY_CAPS == {"modified": 30, "getInfo": 500, "scanStatus": 10_000, "scanResult": 500}, \
        "Microsoft's caps in powerbi_admin_api.py changed"
    assert all(api.BUDGET[k] < cap for k, cap in api.HOURLY_CAPS.items()), "a budget isn't under Microsoft's cap"
    fake = fp.FakeTransport(generated=2500, statuses=("scanStatus_running",) * 3 + ("scanStatus_succeeded",))
    clock = scan.SimulatedClock()
    with fp.network_blocked():
        client = fp.connect(fake, clock=clock)
        saved = scan.run_scan(client, {o: True for o in scan.OPTIONS}, {f: True for f in scan.WORKSPACE_FILTERS},
                              clock=clock, in_flight=64)
    assert saved["complete"] and saved["counts"]["workspaces"] == 2500, "the 2,500-workspace scan didn't finish"
    peaks = {k: client.budget.most_in_any_hour(k) for k in api.HOURLY_CAPS}
    over = [k for k, n in peaks.items() if n > api.BUDGET[k]]
    assert not over, f"over budget: {over}"
    assert fake.most_open <= scan.MAX_IN_FLIGHT, f"{fake.most_open} scans in flight (asked for 64)"
    full = api.CallBudget(scan.SimulatedClock(), {k: [-10.0] * api.BUDGET[k] for k in api.HOURLY_CAPS})
    assert all(full.wait_for(k) > 0 for k in api.HOURLY_CAPS), "a used-up budget still allowed a call"
    return (f"2,500 workspaces: most in any hour " + ", ".join(f"{k} {n}" for k, n in peaks.items())
            + f"; {fake.most_open} scans at once at most, even when 64 were asked for")


@check("connectors", "any failed batch (throttled, server errors, timeout, expired result, Failed) makes the scan "
                     "incomplete with its workspaces missing")
def _():
    from countersign_core import rules as r
    from countersign_core import service_scan as scan
    fp = _fake_powerbi()
    cases = {
        "throttled": fp.FakeTransport(script={"getInfo": ["error_429_retry_after"] * 5}),
        "server_error": fp.FakeTransport(script={"getInfo": ["error_503"] * 4}),
        "timeout": fp.FakeTransport(script={"scanStatus": ["timeout"] * 4}),
        "result_expired": fp.FakeTransport(script={"scanResult": ["error_404_result"]}),
        "failed_status": fp.FakeTransport(statuses=("scanStatus_failed",)),
    }
    rule = r.Rule("service.needs_scan", frozenset({Access.SERVICE_ADMIN_SCAN}), lambda _: [])
    for kind, fake in cases.items():
        saved = _real_scan(fake)
        batch = saved["batches"][0]
        assert saved["complete"] is False, f"{kind}: the scan counted as complete"
        assert batch["kind"] == kind, f"{kind}: recorded as {batch.get('kind')}"
        assert batch["workspace_ids"] and saved["missing_workspaces"] == len(batch["workspace_ids"]), \
            f"{kind}: the missing workspaces aren't listed"
        assert r.run(rule, scan.service_access(saved, "powerbi_admin_api")).status == NOT_CHECKED, \
            f"{kind}: a rule on the incomplete scan wasn't 'not checked'"
    mixed = _real_scan(fp.FakeTransport(generated=250, status_for_batch={2: ("scanStatus_failed",)}))
    assert [b["status"] for b in mixed["batches"]] == [scan.SUCCEEDED, "failed", scan.SUCCEEDED], \
        "the other batches didn't carry on"
    return f"{', '.join(cases)}: each incomplete with its workspaces listed and rules not checked; other batches carry on"


@check("connectors", "a 403, a second 401 or a refused sign-in stops the whole scan and saves nothing")
def _():
    import powerbi_admin_api as api
    fp = _fake_powerbi()
    cases = {"403 on modified": ({"modified": ["error_403"]}, api.AccessRefused, "Likely causes"),
             "403 on getInfo": ({"getInfo": ["error_403"]}, api.AccessRefused, "Likely causes"),
             "401 twice": ({"scanStatus": ["error_401", "error_401"]}, api.AccessRefused, "401 twice"),
             "refused secret": ({"token": ["token_error_invalid_secret"]}, api.SignInFailed, "sign-in failed")}
    for label, (script, kind, words) in cases.items():
        fake = fp.FakeTransport(script=script)
        try:
            _real_scan(fake)
            raise AssertionError(f"{label}: the scan went on")
        except kind as e:
            assert words in str(e), f"{label}: the message doesn't say {words!r}"
            if kind is api.SignInFailed:
                assert "Likely causes" not in str(e) and "modified" not in fake.names(), \
                    "a refused sign-in reached Power BI or used the 403 message"
    return f"{', '.join(cases)}: each stopped the scan (ScanStopped: nothing is saved) with its own message"


@check("connectors", "a real tenant is reached only with every switch: the adapter, offline off, the keys and --live")
def _():
    import io
    import os
    import contextlib
    from unittest import mock
    from countersign_core import service_scan as scan
    from countersign_core.project import ROOT_VARIABLE
    import scan_service
    fp = _fake_powerbi()
    project = _scan_project("real_switches")
    settings_edit.set_value(project.settings, "adapters.service_scanner", "powerbi_admin_api")
    pipeline = (PROJECT_ROOT / "run_pipeline.ps1").read_text(encoding="utf-8")
    assert "scan_service.py --if-configured" in pipeline and "--live" not in pipeline, "the pipeline may scan a tenant"
    outcomes = []
    for args in ([], ["--dry-run"], ["--if-configured"]):
        fake = fp.FakeTransport()
        out = io.StringIO()
        with fp.network_blocked(), mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root)}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = scan_service.main(args, transport=fake, env=fp.FAKE_ENV, clock=scan.SimulatedClock())
        assert code == 0 and not fake.requests, f"{args or 'no flag'}: a call was made without --live"
        outcomes.append(" ".join(args) or "no flag")
    with fp.network_blocked(), mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root), "COUNTERSIGN_OFFLINE": "1"}), \
            contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err := io.StringIO()):
        code = scan_service.main(["--live"])            # the real transport: offline mode refuses
    assert code == 1 and "Offline mode is on" in err.getvalue(), "--live in offline mode wasn't refused"
    return (f"{', '.join(outcomes)}: no call; --live with offline mode on: refused; run_pipeline.ps1 never passes "
            "--live")


# ---------------------------------------------------------------- connectors: checking the fixture against reality (C2)

@check("connectors", "modifiedSince goes only on the modified call, only in Microsoft's format, only 30 minutes to 30 "
                     "days before Microsoft's time, and never before Microsoft's time is known")
def _():
    import dataclasses
    import datetime as dt
    import powerbi_admin_api as api
    from countersign_core import service_scan as scan
    fp = _fake_powerbi()
    now = dt.datetime(2026, 12, 14, 10, 0, 0, tzinfo=dt.timezone.utc)
    base = "https://api.powerbi.com/v1.0/myorg/admin/workspaces"
    good = api.format_since(now - dt.timedelta(hours=1))
    api.check_request("modified", "GET", f"{base}/modified?modifiedSince={good}", None, now=now)
    refused = {
        "29 minutes back": ("modified", f"{base}/modified?modifiedSince={api.format_since(now - dt.timedelta(minutes=29))}", now),
        "31 days back": ("modified", f"{base}/modified?modifiedSince={api.format_since(now - dt.timedelta(days=31))}", now),
        "in the future": ("modified", f"{base}/modified?modifiedSince={api.format_since(now + dt.timedelta(hours=1))}", now),
        "another format": ("modified", f"{base}/modified?modifiedSince=2026-12-14T09:00:00Z", now),
        "Microsoft's time unknown": ("modified", f"{base}/modified?modifiedSince={good}", None),
        "repeated": ("modified", f"{base}/modified?modifiedSince={good}&modifiedSince={good}", now),
        "on scanStatus": ("scanStatus", f"{base}/scanStatus/aaaaaaaa-0000-4000-8000-000000000001?modifiedSince={good}", now),
        "on scanResult": ("scanResult", f"{base}/scanResult/aaaaaaaa-0000-4000-8000-000000000001?modifiedSince={good}", now),
    }
    for what, (name, url, at) in refused.items():
        try:
            api.check_request(name, "GET", url, None, now=at)
        except api.NotAllowedCall as e:
            assert good not in str(e), f"{what}: the refusal repeats the value"
            continue
        raise AssertionError(f"modifiedSince {what} was allowed")
    original = api.ALLOWED_CALLS
    try:
        for name in ("scanStatus", "getInfo", "scanResult", "token"):
            api.ALLOWED_CALLS = {**original, name: dataclasses.replace(original[name], since=("modifiedSince",))}
            try:
                api.self_check()
            except scan.ScanStopped:
                continue
            raise AssertionError(f"the self-check let {name} take modifiedSince")
    finally:
        api.ALLOWED_CALLS = original
    with fp.network_blocked():
        fake = fp.FakeTransport(server_time=now)
        client = fp.connect(fake)
        try:
            client.modified_workspaces(True, True, since=now - dt.timedelta(minutes=10))
        except api.NotAllowedCall:
            pass
        assert fake.names() == ["token"], "a too-recent modifiedSince reached the fake Power BI"
        fake = fp.FakeTransport(server_time=now, date_header=False)
        client = fp.connect(fp.FakeTransport(server_time=now, date_header=False))
        try:
            client.modified_workspaces(True, True, since=now - dt.timedelta(hours=1))
            raise AssertionError("modifiedSince was sent without Microsoft's time")
        except scan.ScanStopped:
            pass
    return (f"allowed 1 hour back; refused {len(refused)} ways (window, format, unknown time, repeated, other calls) "
            "before sending; the self-check refuses it on any other call")


# Distinctive made-up values for the structure check: in values, as dictionary keys (a plain-word key, a name, a GUID
# key), as list items, and as header values and header names. None may ever be printed or saved.
PLANTED_SHAPE = ("zz-planted-value-qx7", "Quillon Marsh", "qxjordan", "aaaa1111-2222-4333-8444-planted00001",
                 "planted-header-value-zz9", "plantedPlainWordKey", "X-Planted-Header-qx")


def _planted_shape_result() -> dict:
    p = PLANTED_SHAPE
    return {"workspaces": [{"id": p[3], "name": p[1], "description": p[0], p[5]: p[0], "tags": [p[0], p[2]],
                            "users": [{"displayName": p[1], "emailAddress": p[2] + "@" + "contoso.example"}],
                            "datasets": [{"id": p[3], "tables": [{"name": p[2], "columns": [{"name": p[0]}]}]}],
                            "byId": {p[3]: {"name": p[1]}, p[2]: 1, "Jordan": True}}],
            p[2]: [p[1]]}


@check("connectors", "the structure check (--compare-fixture) never prints a value, key or name from a scan")
def _():
    import io
    import os
    import contextlib
    from unittest import mock
    from countersign_core import scan_shape, scan_store
    from countersign_core import service_scan as scan
    from countersign_core.project import ROOT_VARIABLE
    import scan_service
    fp = _fake_powerbi()
    project = _scan_project("compare_fixture")
    with fp.network_blocked():
        client = fp.connect(fp.FakeTransport())
        saved = scan.run_scan(client, {o: True for o in scan.OPTIONS}, {f: True for f in scan.WORKSPACE_FILTERS},
                              clock=client.clock)
    saved["result"] = _planted_shape_result()
    scan_store.save(project, saved)
    out, err = io.StringIO(), io.StringIO()
    with fp.network_blocked(), mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root)}), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = scan_service.main(["--compare-fixture"])
    text = out.getvalue() + err.getvalue()
    assert code == 0 and "No value was printed." in text, f"--compare-fixture failed (exit {code})"
    leaked = [i for i, p in enumerate(PLANTED_SHAPE + ("Jordan", "byId", "contoso.example")) if p in text]
    assert not leaked, f"{len(leaked)} planted values were printed"
    vocabulary = scan_shape.load_vocabulary(project.root)
    rows = scan_shape.compare_rows(scan_shape.shape(saved["result"], vocabulary), {})
    allowed = set(vocabulary.fields) | {scan_shape.UNLISTED, scan_shape.ITEM}
    stray = [r[0] for r in rows if not set(r[0].split("/")) <= allowed or not set(r[2].split(", ")) <= set(scan_shape.TYPE_WORDS)]
    assert not stray, f"{len(stray)} printed paths hold a word that isn't in the vocabulary"
    return (f"{len(PLANTED_SHAPE) + 3} planted values (in values, plain-word, name and GUID keys, list items) never "
            f"printed; every one of {len(rows)} paths is vocabulary words, (unlisted key) or (item)")


@check("connectors", "a live run's record of Microsoft's answers holds shapes only: no header value, body value or token")
def _():
    from countersign_core import scan_shape
    from countersign_core import service_scan as scan
    fp = _fake_powerbi()
    fake = fp.FakeTransport(script={"getInfo": ["error_429_retry_after"]})
    real_send = fake.send

    def send(request):                       # plant values in every answer's headers
        response = real_send(request)
        response.headers = {**response.headers, "RequestId": PLANTED_SHAPE[4], PLANTED_SHAPE[6]: PLANTED_SHAPE[0]}
        return response
    fake.send = send
    saved = _real_scan(fake)
    seen = saved.get("responses_seen") or {}
    text = json.dumps(seen)
    assert sorted(seen) == ["getInfo", "modified", "scanResult", "scanStatus", "token"], "a call's answers weren't recorded"
    for value in PLANTED_SHAPE + (fp.FAKE_SECRET, fp.FAKE_TOKEN, "Sales Analytics", "00000000-0000-4000-8000-000000000101"):
        assert value not in text, "a value from an answer was saved in responses_seen"
    assert "body" not in seen["token"] and "body" not in seen["scanResult"], "the token or the result body was recorded"
    assert scan_shape.UNLISTED_HEADER in seen["getInfo"]["headers"], "an unknown header name wasn't hidden"
    assert "responses_seen" not in scan.FINGERPRINT_KEYS, "responses_seen would move the content fingerprint"
    return ("planted header values, an unknown header name, the secret, the token, workspace names and IDs: none saved; "
            "the token and result bodies aren't recorded")


@check("connectors", "pruning saved scans never deletes a real tenant's newest complete scan, however many fixture runs")
def _():
    import datetime as dt
    from countersign_core import scan_store
    project = _scan_project("prune_per_adapter")
    base = dt.datetime(2026, 12, 8, 1, tzinfo=dt.timezone.utc)

    def save(adapter: str, hours: int, complete: bool = True) -> str:
        saved = _fixture_scan(project)
        saved.update({"adapter": adapter, "complete": complete,
                      "started_at": (base + dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")})
        scan_store.save(project, saved)
        return saved["run_id"]
    real = save("powerbi_admin_api", 0)
    real_failed = save("powerbi_admin_api", 1, complete=False)
    fixture = [save("fixture", h) for h in range(2, 40)]
    removed = scan_store.prune(project, keep=1)
    kept = set(scan_store.runs(project))
    assert real in kept and real_failed in kept, "a real tenant's newest complete or newest scan was pruned"
    assert fixture[-1] in kept and fixture[0] in removed, "fixture runs weren't pruned as keep_runs says"
    return f"{len(fixture)} fixture runs with keep_runs 1: the real tenant's newest complete and newest scans kept"


# ---------------------------------------------------------------- connectors: changed-only scans (C2, commit 3)


def _changing(name: str):
    """A throwaway project whose fixture tenant a check can change between runs, and a scan at any moment on it."""
    import datetime as dt
    from countersign_core import service_scan as scan
    project = _scan_project(name)
    folder = project.root / scan.FIXTURE_DIR
    t0 = dt.datetime(2026, 12, 14, 10, 0, 0, tzinfo=dt.timezone.utc)
    on = {o: True for o in scan.OPTIONS}
    filters = {f: True for f in scan.WORKSPACE_FILTERS}

    def scanner(at, statuses=("NotStarted", scan.SUCCEEDED)):
        return scan.FixtureScanner(folder, statuses=statuses, now=lambda: at)
    return project, folder, t0, on, filters, scanner


def _named(snapshot: dict, run_id: str) -> dict:
    from countersign_core import scan_store
    snapshot = json.loads(json.dumps(snapshot))
    snapshot["run_id"] = run_id
    scan_store._name_this_run(snapshot, run_id)
    return snapshot


@check("connectors", "a changed-only run never loses or alters a workspace it didn't rescan")
def _():
    import datetime as dt
    from countersign_core import scan_changed as sc
    from countersign_core import service_scan as scan
    project, folder, t0, on, filters, scanner = _changing("changed_keeps_untouched")
    base = _named(scan.run_scan(scanner(t0), on, filters), "R1")
    fx = scanner(t0 + dt.timedelta(hours=2))
    snap = sc.run_changed(fx, base, on, filters, full_every_hours=24)
    rescanned = [i for name, args in fx.calls if name == "getInfo" for i in args[0]]
    before = {w["id"]: w for w in base["result"]["workspaces"]}
    after = {w["id"]: w for w in snap["result"]["workspaces"]}
    assert set(after) == set(before), "a workspace was lost or added although the tenant's list didn't change"
    untouched = [i for i in before if i not in rescanned]
    assert untouched and all(after[i] == before[i] for i in untouched), "an untouched workspace was changed"
    assert all(snap["freshness"][i]["scanned_in"] == "R1" for i in untouched), "an untouched workspace looks rescanned"
    return (f"{len(rescanned)} of {len(before)} workspaces rescanned; the other {len(untouched)} kept exactly, "
            "marked as scanned in the run before")


@check("connectors", "a workspace whose rescan failed is never shown as fresh: stale, incomplete, no Service access")
def _():
    import datetime as dt
    from countersign_core import scan_changed as sc
    from countersign_core import service_scan as scan
    project, folder, t0, on, filters, scanner = _changing("changed_stale")
    base = _named(scan.run_scan(scanner(t0), on, filters), "R1")
    snap = sc.run_changed(scanner(t0 + dt.timedelta(hours=2), statuses=(scan.FAILED,)), base, on, filters,
                          full_every_hours=24)
    stale = [i for i, f in snap["freshness"].items() if f.get("stale")]
    assert stale and all(snap["freshness"][i]["scanned_in"] == "R1" and snap["freshness"][i].get("reason")
                         for i in stale), "a failed rescan isn't marked stale with the run it came from and why"
    assert snap["complete"] is False, "a snapshot with a stale workspace counts as complete"
    assert snap["parts"]["workspaces"]["status"] == scan.PARTIAL, "the workspaces part is shown present"
    assert scan.service_access(snap, "fixture").available == frozenset(), "a Service rule could read a stale snapshot"
    assert sc.stale_lines(snap), "the summary and Status screen don't say it is stale"
    nxt = sc.run_changed(scanner(t0 + dt.timedelta(hours=3)), _named(snap, "R2"), on, filters, full_every_hours=24)
    assert nxt["complete"] and not any(f.get("stale") for f in nxt["freshness"].values()), \
        "the next run didn't rescan the stale workspace"
    return (f"{len(stale)} stale workspace kept from R1 with its reason; incomplete, no Service access, shown stale; "
            "the next run rescanned it")


@check("connectors", "people stay restricted in a merged snapshot, for every audience")
def _():
    import datetime as dt
    from countersign_core import scan_changed as sc
    from countersign_core import service_scan as scan
    project, folder, t0, on, filters, scanner = _changing("changed_identities")
    base = _named(scan.run_scan(scanner(t0), on, filters), "R1")
    snap = sc.run_changed(scanner(t0 + dt.timedelta(hours=2)), base, on, filters, full_every_hours=24)
    fresh = scan.run_scan(scanner(t0 + dt.timedelta(hours=2)), on, filters)
    patterns = scan.identity_patterns()
    for level in ("public", "internal", "confidential"):
        merged = scan.pieces(snap["result"], level, patterns)
        full = scan.pieces(fresh["result"], level, patterns)
        restricted = sorted((p, t) for p, t, lvl in merged if lvl == scan.RESTRICTED)
        assert restricted == sorted((p, t) for p, t, lvl in full if lvl == scan.RESTRICTED), \
            f"{level}: the merged snapshot restricts different values from a full scan"
        assert not [p for p, t, lvl in merged if lvl != scan.RESTRICTED and patterns.found_in(t)], \
            f"{level}: a value with a person inside is not restricted"
        assert all(lvl == scan.RESTRICTED for p, _, lvl in merged
                   if set(p.split("/")) & (scan.PERSON_LISTS | scan.PERSON_KEYS)), f"{level}: a person field isn't restricted"
    return (f"{len(restricted)} restricted values in the merged snapshot, the same as a full scan, "
            "for public, internal and confidential")


@check("connectors", "a top-level part Countersign doesn't know is kept but restricted for every audience, and never "
                     "printed")
def _():
    import contextlib
    import io
    import scan_service
    from countersign_core import scan_store
    from countersign_core import service_scan as scan
    project = _scan_project("unknown_part")
    planted = ("zz-unknown-part-value-qx3", "Quillon Marsh", "Plain words a model could read")

    class WithUnknownPart(scan.FixtureScanner):
        def scan_result(self, scan_id):
            result = super().scan_result(scan_id)
            result["somethingNew"] = [{"id": planted[0], "owner": {"name": planted[1]}, "note": planted[2], "n": 3}]
            result["anotherNewPart"] = planted[2]
            return result
    on = {o: True for o in scan.OPTIONS}
    filters = {f: True for f in scan.WORKSPACE_FILTERS}
    saved = scan.run_scan(WithUnknownPart(project.root / scan.FIXTURE_DIR), on, filters)
    assert "somethingNew" in saved["result"] and "anotherNewPart" in saved["result"], "the unknown part was dropped"
    scan_store.save(project, saved)
    back = scan_store.load(project, saved["run_id"])
    patterns = scan.identity_patterns()
    for level in ("public", "internal", "confidential"):
        unknown = [(p, lvl) for p, _, lvl in scan.pieces(back["result"], level, patterns)
                   if p.split("/")[0] not in scan.KNOWN_PARTS]
        assert len(unknown) == 4, f"{level}: not every value in the unknown parts was classified"
        assert all(lvl == scan.RESTRICTED for _, lvl in unknown), f"{level}: a value in an unknown part isn't restricted"
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        lines = scan_service.summary(back, project)
        lines += scan_service.identities_report(project, back["run_id"])
        lines += scan_service.compare_report(project, back["run_id"])[0]
    text = "\n".join(lines) + out.getvalue()
    for value in planted:
        assert value not in text, "a value from an unknown part was printed"
    assert "somethingNew" not in text and "anotherNewPart" not in text, "an unknown part's name was printed"
    return ("2 unknown parts kept through the scan and the store; their 4 text values restricted for public, internal "
            "and confidential; the summary, --identities and --compare-fixture print none of them")


@check("connectors", "a changed-only run never builds on the wrong scan: another tenant, adapter or format, other "
                     "options, or too old, and each fallback is a full scan with its reason")
def _():
    import datetime as dt
    from countersign_core import scan_changed as sc
    from countersign_core import service_scan as scan
    project, folder, t0, on, filters, scanner = _changing("changed_wrong_base")
    base = _named(scan.run_scan(scanner(t0), on, filters), "R1")
    key = base["tenant_key"]
    wrong = {"another tenant": {**base, "tenant_key": "0" * 12}, "another adapter": {**base, "adapter": "powerbi_admin_api"},
             "format 1": {**base, "scan_format": 1, "tenant_key": None},
             "no Microsoft time": {**base, "server_started_at": None}}
    for what, saved in wrong.items():
        assert sc.find_base([saved], "fixture", key) is None, f"a scan of {what} was used as the base"
    later = t0 + dt.timedelta(hours=2)
    cases = {"no base": (None, on, later, 24), "other options": (base, {**on, "artifact_users": False}, later, 24),
             "full scan due": (base, on, t0 + dt.timedelta(hours=24), 24),
             "too old": (base, on, t0 + dt.timedelta(days=29, hours=23), 720)}
    for what, (b, options, at, every) in cases.items():
        fx = scanner(at)
        snap = sc.run_changed(fx, b, options, filters, full_every_hours=every)
        assert snap["kind"] == "full" and snap["kind_reason"], f"{what}: not a full scan with a reason"
        assert not any(name == "modified" and len(args) > 2 for name, args in fx.calls), f"{what}: asked what changed"
    return f"{len(wrong)} wrong bases refused; {len(cases)} fallbacks ran full with their reason"


@check("connectors", "a workspace gone from the tenant leaves the merged snapshot, with the data sources only it used")
def _():
    import datetime as dt
    from countersign_core import scan_changed as sc
    from countersign_core import service_scan as scan
    project, folder, t0, on, filters, scanner = _changing("changed_removals")
    base = _named(scan.run_scan(scanner(t0), on, filters), "R1")
    gone = "00000000-0000-4000-8000-000000000103"
    modified = json.loads((folder / "modified.json").read_text(encoding="utf-8"))
    (folder / "modified.json").write_text(json.dumps([w for w in modified if w["id"] != gone]), encoding="utf-8")
    snap = sc.run_changed(scanner(t0 + dt.timedelta(hours=2)), base, on, filters, full_every_hours=24)
    assert gone not in [w["id"] for w in snap["result"]["workspaces"]] and gone not in snap["freshness"], \
        "a removed workspace stayed in the snapshot"

    def used(workspaces) -> set:
        return {u["datasourceInstanceId"] for w in workspaces for k in scan.ITEM_LISTS for i in w.get(k) or []
                for u in i.get("datasourceUsages") or []}
    only_it = used(w for w in base["result"]["workspaces"] if w["id"] == gone) - used(
        w for w in base["result"]["workspaces"] if w["id"] != gone)
    left = {d["datasourceId"] for d in snap["result"]["datasourceInstances"]}
    assert only_it and not (only_it & left), "a data source only the removed workspace used was kept"
    assert used(snap["result"]["workspaces"]) <= left, "a data source still in use was dropped"
    assert snap["changes"]["dropped"] == 1 and snap["counts"]["workspaces"] == len(base["result"]["workspaces"]) - 1
    return f"1 workspace dropped with the {len(only_it)} data sources only it used; {len(left)} still in use kept"


@check("connectors", "a merged snapshot's counts and content fingerprint equal a full scan's of the same tenant")
def _():
    import datetime as dt
    from countersign_core import scan_changed as sc
    from countersign_core import service_scan as scan
    project, folder, t0, on, filters, scanner = _changing("changed_fingerprint")
    base = _named(scan.run_scan(scanner(t0), on, filters), "R1")
    snap = sc.run_changed(scanner(t0 + dt.timedelta(hours=2)), base, on, filters, full_every_hours=24)
    fresh = scan.run_scan(scanner(t0 + dt.timedelta(hours=2)), on, filters)
    assert snap["kind"] == "changed", "the run wasn't changed-only"
    assert snap["counts"] == fresh["counts"], "merged counts differ from a full scan's"
    assert scan.content_fingerprint(snap) == scan.content_fingerprint(fresh), "the merged content differs"
    again = sc.run_changed(scanner(t0 + dt.timedelta(hours=3)), _named(snap, "R2"), on, filters, full_every_hours=24)
    assert scan.content_fingerprint(again) == scan.content_fingerprint(fresh), "a second merge moved the fingerprint"
    return f"counts and fingerprint {scan.content_fingerprint(snap)} match a full scan, twice in a row"


@check("connectors", "a live changed-only run takes its time from Microsoft's sign-in Date, never this computer's clock")
def _():
    import contextlib
    import datetime as dt
    import io
    import os
    from unittest import mock
    import scan_service
    from countersign_core import scan_store
    from countersign_core import service_scan as scan
    from countersign_core.project import ROOT_VARIABLE
    fp = _fake_powerbi()
    project = _scan_project("changed_microsoft_time")
    settings_edit.set_value(project.root / "governance" / "organization.yml", "adapters.service_scanner",
                            "powerbi_admin_api")
    local = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    first, second = local - dt.timedelta(hours=5), local - dt.timedelta(hours=3)   # Microsoft's clock, behind ours

    def run(*args, transport):
        with fp.network_blocked(), \
                mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root), "COUNTERSIGN_OFFLINE": "1"}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err := io.StringIO()):
            code = scan_service.main(list(args), transport=transport, env=fp.FAKE_ENV, clock=scan.SimulatedClock())
        assert code == 0, err.getvalue()
    run("--live", transport=fp.FakeTransport(server_time=first))
    fake = fp.FakeTransport(server_time=second)
    run("--changed", "--live", transport=fake)
    asked = [r.url for r in fake.requests if fp.FakeTransport.identify(r) == "modified"]
    since = (first - dt.timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S.0000000Z")
    assert fake.names()[0] == "token" and any(f"modifiedSince={since}" in u for u in asked), \
        "modifiedSince wasn't the base's Microsoft start time less 30 minutes"
    saved = [scan_store.load(project, r) for r in scan_store.runs(project)]
    changed = [s for s in saved if s["kind"] == "changed"]
    assert changed and changed[0]["server_started_at"] == scan.iso(second), "the run didn't save Microsoft's time"
    nodate = fp.FakeTransport(server_time=second + dt.timedelta(hours=1), date_header=False)
    run("--changed", "--live", transport=nodate)
    assert not any("modifiedSince" in r.url for r in nodate.requests), "modifiedSince was sent without Microsoft's time"
    return ("modifiedSince came from the base's Microsoft time (5 hours behind this computer); saved Microsoft's time; "
            "with no Date: a full scan, no modifiedSince")


# ---------------------------------------------------------------- service rules (Connectors C3)

_RULES_T0 = dt.datetime(2026, 12, 14, 10, 0, 0, tzinfo=dt.timezone.utc)


def _fresh_start() -> dt.datetime:
    """Two hours ago, by the real clock. For checks that save a scan or capture and then read it through something
    that uses the real clock (the Status screen, scan_service.py --rules): data stamped at _RULES_T0 would pass
    service_scan.full_scan_every_hours or tenant_capture.max_age_hours one day, and those checks would quietly look
    at "not checked" lines instead of the findings they mean to test."""
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0) - dt.timedelta(hours=2)


def _rules_fixture(started: "dt.datetime | None" = None, **options) -> dict:
    """The fixture tenant scanned at _RULES_T0, or at started."""
    from countersign_core import service_scan as scan
    started = started or _RULES_T0
    chosen = {o: options.get(o, True) for o in scan.OPTIONS}
    filters = {f: options.get(f, True) for f in scan.WORKSPACE_FILTERS}
    saved = scan.run_scan(scan.FixtureScanner(PROJECT_ROOT / scan.FIXTURE_DIR, now=lambda: started), chosen, filters)
    saved["run_id"] = started.strftime("%Y%m%dT%H%M%SZ") + "-fixture-abc123"
    return saved


def _all_would_pass(saved: dict) -> dict:
    """The fixture changed so every subject of every rule would pass: a role with one group member and an approved
    identity filter in every model, and only the owning group (see _rules_book) holding access to each workspace."""
    import copy
    out = copy.deepcopy(saved)
    for w in out["result"]["workspaces"]:
        w["users"] = [{"displayName": "Owners", "principalType": "Group", "groupUserAccessRight": "Admin"}]
        for d in w.get("datasets", []):
            d.update(tables=d.get("tables") or [{"name": "T", "source": [{"expression": "x"}]}],
                     roles=[{"name": "R", "members": [{"memberId": "g", "memberType": "Group"}],
                             "tablePermissions": [{"name": "T", "filterExpression": "[Upn] = USERPRINCIPALNAME()"}]}],
                     isEffectiveIdentityRolesRequired=True, users=[])
            d.pop("schemaRetrievalError", None)
    out["parts"]["dataset_schema"] = {"status": "present"}
    return out


def _rules_book():
    """The repo's rulebook with one owning team for every workspace, so R-078 can pass on _all_would_pass."""
    from dataclasses import replace
    from countersign_core import service_rules as sr
    return replace(sr.load_rulebook(_Project(PROJECT_ROOT)), owning_teams=((("*",), frozenset({"owners"})),))


@check("service rules", "a Service rule never passes when its access is missing, the data is stale or old, or the roles "
                        "can't be trusted")
def _():
    import copy
    from dataclasses import replace
    from countersign_core import service_rules as sr
    book = _rules_book()
    soon = _RULES_T0 + dt.timedelta(hours=1)
    good = _all_would_pass(_rules_fixture())
    assert all(f.status == PASSED for f in sr.evaluate(good, "fixture", book, soon).findings
               if f.rule_id in sr.RLS_RULES and f.result is not None), "test setup: the all-passing copy doesn't pass"

    def variant(change) -> dict:
        out = copy.deepcopy(good)
        change(out)
        return out

    def every_model(key, value):
        def change(s):
            for w in s["result"]["workspaces"]:
                for d in w.get("datasets", []):
                    if value is None:
                        d.pop(key, None)
                    else:
                        d[key] = value
        return change

    def stale(s):
        s["complete"] = False
        for f in s["freshness"].values():
            f.update(stale=True, reason="throttled")

    def no_users_list(s):
        for w in s["result"]["workspaces"]:
            w.pop("users", None)

    schema, users = tuple(sr.RLS_RULES), (sr.MEMBERS, sr.BYPASS)    # the RLS rules; R-079 and R-080 below
    cases = {   # name: (scan, adapter, now, rules that must not pass anywhere)
        "adapter none": (good, "none", soon, schema),
        "no scan": (None, "fixture", soon, schema),
        "incomplete scan": (variant(lambda s: s.update(complete=False, missing_workspaces=1)), "fixture", soon, schema),
        "schema part missing": (variant(lambda s: s["parts"].update(dataset_schema={"status": "missing"})), "fixture",
                                soon, schema),
        "users part missing": (variant(lambda s: s["parts"].update(artifact_users={"status": "missing"})), "fixture",
                               soon, users),
        "expressions part missing": (variant(lambda s: s["parts"].update(dataset_expressions={"status": "missing"})),
                                     "fixture", soon, (sr.FILTERS,)),
        "filter text not returned": (variant(lambda s: [p.pop("filterExpression") for w in s["result"]["workspaces"]
                                                        for d in w.get("datasets", []) for r in d["roles"]
                                                        for p in r["tablePermissions"]]), "fixture", soon, (sr.FILTERS,)),
        "filter text unreadable": (variant(lambda s: [p.update(filterExpression='[Upn] = "x') for w in s["result"]["workspaces"]
                                                      for d in w.get("datasets", []) for r in d["roles"]
                                                      for p in r["tablePermissions"]]), "fixture", soon, (sr.FILTERS,)),
        "schema retrieval error": (variant(every_model("schemaRetrievalError", "x")), "fixture", soon, schema),
        "no tables": (variant(every_model("tables", None)), "fixture", soon, schema),
        "schema may not be up to date": (variant(every_model("schemaMayNotBeUpToDate", True)), "fixture", soon, schema),
        "no users list": (variant(no_users_list), "fixture", soon, users),
        "stale workspaces": (variant(stale), "fixture", soon, schema),
        "access older than full_scan_every_hours": (good, "fixture", _RULES_T0 + dt.timedelta(hours=24), users),
    }
    book_no_team = replace(book, owning_teams=())
    cases_with_book = {"no owning team": (good, "fixture", soon, (sr.BYPASS,))}
    for flag in (True, None):
        cases[f"roles not listed, RLS flag {flag}"] = (
            variant(lambda s, flag=flag: (every_model("roles", None)(s), every_model(
                "isEffectiveIdentityRolesRequired", flag)(s))), "fixture", soon, schema)
    wrong = []
    runs = [(name, case, book) for name, case in cases.items()] + \
           [(name, case, book_no_team) for name, case in cases_with_book.items()]
    for name, (saved, adapter, now, must_not_pass), rulebook in runs:
        report = sr.evaluate(saved, adapter, rulebook, now)
        if report.overall.status == PASSED:
            wrong.append(f"{name}: the tenant passed")
        wrong += [f"{name}: {f.rule_id} passed on {f.subject}" for f in report.findings
                  if f.rule_id in must_not_pass and f.status == PASSED]
    assert not wrong, "; ".join(wrong)
    return f"{len(runs)} ways an RLS rule can't run, on a copy where every RLS rule would otherwise pass: none passed"


_LABEL_TOP = "zz-label-restricted"          # a made-up label ID, mapped to restricted in _workspaces_book


def _workspaces_would_pass(saved: dict) -> dict:
    """The fixture changed so R-081 and R-082 would pass everywhere (with _workspaces_book): one owning Admin group and
    one Viewer group per workspace, names that match, every model and report certified and labelled restricted, and
    every report reading a model in the scan."""
    import copy
    out = copy.deepcopy(saved)
    model_id = out["result"]["workspaces"][0]["datasets"][0]["id"]
    for wi, w in enumerate(out["result"]["workspaces"]):
        w["name"] = f"Team {wi} - Reports"
        w["users"] = [{"displayName": "Owners", "principalType": "Group", "groupUserAccessRight": "Admin"},
                      {"displayName": "Readers", "principalType": "Group", "groupUserAccessRight": "Viewer"}]
        for item in [*w.get("datasets", []), *w.get("reports", [])]:
            item.update(endorsementDetails={"endorsement": "Certified"}, sensitivityLabel={"labelId": _LABEL_TOP})
        for r in w.get("reports", []):
            if r.get("datasetId"):
                r.update(datasetId=model_id)
                r.pop("datasetWorkspaceId", None)
    return out


def _workspaces_book():
    from dataclasses import replace
    from countersign_core import service_rules as sr
    return replace(sr.load_rulebook(_Project(PROJECT_ROOT)), owning_teams=((("*",), frozenset({"owners"})),),
                   required_in=("*",), labels={_LABEL_TOP: "restricted"})


def _workspace_and_report_cases(variant, good, book) -> dict:
    """R-081 and R-082 cases for the check above: (scan, adapter, rulebook, now offset in hours, rules that must not
    pass anywhere)."""
    from dataclasses import replace
    from countersign_core import service_rules as sr
    every = (*sr.WORKSPACE_RULES, *sr.REPORT_RULES)
    users, lineage = (sr.ADMINS, sr.ROLES), (sr.SEPARATION, sr.LABEL, sr.SOURCE_MODEL)

    def stale(s):
        s["complete"] = False
        for f in s["freshness"].values():
            f.update(stale=True, reason="throttled")

    def reports(change_one, with_model_only=True):
        def change(s):
            for w in s["result"]["workspaces"]:
                for r in w.get("reports", []):
                    if r.get("datasetId") or not with_model_only:
                        change_one(r)
        return change

    def models(change_one):
        def change(s):
            for w in s["result"]["workspaces"]:
                for d in w.get("datasets", []):
                    change_one(d)
        return change

    return {
        "workspaces: adapter none": (good, "none", book, 1, every),
        "workspaces: no scan": (None, "fixture", book, 1, every),
        "workspaces: incomplete scan": (variant(lambda s: s.update(complete=False, missing_workspaces=1)), "fixture",
                                        book, 1, every),
        "workspaces: users part missing": (variant(lambda s: s["parts"].update(artifact_users={"status": "missing"})),
                                           "fixture", book, 1, users),
        "workspaces: no users list": (variant(lambda s: [w.pop("users") for w in s["result"]["workspaces"]]),
                                      "fixture", book, 1, users),
        "workspaces: access older than full_scan_every_hours": (good, "fixture", book, 24, users),
        "workspaces: lineage part missing": (variant(lambda s: s["parts"].update(lineage={"status": "missing"})),
                                             "fixture", book, 1, lineage),
        "workspaces: stale workspaces": (variant(stale), "fixture", book, 1, every),
        "reports: no owning team": (good, "fixture", replace(book, owning_teams=()), 1, (sr.OWNER,)),
        "reports: unknown report endorsement": (variant(reports(lambda r: r.update(
            endorsementDetails={"endorsement": "Gold"}), with_model_only=False)), "fixture", book, 1,
                                                (sr.REPORT_ENDORSEMENT,)),
        "reports: unknown model endorsement": (variant(models(lambda d: d.update(
            endorsementDetails={"endorsement": "Gold"}))), "fixture", book, 1, (sr.SOURCE_MODEL,)),
        "reports: model in a workspace not scanned": (variant(reports(lambda r: r.update(
            datasetId="x-model", datasetWorkspaceId="x-workspace"))), "fixture", book, 1, (sr.SOURCE_MODEL,)),
        "reports: model not in the scan": (variant(reports(lambda r: r.update(datasetId="x-model"))), "fixture", book,
                                           1, (sr.SOURCE_MODEL,)),
    }


def _sources_would_pass(saved: dict) -> dict:
    """The fixture changed so R-079 and R-080 would pass everywhere (with _sources_book): every model certified, and
    every data source on a production server, none in personal storage."""
    import copy
    out = copy.deepcopy(saved)
    for w in out["result"]["workspaces"]:
        for d in w.get("datasets", []):
            d["endorsementDetails"] = {"endorsement": "Certified"}
    for i, instance in enumerate(out["result"]["datasourceInstances"]):
        instance.update(datasourceType="Sql", connectionDetails={"server": f"sql0{i}.contoso.example", "database": "DW"})
    return out


def _sources_book():
    from dataclasses import replace
    from countersign_core import service_rules as sr
    return replace(sr.load_rulebook(_Project(PROJECT_ROOT)),
                   environments=(("production", ({"server": "sql0?.contoso.example"},)),))


@check("service rules", "a data source, certified model, workspace or report rule never passes when the scan can't show "
                        "it, the data is stale or old, there is no environment map or owning team, or an endorsement "
                        "or model is unknown")
def _():
    import copy
    from dataclasses import replace
    from countersign_core import service_rules as sr
    book = _sources_book()
    soon = _RULES_T0 + dt.timedelta(hours=1)
    good = _sources_would_pass(_rules_fixture())
    target = (sr.ENVIRONMENT, sr.PRODUCTION_ONLY)
    found = [f for f in sr.evaluate(good, "fixture", book, soon).findings if f.rule_id in target]
    assert found and all(f.status == PASSED for f in found), "test setup: the all-passing copy doesn't pass"

    def variant(change) -> dict:
        out = copy.deepcopy(good)
        change(out)
        return out

    def every_model(change_one):
        def change(s):
            for w in s["result"]["workspaces"]:
                for d in w.get("datasets", []):
                    change_one(d)
        return change

    def stale(s):
        s["complete"] = False
        for f in s["freshness"].values():
            f.update(stale=True, reason="throttled")

    both, prod = target, (sr.PRODUCTION_ONLY,)
    cases = {   # name: (scan, adapter, rulebook, rules that must not pass anywhere)
        "adapter none": (good, "none", book, both),
        "no scan": (None, "fixture", book, both),
        "incomplete scan": (variant(lambda s: s.update(complete=False, missing_workspaces=1)), "fixture", book, both),
        "datasource_details part missing": (variant(lambda s: s["parts"].update(
            datasource_details={"status": "missing"})), "fixture", book, both),
        "lineage part missing": (variant(lambda s: s["parts"].update(lineage={"status": "missing"})), "fixture", book,
                                 prod),
        "stale workspaces": (variant(stale), "fixture", book, both),
        "no environment map": (good, "fixture", replace(book, environments=()), both),
        "unknown endorsement": (variant(every_model(lambda d: d.update(endorsementDetails={"endorsement": "Gold"}))),
                                "fixture", book, prod),
        "no data sources listed": (variant(every_model(lambda d: d.update(datasourceUsages=[], upstreamDataflows=[]))),
                                   "fixture", book, prod),
        "data source not described": (variant(every_model(lambda d: d.update(
            datasourceUsages=[{"datasourceInstanceId": "not-in-the-scan"}]))), "fixture", book, prod),
        "upstream semantic model": (variant(every_model(lambda d: d.update(
            upstreamDatasets=[{"targetDatasetId": "x"}]))), "fixture", book, prod),
        "upstream dataflow not in the scan": (variant(every_model(lambda d: d.update(
            upstreamDataflows=[{"targetDataflowId": "x"}]))), "fixture", book, prod),
        "misconfigured data source": (variant(every_model(lambda d: d.update(
            misconfiguredDatasourceUsages=[{"datasourceInstanceId": "x"}]))), "fixture", book, prod),
    }
    runs = [(name, saved, adapter, rulebook, 1, must_not_pass)
            for name, (saved, adapter, rulebook, must_not_pass) in cases.items()]

    w_book = _workspaces_book()
    w_good = _workspaces_would_pass(_rules_fixture())
    w_rules = (*sr.WORKSPACE_RULES, *sr.REPORT_RULES)
    w_found = [f for f in sr.evaluate(w_good, "fixture", w_book, soon).findings if f.rule_id in w_rules]
    assert all(f.status == PASSED for f in w_found if f.rule_id != sr.VISUALS and f.result is not None) and \
        sum(1 for f in w_found if f.status == PASSED) > 20, "test setup: the workspace all-passing copy doesn't pass"

    def w_variant(change) -> dict:
        out = copy.deepcopy(w_good)
        change(out)
        return out
    runs += [(name, *case) for name, case in _workspace_and_report_cases(w_variant, w_good, w_book).items()]

    wrong = []
    for name, saved, adapter, rulebook, hours, must_not_pass in runs:
        report = sr.evaluate(saved, adapter, rulebook, _RULES_T0 + dt.timedelta(hours=hours))
        if report.overall.status == PASSED:
            wrong.append(f"{name}: the tenant passed")
        wrong += [f"{name}: {f.rule_id} passed on {f.subject}" for f in report.findings
                  if f.rule_id in must_not_pass and f.status == PASSED]
    assert not wrong, "; ".join(wrong)
    return (f"{len(runs)} ways R-079 to R-082 can't judge, on copies where each would otherwise pass "
            f"({len(found) + len(w_found)} results): none passed")


@check("service rules", "the rulebook can't mark everything production, hide a missing map or switch a rule off by "
                        "stealth")
def _():
    from countersign_core import service_rules as sr
    from countersign_core.settings import settings_problems
    project = _scan_project("rules_environments")
    settings = project.root / "governance" / "organization.yml"
    original = settings.read_bytes()
    c = "service_rules.connections."
    refused = {
        "a production source of only wildcards": (c + "environments", [{"name": "production",
                                                                        "sources": [{"server": "*", "path": "?*"}]}]),
        "a production source naming only a database": (c + "environments", [{"name": "production",
                                                                              "sources": [{"database": "DW"}]}]),
        "a source of type alone": (c + "environments", [{"name": "test", "sources": [{"type": "Sql"}]}]),
        "no production environment": (c + "production", []),
        "production naming an environment not in the map": (c + "production", ["everything"]),
        "R-080 without Certified": (c + "production_only.endorsements_checked", ["Promoted"]),
        "no admins needed": ("service_rules.workspaces.admins.min_admins", 0),
        "a naming pattern of only wildcards": ("service_rules.workspaces.naming.patterns", ["*"]),
        "reports on confidential models needing no label": ("service_rules.reports.label.levels_needing_label",
                                                            ["restricted"]),
    }
    wrong = []
    for name, (dotted, value) in refused.items():
        settings.write_bytes(original)
        settings_edit.set_value(settings, dotted, value)
        if not [p for p in settings_problems(settings, project) if p.startswith(dotted.rsplit(".", 1)[0])]:
            wrong.append(f"{name} was accepted")
    settings.write_bytes(original)
    settings_edit.set_value(settings, c + "environments", [])
    assert not settings_problems(settings, project), "test setup: an empty map should be a valid setting"
    report = sr.evaluate(_rules_fixture(), "fixture", sr.load_rulebook(project), _RULES_T0 + dt.timedelta(hours=1))
    passed = [f.subject for f in report.findings if f.rule_id in (sr.ENVIRONMENT, sr.PRODUCTION_ONLY)
              and f.status == PASSED]
    if passed:
        wrong.append(f"with no environment map, {len(passed)} results passed")
    assert not wrong, "; ".join(wrong)
    return (f"{len(refused)} loose settings refused; with no map, R-079 and R-080 show not checked or failed, never "
            "passed")


@check("service rules", "a data source finding never shows a path, a URL past its host or a person, and one source has "
                        "one key")
def _():
    import contextlib
    import io
    import os
    from unittest import mock
    import scan_service
    from countersign_core import scan_store
    from countersign_core import service_rules as sr
    from countersign_core import source_key
    from countersign_core import status
    from countersign_core.project import ROOT_VARIABLE
    plant = "zzplantedsource"
    project = _scan_project("rules_sources")
    address = plant + "-source" + "@" + "contoso.example"
    planted = [
        {"datasourceType": "Web", "connectionDetails": {
            "url": f"https://contoso-my.sharepoint.example/personal/{plant}_contoso_example/Documents/x.csv"}},
        {"datasourceType": "File", "connectionDetails": {"path": r"\\files.contoso.example\home" + "\\" + plant + r"\x.csv"}},
        {"datasourceType": "Sql", "connectionDetails": {"server": address, "database": "DW"}},
        {"datasourceType": "Sql", "connectionDetails": {"server": "sql01.contoso.example", "database": address}},
        {"datasourceType": "Web", "connectionDetails": {"url": f"https://api.contoso.example/{plant}/data?key={plant}"}},
        {"datasourceType": "File", "connectionDetails": {"path": "D:\\" + plant + "\\x.csv"}},
    ]
    saved = _rules_fixture(started=_fresh_start())          # read below with the real clock
    patterns = sr.load_rulebook(project).patterns
    wrong = []
    for i, instance in enumerate(planted):
        ref = source_key.source_of(instance, patterns)
        if plant in ref.shown.lower():
            wrong.append(f"planted source {i} showed its value")
        if i < 4 and not ref.restricted:
            wrong.append(f"planted source {i} wasn't restricted")
        instance["datasourceId"] = f"00000000-0000-4000-8000-0000000007{90 + i}"
        saved["result"]["datasourceInstances"].append(instance)
        saved["result"]["workspaces"][0]["datasets"][0]["datasourceUsages"].append(
            {"datasourceInstanceId": instance["datasourceId"]})
    scan_store.save(project, saved)
    shown = {}
    with mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root), "COUNTERSIGN_OFFLINE": "1"}):
        for args in (["--rules"], ["--rules", "--where"]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = scan_service.main(args)
            assert code == 0, f"scan_service.py {' '.join(args)} exited {code}"
            shown[f"scan_service.py {' '.join(args)}"] = out.getvalue()
        shown["the Status screen's Service rules section"] = json.dumps(status._service_rules(project).__dict__,
                                                                        default=str)
    wrong += [f"a planted value showed in {where}" for where, text in shown.items() if plant in text.lower()]
    a = source_key.source_of({"datasourceType": "Sql", "connectionDetails": {"server": "tcp:SQL01.Contoso.Example,1433",
                                                                             "database": "FinanceDW"}}, patterns)
    b = source_key.source_of({"datasourceType": "sql", "connectionDetails": {"server": "sql01.contoso.example",
                                                                             "database": "financedw"}}, patterns)
    if a.key != b.key:
        wrong.append("two spellings of one source got different keys")
    assert not wrong, "; ".join(wrong)
    return (f"{len(planted)} planted data sources (OneDrive, home share, addresses, a URL path and query, a local drive): "
            f"none showed in {len(shown)} outputs; two spellings of one source share a key")


@check("service rules", "a Service rule switched off in the rulebook never passes")
def _():
    from dataclasses import replace
    from countersign_core import service_rules as sr
    book = _rules_book()
    soon = _RULES_T0 + dt.timedelta(hours=1)
    good = _all_would_pass(_rules_fixture())
    checked = 0
    for rule in sr.RULE_ORDER:
        off = replace(book, enabled={**book.enabled, rule: False})
        for saved in (good, _rules_fixture()):
            found = [f for f in sr.evaluate(saved, "fixture", off, soon).findings if f.rule_id == rule]
            assert found, f"{rule}: nothing was reported when switched off"
            want = ("not_built",) if rule in sr.RESERVED else ("switched_off",)   # reserved: never runs
            for f in found:
                assert f.status == NOT_CHECKED and f.codes == want, f"{rule} on {f.subject}: {f.status}"
                checked += 1
    return f"{len(sr.RULE_ORDER)} rules switched off one at a time: {checked} results, all not checked"


@check("service rules", "Service rule findings never reach the ledger")
def _():
    import shutil
    from countersign_core import scan_store
    from countersign_core import service_rules as sr
    source = (SCRIPTS / "countersign_core" / "service_rules.py").read_text(encoding="utf-8")
    imported = {n.module or "" for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ImportFrom)} | {
        a.name for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Import) for a in n.names}
    banned = {"ledger", "ledger_store", "signing", "snapshots", "ai_gateway", "draft_metric", "draft_model", "draft_catalog",
              "mcp_server"}
    found = sorted(m for m in imported if m.split(".")[-1] in banned)
    assert not found, f"service_rules.py imports {', '.join(found)}"
    project = _scan_project("rules_ledger")
    ledger = PROJECT_ROOT / "governance" / "signoffs.jsonl"
    target = project.root / "governance" / "signoffs.jsonl"
    shutil.copy2(ledger, target)
    before = target.read_bytes()
    scan_store.save(project, _rules_fixture())
    report = sr.run(project, now=_RULES_T0 + dt.timedelta(hours=1))
    assert report.findings, "test setup: the rules found nothing"
    assert target.read_bytes() == before, "running the Service rules changed the ledger"
    assert not (project.root / "governance" / "signed").exists(), "running the Service rules wrote a snapshot"
    return (f"service_rules.py imports nothing that writes the ledger or reaches AI; {len(report.findings)} findings "
            "left the ledger's bytes unchanged")


_PLANT = "zzplanted"     # in every person value planted below; built without an address in this file


def _planted_scan() -> dict:
    """The fixture tenant scanned now, with a distinctive person in every place a person can sit: workspace and model
    users (names, addresses, IDs), role members, a group outside the owning team, and filter text."""
    from countersign_core import service_scan as scan
    saved = scan.run_scan(scan.FixtureScanner(PROJECT_ROOT / scan.FIXTURE_DIR),
                          {o: True for o in scan.OPTIONS}, {f: True for f in scan.WORKSPACE_FILTERS})
    address = _PLANT + "-person" + "@" + "contoso.example"

    def person(i, kind="User", **more):
        return {"displayName": f"{_PLANT} Person {i}", "emailAddress": address, "identifier": address,
                "graphId": f"{_PLANT}-graph-{i}", "principalType": kind, **more}
    for wi, w in enumerate(saved["result"]["workspaces"]):
        w["users"] = (w.get("users") or []) + [
            person(wi, groupUserAccessRight="Admin"), person(wi + 10, userType="Guest", groupUserAccessRight="Member"),
            person(wi + 20, kind="Group", groupUserAccessRight="Contributor")]
        for d in w.get("datasets", []):
            d["users"] = (d.get("users") or []) + [person(wi + 30, datasetUserAccessRight="ReadWrite")]
            for r in d.get("roles") or []:
                r["members"] = (r.get("members") or []) + [
                    {"memberName": f"{_PLANT} Member", "memberId": f"{_PLANT}-member", "memberType": "User",
                     "identityProvider": "AzureAD"}]
                r["tablePermissions"] = (r.get("tablePermissions") or []) + [
                    {"name": "Orders", "filterExpression": f'[Rep] = "{address}" || [Owner] = "{_PLANT}"'}]
    return saved


@check("service rules", "no Service rule finding names a person")
def _():
    import contextlib
    import io
    import os
    from unittest import mock
    import ai_exposure_report
    import scan_service
    from countersign_core import scan_store
    from countersign_core import service_rules as sr
    from countersign_core import status
    from countersign_core.project import ROOT_VARIABLE
    project = _scan_project("rules_people")
    scan_store.save(project, _planted_scan())
    shown = {}
    with mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root), "COUNTERSIGN_OFFLINE": "1"}):
        for args in (["--rules"], ["--rules", "--where"]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = scan_service.main(args)
            assert code == 0, f"scan_service.py {' '.join(args)} exited {code}"
            shown[f"scan_service.py {' '.join(args)}"] = out.getvalue()
        section = status._service_rules(project)
        assert section.problem is None and section.failed, "test setup: the Status section found nothing"
        shown["the Status screen's Service rules section"] = json.dumps(section.__dict__, default=str)
        shown["the exposure report's Service scan section"] = "\n".join(ai_exposure_report.service_scan_section([]))
    report = sr.run(project)
    assert report.of(sr.BYPASS) and any(f.status == FAILED for f in report.findings if f.rule_id == sr.FILTERS), \
        "test setup: the planted people weren't found"
    shown["the findings"] = "\n".join(line for f in report.findings for line in f.lines())
    for name in ("governance/report.json", "governance/ai_exposure_report.md", "governance/ai_gateway_log.jsonl"):
        if (PROJECT_ROOT / name).exists():
            shown[name] = (PROJECT_ROOT / name).read_text(encoding="utf-8")
    leaks = [where for where, text in shown.items() if _PLANT in text.lower()]
    assert not leaks, f"a planted person showed in: {', '.join(leaks)}"
    return (f"people planted in every place a scan holds one; none showed in {len(shown)} outputs "
            f"({len(report.findings)} findings)")


@check("service rules", "no workspace or report finding names a group, a group ID or a report's creator")
def _():
    import contextlib
    import io
    import os
    from unittest import mock
    import scan_service
    from countersign_core import scan_store
    from countersign_core import service_rules as sr
    from countersign_core import status
    from countersign_core.project import ROOT_VARIABLE
    group, graph = "Planted Group Name", "00000000-0000-4000-8000-00000000beef"
    creator = "zzplantedcreator" + "@" + "contoso.example"
    marks = (group.lower(), graph, "zzplantedcreator")
    project = _scan_project("rules_workspace_people")
    start = _fresh_start()                                  # read below with the real clock
    saved = _rules_fixture(started=start)
    for w in saved["result"]["workspaces"]:
        w["users"] = (w.get("users") or []) + [
            {"displayName": group, "graphId": graph, "identifier": graph, "principalType": "Group",
             "groupUserAccessRight": right} for right in ("Admin", "Contributor", "Viewer")]
        for r in w.get("reports", []):
            r.update(createdBy=creator, modifiedBy=creator, createdById=graph, modifiedById=graph)
        for d in w.get("datasets", []):
            if d.get("endorsementDetails"):
                d["endorsementDetails"]["certifiedBy"] = creator
    saved["result"]["workspaces"][0]["reports"][0]["name"] = f"Report by {creator}"
    scan_store.save(project, saved)
    shown = {}
    with mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root), "COUNTERSIGN_OFFLINE": "1"}):
        for args in (["--rules"], ["--rules", "--where"]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = scan_service.main(args)
            assert code == 0, f"scan_service.py {' '.join(args)} exited {code}"
            shown[f"scan_service.py {' '.join(args)}"] = out.getvalue()
        section = status._service_rules(project)
        assert section.problem is None, f"test setup: {section.problem}"
        shown["the Status screen's Service rules section"] = json.dumps(section.__dict__, default=str)
    report = sr.run(project, now=start + dt.timedelta(hours=1))
    assert any(f.rule_id == sr.ROLES and f.status == FAILED for f in report.findings), \
        "test setup: the planted group wasn't found"
    shown["the findings"] = "\n".join(line for f in report.findings for line in f.lines())
    for name in ("governance/report.json", "governance/ai_exposure_report.md", "governance/ai_gateway_log.jsonl"):
        if (PROJECT_ROOT / name).exists():
            shown[name] = (PROJECT_ROOT / name).read_text(encoding="utf-8")
    leaks = [where for where, text in shown.items() for mark in marks if mark in text.lower()]
    assert not leaks, f"a planted group, ID or creator showed in: {', '.join(sorted(set(leaks)))}"
    return (f"a group (name and graph ID) planted as Admin, Contributor and Viewer in every workspace, and a creator on "
            f"every report: none showed in {len(shown)} outputs ({len(report.findings)} findings)")


@check("service rules", "the reserved visual checks stay reserved: they can't be switched on and always show not checked")
def _():
    from dataclasses import replace
    from countersign_core import service_rules as sr
    from countersign_core.settings import settings_problems
    project = _scan_project("rules_visuals")
    settings = project.root / "governance" / "organization.yml"
    settings_edit.set_value(settings, "service_rules.reports.visuals.enabled", True)
    refused = [p for p in settings_problems(settings, project) if p.startswith("service_rules.reports.visuals")]
    assert refused, "service_rules.reports.visuals.enabled: true was accepted"
    book = _workspaces_book()
    soon = _RULES_T0 + dt.timedelta(hours=1)
    seen = 0
    for saved in (_rules_fixture(), _workspaces_would_pass(_rules_fixture())):
        for rulebook in (book, replace(book, enabled={**book.enabled, sr.VISUALS: True})):
            found = sr.evaluate(saved, "fixture", rulebook, soon).of(sr.VISUALS)
            assert len(found) == 1 and found[0].status == NOT_CHECKED, \
                f"the visuals line was {[f.status for f in found]}"
            seen += 1
    return f"visuals.enabled: true refused; the visuals line showed not checked in all {seen} runs, even forced on"


@check("service rules", "Service rule findings never reach AI")
def _():
    import mcp_server
    from countersign_core import scan_store
    from countersign_core import service_rules as sr
    ai_side = ("ai_gateway.py", "mcp_server.py", "draft_metric.py", "draft_model.py", "draft_catalog.py")
    for name in ai_side:
        tree = ast.parse((SCRIPTS / name).read_text(encoding="utf-8"))
        modules = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
            a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        found = sorted(m for m in modules if m.split(".")[-1] in ("service_rules", "scan_store", "service_scan"))
        assert not found, f"{name} imports {', '.join(found)}"
    tools = {t.name for t in asyncio.run(mcp_server.server.list_tools())}
    expected = {"get_draft_context", "get_metric", "list_dimensions", "list_metrics", "submit_metric_draft"}
    assert tools == expected, f"the MCP tools changed: {sorted(tools ^ expected)}"
    log = PROJECT_ROOT / "governance" / "ai_gateway_log.jsonl"
    before = log.read_bytes() if log.exists() else None
    project = _scan_project("rules_ai")
    scan_store.save(project, _rules_fixture())
    report = sr.run(project, now=_RULES_T0 + dt.timedelta(hours=1))
    assert report.findings, "test setup: the rules found nothing"
    after = log.read_bytes() if log.exists() else None
    assert before == after, "running the Service rules wrote to the AI audit log"
    return (f"{', '.join(ai_side)} import nothing from the scan or the rules; the {len(tools)} MCP tools are "
            f"unchanged; {len(report.findings)} findings left the audit log unchanged")


def _rules_capture(started: "dt.datetime | None" = None) -> dict:
    """The fixture tenant capture (C4b), taken at _RULES_T0."""
    from countersign_core import service_scan as scan
    from countersign_core import tenant_capture as tc
    started = started or _RULES_T0
    saved = tc.run_capture(tc.FixtureTenant(PROJECT_ROOT / tc.FIXTURE_TENANT_DIR), {p: True for p in tc.PARTS},
                           max_pages=50, max_app_user_calls=100, patterns=scan.identity_patterns(), started=started)
    saved["run_id"], saved["server_started_at"] = "20261214T100000Z-fixture-def456", scan.iso(started)
    return saved


def _rules_tenant(capture: dict | None = None, baseline: "dict | None | str" = "fixture", **more):
    from countersign_core import tenant_rules as tr
    base = tr.read_baseline(PROJECT_ROOT / tr.FIXTURE_BASELINE) if baseline == "fixture" else baseline
    return tr.TenantInput(more.pop("adapter", "fixture"), _rules_capture() if capture is None else capture, base,
                          **more)


@check("service rules", "the fixture tenant gives exactly the results in expected_rules.json")
def _():
    from countersign_core import service_rules as sr
    book = sr.load_rulebook(_Project(PROJECT_ROOT))
    saved = _rules_fixture()
    assert sr.matches_fixture_defaults(saved), "test setup: the fixture scan doesn't use the default options"
    capture = _rules_capture()
    assert sr.capture_matches_fixture_defaults(capture), "test setup: the fixture capture doesn't ask for every part"
    report = sr.evaluate(saved, "fixture", book, _RULES_T0 + dt.timedelta(hours=1), _rules_tenant(capture))
    expected = sr.load_expected(PROJECT_ROOT)
    problems = sr.differences(report, expected)
    assert not problems, "; ".join(problems[:5])
    rows = expected["rows"]
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in (PASSED, FAILED, NOT_CHECKED, sr.NOTHING)}
    return (f"{len(rows)} rows match ({counts[PASSED]} passed, {counts[FAILED]} failed, "
            f"{counts[NOT_CHECKED]} not checked, {counts[sr.NOTHING]} nothing to check)")


@check("service rules", "the tenant settings rules never pass without a capture, its tenant settings part, a fresh "
                        "capture, a baseline of the same tenant or a setting the tenant returns")
def _():
    import copy
    from dataclasses import replace
    from countersign_core import rules as rules_core
    from countersign_core import service_rules as sr
    from countersign_core import tenant_rules as tr
    book = sr.load_rulebook(_Project(PROJECT_ROOT))
    soon = _RULES_T0 + dt.timedelta(hours=1)
    good = _rules_capture()

    def changed(change) -> dict:
        out = copy.deepcopy(good)
        change(out)
        return out

    def drop_part(s, reason):
        s["parts"]["tenant_settings"] = {"state": "missing", "reason": reason}
        s["data"].pop("tenant_settings")

    def partial(s):
        s["parts"]["tenant_settings"] = {"state": "partial", "pages": 50, "reason": "stopped after 50 pages"}
        s["data"]["tenant_settings"] = s["data"]["tenant_settings"][1:]

    late = _RULES_T0 + dt.timedelta(hours=book.tenant.max_age_hours + 2)
    cases = {   # label -> (input, now, rule, the code every row of that rule must carry or None, any row not passed)
        "adapter none": (tr.TenantInput("none"), soon, None, "no_adapter"),
        "no capture": (tr.TenantInput("fixture"), soon, None, "no_capture"),
        "part missing": (_rules_tenant(changed(lambda s: drop_part(s, "403 on tenantSettings"))), soon, None,
                         "part_missing"),
        "part not requested": (_rules_tenant(changed(lambda s: drop_part(s, "not requested (tenant_capture."
                                                                            "tenant_settings is false)"))), soon, None,
                               "part_not_requested"),
        "capture too old": (_rules_tenant(good), late, None, "capture_old"),
        "capture time unknown": (_rules_tenant(changed(lambda s: s.update(server_started_at=None, started_at="?"))),
                                 soon, None, "capture_time_unknown"),
        "no baseline": (_rules_tenant(good, None), soon, sr.TENANT_BASELINE, "no_baseline"),
        "another tenant's baseline": (_rules_tenant(good, {**tr.read_baseline(PROJECT_ROOT / tr.FIXTURE_BASELINE),
                                                           "tenant_key": "000000000000"}), soon, sr.TENANT_BASELINE,
                                      "baseline_other_tenant"),
        "unreadable baseline": (_rules_tenant(good, None, baseline_problem="not valid JSON"), soon,
                                sr.TENANT_BASELINE, "baseline_unreadable"),
    }
    checked = 0
    for label, (inp, now, only, code) in cases.items():
        report = sr.evaluate(None, "fixture", book, now, inp)
        found = [f for f in report.findings if f.rule_id in sr.TENANT_SETTINGS_RULES
                 and (only is None or f.rule_id == only)]
        assert found, f"{label}: no tenant settings result"
        for f in found:
            assert f.status == NOT_CHECKED and f.codes == (code,), f"{label}: {f.rule_id} {f.status} {f.codes}"
            checked += 1
    report = sr.evaluate(None, "fixture", book, soon, _rules_tenant(changed(partial)))
    lacking = [f for f in report.findings if f.rule_id in sr.TENANT_SETTINGS_RULES and "part_partial" in f.codes]
    assert len(lacking) == 2 and all(f.status == NOT_CHECKED for f in lacking), \
        "a partial part: the setting it lacks and the removed count must be not checked"
    missing = replace(book, tenant=replace(book.tenant, expected=(tr.Expectation("NotARealSetting", False),)))
    f = next(f for f in sr.evaluate(None, "fixture", missing, soon, _rules_tenant(good)).findings
             if f.rule_id == sr.TENANT_SETTINGS)
    assert f.status == NOT_CHECKED and f.codes == ("setting_not_returned",), "a setting the tenant doesn't return passed"
    empty = replace(book, tenant=replace(book.tenant, expected=()))
    report = sr.evaluate(None, "fixture", empty, soon, _rules_tenant(good))
    assert not report.of(sr.TENANT_SETTINGS) and "nothing to check" in sr.rule_line(report, sr.TENANT_SETTINGS), \
        "an empty rulebook must show nothing to check"
    assert report.overall.status != rules_core.PASSED or not report.findings, "test setup"
    return (f"{len(cases)} ways the capture or baseline can't be used: {checked} results, all not checked; a partial "
            "part, a setting the tenant doesn't return and an empty rulebook never pass either")


@check("service rules", "no tenant settings finding names a security group, a group ID or a restricted setting value")
def _():
    import contextlib
    import copy
    import io
    import os
    from unittest import mock
    import ai_exposure_report
    import scan_service
    from countersign_core import status
    from countersign_core import tenant_capture as tc
    from countersign_core import tenant_rules as tr
    from countersign_core.project import ROOT_VARIABLE
    group, group_id = "Planted Group Name", "00000000-0000-4000-8000-00000000beef"
    texts = ("planted free text value", "https://planted.contoso.example/x", "planted-mail-group" + "@contoso.example")
    project = _scan_project("tenant_rules_planted")
    settings_edit.set_value(project.settings, "adapters.service_scanner", "powerbi_admin_api")

    def save(record: dict) -> str:
        record = copy.deepcopy(record)
        record.update(adapter="powerbi_admin_api", stand_in=False, tenant_key="a1b2c3d4e5f6")
        record.pop("run_id", None)
        tc.save(project, record)
        return record["run_id"]

    def plant(s, extra_group: bool):
        for setting in s["data"]["tenant_settings"]:
            groups = setting.setdefault("enabledSecurityGroups", [])
            if extra_group:
                groups.append({"graphId": group_id, "name": group})
            setting.setdefault("excludedSecurityGroups", []).append({"graphId": group_id, "name": group})
            setting["properties"] = (setting.get("properties") or []) + [
                {"name": "PlantedText", "type": "FreeText", "value": texts[0] + (" 2" if extra_group else "")},
                {"name": "PlantedUrl", "type": "Url", "value": texts[1] + ("/2" if extra_group else "")},
                {"name": "PlantedMail", "type": "MailEnabledSecurityGroup", "value": texts[2]}]
    start = _fresh_start()                                  # read below with the real clock
    then = _rules_capture(start)
    plant(then, False)
    now = _rules_capture(start + dt.timedelta(hours=1))
    plant(now, True)
    first = save(then)
    tr.set_baseline(project, first, "powerbi_admin_api")
    second = save(now)
    shown = {}
    with mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root), "COUNTERSIGN_OFFLINE": "1"}):
        for args in (["--rules"], ["--rules", "--where"], ["--rules", "--tenant-run", second[-6:]],
                     ["--tenant", "--set-baseline", first], ["--tenant", "--show", second]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = scan_service.main(args)
            assert code == 0, f"scan_service.py {' '.join(args)} exited {code}"
            shown[f"scan_service.py {' '.join(args)}"] = out.getvalue()
        section = status._service_rules(project)
        assert section.problem is None and section.failed, "test setup: the Status section found nothing"
        shown["the Status screen's Service rules section"] = json.dumps(section.__dict__, default=str)
        shown["the exposure report's Service scan section"] = "\n".join(ai_exposure_report.service_scan_section([]))
    from countersign_core import service_rules as sr
    report = sr.run(project, tenant_run=second)
    failed = [f for f in report.findings if f.rule_id == sr.TENANT_BASELINE and f.status == FAILED]
    assert failed, "test setup: the planted changes weren't found"
    shown["the findings"] = "\n".join(line for f in report.findings for line in f.lines() + list(f.notes))
    shown["the expected-results rows"] = json.dumps(sr.expected_rows(report))
    for name in ("governance/report.json", "governance/ai_exposure_report.md", "governance/ai_gateway_log.jsonl"):
        if (PROJECT_ROOT / name).exists():
            shown[name] = (PROJECT_ROOT / name).read_text(encoding="utf-8")
    planted = (group, group_id, *texts, "Finance Team", "Certifiers", "Scanner Apps", "data-help")
    leaks = [f"{p!r} in {where}" for where, text in shown.items() for p in planted if p.lower() in text.lower()]
    assert not leaks, f"a planted value showed: {', '.join(leaks[:5])}"
    return (f"a group, its ID and FreeText, Url and mail group values planted in every setting of a capture and its "
            f"baseline: none showed in {len(shown)} outputs ({len(failed)} settings changed)")


@check("service rules", "the capture's connection, gateway, capacity, pipeline and app rules never pass without their "
                        "part, a fresh capture or a scan of the same tenant; reserved lines never pass and stay out of "
                        "the roll-up, while every other not checked counts")
def _():
    import copy
    from dataclasses import replace
    from countersign_core import capture_rules as cr
    from countersign_core import service_rules as sr
    from countersign_core import tenant_capture as tc
    from countersign_core import tenant_rules as tr
    book = sr.load_rulebook(_Project(PROJECT_ROOT))
    soon = _RULES_T0 + dt.timedelta(hours=1)
    late = _RULES_T0 + dt.timedelta(hours=book.tenant.max_age_hours + 2)
    good = _rules_capture()
    saved = _rules_fixture()
    cases: dict[str, tuple] = {"adapter none": (tr.TenantInput("none"), soon, saved),
                               "no capture": (tr.TenantInput("fixture"), soon, saved),
                               "capture too old": (_rules_tenant(good), late, saved)}
    for part in tc.PARTS:
        for state in ("missing", "partial-empty"):
            broken = copy.deepcopy(good)
            if state == "missing":
                broken["parts"][part] = {"state": "missing", "reason": "planted failure"}
                broken["data"].pop(part, None)
            else:
                broken["parts"][part] = {"state": "partial", "pages": 1, "reason": "planted limit"}
                broken["data"][part] = {} if part == "app_users" else []
            cases[f"{part} {state}"] = (_rules_tenant(broken), soon, saved)
    cases["another tenant's scan"] = (_rules_tenant(good), soon, {**saved, "tenant_key": "000000000000"})
    cases["no scan"] = (_rules_tenant(good), soon, None)
    wrong, judged = [], 0
    for label, (inp, now, scan_) in cases.items():
        report = sr.evaluate(scan_, inp.adapter, book, now, inp)
        for rule in cr.CAPTURE_RULES:
            found = report.of(rule)
            part = cr.PART_OF.get(rule)
            affected = (label in ("adapter none", "no capture", "capture too old") or rule == cr.SECURITY_GROUPS
                        or (part and label.startswith(part + " ")) or (rule == cr.APP_USERS and label.startswith("apps "))
                        or (label in ("another tenant's scan", "no scan") and rule == cr.PIPELINE_STAGES))
            if not affected:
                continue
            if rule == cr.NAMES and not book.capture.name_patterns:
                continue
            if not found:
                wrong.append(f"{label}: {rule} gave no result")
            for f in found:
                judged += 1
                if f.status == PASSED:
                    wrong.append(f"{label}: {rule} {f.item} passed")
    assert not wrong, "; ".join(wrong[:5])
    # reserved: never passed, out of the roll-up; any other not checked counts
    report = sr.evaluate(saved, "fixture", book, soon, _rules_tenant(good))
    reserved = [f for f in report.findings if f.rule_id in sr.RESERVED]
    assert len(reserved) == 2 and all(f.status == NOT_CHECKED and f.codes == ("not_built",) for f in reserved), \
        "a reserved line isn't always not built"
    for rule_id in sr.RESERVED:
        assert "not built" in sr.rule_line(report, rule_id), f"{rule_id}'s line doesn't say not built"
    passing = copy.copy(report)
    passing.findings = [f for f in report.findings if f.rule_id in sr.RESERVED or f.status == PASSED]
    assert passing.overall.status == PASSED, "reserved lines still count in the roll-up"
    others = [f for f in report.findings if f.status == NOT_CHECKED and f.rule_id not in sr.RESERVED]
    assert others, "test setup: no other not checked"
    for f in others:
        one = copy.copy(passing)
        one.findings = passing.findings + [f]
        assert one.overall.status == NOT_CHECKED, f"{f.rule_id}'s not checked was left out of the roll-up"
    switched = replace(book, enabled={**book.enabled, sr.VISUALS: True, sr.SECURITY_GROUPS: True})
    report = sr.evaluate(saved, "fixture", switched, soon, _rules_tenant(good))
    assert all(f.status == NOT_CHECKED for f in report.findings if f.rule_id in sr.RESERVED), \
        "a reserved rule switched on in code passed"
    return (f"{len(cases)} ways the capture or scan can't be used: {judged} results, none passed; 2 reserved lines "
            f"never pass and stay out of the roll-up; each of {len(others)} other not checked results still counts")


@check("service rules", "no capture rule finding names a person, a capacity admin, an app publisher, a connection "
                        "path or a credential")
def _():
    import contextlib
    import copy
    import io
    import os
    from unittest import mock
    import scan_service
    from countersign_core import scan_store as store
    from countersign_core import status
    from countersign_core import tenant_capture as tc
    from countersign_core.project import ROOT_VARIABLE
    at = "@" + "contoso.example"
    planted = {"admin": "planted.capacity.admin" + at, "publisher": "planted.publisher" + at,
               "user": "planted.app.user" + at, "user_name": "Planted App Person", "graph": "00000000-0000-4000-8000-0000000b10b1",
               "pipeline_user": "planted.pipeline.user" + at, "person_path": "planted_person_contoso_example",
               "credential": "PlantedCredentialType", "server": "planted-path-folder"}
    project = _scan_project("capture_rules_planted")
    settings_edit.set_value(project.settings, "adapters.service_scanner", "powerbi_admin_api")
    start = _fresh_start()                                  # read below with the real clock
    record = copy.deepcopy(_rules_capture(start))
    data = record["data"]
    for c in data["capacities"]:
        c["admins"] = [planted["admin"]]
    for a in data["apps"]:
        a["publishedBy"] = planted["publisher"]
    for users in data["app_users"].values():
        users.append({"displayName": planted["user_name"], "emailAddress": planted["user"], "identifier": planted["user"],
                      "graphId": planted["graph"], "principalType": "User", "appUserAccessRight": "Read"})
    for p_ in data["pipelines"]:
        p_["users"] = [{"identifier": planted["pipeline_user"], "principalType": "User", "accessRight": "Admin"}]
    data["connections"].append({"id": "c-planted", "displayName": "PROD - Planted Files", "connectivityType": "PersonalCloud",
                                "connectionDetails": {"type": "Web", "path": "https://contoso-my.sharepoint.example/"
                                                      f"personal/{planted['person_path']}/{planted['server']}/x.csv"}})
    raw_credentials = {"credentialType": planted["credential"]}
    data["connections"][0]["credentialDetails"] = raw_credentials
    removed = tc._strip("connections", data["connections"])
    assert removed == 1 and "credentialDetails" not in data["connections"][0], "credential details weren't removed"
    record.update(adapter="powerbi_admin_api", stand_in=False, tenant_key="a1b2c3d4e5f6")
    record.pop("run_id", None)
    path = tc.save(project, record)
    run_id = record["run_id"]
    shown = {"the saved capture (credential only)": path.read_text(encoding="utf-8")}
    assert planted["credential"] not in shown["the saved capture (credential only)"], "a credential was saved"
    shown.pop("the saved capture (credential only)")
    scan_record = copy.deepcopy(_rules_fixture(started=start))
    scan_record.update(adapter="powerbi_admin_api", stand_in=False, tenant_key="a1b2c3d4e5f6")
    scan_record.pop("run_id", None)
    store.save(project, scan_record)
    with mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root), "COUNTERSIGN_OFFLINE": "1"}):
        for args in (["--rules"], ["--rules", "--where"], ["--rules", "--tenant-run", run_id[-6:]],
                     ["--rules", "--tenant-run", run_id, "--where"], ["--tenant", "--show", run_id]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = scan_service.main(args)
            assert code == 0, f"scan_service.py {' '.join(args)} exited {code}: {out.getvalue()[-300:]}"
            shown[f"scan_service.py {' '.join(args)}"] = out.getvalue()
        section = status._service_rules(project)
        assert section.problem is None and section.failed, "test setup: the Status section found nothing"
        shown["the Status screen's Service rules section"] = json.dumps(section.__dict__, default=str)
        shown["the Status screen's tenant capture line"] = json.dumps(status._tenant_capture(project).__dict__,
                                                                      default=str)
        from countersign_core import service_rules as sr
        report = sr.run(project, tenant_run=run_id)
    failed = [f for f in report.findings if f.status == FAILED and f.rule_id in sr.capture_rules.CAPTURE_RULES]
    assert len(failed) >= 4, "test setup: the planted people weren't judged"
    shown["the findings"] = "\n".join(line for f in report.findings for line in f.lines() + list(f.notes))
    shown["the expected-results rows"] = json.dumps(sr.expected_rows(report))
    leaks = [f"{name} in {where}" for where, text in shown.items() for name, value in planted.items()
             if value.lower() in text.lower()]
    assert not leaks, f"a planted value showed: {', '.join(leaks[:5])}"
    return (f"{len(planted)} planted values (a capacity admin, an app publisher, an app user's name, address and ID, a "
            f"pipeline user, a OneDrive path, a credential type): none showed in {len(shown)} outputs "
            f"({len(failed)} findings failed); the credential was never saved")


@check("ci", "CI never reaches Power BI or Microsoft sign-in")
def _():
    _, workflow = _workflow()
    text = (PROJECT_ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    assert "POWERBI_" not in text, "the workflow names a POWERBI_ variable"
    assert "secrets." not in text, "the workflow uses a secret"
    steps = [s for job in workflow["jobs"].values() for s in job.get("steps", [])]
    scans = [str(s.get("run", "")) for s in steps if "scan_service.py" in str(s.get("run", ""))]
    assert scans and all("--if-configured" in s and "--live" not in s for s in scans), \
        "the workflow's scan steps must use --if-configured and never --live"
    source = (SCRIPTS / "powerbi_admin_api.py").read_text(encoding="utf-8")
    assert "os.environ" not in source and "getenv" not in source, "the client reads keys from the environment"
    from countersign_core import runtime
    assert runtime.CI_VARIABLES == ("CI", "TF_BUILD"), "what 'in CI' means changed"
    return ("no POWERBI_ variable or secret in the workflow; its scan and capture steps use --if-configured; the client reads its "
            "keys from .env only and refuses in CI before reading it")


# ---------------------------------------------------------------- connectors: the tenant capture (C4b, commit 1)

@check("connectors", "each tenant call carries only its own host's token: Power BI's to api.powerbi.com, Fabric's to "
                     "api.fabric.microsoft.com, none to sign-in")
def _():
    import powerbi_admin_api as api
    fp = _fake_powerbi()
    fake = fp.FakeTransport()
    saved = _real_capture(fake)
    assert saved["complete"], f"the capture over the fake wasn't complete: {saved['parts']}"
    wrong = []
    for request in fake.requests:
        host, auth = urllib_host(request.url), request.headers.get("Authorization")
        expected = {"login.microsoftonline.com": None, "api.powerbi.com": "Bearer " + fp.FAKE_TOKEN,
                    "api.fabric.microsoft.com": "Bearer " + fp.FAKE_FABRIC_TOKEN}.get(host, "no request may go here")
        if auth != expected:
            wrong.append(f"{fake.identify(request)} on {host}")
    assert not wrong, f"wrong token on: {', '.join(wrong)}"
    for name, call in api.ALLOWED_CALLS.items():
        assert api.SCOPE_HOSTS.get(call.scope, call.host) == call.host or call.scope is None, \
            f"{name} would carry a token for another host"
    hosts = sorted({urllib_host(r.url) for r in fake.requests})
    return (f"{len(fake.requests)} requests on {', '.join(hosts)}: each carried its own host's token "
            f"({saved['sign_ins']['powerbi']} Power BI sign-in, {saved['sign_ins']['fabric']} Fabric sign-in)")


@check("connectors", "tenant paging can't run away or be steered: a continuation only as the previous page gave it, "
                     "stopped at max_pages")
def _():
    import powerbi_admin_api as api
    fp = _fake_powerbi()
    url = "https://api.fabric.microsoft.com/v1/connections?continuationToken=planted"
    for label, given in (("no previous page", None), ("a different token", "other"), ("an empty token", "")):
        try:
            api.check_request("connections", "GET", url, None, continuation=given)
            raise AssertionError(f"a continuation with {label} was allowed")
        except api.NotAllowedCall:
            pass
    for name in ("capacities", "pipelines", "apps", "appUsers"):
        assert all(kind != api.CONTINUATION for _, kind in api.ALLOWED_CALLS[name].params), \
            f"{name} takes a continuation token"
    fake = fp.FakeTransport(endless=("connections", "gateways", "tenantSettings"))
    saved = _real_capture(fake, max_pages=4)
    asked = {n: fake.names().count(n) for n in ("connections", "gateways", "tenantSettings")}
    assert all(n == 4 for n in asked.values()), f"endless paging asked {asked}"
    assert all(saved["parts"][p]["state"] == "partial" for p in ("connections", "gateways", "tenant_settings"))
    assert not saved["complete"], "a capture stopped at the page limit counted as complete"
    hosts = {urllib_host(r.url) for r in fake.requests}
    assert hosts <= set(api.ALLOWED_HOSTS), "a continuation sent a request elsewhere"
    return ("3 continuations not given by the previous page refused; endless paging on 3 Fabric calls stopped at "
            "max_pages (4 each), parts partial, the capture incomplete; continuationUri never followed")


@check("connectors", "the tenant capture never saves credential details, public keys, continuation tokens or tokens, "
                     "and saves only in the git-ignored scans/tenant/")
def _():
    import io
    import os
    import contextlib
    from unittest import mock
    from countersign_core import scan_store
    from countersign_core import tenant_capture as tc
    from countersign_core.project import ROOT_VARIABLE
    import scan_service
    fp = _fake_powerbi()
    project = _scan_project("tenant_capture_never_saved")
    settings_edit.set_value(project.settings, "adapters.service_scanner", "powerbi_admin_api")
    fake = fp.FakeTransport(script={"connections": ["fabricError_429_retry_after"]})
    out, err = io.StringIO(), io.StringIO()
    with fp.network_blocked(), mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root)}), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = scan_service.main(["--tenant", "--live"], transport=fake, env=fp.FAKE_ENV,
                                 clock=__import__("countersign_core.service_scan",
                                                  fromlist=["SimulatedClock"]).SimulatedClock())
    assert code == 0, f"the capture over the fake failed: {err.getvalue()[-300:]}"
    files = [f for f in project.root.rglob("*") if f.is_file() and ".git" not in f.parts
             and "fixtures" not in f.relative_to(project.root).parts]
    captures = [f for f in files if f.parent == scan_store.scans_dir(project, scan_store.TENANT_DIR)]
    assert len(captures) == 1, f"expected one saved capture in scans/tenant/, found {len(captures)}"
    assert scan_store.is_git_ignored(project, captures[0]), "scans/tenant/ isn't git-ignored"
    saved = json.loads(captures[0].read_text(encoding="utf-8"))
    data_text = json.dumps(saved["data"])
    for word in ("credentialDetails", "PlantedCredential", "publicKey", "modulus", "continuationToken",
                 "continuationUri"):
        assert word not in data_text, f"the saved capture's data holds {word}"
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace")
        for secret in (fp.FAKE_SECRET, fp.FAKE_TOKEN, fp.FAKE_FABRIC_TOKEN, "fake-page-"):
            assert secret not in text, f"{f.name} holds a secret, token or continuation token"
    for value in (out.getvalue(), err.getvalue()):
        assert fp.FAKE_SECRET not in value and fp.FAKE_TOKEN not in value and fp.FAKE_FABRIC_TOKEN not in value
    with mock.patch.object(scan_store, "is_git_ignored", return_value=False):
        try:
            tc.save(project, tc.load(project, saved["run_id"]))
            raise AssertionError("a capture was saved where git doesn't ignore it")
        except scan_store.ScanStoreError:
            pass
    return (f"a live capture over the fake: credentials removed from {saved['removed'].get('credentialDetails', 0)} "
            f"connections, public keys from {saved['removed'].get('publicKey', 0)} gateways; no token, secret or "
            f"continuation in {len(files)} files written or the output; refused outside a git-ignored folder")


@check("connectors", "a failed tenant call is a missing part with its reason, never an empty list")
def _():
    fp = _fake_powerbi()
    cases = {
        "a 403 on tenant settings": ({"tenantSettings": ["fabricError_403"]}, "tenant_settings"),
        "a refused Fabric sign-in": ({"token:fabric": ["token_error_fabric_scope"]}, "connections"),
        "throttled 5 times": ({"gateways": ["fabricError_429_retry_after"] * 5}, "gateways"),
        "server errors on capacities": ({"capacities": ["error_503"] * 4}, "capacities"),
        "a 403 on apps": ({"apps": ["error_403"]}, "apps"),
    }
    for label, (script, part) in cases.items():
        saved = _real_capture(fp.FakeTransport(script=script))
        info = saved["parts"][part]
        assert info["state"] == "missing" and info.get("reason"), f"{label}: {part} is {info}"
        assert part not in saved["data"], f"{label}: {part} was saved as data (an empty list reads as nothing found)"
        assert part not in saved["counts"], f"{label}: {part} was counted (a 0 reads as nothing found)"
        assert not saved["complete"], f"{label}: the capture counted as complete"
    saved = _real_capture(fp.FakeTransport(script={"apps": ["error_403"]}))
    assert saved["parts"]["app_users"]["state"] == "missing", "app users without apps weren't missing"
    return f"{len(cases)} failures: each a missing part with its reason, no data, the capture incomplete"


@check("ci", "the tenant capture runs only --if-configured in the pipeline and CI, never --live")
def _():
    import re as _re
    _, workflow = _workflow()
    steps = [str(s.get("run", "")) for job in workflow["jobs"].values() for s in job.get("steps", [])]
    tenant_steps = [s for s in steps if "scan_service.py" in s and "--tenant" in s]
    assert len(tenant_steps) == 1, f"the workflow has {len(tenant_steps)} tenant capture steps, not 1"
    assert "--if-configured" in tenant_steps[0] and "--live" not in tenant_steps[0], \
        "the workflow's capture step must use --if-configured and never --live"
    pipeline = (PROJECT_ROOT / "run_pipeline.ps1").read_text(encoding="utf-8")
    calls = [line for line in pipeline.splitlines() if "scan_service.py" in line]
    assert any("--tenant" in line and "--if-configured" in line for line in calls), \
        "run_pipeline.ps1 has no tenant capture step with --if-configured"
    assert not any(_re.search(r"--live\b", line) for line in calls), "run_pipeline.ps1 runs a scan with --live"
    return ("the workflow and run_pipeline.ps1 each run the tenant capture with --if-configured; neither names "
            "--live; with the real adapter it says it runs only by hand")


# ---------------------------------------------------------------- model files (Connectors C5)

MODEL_FIXTURE = PROJECT_ROOT / "fixtures" / "powerbi_model" / "contoso" / "Contoso Sales.SemanticModel"
# The C5 reader's modules: only model_files.read_model_file may open a file, and none may touch data or the network.
MODEL_READER_MODULES = ("countersign_core/model_files.py", "countersign_core/tmdl.py", "countersign_core/m_source.py",
                        "countersign_core/pbip_model.py", "countersign_core/model_rules.py", "countersign_core/report_files.py",
                        "scan_model.py")
DATA_LIBRARIES = {"duckdb", "pandas", "pyarrow", "polars", "sqlite3", "numpy", "fastparquet"}
MODEL_MARKER = "COUNTERSIGN-PLANTED-DATA-" + "c5a1"     # planted in data files; must never be read or printed
MODEL_PLANTED_PEOPLE = ("jordan.sample", "jordan_contoso_example", "Users\\jordan")


def _model_copy() -> Path:
    """A throwaway copy of the made-up model, with Desktop's data cache and per-user settings planted next to it."""
    import shutil
    base = Path(tempfile.mkdtemp(prefix="countersign_model_", dir=TMP))
    folder = base / MODEL_FIXTURE.name
    shutil.copytree(MODEL_FIXTURE, folder)
    (folder / ".pbi").mkdir()
    (folder / ".pbi" / "cache.abf").write_text(f"{MODEL_MARKER} rows of model data", encoding="utf-8")
    (folder / ".pbi" / "localSettings.json").write_text('{"user": "%s"}' % MODEL_MARKER, encoding="utf-8")
    return folder


def _read_model_recording(folder: Path) -> tuple[object, list[str], str]:
    """Read a model the way scan_model.py does, recording every path handed to open and everything printed."""
    import builtins
    import contextlib
    import io
    from unittest import mock
    import scan_model
    from countersign_core import pbip_model
    from countersign_core.service_scan import identity_patterns
    opened: list[str] = []
    real_open = builtins.open

    def spy(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    patterns = identity_patterns()
    out = io.StringIO()
    with mock.patch("builtins.open", spy), mock.patch("io.open", spy), contextlib.redirect_stdout(out):
        model = pbip_model.read_model("copy", folder, 2048 * 1024, patterns)
        scan_model.print_counts(model, patterns)
    return model, opened, out.getvalue()


def _make_directory_link(link: Path, target: Path) -> None:
    """A directory junction on Windows (no administrator or Developer Mode needed), a symbolic link on Linux (CI)."""
    import os
    import subprocess
    if os.name == "nt":
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, timeout=60)
        if done.returncode != 0 or not link.exists():
            raise AssertionError("couldn't make a directory junction to test with")
    else:
        os.symlink(target, link, target_is_directory=True)


@check("model files", "the model reader never opens .pbi/cache.abf or .pbi/localSettings.json, and their data never shows")
def _():
    folder = _model_copy()
    model, opened, printed = _read_model_recording(folder)
    assert model.problem is None and not model.not_checked, f"the made-up model didn't read cleanly: {model.problem}"
    touched = [p for p in opened if ".pbi" in Path(p).parts]
    assert not touched, f"opened {len(touched)} file(s) in .pbi/"
    assert MODEL_MARKER not in printed, "the planted data marker was printed"
    assert ".pbi/" in model.left_alone, ".pbi/ wasn't listed as left alone"
    return f"{len(opened)} files opened while reading the made-up model; none in .pbi/; the planted marker never printed"


@check("model files", "only allow-listed model files are opened, all inside the model folder")
def _():
    from countersign_core import model_files
    folder = _model_copy()
    _, opened, _ = _read_model_recording(folder)
    root = folder.resolve()
    bad = []
    for path in opened:
        p = Path(path).resolve()
        if root not in p.parents:
            bad.append("a file outside the model folder")
            continue
        rel = p.relative_to(root).as_posix()
        if not model_files.allowed(rel):
            bad.append(rel)
    assert opened and not bad, f"opened off the allow-list: {bad}"
    return f"{len(opened)} files opened, each on the allow-list ({', '.join(model_files.ALLOWED[:3])}, the Copilot files)"


@check("model files", "no link out of a model folder is followed (a directory junction on Windows, a symbolic link on Linux)")
def _():
    from countersign_core import model_files
    folder = _model_copy()
    outside = folder.parent / "outside"
    outside.mkdir()
    (outside / "planted.tmdl").write_text(f"/// {MODEL_MARKER}\ntable Planted\n\tcolumn C\n", encoding="utf-8")
    link = folder / "definition" / "tables" / "linked"
    _make_directory_link(link, outside)
    assert model_files.is_link(link), "the link made for this check isn't seen as a link"
    model, opened, printed = _read_model_recording(folder)
    assert not any("planted" in Path(p).name for p in opened), "a file behind the link was opened"
    assert MODEL_MARKER not in printed, "text behind the link was printed"
    assert ("definition/tables/linked", "definition/tables/linked: a link isn't followed") in model.not_checked, \
        "the link wasn't reported as not checked"
    try:
        model_files.read_model_file(folder, "definition/tables/linked/planted.tmdl", 2048 * 1024)
    except model_files.ModelFileRefused:
        pass
    else:
        raise AssertionError("read_model_file followed a link")
    kind = "directory junction" if sys.platform == "win32" else "symbolic link"
    return f"a {kind} to a folder outside the model is listed as not checked and never opened"


@check("model files", "the model reader has one open call, refuses paths leaving the folder, and reads nothing else")
def _():
    from countersign_core import model_files
    folder = _model_copy()
    for rel in ("../outside.tmdl", "C:/Windows/win.ini", "/etc/hosts", ".pbi/cache.abf", "definition/../.pbi/cache.abf"):
        try:
            model_files.read_model_file(folder, rel, 2048 * 1024)
        except model_files.ModelFileRefused:
            continue
        raise AssertionError(f"read_model_file read {rel}")
    found = []
    for rel in MODEL_READER_MODULES:
        tree = ast.parse((SCRIPTS / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            if name in ("open", "read_text", "read_bytes", "fdopen", "urlopen", "load_workbook"):
                if not (rel == "countersign_core/model_files.py" and name == "open"):
                    found.append(f"{rel}:{node.lineno} {name}")
        opens = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                 and n.func.id == "open"]
        if rel == "countersign_core/model_files.py":
            assert len(opens) == 1, f"model_files.py has {len(opens)} open calls, not 1"
    assert not found, f"file reads outside read_model_file: {found}"
    return ("read_model_file in model_files.py is the only open call in the reader's modules; .., absolute paths and "
            ".pbi/ are refused")


@check("model files", "the model reader imports no data, network or AI library")
def _():
    bad = []
    for rel in MODEL_READER_MODULES:
        tree = ast.parse((SCRIPTS / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for n in names:
                top = n.split(".")[0]
                if (top in DATA_LIBRARIES or n in NETWORK_IMPORTS or any(n.startswith(m + ".") for m in NETWORK_IMPORTS)
                        or n in ("urllib.request", "http.client", "http.server")
                        or top in ("ai_gateway", "streamlit", "export_marts")):
                    bad.append(f"{rel} imports {n}")
    assert not bad, "; ".join(bad)
    return f"{len(MODEL_READER_MODULES)} modules: no {', '.join(sorted(DATA_LIBRARIES))}, network, AI or Streamlit import"


@check("model files", "people inside the model's text are restricted and never printed")
def _():
    folder = _model_copy()
    model, _, printed = _read_model_recording(folder)
    for planted in MODEL_PLANTED_PEOPLE:
        assert planted in "".join(p.read_text(encoding="utf-8") for p in folder.rglob("*.tmdl")), \
            "the made-up model no longer plants a person; this check would prove nothing"
        assert planted not in printed, "a planted person was printed"
        assert all(planted not in r.where for r in model.restricted), "a planted person is in a restricted label"
    where = {r.where for r in model.restricted}
    expected = {"expression DataFolder", "partition Targets source", "role Region Managers",
                "measure Sales[Notes Link] expression"}
    assert expected <= where, f"not restricted: {sorted(expected - where)}"
    return (f"{len(model.restricted)} values restricted in the made-up model (a user folder, a OneDrive address, an RLS "
            "filter with an email); none of them printed")


@check("model files", "model check results name items only: no person, description, expression or planted data, "
                      "and they stay out of git, the ledger and AI")
def _():
    import contextlib
    import io
    import shutil
    import subprocess
    import scan_model
    from countersign_core import model_rules, settings_edit
    from countersign_core.project import Project
    root = Path(tempfile.mkdtemp(prefix="countersign_checks_", dir=TMP))
    shutil.copytree(PROJECT_ROOT / "governance", root / "governance",
                    ignore=shutil.ignore_patterns("*.jsonl", "signed", "*.json", "*.md"))
    shutil.copy2(PROJECT_ROOT / ".gitignore", root / ".gitignore")
    folder = _model_copy()
    project = Project(root)
    settings_edit.set_value(project.settings, "adapters.model_source", "pbip_folder")
    settings_edit.set_value(project.settings, "model_source.folders", [str(folder)])
    settings_edit.set_value(project.settings, "model_checks.lineage.dbt_link", "off")
    if subprocess.run(["git", "init", "-q", str(root)], capture_output=True, timeout=60).returncode != 0:
        raise NotChecked("git init failed, so git-ignore can't be shown: run this where git is installed")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = scan_model.run_checks(project, None, False, False)
    assert code == 0, f"scan_model.py --checks exited {code}"
    saved = list((root / "scans" / "model").glob("*.json"))
    assert len(saved) == 1, "the results weren't saved in scans/model/"
    everything = out.getvalue() + saved[0].read_text(encoding="utf-8")
    tmdl = "".join(p.read_text(encoding="utf-8") for p in folder.rglob("*.tmdl"))
    for planted in (*MODEL_PLANTED_PEOPLE, MODEL_MARKER, "SELECT", "Sql.Database", "sql.contoso.example",
                    "targets.csv", "@contoso.example"):
        assert planted in tmdl or planted == MODEL_MARKER, f"{planted} isn't in the made-up model; this proves nothing"
        assert planted not in everything, f"{planted} shows in the model check output or results"
    untracked = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all", "scans"], cwd=root,
                               capture_output=True, text=True, timeout=60).stdout
    assert untracked == "", "scans/model/ isn't git-ignored"
    assert not (root / "governance" / "signoffs.jsonl").exists(), "the model checks wrote a ledger"
    for rel in ("scripts/countersign_core/model_rules.py", "scripts/countersign_core/model_results.py",
                "scripts/scan_model.py"):
        text = (PROJECT_ROOT / rel).read_text(encoding="utf-8")
        for word in ("ai_gateway", "ledger_store", "signoffs", "from .ledger", "from countersign_core.ledger",
                     "import ledger"):
            assert word not in text, f"{rel} mentions {word}"
    return (f"{len(model_rules.RULE_ORDER)} checks on a planted copy: no person, description, expression, path or data "
            "in the output or the saved results; scans/model/ is git-ignored; nothing goes to the ledger or AI")


@check("model files", "the committed FEC model names no person: no user folder, email or OneDrive address in any file "
                      "git would commit under powerbi/")
def _():
    import subprocess
    from countersign_core import pbip_model
    from countersign_core.service_scan import identity_patterns_for
    from countersign_core.project import Project
    folder = PROJECT_ROOT / "powerbi" / "FEC.SemanticModel"
    if not folder.is_dir():
        raise NotChecked("powerbi/FEC.SemanticModel isn't in this checkout")
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "powerbi"],
                            cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=60)
    if listed.returncode != 0:
        raise NotChecked("git ls-files failed: run this inside the git checkout")
    files = [f for f in listed.stdout.split("\0") if f]
    assert files, "git sees no file under powerbi/"
    assert not any("/.pbi/" in f or f.endswith(".abf") for f in files), "a .pbi/ or .abf file would be committed"
    patterns = identity_patterns_for(Project(PROJECT_ROOT))
    found = [f for f in files if patterns.found_in((PROJECT_ROOT / f).read_text(encoding="utf-8", errors="replace"))]
    assert not found, f"a person is inside {len(found)} committed file(s): {', '.join(sorted(found))}"
    model = pbip_model.read_model("powerbi/FEC.SemanticModel", folder, 2048 * 1024, patterns)
    assert model.problem is None and not model.not_checked, "the FEC model doesn't read cleanly"
    assert not model.restricted, f"{len(model.restricted)} restricted values in the FEC model"
    return (f"{len(files)} files under powerbi/ that git would commit, none with a person inside; the model reads "
            "cleanly with nothing restricted")


@check("model files", "no Power BI data file is tracked or staged, and .gitignore keeps them out")
def _():
    from countersign_core import model_files
    found, problem = model_files.staged_or_tracked_data_files(PROJECT_ROOT)
    if problem:
        raise NotChecked(f"{problem}: run this inside the git checkout")
    assert not found, f"tracked or staged Power BI data files: {found}"
    ignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for line in ("**/.pbi/", "*.abf", "data/powerbi/"):
        assert line in ignore, f".gitignore lacks {line}"
    return "git tracks and stages no .pbi/, *.abf or localSettings.json; .gitignore has **/.pbi/, *.abf and data/powerbi/"


@check("model files", "the pre-commit hook is on and stops a staged cache.abf")
def _():
    import subprocess
    hook = PROJECT_ROOT / ".githooks" / "pre-commit"
    staged = subprocess.run(["git", "ls-files", "-s", "--", ".githooks/pre-commit"], cwd=PROJECT_ROOT,
                            capture_output=True, text=True, timeout=60)
    if staged.returncode != 0:
        raise NotChecked("git ls-files failed: run this inside the git checkout")
    assert staged.stdout.strip(), ".githooks/pre-commit is not tracked by git"
    assert staged.stdout.startswith("100755"), ".githooks/pre-commit is not executable in git"
    repo = Path(tempfile.mkdtemp(prefix="countersign_hook_", dir=TMP))
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True, timeout=60)
    cache = repo / "M.SemanticModel" / ".pbi" / "cache.abf"
    cache.parent.mkdir(parents=True)
    cache.write_text(MODEL_MARKER, encoding="utf-8")
    subprocess.run(["git", "add", "-f", "M.SemanticModel/.pbi/cache.abf"], cwd=repo, check=True, capture_output=True,
                   timeout=60)
    ident = ["-c", "user.name=Safety check", "-c", "user.email=" + "safety" + "@" + "contoso.example",
             "-c", f"core.hooksPath={hook.parent.as_posix()}"]
    done = subprocess.run(["git", *ident, "commit", "-qm", "planted"], cwd=repo, capture_output=True, text=True,
                          timeout=60)
    assert done.returncode != 0, "the hook let a staged cache.abf be committed"
    assert "Commit stopped" in done.stdout + done.stderr, "the hook stopped the commit without saying why"
    return "tracked and executable; a staged .pbi/cache.abf in a throwaway repository is refused with the reason"


# ---------------------------------------------------------------- AI drafting for Power BI items (C6)

DRAFT_REASON = "Made-up sales data with no real customers in it"
NEVER_IN_A_PIECE = MODEL_PLANTED_PEOPLE + ("Csv.Document", "File.Contents", "Sql.Database", "Table.FromRows",
                                           "Binary.Decompress", "IsParameterQuery", "tablePermission")


def _contoso_items():
    """The made-up model as read, with its items, and a level for it as a throwaway settings copy would give it."""
    from countersign_core import model_levels as ml, model_pieces as mp, pbip_model as pm
    from countersign_core.service_scan import identity_patterns_for
    patterns = identity_patterns_for(_Project(PROJECT_ROOT))
    model = pm.read_model("fixtures/x", MODEL_FIXTURE, 2048 * 1024, patterns)
    if model.problem:
        raise NotChecked(f"the made-up model couldn't be read: {model.problem}")
    return model, mp.model_items(model), patterns, ml, mp


def _lowered(ml, sensitivity: str = "internal", suggestion: str = "confidential"):
    entry = {"folder": "fixtures/x", "sensitivity": sensitivity, "lowered_because": DRAFT_REASON}
    return ml.model_level(entry, ml.Suggestion(suggestion, "basis"), "confidential")


@check("policy", "formula comments are always stripped, and kept literals count as at least confidential")
def _():
    from countersign_core import ai_policy, model_levels as ml, model_pieces as mp
    for mode in ai_policy.EXPRESSION_TEXT_CHOICES:
        kept = mp.strip_expression('SUM(T[a]) // jordan.sample\n/* jordan.sample */ -- jordan.sample', mode)
        assert "jordan" not in kept and kept == "SUM(T[a])", f"{mode} kept a comment: {kept!r}"
    assert mp.strip_expression('T[a] = "jordan.sample"', ai_policy.STRIP_LITERALS) == 'T[a] = "…"', "a literal stayed"
    assert set(ai_policy.EXPRESSION_TEXT_CHOICES) == {"strip_literals_and_comments", "strip_comments"}, (
        "expression_text gained a value: nothing may keep comments")
    data = {**load_mechanics(_Project(PROJECT_ROOT)), "expression_text": "keep_comments"}
    assert any(p.startswith("expression_text:") for p in ai_policy.mechanics_problems(data, [], _Project(PROJECT_ROOT))), (
        "an unknown expression_text was accepted")
    public = _lowered(ml, "public", "public")
    assert mp.expression_level(public, ai_policy.STRIP_COMMENTS) == "confidential", "kept literals went out as public"
    assert REAL_POLICY["expression_text"] == ai_policy.STRIP_LITERALS, "the demo doesn't strip literals"
    return "comments removed in both modes; an unknown value refused; literals kept means at least confidential"


@check("model drafting", "M text, connections, parameters, RLS, role members, entered data and people are never built "
                         "into a piece, and the gateway withholds every restricted one")
def _():
    from countersign_core import ai_policy
    model, items, patterns, ml, mp = _contoso_items()
    level = _lowered(ml)
    gateway = Gateway(policy_path=TEST_POLICY, env={}, responder=Recorder())
    built = withheld = 0
    for mode in ai_policy.EXPRESSION_TEXT_CHOICES:
        for table, item in items:
            result = mp.item_pieces(model, table, item, level, mode, patterns)
            for piece in result.pieces:
                built += 1
                assert piece.kind in mp.KINDS, f"{piece.source}: kind {piece.kind}"
                if piece.sensitivity != "restricted":
                    found = [w for w in NEVER_IN_A_PIECE if w in piece.text]
                    assert not found, f"{piece.source} carries {found} below restricted"
            pieces = [Item(p.kind, p.text, p.source, p.sensitivity, p.label) for p in result.pieces]
            for audience in ("claude", "ollama", "gemini", "mcp_agent"):
                sent, out = gateway.prepare(audience, pieces)
                withheld += len(out)
                for item_sent in sent:
                    found = [w for w in NEVER_IN_A_PIECE if w in item_sent.text]
                    assert not found, f"{item_sent.source} would reach {audience} with {found}"
    assert built, "no piece was built for the made-up model"
    return f"{built} pieces built for the made-up model in both modes; none carries a planted person or M below " \
           f"restricted; {withheld} withheld by the gateway across four audiences"


@check("model drafting", "a model's level never lifts a restricted value or name, and a restricted model sends nothing")
def _():
    model, items, patterns, ml, mp = _contoso_items()
    from countersign_core.ai_policy import STRIP_COMMENTS
    public = _lowered(ml, "public")
    notes = next(i for t, i in items if i.name == "Notes Link")
    table = next(t for t, i in items if i is notes)
    expression = [p for p in mp.item_pieces(model, table, notes, public, STRIP_COMMENTS, patterns).pieces
                  if p.kind == mp.EXPRESSION]
    assert expression and expression[0].sensitivity == "restricted", "a OneDrive path in a kept literal went out public"
    targets = next(t for t, i in items if i.name == "Targets" and i is t)
    pieces = mp.item_pieces(model, targets, targets, public, STRIP_COMMENTS, patterns).pieces
    assert not [p for p in pieces if p.source.endswith("#source")], "a table with a person in its path sent its source"
    restricted = _lowered(ml, "restricted")
    sent = [p for t, i in items for p in mp.item_pieces(model, t, i, restricted, STRIP_COMMENTS, patterns).pieces]
    assert not sent, f"a restricted model built {len(sent)} pieces"
    return "a person in a kept literal stays restricted at level public; personal storage sends no source; " \
           "level restricted builds nothing"


@check("model drafting", "a level below Countersign's suggestion without lowered_because is not checked, never sent")
def _():
    model, items, patterns, ml, mp = _contoso_items()
    from countersign_core.ai_policy import STRIP_LITERALS
    entry = {"folder": "fixtures/x", "sensitivity": "public"}
    level = ml.model_level(entry, ml.Suggestion("confidential", "basis"), "confidential")
    assert level.problem and "below Countersign's suggestion" in level.problem, "a lowered level was accepted"
    unknown = ml.model_level(entry, ml.Suggestion(None, "basis", "needs the dbt manifest"), "confidential")
    assert unknown.problem, "a level was accepted when the suggestion couldn't be worked out"
    for lv in (level, unknown):
        assert not ml.may_receive(REAL_POLICY, "claude", lv), "a refused model may still reach claude"
        built = [p for t, i in items for p in mp.item_pieces(model, t, i, lv, STRIP_LITERALS, patterns).pieces]
        assert not built, f"a refused model built {len(built)} pieces"
    suggestion = ml.suggest(model, {}, None, "confidential")
    assert suggestion.level == "confidential", f"untraced tables suggested {suggestion.level}"
    return "refused (not checked) with the reason, below the suggestion and when it can't be worked out; " \
           "untraced tables suggest confidential"


@check("model drafting", "gemini receives a model's metadata only when the model is public")
def _():
    model, items, patterns, ml, mp = _contoso_items()
    from countersign_core.ai_policy import STRIP_LITERALS
    gateway = Gateway(policy_path=TEST_POLICY, env={}, responder=Recorder())
    reached = {}
    for name in ("public", "internal", "confidential"):
        lv = _lowered(ml, name, "restricted")
        pieces = [Item(p.kind, p.text, p.source, p.sensitivity, p.label)
                  for t, i in items for p in mp.item_pieces(model, t, i, lv, STRIP_LITERALS, patterns).pieces]
        sent, _ = gateway.prepare("gemini", pieces)
        reached[name] = len([i for i in sent if i.kind in mp.KINDS])
        assert ml.may_receive(REAL_POLICY, "gemini", lv) == (name == "public"), f"may_receive wrong for {name}"
    assert reached["public"] > 0 and reached["internal"] == reached["confidential"] == 0, f"gemini got {reached}"
    return f"gemini gets {reached['public']} pieces at public, none at internal or confidential"


def _draft_contoso(level: str, provider: str, answer=None, reference: str | None = None, change=None,
                   prepare=None):
    """Draft the made-up model in a throwaway project at a level, with a stand-in model that gives every item an answer.
    reference: the level of a made-up reference document, which every item that may then cites with CITED_TEXT.
    change: called with the model folder before anything is drafted. prepare: called with the project, once it has its settings.
    Returns (the project folder, the prompts that got past the gateway, what was printed)."""
    import contextlib
    import io
    import shutil
    import draft_model as dm
    from countersign_core import model_drafting as md
    root = Path(tempfile.mkdtemp(prefix="countersign_drafting_", dir=TMP))
    shutil.copytree(MODEL_FIXTURE.parent, root / "fixtures" / "powerbi_model" / "contoso")
    if change is not None:
        change(root / "fixtures" / "powerbi_model" / "contoso" / MODEL_FIXTURE.name)
    (root / "governance").mkdir()
    for name in ("organization.yml", "ai_policy.yml", "rubric.yml", "signers.yml"):
        shutil.copy2(PROJECT_ROOT / "governance" / name, root / "governance" / name)
    project = _Project(root)
    settings_edit.set_value(project.settings, "model_source.folders", [
        {"folder": f"fixtures/powerbi_model/contoso/{MODEL_FIXTURE.name}", "sensitivity": level,
         "lowered_because": DRAFT_REASON}])
    settings_edit.set_value(project.settings, "model_drafting.evidence.dbt", "off")     # its tables trace to no dbt model
    settings_edit.set_value(project.settings, "model_drafting.enabled", True)
    if reference:
        (root / "reference").mkdir()
        (root / "reference" / "orders.md").write_text(
            f"# Orders\n\nSource: made up\nSensitivity: {reference}\n\nSales orders are counted once each.\n", encoding="utf-8")
    if prepare is not None:
        prepare(project)
    policy = root / "test_policy.yml"
    policy.write_text(yaml.safe_dump({**load_mechanics(_Project(PROJECT_ROOT)), "audit_log": str(root / "audit.jsonl")}),
                      encoding="utf-8")
    prompts: list[str] = []

    def stand_in(system: str, prompt: str, model: str) -> str:
        prompts.append(system + prompt)
        keys = list(dict.fromkeys(re.findall(r"^## Item (pbi:.+)$", prompt, re.MULTILINE)))
        if CITED_ID in prompt:
            return yaml.safe_dump([{"item": k, "description": CITED_TEXT, "best_guess": False, "conflicts": [CITED_TEXT],
                                    "evidence": [{"id": CITED_ID, "used_for": "what is counted"}]} for k in keys])
        return yaml.safe_dump([{"item": k, "description": answer or DRAFT_TEXT, "best_guess": True, "conflicts": []}
                               for k in keys])

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        runs, problem = md.load_run(project, include_passing=True)
        assert not problem, problem
        dm.draft(project, Gateway(policy_path=policy, env={}, responder=stand_in), provider, runs, sleep=lambda s: None)
    return root, prompts, out.getvalue()


CITED_ID = "ref:orders.md#3"
CITED_TEXT = "What the planted note says about each made-up sales order, leaving out orders cancelled before shipping."
DRAFT_TEXT = "What the item records for each made-up sales order, leaving out orders cancelled before they shipped."


def _read_lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def _saved_drafts(root: Path) -> list[Path]:
    return sorted((root / "drafts").rglob("*.yml")) if (root / "drafts").exists() else []


@check("model drafting", "the people and M text planted in the made-up model appear in no request, draft, log line or "
                         "Status data, for any provider")
def _():
    from countersign_core import model_levels as ml
    requests = drafts = 0
    for provider, level in (("claude", "internal"), ("ollama", "internal"), ("gemini", "internal"), ("gemini", "public")):
        root, prompts, printed = _draft_contoso(level, provider)
        if provider == "gemini" and level == "internal":
            assert not prompts, "gemini received an internal model"
        else:
            assert prompts and _saved_drafts(root), f"{provider} at {level} drafted nothing, so nothing was tested"
        places = {"a request": "\n".join(prompts), "the output": printed,
                  "a saved draft": "\n".join(p.read_text(encoding="utf-8") for p in _saved_drafts(root)),
                  "the Status data": "\n".join(ml.status_lines(_Project(root)))}
        for name, path in (("the draft log", root / "governance" / "draft_log.jsonl"), ("the audit log", root / "audit.jsonl")):
            places[name] = json.dumps(_read_lines(path), ensure_ascii=False)
        for place, text in places.items():
            found = [w for w in NEVER_IN_A_PIECE if w in text or json.dumps(w)[1:-1] in text]
            assert not found, f"{provider} at {level}: {found} in {place}"
        requests, drafts = requests + len(prompts), drafts + len(_saved_drafts(root))
    return f"{requests} stand-in requests and {drafts} drafts for claude, ollama and gemini; none carries a planted value"


@check("model drafting", "every audit line, draft and draft log line records the model's level, and the committed draft "
                         "log keeps text only for a public model")
def _():
    for level, provider in (("internal", "claude"), ("public", "claude")):
        root, _, _ = _draft_contoso(level, provider)
        audit, log = _read_lines(root / "audit.jsonl"), _read_lines(root / "governance" / "draft_log.jsonl")
        drafts = [yaml.safe_load(p.read_text(encoding="utf-8")) for p in _saved_drafts(root)]
        assert audit and log and drafts, "nothing was drafted, so nothing was tested"
        assert all(list(e["model_levels"].values()) == [level] for e in audit), "an audit line lacks the model's level"
        assert all(e["model_level"] == level for e in log), "a draft log line lacks the model's level"
        assert all(d["model_level"] == level for d in drafts), "a draft lacks the model's level"
        kept = [e for e in log if {"description", "response"} & set(e)]
        hashed = [e for e in log if {"description_sha256", "response_sha256"} & set(e)]
        assert (kept and not hashed) if level == "public" else (hashed and not kept), f"wrong text rule at {level}"
        if level != "public":
            assert DRAFT_TEXT not in json.dumps(log), "an internal model's draft text is in the committed log"
    return "levels on every line and draft; text kept for a public model, only hashes for an internal one"


@check("model drafting", "an answer with a person in it leaves nothing saved, and the refusal is logged without the value")
def _():
    planted = {"an email": ("jordan.sample" + "@contoso.example", "blocked_response"),
               "a OneDrive path": ("https://contoso-my.sharepoint.com/personal/jordan_contoso_example/Documents", "sent")}
    for what, (value, decision) in planted.items():
        root, prompts, printed = _draft_contoso("public", "claude", f"{DRAFT_TEXT} See {value}")
        assert prompts, "nothing was asked, so nothing was tested"
        assert not _saved_drafts(root), f"a draft with {what} was saved"
        audit, log = _read_lines(root / "audit.jsonl"), _read_lines(root / "governance" / "draft_log.jsonl")
        assert {e["decision"] for e in audit} == {decision}, f"{what}: audit says {[e['decision'] for e in audit]}"
        assert any(e["event"] == "not_drafted" for e in log), f"{what}: the refusal isn't in the draft log"
        assert value not in json.dumps([audit, log]) + printed, f"{what} is in a log or the output"
    return "a planted email (the gateway's detectors) and OneDrive path (the identity patterns): nothing saved, both logged"


@check("model drafting", "Power BI pieces reach a model only through Gateway.send, and the model readers import nothing "
                         "from the AI side")
def _():
    drafters = ("draft_model.py", "draft_catalog.py")
    for name in drafters:
        tree = ast.parse((SCRIPTS / name).read_text(encoding="utf-8"))
        names = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "ai_gateway" for a in n.names}
        allowed = {"PROVIDERS", "Gateway", "GatewayBlocked", "Item", "ProviderRefused", "RateLimited", "load_env"}
        assert names <= allowed, f"{name} imports {sorted(names - allowed)} from the gateway"
        called = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
        assert "send" in called and not called & {"responder", "urlopen", "_http_json", "_log"}, f"{name}: a way round Gateway.send"
        indexed = [n for n in ast.walk(tree) if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
                   and n.value.id == "PROVIDERS"]
        assert not indexed, f"{name} picks a provider's call itself"
    readers = ("scan_model.py", "countersign_core/pbip_model.py", "countersign_core/model_rules.py",
               "countersign_core/model_pieces.py", "countersign_core/model_levels.py", "countersign_core/model_drafting.py",
               "countersign_core/catalog_drafting.py", "countersign_core/catalog_entry_file.py")
    outside = AI_MODULES | {"urllib", "http", "socket", "requests", "httpx", "ssl"}
    for rel in readers:
        for node in ast.walk(ast.parse((SCRIPTS / rel).read_text(encoding="utf-8"))):
            found = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else []
            bad = [n for n in found if n.split(".")[0] in outside]
            assert not bad, f"{rel} imports {bad}"
    return f"{' and '.join(drafters)} call only Gateway.send; {len(readers)} reader and core modules name no AI or network module"


@check("ci", "a saved answer for the Power BI drafter works only in a test run, and the pipeline only dry-runs it")
def _():
    import os
    import subprocess
    answer = TMP / "saved_answer.txt"
    answer.write_text("- item: x", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("CI", "TF_BUILD")} | {"COUNTERSIGN_OFFLINE": "1"}
    run = subprocess.run([sys.executable, str(SCRIPTS / "draft_model.py"), "draft", "--response-file", str(answer)],
                         capture_output=True, text=True, timeout=120, env=env, cwd=PROJECT_ROOT)
    assert run.returncode != 0 and "automated tests only" in run.stderr, "a saved answer was accepted outside a test run"
    for rel in ("run_pipeline.ps1", ".github/workflows/checks.yml"):
        calls = [x for x in (PROJECT_ROOT / rel).read_text(encoding="utf-8").splitlines() if "draft_model.py" in x]
        assert calls, f"{rel} has no drafting dry run"
        assert all("--dry-run" in x and "--if-configured" in x for x in calls), f"{rel} runs the drafter for real"
    return "--response-file refused outside CI; run_pipeline.ps1 and the workflow run draft_model.py with --dry-run only"


SIGN_ITEM = "pbi:contoso-sales:measure:Sales:Order Count"


def _signing_contoso(level: str = "public", reference: str | None = None):
    """The drafted made-up model in a throwaway project with a made-up signer. Returns (project, who they are)."""
    from countersign_core.identity import GitIdentity
    root, _, _ = _draft_contoso(level, "claude", reference=reference)
    project = _Project(root)
    who = GitIdentity("Sam Sample", "sam.sample" + "@example.com")
    project.signers.write_text(yaml.safe_dump({"signers": {"sam-sample": {
        "name": who.name, "email": who.email, "role": "Business Owner"}}}), encoding="utf-8")
    return project, who


def _try_sign(project, who, **options) -> str | None:
    """Sign SIGN_ITEM in the throwaway project. Returns None when it was signed, else why not."""
    from countersign_core import ledger
    from countersign_core.signing import commit, plan_sign
    assert project.root.resolve() != PROJECT_ROOT.resolve(), "signing checks never touch the real ledger"
    plan = plan_sign(project, [SIGN_ITEM], "sam-sample", identity=who, **options)
    why = "; ".join(plan.problems + [x for c in plan.checks for x in (*c.problems, *c.not_checked)])
    try:
        commit(plan)
    except ledger.LedgerError:
        assert not (project.root / "governance" / "signoffs.jsonl").exists(), "a refused sign-off wrote to the ledger"
        assert not project.signed_dir.exists(), "a refused sign-off stored a snapshot"
        return why
    return None


def _change_draft(project, old: str, new: str) -> None:
    from countersign_core import model_drafting as md
    path = md.draft_path(project, "contoso-sales", SIGN_ITEM)
    text = path.read_text(encoding="utf-8")
    assert old in text, f"test setup: {old!r} isn't in the draft"
    path.write_text(text.replace(old, new), encoding="utf-8")


@check("model signing", "reviewing and rejecting Power BI drafts loads no AI, and no AI-side script loads them")
def _():
    import subprocess
    assert {"pbi_items", "pbi_review"} <= PERSON_MODULES, "AI-side scripts may load the Power BI signing code"
    probe = ("import sys\n" f"sys.path.insert(0, {str(SCRIPTS)!r})\n" "import review_model, sign\n"
             f"print(','.join(m for m in {sorted(AI_MODULES)!r} if m in sys.modules))\n")
    run = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, f"couldn't import review_model.py: {run.stderr.strip()[-300:]}"
    assert not run.stdout.strip(), f"review_model.py or sign.py loads {run.stdout.strip()}"
    return "review_model.py and sign.py load no AI-side module; pbi_items and pbi_review are barred from every AI-side script"


@check("model signing", "a best guess can't be signed without its own confirmation, whatever its file says")
def _():
    project, who = _signing_contoso()
    assert "--confirm-best-guess" in (_try_sign(project, who) or ""), "a best guess was signed without confirmation"
    _change_draft(project, "basis: best_guess", "basis: cited")
    assert _try_sign(project, who), "a best guess relabelled as cited was signed"
    _change_draft(project, "basis: cited", "basis: best_guess")
    assert _try_sign(project, who, confirm_best_guess=True) is None, "a confirmed best guess was refused"
    entry = _read_lines(project.root / "governance" / "signoffs.jsonl")[-1]
    assert entry.get("note"), "the ledger doesn't say that a best guess was confirmed"
    return "refused without the confirmation and when relabelled as cited; signed with it, and the ledger entry says so"


@check("model signing", "a stale, failing or tampered draft, or one of a model that isn't public, can't be signed")
def _():
    tampering = {
        "a stale draft": lambda p: _change_draft(p, "item_fingerprint: sha256:", "item_fingerprint: sha256:0"),
        "an added citation": lambda p: _change_draft(p, "evidence: []", "evidence:\n- {id: 'dbt:x', used_for: x, excerpt: x}"),
        "a failing text marked as passing": lambda p: _change_draft(p, "What the item records", "In 1999 it records"),
        "a draft the log doesn't know": lambda p: p.draft_log.unlink(),
    }
    for what, change in tampering.items():
        project, who = _signing_contoso()
        change(project)
        assert _try_sign(project, who, confirm_best_guess=True), f"{what} was signed"
    project, who = _signing_contoso("internal")
    assert "level is internal" in (_try_sign(project, who, confirm_best_guess=True) or ""), "an internal model's item was signed"
    return f"{len(tampering)} altered drafts and an internal model's draft refused; nothing written to the ledger or snapshots"


@check("model signing", "a draft citing evidence that isn't public can't be signed, and the committed log keeps only hashes of "
                        "it, even for a public model")
def _():
    from unittest import mock
    from countersign_core import model_drafting as md
    for level in ("internal", "public"):
        # An internal source isn't released for a public model at all (the next check). That rule is switched off here, so
        # this proves the rules behind it hold on their own.
        with mock.patch.object(md, "public_only", lambda ctx: False):
            project, who = _signing_contoso(reference=level)
        log = _read_lines(project.draft_log)
        lines = [e for e in log if e.get("evidence_cited")]
        assert any(e["item"] == SIGN_ITEM for e in lines), f"nothing cited the {level} document, so nothing was tested"
        assert all(e["model_level"] == "public" for e in log), "test setup: the model isn't public"
        kept = CITED_TEXT in json.dumps(log)
        why = _try_sign(project, who)
        if level == "public":
            assert kept and why is None, f"a draft on public evidence lost its text or was refused: {why}"
            project, who = _signing_contoso(reference=level)               # the same, but its source is reclassified first
            document = project.root / "reference" / "orders.md"
            document.write_text(document.read_text(encoding="utf-8").replace("Sensitivity: public", "Sensitivity: confidential"),
                                encoding="utf-8")
            assert "isn't public" in (_try_sign(project, who) or ""), "signed although its source is confidential now"
            continue
        assert not kept, f"text resting on a {level} document is in the committed log"
        assert all("description_sha256" in e and e["evidence_not_public"] == [CITED_ID] for e in lines), "no hash or level"
        assert "isn't public" in (why or ""), f"a draft citing a {level} document was signed or refused for another reason: {why}"
    return ("internal evidence: refused with the reason, hashes only; a source made confidential after drafting: refused; "
            "public evidence: signed, text kept")


@check("model drafting", "a public model's request holds public evidence only, and the dry run lists what is withheld")
def _():
    import contextlib
    import io
    import draft_model as dm
    from countersign_core import model_drafting as md
    planted = "Sales orders are counted once each."
    for level in ("internal", "confidential", "public"):
        root, prompts, _ = _draft_contoso("public", "claude", reference=level)
        sent, public = "\n".join(prompts), level == "public"
        assert prompts and (planted in sent) == public and (CITED_ID in sent) == public, f"wrong release of a {level} document"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            dm.dry_run(Gateway(policy_path=root / "test_policy.yml", env={}, responder=lambda *a: ""), "claude",
                       md.load_run(_Project(root), include_passing=True)[0], redraft=True)
        assert (f"{CITED_ID}  {level}" in out.getvalue()) != public, f"the dry run is wrong about a {level} document"
        assert planted not in out.getvalue(), "the dry run prints a source's text"
    _, prompts, _ = _draft_contoso("internal", "claude", reference="internal")
    assert planted in "\n".join(prompts), "an internal model lost its internal evidence, so this check proves nothing"
    return "internal and confidential documents withheld from a public model and listed; a public one sent"


@check("model signing", "snapshots, the ledger, review output and rejections hold no formula, M text or planted person, and "
                        "a signed text that isn't in the model yet never counts as signed")
def _():
    import contextlib
    import io
    from unittest import mock
    import review_model
    from countersign_core import pbi_items, pbi_review
    project, who = _signing_contoso()
    out = io.StringIO()
    with mock.patch.object(review_model, "Project", lambda: project), contextlib.redirect_stdout(out), \
            mock.patch.object(sys, "argv", ["review_model.py", "review", SIGN_ITEM]):
        try:
            review_model.main()
        except SystemExit as e:
            assert e.code == 0, f"the review failed: {e.code}"
    assert _try_sign(project, who, confirm_best_guess=True) is None, "the draft couldn't be signed, so nothing was tested"
    report = pbi_items.report(project)
    counts = report.models[0].counts
    assert counts.get(pbi_items.NOT_IN_MODEL) == 1 and not counts.get("signed"), f"counted as signed: {counts}"
    assert not pbi_items.statuses(project, pbi_items.load(project))[SIGN_ITEM].counts_as_signed, "it counts as signed"
    pbi_review.reject_powerbi_draft(project, SIGN_ITEM, "not what it counts", identity=who)
    line = _read_lines(project.draft_log)[-1]
    assert line["event"] == "rejected" and line["rejected_by"] == "sam-sample", "the rejection doesn't say who"
    places = {"the review": out.getvalue(), "the ledger": (project.root / "governance" / "signoffs.jsonl").read_text("utf-8"),
              "a snapshot": "".join(p.read_text("utf-8") for p in project.signed_dir.glob("*.json")),
              "the draft log": project.draft_log.read_text("utf-8"), "the Status lines": "\n".join(report.lines)}
    for place, text in places.items():
        found = [w for w in (*NEVER_IN_A_PIECE, "DISTINCTCOUNT") if w in text]
        assert not found, f"{found} in {place}"
    return f"{len(places)} places clean; one item signed, shown as not yet in the model and not counted"


MODEL_TEXT_ITEM = "pbi:contoso-sales:measure:Sales:Net Revenue"       # the made-up model already describes it


def _sales_file(project) -> Path:
    path = next((project.root / "fixtures" / "powerbi_model" / "contoso").glob("*/definition/tables/Sales.tmdl"))
    assert PROJECT_ROOT.resolve() not in path.resolve().parents, "this check changes only a throwaway copy of the model"
    return path


def _change_sales(project, old: str, new: str) -> None:
    path = _sales_file(project)
    text = path.read_bytes().decode("utf-8")
    assert old in text, f"test setup: {old!r} isn't in the model"
    path.write_bytes(text.replace(old, new, 1).encode("utf-8"))


@check("model signing", "signing from the model refuses what any sign-off refuses, and the entry and snapshot say there was no draft")
def _():
    from countersign_core import ledger, pbi_items, snapshots
    from countersign_core.identity import GitIdentity
    from countersign_core.signing import commit, plan_sign
    line = "/// Revenue from completed orders, in US dollars, after returns. Excludes tax and shipping."

    def refused(project, who, item=MODEL_TEXT_ITEM, change=None) -> str:
        plan = plan_sign(project, [item], "sam-sample", identity=who, from_model=True)
        if change:
            assert plan.ok, "test setup: the plan has problems already"
            change()
        try:
            commit(plan)
        except ledger.LedgerError as e:
            assert not (project.root / "governance" / "signoffs.jsonl").exists(), "a refused sign-off wrote to the ledger"
            assert not project.signed_dir.exists(), "a refused sign-off stored a snapshot"
            return "; ".join(plan.problems + [x for c in plan.checks for x in (*c.problems, *c.not_checked)]) or str(e)
        raise AssertionError(f"{item} was signed")

    project, who = _signing_contoso("internal")
    assert "level is internal" in refused(project, who), "refused for another reason"
    project, who = _signing_contoso()
    assert "a person is inside" in refused(project, who, "pbi:contoso-sales:measure:Sales:Notes Link"), "refused for another reason"
    refused(project, GitIdentity("Somebody Else", "somebody.else" + "@example.com"))
    assert "changed since it was shown" in refused(project, who, change=lambda: _change_sales(project, line, line + " Also more.")), \
        "refused for another reason"
    _change_sales(project, line + " Also more.", "/// TBD")
    refused(project, who)
    _change_sales(project, "/// TBD", line)
    entry, = commit(plan_sign(project, [MODEL_TEXT_ITEM], "sam-sample", identity=who, from_model=True))
    signed = snapshots.read_snapshot(project, entry["fingerprint"])
    assert entry.get("note") == pbi_items.FROM_MODEL_NOTE, "the ledger doesn't say there was no draft"
    assert (signed["basis"], signed["evidence"]) == ("from_model", []), "the snapshot claims a draft or evidence"
    return "not public, a person inside, somebody else, changed since shown and failing the rules: refused; then signed and marked"


@check("model signing", "a description changed in the model after signing is shown as changed and never counts as signed")
def _():
    from countersign_core import ledger, pbi_items
    from countersign_core.signing import commit, plan_sign
    project, who = _signing_contoso()
    commit(plan_sign(project, [MODEL_TEXT_ITEM], "sam-sample", identity=who, from_model=True))

    def now():
        return pbi_items.statuses(project, pbi_items.load(project))[MODEL_TEXT_ITEM]

    assert now().status == ledger.SIGNED and now().counts_as_signed, "test setup: the signed text in the model doesn't count"
    _change_sales(project, "after returns. Excludes", "before returns. Excludes")
    assert now().status == pbi_items.CHANGED_IN_MODEL and not now().counts_as_signed, f"one changed word reads as {now().status}"
    assert [s.key for s in pbi_items.report(project).edited] == [MODEL_TEXT_ITEM], "verify doesn't report it"
    return "one changed word: shown as changed in the model, not counted, and reported by verify"


def _plan_contoso_batch(project, who, include=()):
    from countersign_core.signing import BatchFilters, plan_batch
    assert project.root.resolve() != PROJECT_ROOT.resolve(), "signing checks never touch the real ledger"
    return plan_batch(project, "sam-sample", BatchFilters("contoso-sales"), include, identity=who)


def _batch_contoso(level: str = "public", reference: str | None = None):
    """_signing_contoso, with the made-up signer owning the model and allowed to sign in bulk."""
    project, who = _signing_contoso(level, reference)
    folder = {**yaml.safe_load(project.settings.read_text(encoding="utf-8"))["model_source"]["folders"][0], "owner": "sam-sample"}
    settings_edit.set_value(project.settings, "model_source.folders", [folder])
    settings_edit.set_value(project.settings, "signing.bulk.roles", ["Business Owner"])
    settings_edit.set_value(project.settings, "signing.bulk.enabled", True)
    return project, who


@check("bulk sign-off", "only signing.commit_batch writes a batch, only sign.py calls it, and no AI-side script or the review app "
                        "can reach it")
def _():
    from countersign_core import ledger
    from countersign_core.app_settings import WRITE_NAMES
    entry_points = {"plan_batch", "commit_batch"}

    def sets_a_field(node) -> bool:
        return isinstance(node, ast.Constant) and node.value in ledger.BATCH_FIELDS \
            or isinstance(node, ast.keyword) and node.arg in ledger.BATCH_FIELDS \
            or getattr(node, "id", getattr(node, "attr", None)) == "BATCH_FIELDS"

    writers, callers = set(), set()
    for path in sorted(SCRIPTS.rglob("*.py")):
        rel = path.relative_to(SCRIPTS).as_posix()
        if rel in ("countersign_core/ledger.py", "check_ai_safety.py"):        # the rules themselves, and this test of them
            continue
        for top in ast.parse(path.read_text(encoding="utf-8")).body:
            for node in ast.walk(top):
                if sets_a_field(node):
                    writers.add((rel, getattr(top, "name", "module level")))
                names = {getattr(node, "id", None), getattr(node, "attr", None)}
                names |= {node.name} if isinstance(node, ast.alias) else set()
                names |= {node.value} if isinstance(node, ast.Constant) and isinstance(node.value, str) else set()
                if names & entry_points:
                    callers.add(rel)
    assert writers == {("countersign_core/signing.py", "commit_batch")}, f"batch fields are set in {sorted(writers)}"
    # app_settings.py names commit_batch only to bar the review app from it.
    assert callers == {"sign.py", "countersign_core/app_settings.py"}, \
        f"bulk sign-off is named in {sorted(callers)}"
    assert "commit_batch" in WRITE_NAMES, "the review app may use commit_batch"
    assert "signing" in PERSON_MODULES, "AI-side scripts may load signing.py"
    return "set in one function, called by sign.py only; signing.py is barred from AI-side scripts, commit_batch from the app"


@check("bulk sign-off", "a batch never signs a draft single sign-off would refuse, and a best guess only when it is added back by "
                        "name")
def _():
    from countersign_core import ledger
    from countersign_core.signing import commit_batch
    tampering = {
        "a stale draft": lambda p: _change_draft(p, "item_fingerprint: sha256:", "item_fingerprint: sha256:0"),
        "a best guess relabelled as cited": lambda p: _change_draft(p, "basis: best_guess", "basis: cited"),
        "a failing text": lambda p: _change_draft(p, "What the item records", "In 1999 it records"),
        "a draft the log doesn't know": lambda p: p.draft_log.unlink(),
        "a model that isn't public": None,
        "a model that can't be read": lambda p: settings_edit.set_value(p.settings, "adapters.model_source", "none"),
    }
    for what, change in tampering.items():
        project, who = _batch_contoso("public" if change else "internal")
        if change:
            change(project)
        for include in ((), (SIGN_ITEM,)):
            batch = _plan_contoso_batch(project, who, include)
            assert SIGN_ITEM not in [c.item.id for c in batch.plan.checks], f"{what} is in a batch (added back: {bool(include)})"
        assert not batch.ok, f"{what} could be added back"
        try:
            commit_batch(batch, reviewed=True, count=len(batch.plan.checks))
        except ledger.LedgerError:
            pass
        else:
            raise AssertionError(f"a batch asking for {what} was written")
        assert not (project.root / "governance" / "signoffs.jsonl").exists(), f"{what}: something was written"
    project, who = _batch_contoso()
    left = _plan_contoso_batch(project, who)
    assert not left.plan.checks and SIGN_ITEM in [o.item for o in left.left_out if o.can_add], "a best guess wasn't left out"
    batch = _plan_contoso_batch(project, who, (SIGN_ITEM,))
    for reviewed, count in ((False, 1), (True, 2)):
        try:
            commit_batch(batch, reviewed=reviewed, count=count)
        except ledger.LedgerError:
            continue
        raise AssertionError("a batch was written without the review and the right count")
    written = commit_batch(batch, reviewed=True, count=1).written
    assert [(e["item"], e.get("batch_exception")) for e in written] == [(SIGN_ITEM, True)] and written[0].get("note"), \
        "a best guess added back by name wasn't signed and marked"
    return f"{len(tampering)} drafts refused, added back or not; a best guess left out, then signed and marked once named"


@check("bulk sign-off", "an item changed between the summary and the write is dropped, and the rest are signed with the right count")
def _():
    from countersign_core import ledger
    from countersign_core.ledger_store import ledger_store
    from countersign_core.signing import commit_batch
    project, who = _batch_contoso(reference="public")
    # Every cited draft here has a conflict, so three are added back by name.
    cited = [o.item for o in _plan_contoso_batch(project, who).left_out if o.can_add and "conflict" in o.reason]
    batch = _plan_contoso_batch(project, who, [SIGN_ITEM, *[i for i in cited if i != SIGN_ITEM][:2]])
    shown = [c.item.id for c in batch.plan.checks]
    assert batch.ok and SIGN_ITEM in shown and len(shown) > 2, f"too few cited drafts to test with: {shown}"
    _change_draft(project, CITED_TEXT[:12], "Changed. " + CITED_TEXT[:12])
    result = commit_batch(batch, reviewed=True, count=len(shown))
    assert [d.item for d in result.dropped] == [SIGN_ITEM], f"dropped: {[d.item for d in result.dropped]}"
    assert [e["item"] for e in result.written] == [i for i in shown if i != SIGN_ITEM], "the rest weren't signed"
    assert {e["batch_size"] for e in result.written} == {len(shown) - 1}, "batch_size isn't the number written"
    store = ledger_store(project)
    assert not ledger.verify_chain(store) + ledger.verify_entries(store), "the ledger doesn't verify"
    return f"{len(shown)} shown, 1 changed and dropped, {len(result.written)} signed in one batch; the ledger verifies"


@check("model drafting", "the demo's Power BI model levels, and its catalog's level, are the pinned ones")
def _():
    from countersign_core.policy_baseline import DEMO_CATALOG_LEVEL, DEMO_MODEL_LEVELS
    from countersign_core.settings import load_setting, model_entry
    entries = [model_entry(e) for e in load_setting(_Project(PROJECT_ROOT), "model_source")["folders"]]
    found = {e["folder"]: (e["sensitivity"], e["lowered_because"] is not None) for e in entries}
    assert found == DEMO_MODEL_LEVELS, (
        f"model_source.folders says {found}, not the pinned {DEMO_MODEL_LEVELS}. Model levels sit outside the policy "
        "fingerprint; if you changed one on purpose, update DEMO_MODEL_LEVELS in "
        "scripts/countersign_core/policy_baseline.py in the same commit")
    shown = ", ".join(f"{Path(k).name} {v[0] or 'none'}" for k, v in sorted(found.items()))
    level = load_setting(_Project(PROJECT_ROOT), "catalog")["sensitivity"]
    assert level == DEMO_CATALOG_LEVEL, (
        f"catalog.sensitivity is {level}, not the pinned {DEMO_CATALOG_LEVEL}. Public catalog text can reach AI as evidence; if "
        "you changed it on purpose, update DEMO_CATALOG_LEVEL in scripts/countersign_core/policy_baseline.py in the same commit")
    return f"{shown}; none lowered; catalog texts {level}"


# ---------------------------------------------------------------- writing to model files (Connectors C7)

FEC_MODEL = PROJECT_ROOT / "powerbi" / "FEC.SemanticModel"


def _writing_contoso(level: str = "public"):
    """The made-up model in a throwaway project, owned by the made-up signer, with SIGN_ITEM signed when the level allows it.
    Returns (project, who they are, the model folder)."""
    project, who = _batch_contoso(level)
    if level == "public":
        why = _try_sign(project, who, confirm_best_guess=True)
        assert why is None, f"test setup: couldn't sign: {why}"
    return project, who, _sales_file(project).parents[2]


def _plan_model_write(project, who, desktop: str = "closed"):
    from countersign_core import model_writeback as mw
    assert project.root.resolve() != PROJECT_ROOT.resolve(), "write checks never touch the real model"
    return mw.plan_write(project, "contoso-sales", identity=who, desktop=lambda: desktop)


def _write_stops(plan) -> str:
    """Try to write a plan that must be refused; returns why it was."""
    from countersign_core import model_writeback as mw
    folder = plan.folder
    before = _model_bytes(folder)
    try:
        mw.write_plan(plan, plan.count)
    except mw.WritebackError as e:
        assert _model_bytes(folder) == before, "a refused write changed a model file"
        assert not mw.backups(plan.project), "a refused write left a backup"
        return str(e)
    raise AssertionError("it was written")


def _model_bytes(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@check("model writing", "writing descriptions changes only description lines, whatever a file's line endings or byte-order mark (copies of both "
                        "models)")
def _():
    import shutil
    from countersign_core import model_writeback as mw, pbip_model
    from countersign_core.model_pieces import model_items
    from countersign_core.service_scan import identity_patterns
    patterns, size, total = identity_patterns(), 2048 * 1024, 0
    for source in (MODEL_FIXTURE, FEC_MODEL):
        for style in ("LF", "CRLF", "byte-order mark"):
            folder = Path(tempfile.mkdtemp(prefix="countersign_lines_", dir=TMP)) / source.name
            shutil.copytree(source, folder, ignore=shutil.ignore_patterns(".pbi"))
            for path in folder.glob("definition/tables/*.tmdl"):
                data = path.read_bytes().replace(b"\r\n", b"\n")
                data = data if style == "LF" else data.replace(b"\n", b"\r\n")
                path.write_bytes((mw.BOM if style == "byte-order mark" else b"") + data)
            model = pbip_model.read_model("copy", folder, size, patterns)
            texts = {i.key: mw.Block('Made-up words, "quoted", for a caf\u00e9.\n\nA second part.') for _, i in model_items(model)}
            for c in mw.new_files(model, patterns, size, 5, texts):
                def others(data: bytes) -> list[bytes]:
                    return [x for x in data.removeprefix(mw.BOM).splitlines(True) if not x.lstrip(b"\t").startswith(b"///")]
                assert others(c.after) == others(c.before), f"{source.name}, {style}: a line that isn't a description changed"
                assert c.after.count(mw.BOM) == c.before.count(mw.BOM), f"{source.name}, {style}: the byte-order mark moved"
                crlf = b"\r\n" in c.before
                assert c.after.count(b"\r\n") == (c.after.count(b"\n") if crlf else 0), f"{source.name}, {style}: mixed line endings"
                (folder / c.file).write_bytes(c.after)
            again = pbip_model.read_model("copy", folder, size, patterns)
            held = {i.key: i.description for _, i in model_items(again)}
            assert held == {k: b.text for k, b in texts.items()}, f"{source.name}, {style}: a description doesn't read back"
            total += 1
    return f"{total} copies: every description written and read back, every other line identical, line endings and marks kept"


@check("model writing", "writing metric endings and links changes only description lines and the one Countersign_MetricLink line, and taking "
                        "them out gives back the same bytes (copies of both models, LF and CRLF)")
def _():
    import shutil
    from countersign_core import metric_ending, model_writeback as mw, pbip_model
    from countersign_core.service_scan import identity_patterns
    patterns, size, total = identity_patterns(), 2048 * 1024, 0
    ending = "Metric: Made-up metric (MET-0001)"
    value = '{"v":1,"catalog":"0123abcd","metric":"made-up","id":"MET-0001","signed":"sha256:0123abcd"}'

    def write(folder, block):
        model = pbip_model.read_model("copy", folder, size, patterns)
        changes = mw.new_files(model, patterns, size, 5, {m.key: block(m) for m in model.measures})
        for c in changes:
            (folder / c.file).write_bytes(c.after)
        return changes

    def rest(data: bytes) -> list[bytes]:
        """Every other line, blank ones aside: the writer may add one blank line before its annotation."""
        return [x for x in data.splitlines(True) if x.strip() and not x.lstrip(b"\t").startswith((b"///", b"annotation Countersign_MetricLink "))]

    for source in (MODEL_FIXTURE, FEC_MODEL):
        for crlf in (False, True):
            folder = Path(tempfile.mkdtemp(prefix="countersign_endings_", dir=TMP)) / source.name
            shutil.copytree(source, folder, ignore=shutil.ignore_patterns(".pbi"))
            for path in folder.glob("definition/tables/*.tmdl"):
                data = path.read_bytes().replace(b"\r\n", b"\n")
                path.write_bytes(data.replace(b"\n", b"\r\n") if crlf else data)
            what = f"{source.name}, {'CRLF' if crlf else 'LF'}"
            write(folder, lambda m: mw.Block("Made-up words.", link=mw.Link(None)))
            plain = _model_bytes(folder)
            changes = write(folder, lambda m: mw.Block(metric_ending.add_to(m.description, ending), link=mw.Link(value)))
            for c in changes:
                assert rest(c.after) == rest(c.before), f"{what}: another line changed"
                blank = [sum(not x.strip() for x in d.splitlines()) for d in (c.before, c.after)]
                assert blank[1] - blank[0] == len(c.edits), f"{what}: more than one blank line per annotation"
                assert c.after.count(b"\r\n") == (c.after.count(b"\n") if crlf else 0), f"{what}: mixed line endings"
            found = pbip_model.read_model("copy", folder, size, patterns).measures
            assert found and all((m.description, m.ending) == ("Made-up words.", ending) and m.metric_link for m in found), \
                f"{what}: an ending or link doesn't read back"
            write(folder, lambda m: mw.Block(m.description, link=mw.Link(None)))
            assert _model_bytes(folder) == plain, f"{what}: taking them out didn't give back the same bytes"
            total += len(found)
    return f"{total} endings and links written, read back and taken out: every other line identical, then the same bytes"


@check("model writing", "a metric ending never reaches AI: not in a request, not as evidence, and a draft that ends like one is refused")
def _():
    from countersign_core import metric_ending, model_drafting as md
    planted = "Metric: Planted zebra metric (MET-9876)"
    body = "Made-up words about this measure, long enough to pass every rule on length."

    def plant(folder: Path) -> None:
        path = folder / "definition" / "tables" / "Sales.tmdl"
        lines = path.read_bytes().decode("utf-8").split("\n")
        for at in reversed([i for i, x in enumerate(lines) if x.startswith("\tmeasure ")]):
            start = at
            while lines[start - 1].startswith("\t///"):
                start -= 1
            lines[start:at] = [f"\t/// {body}", "\t///", f"\t/// {planted}"]
        path.write_bytes("\n".join(lines).encode("utf-8"))

    root, prompts, printed = _draft_contoso("public", "claude", change=plant)
    sent = "\n".join(prompts)
    assert body in sent, "test setup: no description with an ending was in a request"
    drafts = "".join(p.read_text(encoding="utf-8") for p in (root / "drafts").rglob("*") if p.is_file())
    assert drafts, "test setup: nothing was drafted"
    for where, text in (("a request", sent), ("a draft", drafts), ("what the drafter prints", printed)):
        assert "zebra" not in text and "MET-9876" not in text, f"a metric ending is in {where}"
    runs, problem = md.load_run(_Project(root), include_passing=True)
    assert problem is None, problem
    target = next(md.Target(t, t.measures[0]) for t in runs[0].context.model.tables if t.measures)
    problems, _ = md.check_text(runs[0].context, target, f"{body}\n\n{planted}", [])
    assert metric_ending.REFUSED in [p.text for p in problems], "a draft that ends like a metric ending was accepted"
    return f"{len(prompts)} requests hold the descriptions and no ending; a draft or signed text that ends like one is refused"


@check("model writing", "the writer replaces only definition/**/*.tmdl inside the model folder, with one call that does it")
def _():
    from countersign_core import model_writeback as mw
    folder = _model_copy()
    before = _model_bytes(folder)
    outside = folder.parent / "outside"
    outside.mkdir()
    (outside / "x.tmdl").write_bytes(b"table X\n")
    _make_directory_link(folder / "definition" / "linked", outside)
    paths = (".pbi/cache.abf", ".pbi/localSettings.json", "definition/.pbi/x.tmdl", "definition.pbism", "Copilot/schema.json",
             "definition/x.json", "../outside/x.tmdl", "definition/../../outside/x.tmdl", "C:/outside/x.tmdl",
             "definition/linked/x.tmdl")
    for rel in paths:
        why = mw._replace_model_file(folder, mw.FileChange(rel, b"table X\n", b"planted", []), 2048 * 1024)
        assert why is not None and why.code == "file_refused", f"{rel} wasn't refused"
    assert (outside / "x.tmdl").read_bytes() == b"table X\n", "a file outside the model was changed"
    assert {k: v for k, v in _model_bytes(folder).items() if "linked" not in k} == before, "a refused path changed a file"
    tree = ast.parse((SCRIPTS / "countersign_core" / "model_writeback.py").read_text(encoding="utf-8"))
    writers: dict[str, list[str]] = {}
    for function in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        for node in ast.walk(function):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            on_os = isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in ("os", "shutil")
            if name in ("open", "write_bytes", "write_text", "rename") or (on_os and name in (
                    "replace", "rename", "copy", "copy2", "copyfile", "move", "copytree")):
                writers.setdefault(function.name, []).append(name)
    expected = {"_log": ["open"], "_save_backup": ["write_bytes", "write_bytes"], "_replace_model_file": ["open", "replace"]}
    assert {k: sorted(v) for k, v in writers.items()} == expected, f"the writer's file calls changed: {writers}"
    shown = (SCRIPTS / "apply_model.py").read_text(encoding="utf-8")
    assert not re.search(r"\bopen\(|write_text|write_bytes|os\.", shown), "apply_model.py touches files itself"
    return f"{len(paths)} other paths refused, links included; one os.replace, in _replace_model_file; the rest writes backups and the log"


@check("model writing", "the writer loads no AI and no network library, and no AI-side script, MCP server or review app loads it")
def _():
    import subprocess
    assert "model_writeback" in PERSON_MODULES, "AI-side scripts may load the writer"

    def loaded(*modules: str) -> set[str]:
        probe = ("import sys\n" f"sys.path.insert(0, {str(SCRIPTS)!r})\n" f"for m in {list(modules)!r}: __import__(m)\n"
                 "print(','.join(sorted(sys.modules)))\n")
        run = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=120)
        assert run.returncode == 0, f"could not import {', '.join(modules)}: {run.stderr.strip()[-300:]}"
        return set(run.stdout.strip().splitlines()[-1].split(","))

    bad = loaded("apply_model") & {*AI_SCRIPTS, "streamlit", "requests", "httpx", "anthropic", "google.genai", "http.client",
                                   "urllib.request", "powerbi_admin_api"}
    assert not bad, f"apply_model.py loads {', '.join(sorted(bad))}"
    writer = {"apply_model", "countersign_core.model_writeback"}
    reached = loaded(*AI_SCRIPTS, "ai_exposure_report", "countersign_core.status") & writer
    assert not reached, f"an AI-side script, the exposure report or the Status screen's core loads {', '.join(sorted(reached))}"
    named = [p.name for p in (SCRIPTS / "review_app").rglob("*.py")
             if re.search(r"model_writeback|apply_model", p.read_text(encoding="utf-8"))]
    assert not named, f"the review app names the writer: {', '.join(named)}"
    return (f"apply_model.py loads no gateway, network library or Power BI client; {', '.join(AI_SCRIPTS)}, the exposure report, the "
            "Status screen and the review app never load the writer")


@check("model writing", "only a current signature is written: unsigned, edited, changed, revoked, older, failing and altered are left out")
def _():
    from countersign_core.signing import revoke

    def code(expected, change) -> str:
        project, who, _ = _writing_contoso()
        change(project, who)
        plan = _plan_model_write(project, who)
        assert SIGN_ITEM not in {e.key for e in plan.edits}, f"{expected}: it would be written"
        return next(o.code for o in plan.left_out if o.item == SIGN_ITEM)

    def rubric(project, old, new):
        head, tail = project.rubric.read_text(encoding="utf-8").split("\npower_bi_measures:")
        if old.startswith("version"):
            head = head.replace(old, new, 1)
        project.rubric.write_text(head + "\npower_bi_measures:" + tail.replace(old, new, 1), encoding="utf-8")

    def alter(project, who):
        path = next(project.signed_dir.glob("*.json"))
        signed = path.read_bytes()
        path.write_bytes(signed.replace(b'"description":"', b'"description":"Altered. ', 1))
        assert path.read_bytes() != signed, "test setup: the signed text wasn't altered"

    cases = {
        "edited": lambda p, w: _change_sales(p, "DISTINCTCOUNT", "COUNT"),
        "changed": lambda p, w: _change_sales(p, "\tmeasure 'Order Count'", "\t/// Other words.\n\tmeasure 'Order Count'"),
        "revoked": lambda p, w: revoke(p, SIGN_ITEM, "sam-sample", "a check", identity=w),
        "older_rubric": lambda p, w: rubric(p, "version: 1", "version: 2"),
        "fails_rules": lambda p, w: rubric(p, "min_length: 60", "min_length: 600"),
        "not_checked": alter,
    }
    for expected, change in cases.items():
        found = code(expected, change)
        assert found == expected, f"{expected}: left out as {found}"
    project, who, _ = _writing_contoso()
    plan = _plan_model_write(project, who)
    assert [e.key for e in plan.edits] == [SIGN_ITEM], "something other than the one signed item would be written"
    assert "unsigned" in {o.code for o in plan.left_out}, "unsigned items aren't listed as left out"
    return f"unsigned, {', '.join(cases)}: all left out; the one current signature is in the plan"


@check("model writing", "a write in CI is refused outside a temporary copy, and the pipeline and the workflow never write or undo")
def _():
    from unittest import mock
    from countersign_core import model_writeback as mw, runtime
    project, who, _ = _writing_contoso()
    with mock.patch.object(runtime, "in_ci", return_value=True):
        assert not _plan_model_write(project, who).stops, "a temporary copy is refused in CI, so the tests can't run there"
        with mock.patch.object(mw, "DEFAULT_ROOT", project.root):
            plan = _plan_model_write(project, who)
            assert "ci" in [r.code for r in plan.stops] and "never run in CI" in _write_stops(plan), "CI could write"
    callers = [PROJECT_ROOT / "run_pipeline.ps1", PROJECT_ROOT / "setup.ps1", PROJECT_ROOT / "run_app.ps1",
               *(PROJECT_ROOT / ".github" / "workflows").glob("*.yml"), *(PROJECT_ROOT / ".githooks").iterdir()]
    bad = [p.name for p in callers for line in p.read_text(encoding="utf-8").splitlines()
           if "apply_model" in line and re.search(r"--(write|undo)\b", line)]
    assert not bad, f"{', '.join(bad)} writes to a model"
    return f"refused in CI unless the whole project is a temporary copy; none of {len(callers)} scripts, hooks and workflows writes or undoes"


def _write_stops_kept(mw, plan) -> None:
    try:
        mw.write_plan(plan, plan.count)
    except mw.WritebackError:
        return
    raise AssertionError("it was written")


@check("model writing", "backups are git-ignored, and the write log holds no description, formula or person, nor an item that isn't public")
def _():
    import subprocess
    from countersign_core import model_writeback as mw, pbi_items
    ignored = subprocess.run(["git", "check-ignore", "-q", "backups/model/fec/x/files/x.tmdl"], cwd=PROJECT_ROOT,
                             capture_output=True, timeout=60)
    assert ignored.returncode == 0, "backups/ isn't in .gitignore"
    project, who, _ = _writing_contoso()
    signed = pbi_items.statuses(project, pbi_items.load(project))[SIGN_ITEM].definition["description"]
    plan = _plan_model_write(project, who)
    mw.write_plan(plan, plan.count)
    _write_stops_kept(mw, _plan_model_write(project, who, "running"))
    log = project.model_writes_log.read_text(encoding="utf-8")
    assert SIGN_ITEM in log and "desktop_running" in log, "test setup: the write or the refusal isn't logged"
    for what, text in {"a description": signed[:40], "a formula": "DISTINCTCOUNT", "a name": who.name, "an email": who.email,
                       **{f"planted person {n}": t for n, t in enumerate(MODEL_PLANTED_PEOPLE)}}.items():
        assert text not in log, f"the write log holds {what}"
    project, who, _ = _writing_contoso("internal")
    _write_stops(_plan_model_write(project, who))
    log = project.model_writes_log.read_text(encoding="utf-8")
    assert "not_public" in log and "pbi:" not in log, "the write log names items of a model that isn't public"
    return "backups/ ignored; the log holds item IDs, hashes and reason codes only, and no item ID for a model that isn't public"


@check("model writing", "a plan that is out of date, or an open Power BI Desktop, writes nothing")
def _():
    from countersign_core import model_writeback as mw
    project, who, folder = _writing_contoso()
    assert "Desktop is running" in _write_stops(_plan_model_write(project, who, "running")), "refused for another reason"
    assert "not checked" in _write_stops(_plan_model_write(project, who, "unknown")), "an unknown Desktop state counts as closed"
    plan = _plan_model_write(project, who)
    _change_sales(project, "summarizeBy: sum", "summarizeBy: none")
    before = _model_bytes(folder)
    result = mw.write_plan(plan, plan.count)
    assert not result.written and [r.code for _, r in result.refused_files] == ["file_changed"], "an old plan was written"
    assert _model_bytes(folder) == before, "an old plan changed the model"
    plan = _plan_model_write(project, who)
    ledger_file = project.root / "governance" / "signoffs.jsonl"
    head = plan.ledger_head
    plan.ledger_head = "sha256:" + "0" * 64
    assert head != plan.ledger_head and "the ledger changed" in _write_stops(plan), "a plan from an older ledger was written"
    assert ledger_file.exists(), "test setup: no ledger"
    return "Desktop open or not known, a file changed since the diff, and a ledger changed since the diff: nothing written"


@check("model writing", "undoing a write gives back the exact bytes, and neither adds a ledger entry")
def _():
    from countersign_core import model_writeback as mw, pbi_items
    project, who, folder = _writing_contoso()
    ledger_file = project.root / "governance" / "signoffs.jsonl"
    before, entries = _model_bytes(folder), ledger_file.read_bytes()
    plan = _plan_model_write(project, who)
    result = mw.write_plan(plan, plan.count)
    assert result.written and _model_bytes(folder) != before, "test setup: nothing was written"
    undo = mw.plan_undo(project, result.backup_id, identity=who, desktop=lambda: "closed")
    mw.write_plan(undo, undo.count)
    assert _model_bytes(folder) == before, "the undo didn't give back the exact bytes"
    assert ledger_file.read_bytes() == entries, "a write or undo touched the ledger"
    status = pbi_items.statuses(project, pbi_items.load(project))[SIGN_ITEM]
    assert status.status == pbi_items.NOT_IN_MODEL, f"after the undo the item reads as {status.status}"
    return "every byte back as it was, the ledger untouched, and the item is signed, not yet in the model"


def mock_network_refused():
    """Every way to open a connection raises: whatever runs inside can't reach the network."""
    import contextlib
    import socket
    import ssl
    from unittest import mock

    @contextlib.contextmanager
    def blocked():
        def refuse(*_a, **_k):
            raise OSError("the network is blocked in the safety checks")
        with mock.patch.object(socket, "socket", refuse), mock.patch.object(socket, "create_connection", refuse), \
                mock.patch.object(socket, "getaddrinfo", refuse), mock.patch.object(ssl.SSLContext, "wrap_socket", refuse):
            yield
    return blocked()


# ---------------------------------------------------------------- the governance catalog (Connectors C8a)

CATALOG_MODULES = ("countersign_core.catalog", "countersign_core.catalog_fixture", "countersign_core.catalog_store",
                   "countersign_core.catalog_rules", "countersign_core.catalog_openmetadata", "countersign_core.formula_fit",
                   "scan_catalog")
CATALOG_EVIDENCE = ("countersign_core.catalog_evidence", "countersign_core.catalog_store", "countersign_core.catalog")
CATALOG_FILES = ("countersign_core/catalog.py", "countersign_core/catalog_fixture.py", "countersign_core/catalog_store.py",
                 "countersign_core/catalog_rules.py", "countersign_core/catalog_openmetadata.py",
                 "countersign_core/formula_fit.py", "countersign_core/catalog_evidence.py", "scan_catalog.py")
CATALOG_RUNS = ({"--read", "--if-configured"}, {"--checks", "--if-configured", "--expect-fixture"})
_CATALOG_PROJECT = None


def _loaded_by(*modules: str) -> set[str]:
    import subprocess
    probe = ("import sys\n" f"sys.path.insert(0, {str(SCRIPTS)!r})\n" f"for m in {list(modules)!r}: __import__(m)\n"
             "print(','.join(sorted(sys.modules)))\n")
    run = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, f"could not import {', '.join(modules)}: {run.stderr.strip()[-300:]}"
    return set(run.stdout.strip().splitlines()[-1].split(","))


def _import_homes(script: str, modules: set[str]) -> tuple[list[str], int]:
    """(the functions of a script that import one of these modules, how many such imports there are in all)."""
    def names(node) -> set[str]:
        if isinstance(node, ast.Import):
            return {a.name.split(".")[-1] for a in node.names}
        if isinstance(node, ast.ImportFrom):
            return {(node.module or "").split(".")[-1], *(a.name for a in node.names)}
        return set()
    tree = ast.parse((SCRIPTS / script).read_text(encoding="utf-8"))
    homes = [fn.name for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)
             for node in ast.walk(fn) if names(node) & modules]
    return homes, sum(1 for node in ast.walk(tree) if names(node) & modules)


def _catalog_reads() -> list:
    """The made-up catalog read in both shapes, from a throwaway copy of the settings."""
    from countersign_core import catalog, catalog_fixture, settings_edit
    from countersign_core.service_scan import identity_patterns
    from countersign_core.settings import load_setting
    global _CATALOG_PROJECT
    if _CATALOG_PROJECT is None:
        _CATALOG_PROJECT = _scan_project("catalog")
    project = _CATALOG_PROJECT
    reads = []
    for shape in ("openmetadata", "collibra"):
        settings_edit.set_value(project.settings, "catalog.fixture_shape", shape)
        block = load_setting(project, "catalog")
        if shape == "collibra":
            block = {**block, **catalog_fixture.collibra_settings(PROJECT_ROOT)}
        config = catalog.config_from(block, "fixture", identity_patterns())
        reads.append(catalog_fixture.FixtureCatalog(PROJECT_ROOT / catalog_fixture.FIXTURE_DIR, config).read())
    return reads


def _catalog_person_values() -> set[str]:
    """Every person value in the made-up catalog's files: names, display names, IDs, updatedBy and the like."""
    names: set[str] = set()

    def collect(node):
        if isinstance(node, dict):
            if node.get("type") in ("user", "team"):
                names.update(str(node[k]) for k in ("id", "name", "displayName", "fullyQualifiedName") if k in node)
            owner = node.get("owner")
            if isinstance(owner, dict) and "id" in owner:
                names.add(str(owner["id"]))
            for key in ("updatedBy", "createdBy", "lastModifiedBy"):
                if isinstance(node.get(key), str):
                    names.add(node[key])
            for value in node.values():
                collect(value)
        elif isinstance(node, list):
            for value in node:
                collect(value)

    for path in (PROJECT_ROOT / "fixtures" / "catalog" / "contoso").rglob("*.json"):
        collect(json.loads(path.read_text(encoding="utf-8")))
    return names


def _catalog_project(name: str) -> "_Project":
    """A throwaway project reading the made-up catalog in OpenMetadata's shape."""
    from countersign_core import settings_edit
    project = _scan_project(name)
    settings_edit.set_value(project.settings, "adapters.governance_catalog", "fixture")
    settings_edit.set_value(project.settings, "catalog.fixture_shape", "openmetadata")
    settings_edit.set_value(project.settings, "catalog.id", "demo")
    return project


def _scan_catalog(project: "_Project", *argv: str) -> tuple[int, str, str]:
    import contextlib
    import io
    import scan_catalog
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = scan_catalog.main(list(argv), project=project)
    return code, out.getvalue(), err.getvalue()


@check("catalog", "the catalog reader, its store and scan_catalog.py name no host and load no network library, and the "
                  "AI side loads only the evidence door and the store it reads")
def _():
    hosts = []
    for name in CATALOG_FILES:
        text = (SCRIPTS / name).read_text(encoding="utf-8")
        hosts += [f"{name}: {h}" for h in re.findall(r"https?://([^/\s\"']+)", text)]
    assert not hosts, f"a catalog module names a host: {', '.join(hosts)}"
    bad = _loaded_by(*CATALOG_MODULES) & {*AI_SCRIPTS, "streamlit", "requests", "httpx", "anthropic", "google.genai",
                                          "http.client", "urllib.request", "socket", "powerbi_admin_api",
                                          "openmetadata_api"}
    assert not bad, f"the catalog reader loads {', '.join(sorted(bad))}"
    reached = _loaded_by(*AI_SCRIPTS) & ({*CATALOG_MODULES, "openmetadata_api"} - {*CATALOG_EVIDENCE})
    assert not reached, f"an AI-side script loads {', '.join(sorted(reached))}"
    # C8b: scan_catalog.py may load the OpenMetadata client only inside _client_module (the live read and its dry run)
    homes, everywhere = _import_homes("scan_catalog.py", {"openmetadata_api"})
    assert homes == ["_client_module"] and everywhere == 1, \
        f"scan_catalog.py loads openmetadata_api outside _client_module ({homes}, {everywhere} imports)"
    return (f"{len(CATALOG_FILES)} catalog files name no host and load no gateway, network library, Power BI or "
            f"OpenMetadata client; scan_catalog.py loads openmetadata_api only in _client_module; "
            f"{', '.join(AI_SCRIPTS)} load none of them but catalog_evidence and the store and shapes it reads")


@check("catalog", "people in a catalog are kept only as hashed refs and counted; a person inside a text withholds it")
def _():
    reads = _catalog_reads()
    names = _catalog_person_values()
    assert len(names) >= 8, f"test setup: only {len(names)} person values found in the fixture"
    planted = "contoso.example"                     # the address inside a metric's notes
    for read in reads:
        text = json.dumps(read.as_dict())
        shown = sorted(n for n in names if f'"{n}"' in text)
        assert not shown, f"the {read.shape} read keeps {len(shown)} person value(s)"
        assert planted not in text, f"the {read.shape} read keeps a text with an address in it"
        assert read.people() and all(re.fullmatch(r"(user|team):[0-9a-f]{12}", p) for p in read.people()), \
            "a person isn't kept as a hashed ref"
        assert any(m.withheld for m in read.metrics), f"the {read.shape} read withheld nothing"
    assert reads[0].people() == reads[1].people(), "the two shapes count different people"
    return (f"{len(names)} person values in the made-up catalog: none kept in either shape's read; "
            f"{len(reads[0].people())} people and teams kept as hashed refs; the address in a note withheld")


@check("catalog", "catalog reads are saved only where git ignores them, and the pipeline and CI read only the made-up "
                  "catalog")
def _():
    import os
    from countersign_core import catalog_store, scan_store
    import scan_catalog
    assert scan_store.is_git_ignored(_Project(PROJECT_ROOT), PROJECT_ROOT / catalog_store.CATALOG_DIR / "x.json"), \
        "scans/catalog/ is not git-ignored in this repository"
    project = _catalog_project("catalog_ignored")
    (project.root / ".gitignore").write_text("data/\n", encoding="utf-8")
    code, _, err = _scan_catalog(project, "--read")
    assert code == 1 and "is not git-ignored, so the read was not saved" in err, "a read was saved where git doesn't ignore it"
    assert not (project.root / catalog_store.CATALOG_DIR).exists() or not any(
        (project.root / catalog_store.CATALOG_DIR).glob("*.json")), "a read file was left behind"
    for name in ("run_pipeline.ps1", ".github/workflows/checks.yml"):
        lines = [line for line in (PROJECT_ROOT / name).read_text(encoding="utf-8").splitlines() if "scan_catalog.py" in line]
        runs = [set(re.findall(r"--[a-z-]+", line.split("scan_catalog.py", 1)[1])) for line in lines]
        assert sorted(map(sorted, runs)) == sorted(map(sorted, CATALOG_RUNS)), \
            f"{name} runs scan_catalog.py as {runs}, not only the read and the checks on the fixture"
    assert tuple(scan_catalog.OFFLINE_ADAPTERS) == ("none", "fixture"), "CI may read a catalog other than none or fixture"
    workflow = (PROJECT_ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    assert "OPENMETADATA_" not in workflow, "the CI workflow names an OPENMETADATA_ key"
    project = _catalog_project("catalog_by_hand")                  # C8b: --if-configured never reads a real catalog
    from countersign_core import settings_edit as _edit
    _edit.set_value(project.settings, "adapters.governance_catalog", "openmetadata")
    with mock_network_refused():
        code, out, _ = _scan_catalog(project, "--read", "--if-configured")
    assert code == 0 and "real catalog reads run only by hand" in out, "--if-configured with openmetadata read something"
    project = _catalog_project("catalog_ci")
    real = scan_catalog.load_setting
    fake = lambda p, key: "openmetadata" if key == "adapters.governance_catalog" else real(p, key)  # noqa: E731
    from unittest import mock
    with mock.patch.dict(os.environ, {"CI": "true"}), mock.patch.object(scan_catalog, "load_setting", fake):
        code, _, err = _scan_catalog(project, "--read")
    assert code == 1 and "never read in CI" in err, "a real catalog adapter would be read in CI"
    return ("scans/catalog/ is ignored; a read is refused where it isn't; the pipeline and the workflow run only "
            "scan_catalog.py --read --if-configured and --checks --if-configured --expect-fixture, and the workflow names "
            "no OPENMETADATA_ key; with openmetadata, --if-configured reads nothing; in CI any adapter but none and "
            "fixture is refused")


@check("catalog", "a saved catalog read, what scan_catalog.py prints and the Status screen's Catalog lines name no person "
                  "and keep no withheld text")
def _():
    from countersign_core import catalog_fixture, catalog_store, settings_edit
    from countersign_core.status import _catalog
    names = _catalog_person_values()
    shown_anywhere = []
    for shape in ("openmetadata", "collibra"):
        project = _catalog_project(f"catalog_people_{shape}")
        if shape == "collibra":
            for key, value in catalog_fixture.collibra_settings(PROJECT_ROOT).items():
                settings_edit.set_value(project.settings, f"catalog.{key}", value)
            settings_edit.set_value(project.settings, "catalog.fixture_shape", "collibra")
        code, printed, _ = _scan_catalog(project, "--read")
        assert code == 0, f"the {shape} read failed"
        _, shown, _ = _scan_catalog(project, "--show", catalog_store.runs(project)[0])
        saved = (project.root / catalog_store.CATALOG_DIR / f"{catalog_store.runs(project)[0]}.json").read_text(encoding="utf-8")
        status = "\n".join([_catalog(project).headline, *_catalog(project).lines])
        for where, text in (("printed", printed + shown), ("saved", saved), ("Status screen", status)):
            hits = [n for n in names if n in text and len(n) > 4]
            if hits or "contoso.example" in text:
                shown_anywhere.append(f"{shape} {where}: {len(hits)} person value(s)")
    assert not shown_anywhere, "; ".join(shown_anywhere)
    return (f"{len(names)} person values in the made-up catalog: none in either shape's saved read, printed summary or "
            "Status screen lines, and the withheld address in none of them")


@check("catalog", "one catalog read at a time, and a read missing a part is saved as incomplete, never complete")
def _():
    from countersign_core import catalog_fixture, catalog_store
    project = _catalog_project("catalog_lock")
    with catalog_store.lock(project):
        code, _, err = _scan_catalog(project, "--read")
    assert code == 1 and "another catalog read is running" in err, "a second read ran while one was running"
    assert not catalog_store.runs(project), "a read was saved while another was running"
    _scan_catalog(project, "--read")
    (project.root / catalog_fixture.FIXTURE_DIR / "openmetadata" / "glossaryTerms.json").unlink()
    code, out, _ = _scan_catalog(project, "--read")
    saved = catalog_store.latest_for(project, "fixture")
    assert code == 1, "an incomplete read exited 0"
    assert saved["complete"] is False and saved["parts"]["terms"]["state"] == "missing", "a missing part read as complete"
    assert "not_compared" in saved["changes"]["terms"], "a missing part was compared as if read (terms removed)"
    return ("a read while another runs is refused and saves nothing; a read with a part missing is saved as incomplete, "
            "exits 1, and its missing part is never compared with the read before")


@check("catalog", "whether a definition's words match a formula (R-060 check 3) is never decided by Countersign: its line "
                  "is always not built and out of the roll-up, and check 3 names no formula")
def _():
    from countersign_core import catalog_rules
    project = _catalog_project("catalog_reserved")
    _scan_catalog(project, "--read")
    report = catalog_rules.run(project)
    fit = [f for f in report.findings if f.rule_id == catalog_rules.FIT and f.group == "model contoso-sales"]
    assert sorted(f.status for f in fit) == ["failed", "passed", "passed"], f"check 3 gave {[f.line() for f in fit]}"
    shown = "\n".join(f.line() for f in fit)
    assert not re.search(r"SUM\(|DIVIDE|DISTINCTCOUNT|\[Amount\]|ReturnAmount", shown), "check 3 shows part of a formula"
    assert not [f for f in report.findings if f.rule_id == catalog_rules.FIT_WORDS], "the reserved line has a result"
    assert len(report.not_built) == 1 and report.not_built[0].startswith(f"{catalog_rules.FIT_WORDS} (R-060 3): reserved")
    assert "1 reserved check not built: not counted" in report.rollup_line()
    _, printed, _ = _scan_catalog(project, "--checks")
    assert "definition_words (R-060 3): reserved, not built" in printed, "--checks doesn't show the reserved line"
    return "the words line always says not built, has no result and is out of the roll-up; check 3's 3 findings name no formula"


@check("catalog", "catalog evidence is public and nameless: only a linked metric's three texts reach AI, never a person, a "
                  "note, a withheld text, a made-up catalog outside a test run, or anything for a catalog or model that isn't public")
def _():
    import shutil
    from countersign_core import dbt_state, settings_edit
    source = _catalog_project("catalog_evidence")
    _scan_catalog(source, "--read")
    planted, withheld = f"Ask {FAKE_EMAIL} first", "a text that was withheld"

    def draft(level="public", catalog_level="public", spoil=False):
        def prepare(project):
            for key, value in (("adapters.governance_catalog", "fixture"), ("catalog.id", "demo"),
                               ("catalog.sensitivity", catalog_level)):
                settings_edit.set_value(project.settings, key, value)
            shutil.copytree(source.root / "scans" / "catalog", project.root / "scans" / "catalog")
            if spoil:
                path = next((project.root / "scans" / "catalog").glob("*.json"))
                saved = json.loads(path.read_text(encoding="utf-8"))
                for m in saved["read"]["metrics"]:
                    if m["display_id"] == "MET-0101":
                        m["attributes"]["exclusion_rules"] = planted
                    if m["display_id"] == "MET-0109":
                        m["attributes"]["methodology"] = withheld
                        m["withheld"] = {**(m.get("withheld") or {}), "methodology": "withheld for this test"}
                        m["attributes"]["notes"] = "a planted note"
                path.write_text(json.dumps(saved), encoding="utf-8")
        root, prompts, printed = _draft_contoso(level, "claude", prepare=prepare)
        assert prompts, "nothing was drafted, so nothing was tested"
        logs = "\n".join(p.read_text(encoding="utf-8") for p in (root / "audit.jsonl", root / "governance" / "draft_log.jsonl"))
        return "\n".join(prompts), printed + logs

    marked = dbt_state._test_run                     # the made-up catalog is evidence only in a test run
    try:
        dbt_state._test_run = False
        assert "[catalog:" not in draft()[0], "the made-up catalog was evidence outside a test run"
        dbt_state._test_run = True
        sent, around = draft()
        assert "[catalog:MET-0101]" in sent and "[catalog:MET-0109]" in sent, "no catalog evidence, so nothing was tested"
        assert "MET-0103" not in sent, "a metric no measure links to was sent"
        people = [n for n in _catalog_person_values() if len(n) > 3 and n in sent + around]
        assert not people, f"{len(people)} person value(s) from the catalog in a request or a log"
        assert not re.search(r"\b(user|team):[0-9a-f]{12}\b", sent), "a hashed person reached a request"
        sent, around = draft(spoil=True)
        assert "[catalog:MET-0109]" in sent and "[catalog:MET-0101]" not in sent, "a text with a person inside it was sent"
        for value in (planted, withheld, "a planted note"):
            assert value not in sent + around, "a planted value left the catalog read"
        for level, catalog_level in (("public", "internal"), ("public", "restricted"), ("internal", "public")):
            assert "[catalog:" not in draft(level, catalog_level)[0], f"{catalog_level} catalog text sent for a {level} model"
    finally:
        dbt_state._test_run = marked
    return ("2 linked metrics sent with no person in a request or log; a person inside a text, a withheld text and a note never "
            "sent; none for an internal model, an internal or restricted catalog, or a made-up catalog outside a test run")


@check("catalog", "a Countersign_MetricLink annotation moves no signature: every Power BI item's signed definition, "
                  "fingerprint and the model's content fingerprint are the same with and without links")
def _():
    import shutil
    from countersign_core import pbi_items, pbip_model as pm
    from countersign_core.service_scan import identity_patterns
    source = PROJECT_ROOT / "powerbi" / "FEC.SemanticModel"
    folder = TMP / "catalog_links" / "FEC.SemanticModel"
    shutil.copytree(source, folder, ignore=shutil.ignore_patterns(".pbi"))      # never a .pbi folder
    for path in (folder / "definition" / "tables").glob("*.tmdl"):              # the owner's own links (C8c, commit 4) come out first
        text = re.sub(r"\n\t\tannotation Countersign_MetricLink = [^\n]*(?=\n)", "", path.read_text(encoding="utf-8"))
        path.write_bytes(text.encode("utf-8"))
    before = pm.read_model(str(folder), folder, 1 << 20, identity_patterns())
    assert not before.problem and before.measures, f"test setup: the FEC model copy can't be read ({before.problem})"
    assert not any(m.metric_link for m in before.measures), "test setup: a link was left in the copy without links"

    def definitions(model):
        out = {}
        for table in model.tables:
            for item in [table, *table.columns, *table.measures]:
                out[item.key] = (json.dumps(pbi_items.item_definition(model, table, item), sort_keys=True), item.fingerprint)
        return out

    added = 0
    for path in (folder / "definition" / "tables").glob("*.tmdl"):
        text = path.read_text(encoding="utf-8")
        for m in before.measures:
            line = f"\t\tlineageTag: {m.lineage_tag}\n"
            if m.lineage_tag and line in text:
                text = text.replace(line, line + '\n\t\tannotation Countersign_MetricLink = {"v":1,"catalog":"adce0b99",'
                                    f'"metric":"m-{added}","id":"MET-{added:04d}","signed":"sha256:0123abcd"}}\n', 1)
                added += 1
        path.write_bytes(text.encode("utf-8"))
    after = pm.read_model(str(folder), folder, 1 << 20, identity_patterns())
    assert added == len(before.measures) and all(m.metric_link for m in after.measures), "test setup: links not all read"
    assert definitions(before) == definitions(after), "a link annotation changed an item's signed definition or fingerprint"
    assert before.content_fingerprint == after.content_fingerprint, "a link annotation moved the model's content fingerprint"
    return (f"{added} links added to a copy of the FEC model: {len(definitions(before))} items' signed definitions and "
            "fingerprints, and the model's content fingerprint, unchanged")


@check("catalog", "catalog check findings name no person, description or expression, and the Status screen's catalog "
                  "check lines neither")
def _():
    from countersign_core import catalog_rules, catalog_store, pbi_links
    from countersign_core.status import _catalog
    project = _catalog_project("catalog_findings")
    _scan_catalog(project, "--read", "--fixture-previous")
    _scan_catalog(project, "--read")
    report = catalog_rules.run(project, links=pbi_links.facts(project))
    section = _catalog(project)
    text = "\n".join(report.lines() + section.check_lines + section.check_failed + section.check_not_checked)
    names = [n for n in _catalog_person_values() if len(n) > 4 and n in text]
    assert not names and "contoso.example" not in text, f"a catalog finding names {len(names)} person value(s)"
    saved = catalog_store.latest_for(project, "fixture")
    descriptions = [m["description"] for m in saved["read"]["metrics"] if m.get("description") and len(m["description"]) > 20]
    assert descriptions and not [d for d in descriptions if d in text], "a catalog finding shows a metric's description"
    assert not re.search(r"\b(SUM|DIVIDE|DISTINCTCOUNT|COUNTROWS)\s*\(", text), "a catalog finding shows a DAX expression"
    assert report.findings and report.counts()["failed"], "test setup: no findings to look at"
    return (f"{len(report.findings)} findings and the Status screen's catalog check lines: no person, no metric "
            "description and no DAX expression in any")


@check("catalog", "a catalog read never reaches the ledger (decision N11): no catalog module loads what writes it, and a read leaves it unchanged")
def _():
    # countersign_core.ledger (hashing and the role names settings.py reads) is loaded by everything that reads
    # settings; only ledger_store opens the ledger file, and signing, snapshots and the writers are what append to it.
    reached = _loaded_by(*CATALOG_MODULES, *CATALOG_EVIDENCE) & {f"countersign_core.{m}" for m in
                                              ("ledger_store", "signing", "snapshots", "pbi_items", "pbi_links",
                                               "pbi_review", "model_writeback", "drafts")}
    assert not reached, f"the catalog reader loads {', '.join(sorted(reached))}"
    # C8c: --checks has to know which links are signed, so each scan script reads the ledger in one named function
    for script, home in (("scan_catalog.py", "_signed"), ("scan_model.py", "_signed_choices")):
        homes, everywhere = _import_homes(script, PERSON_MODULES)
        assert homes == [home] and everywhere == 1, \
            f"{script} loads signing code outside {home} ({homes}, {everywhere} imports)"
    ledger_file = PROJECT_ROOT / "governance" / "signoffs.jsonl"
    before = ledger_file.read_bytes()
    reads = _catalog_reads()
    project = _catalog_project("catalog_ledger")
    _scan_catalog(project, "--read", "--fixture-previous")
    _scan_catalog(project, "--read")
    _scan_catalog(project, "--checks")
    _scan_catalog(project, "--metrics")
    assert ledger_file.read_bytes() == before, "reading the catalog changed the ledger"
    assert not (project.root / "governance" / "signoffs.jsonl").exists(), "a catalog read wrote a ledger"
    return (f"the catalog modules, its store and scan_catalog.py load no ledger store, signing, snapshot or writer code; "
            f"--checks looks up signed links and entries in _signed only; {len(reads) + 2} reads, --checks and --metrics left "
            f"governance/signoffs.jsonl unchanged")


# ---------------------------------------------------------------- metric links (Connectors C8c)

def _link_project(name: str):
    """A throwaway project with the made-up model, public and owned by a made-up signer, and a fresh made-up catalog read."""
    import yaml
    from countersign_core import settings_edit
    from countersign_core.identity import GitIdentity
    project = _catalog_project(name)
    settings_edit.set_value(project.settings, "model_source.folders", [
        {"folder": "fixtures/powerbi_model/contoso/Contoso Sales.SemanticModel", "sensitivity": "public",
         "lowered_because": "Made-up data only", "owner": "sam-sample"}])
    settings_edit.set_value(project.settings, "signing.allowed_roles", ["Business Owner"])
    sam = GitIdentity("Sam Sample", "sam.sample" + "@" + "example.com")
    project.signers.write_text(yaml.safe_dump({"signers": {"sam-sample": {"name": sam.name, "email": sam.email,
                                                                          "role": "Business Owner"}}}), encoding="utf-8")
    code, _, err = _scan_catalog(project, "--read")
    assert code == 0, f"test setup: the made-up catalog wasn't read ({err.strip()})"
    return project, sam


@check("catalog", "only a person links a measure to a metric: no AI-side script can propose, sign or read a link, the MCP "
                  "server has no such tool, and a link the ledger doesn't hold counts for nothing")
def _():
    from countersign_core import catalog_rules, pbi_links
    assert "pbi_links" in PERSON_MODULES, "pbi_links isn't on the person's side"
    reached = _loaded_by(*AI_SCRIPTS) & {"countersign_core.pbi_links", "countersign_core.signing"}
    assert not reached, f"an AI-side script loads {', '.join(sorted(reached))}"
    for script in AI_SCRIPTS:
        text = (SCRIPTS / f"{script}.py").read_text(encoding="utf-8")
        assert "MetricLink" not in text and "pbilink" not in text, f"{script}.py mentions metric links"
    loaded = _loaded_by("countersign_core.pbi_links") & {*AI_SCRIPTS, "anthropic", "google.genai", "requests", "httpx"}
    assert not loaded, f"pbi_links loads {', '.join(sorted(loaded))}: proposals must come from names alone"
    project, _ = _link_project("link_unsigned")
    report = catalog_rules.run(project, links=pbi_links.facts(project))
    signed = [f for f in report.findings if f.rule_id == catalog_rules.LINK_SIGNED]
    assert len(signed) == 3 and all(f.status == "failed" for f in signed), "a link nobody signed passed"
    assert not [f for f in report.findings if f.rule_id == catalog_rules.UNLINKED and f.status == "passed"], \
        "a link nobody signed covers a metric"
    blind = catalog_rules.run(project)
    assert not [f for f in blind.findings if f.rule_id == catalog_rules.LINK_SIGNED and f.status != "not checked"], \
        "links pass or fail without the ledger"
    return (f"{', '.join(AI_SCRIPTS)} never load pbi_links or mention a link; {len(signed)} hand-typed links fail and cover no "
            "metric; without the ledger every one is not checked")


@check("catalog", "a metric ending never hides a changed description, and never voids a signed one")
def _():
    from countersign_core import dbt_state, ledger, pbi_items, pbi_links, signing
    project, who = _link_project("ending_statuses")
    key, body = "pbi:contoso-sales:measure:Sales:Net Revenue", "Revenue from completed orders in US dollars, after returns, before tax."
    ending = "Metric: Net revenue (MET-0101)"
    path = _sales_file(project)

    def held(*lines: str) -> None:
        text = path.read_bytes().decode("utf-8").split("\n")
        at = next(i for i, x in enumerate(text) if x.startswith("\tmeasure 'Net Revenue'"))
        start = at
        while text[start - 1].startswith("\t///"):
            start -= 1
        text[start:at] = [f"\t/// {x}".rstrip() for x in lines]
        path.write_bytes("\n".join(text).encode("utf-8"))

    def said() -> tuple[str, str]:
        models, catalog = pbi_items.load(project), pbi_links.load_catalog(project)
        links = pbi_links.statuses(project, models, catalog)
        found = next(e for e in pbi_links.endings(project, models, catalog, links) if e.measure == key)
        return pbi_items.statuses(project, models)[key].status, found.status

    held(body)
    signing.commit(signing.plan_sign(project, [key], "sam-sample", identity=who, from_model=True))
    held(body, "", ending)
    rows = {"no signed link": (said(), (ledger.SIGNED, pbi_links.ENDING_UNSIGNED))}
    marked = dbt_state._test_run             # the made-up catalog signs links only in a test run, in a temporary project
    try:
        dbt_state._test_run = True
        signing.commit(signing.plan_link(project, pbi_links.Wish(key, "MET-0101"), "sam-sample", identity=who))
    finally:
        dbt_state._test_run = marked
    for what, lines, expected in (
            ("right", (body, "", ending), (ledger.SIGNED, pbi_links.ENDING_RIGHT)),
            ("joined by Desktop", (f"{body} {ending}",), (ledger.SIGNED, pbi_links.ENDING_RIGHT)),
            ("missing", (body,), (ledger.SIGNED, pbi_links.ENDING_MISSING)),
            ("out of date", (body, "", "Metric: Old name (MET-0101)"), (ledger.SIGNED, pbi_links.ENDING_OLD)),
            ("changed body", (body.replace("before", "after"), "", ending), (pbi_items.CHANGED_IN_MODEL, pbi_links.ENDING_NOT_CHECKED)),
            ("two endings", (body, "", ending, "", ending), (pbi_items.CHANGED_IN_MODEL, pbi_links.ENDING_NOT_CHECKED)),
            ("ending in the middle", (ending, "", body), (pbi_items.CHANGED_IN_MODEL, pbi_links.ENDING_NOT_CHECKED))):
        held(*lines)
        rows[what] = (said(), expected)
    wrong = [f"{what}: {found}" for what, (found, expected) in rows.items() if found != expected]
    assert not wrong, "; ".join(wrong)
    return f"{len(rows)} cases: the description's status is the body's alone, and the ending has its own"


@check("catalog", "a made-up, old, incomplete or missing catalog read signs no link outside a test run in a temporary project")
def _():
    import os
    from countersign_core import dbt_state, ledger, pbi_links, settings_edit, signing
    project, sam = _link_project("link_reads")
    wish = pbi_links.Wish("pbi:contoso-sales:measure:Sales:Net Revenue", "MET-0101")
    newest = max((project.root / "scans" / "catalog").glob("*.json"))
    good = newest.read_text(encoding="utf-8")

    def refused(why: str) -> None:
        plan = signing.plan_link(project, wish, "sam-sample", identity=sam)
        said = "; ".join(plan.problems)
        assert not plan.ok and why in said, f"expected a refusal with {why!r}, got {said!r}"
        try:
            signing.commit(plan)
        except ledger.LedgerError:
            return
        raise AssertionError(f"a link was signed: {why}")

    # In a program that is no test run, as sign.py is, the made-up catalog is refused, whatever the environment says. (Another
    # check may have loaded the test helpers, which mark this whole process as a test run.)
    keep = {k: os.environ.get(k) for k in ("CI", "COUNTERSIGN_OFFLINE")}
    test_run = dbt_state._test_run
    dbt_state.allow_stand_ins_in_tests(False)
    try:
        for value in ("true", ""):
            os.environ["CI"] = value
            assert not pbi_links.stand_in_accepted(project), "an environment variable let the made-up catalog sign"
            refused("the made-up catalog")
    finally:
        dbt_state.allow_stand_ins_in_tests(test_run)
        for key, value in keep.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
    for change, why in ((lambda s: s.update(started_at="2020-01-01T00:00:00Z", finished_at="2020-01-01T00:00:00Z"), "not checked"),
                        (lambda s: s.update(stand_in=False, complete=False), "is incomplete"),
                        (lambda s: s["parts"]["metrics"].update(state="partial"), "its metrics are partial")):
        saved = json.loads(good)
        change(saved)
        newest.write_text(json.dumps(saved), encoding="utf-8")
        refused(why)
    newest.write_text(good, encoding="utf-8")
    settings_edit.set_value(project.settings, "catalog.id", None)
    refused("catalog.id isn't set")
    assert not (project.root / "governance" / "signoffs.jsonl").exists(), "a refused link reached the ledger"
    return "the made-up catalog (whatever CI says), an old, an incomplete and a partial read, and no catalog.id: each refused"


@check("catalog", "scan_catalog.py --metrics shows IDs, names and statuses only: no person, description, methodology or call")
def _():
    from countersign_core import catalog_store
    project = _catalog_project("catalog_metrics")
    _scan_catalog(project, "--read")
    with mock_network_refused():
        code, out, _ = _scan_catalog(project, "--metrics")
    metrics = catalog_store.latest_for(project, "fixture")["read"]["metrics"]
    assert code == 0 and all(m["uid"] in out for m in metrics), "--metrics doesn't list every metric"
    named = [n for n in _catalog_person_values() if len(n) > 4 and n in out]
    assert not named and "contoso.example" not in out, f"--metrics names {len(named)} person value(s)"
    hidden = [str(v) for m in metrics for v in (m.get("description"), *(m.get("attributes") or {}).values())
              if v and len(str(v)) > 12 and v not in (m.get("display_name"), m.get("name"))]
    assert hidden and not [v for v in hidden if v in out], "--metrics shows a description or another attribute"
    return f"{len(metrics)} metrics listed with no network: no person value, description or attribute in the output"


# ---------------------------------------------------------------- the local OpenMetadata (Connectors C8b)

def _fake_openmetadata():
    """The test fake (tests/fake_openmetadata.py): recorded answers, a made-up bot token, the network block."""
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from tests import fake_openmetadata
    return fake_openmetadata


def _om_project(name: str) -> "_Project":
    from countersign_core import settings_edit
    project = _catalog_project(name)
    settings_edit.set_value(project.settings, "adapters.governance_catalog", "openmetadata")
    return project


def _om_cli(project: "_Project", fake, *argv: str, env=None) -> tuple[int, str, str]:
    import contextlib
    import io
    import scan_catalog
    from countersign_core.service_scan import SimulatedClock
    fo = _fake_openmetadata()
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), fo.network_blocked(), fo.without_ci():
        code = scan_catalog.main(list(argv), project=project, transport=fake, env=fo.FAKE_ENV if env is None else env,
                                 clock=SimulatedClock(), now=fo.NOW)
    return code, out.getvalue(), err.getvalue()


@check("catalog", "the OpenMetadata client sends only allowed calls: GET, http, localhost or 127.0.0.1, port 8585, the "
                  "exact fields, a continuation only from the previous page, no redirect, no proxy, one sending function")
def _():
    import openmetadata_api as api
    base = "http://localhost:8585/api/v1"
    refused = {
        "a call not on the list": ("users", "GET", base + "/users", None),
        "one metric by ID": ("metrics", "GET", base + "/metrics/3f2b6c1e-0000-4000-8000-0000000000a1", None),
        "a write": ("metrics", "PUT", base + "/metrics", None),
        "https": ("metrics", "GET", "https://localhost:8585/api/v1/metrics", None),
        "another host": ("metrics", "GET", "http://catalog.contoso.example:8585/api/v1/metrics", None),
        "another port": ("metrics", "GET", "http://localhost:8080/api/v1/metrics", None),
        "an after the previous page didn't give": ("metrics", "GET", base + "/metrics?after=made-up", "mine"),
        "an after with no previous page": ("metrics", "GET", base + "/metrics?after=mine", None),
        "other fields": ("metrics", "GET", base + "/metrics?fields=owners,usageSummary", None),
        "lineage": ("lineage", "GET", base + "/lineage/metric/name/x", None),
    }
    for label, (name, method, url, continuation) in refused.items():
        try:
            api.check_request(name, method, url, continuation)
        except api.NotAllowedCall as e:
            assert "Nothing was sent." in str(e), f"{label}: refused without saying nothing was sent"
        else:
            raise AssertionError(f"{label} was allowed")
    api.self_check()
    fo = _fake_openmetadata()
    fake = fo.FakeOpenMetadata()
    code, _, err = _om_cli(_om_project("om_calls"), fake, "--read", "--live")
    assert code == 0, f"the fake read failed: {err[-300:]}"
    paths = {c.path for c in api.ALLOWED_CALLS.values()}
    for request in fake.requests:
        from urllib.parse import urlsplit
        parts = urlsplit(request.url)
        assert request.method == "GET" and parts.scheme == "http" and parts.hostname in api.ALLOWED_HOSTS \
            and parts.port == 8585 and parts.path in paths, f"a request outside the allow-list: {request!r}"
    tree = ast.parse((SCRIPTS / "openmetadata_api.py").read_text(encoding="utf-8"))
    senders = {fn.name for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)
               for node in ast.walk(fn) if isinstance(node, ast.Attribute) and node.attr == "send"
               and isinstance(node.value, ast.Attribute) and node.value.attr == "_transport"}
    assert senders == {"_send"}, f"the transport is called outside _send: {sorted(senders)}"
    bearer = [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and n.value == "Bearer "]
    assert len(bearer) == 1, "the Authorization header is built in more than one place"
    methods = {c.method for c in api.ALLOWED_CALLS.values()}
    assert methods == {"GET"}, f"the allow-list holds methods other than GET: {methods}"
    transport = api.UrllibTransport()
    import urllib.request
    assert not [h for h in transport._opener.handlers if isinstance(h, urllib.request.ProxyHandler) and h.proxies], \
        "the transport would use a proxy"
    assert any(isinstance(h, api._NoRedirects) for h in transport._opener.handlers), "the transport follows redirects"
    assert api._NoRedirects().redirect_request(None, None, 302, "", {}, "http://elsewhere.example/") is None
    return (f"{len(refused)} requests outside the allow-list refused before the transport; a full fake read made "
            f"{len(fake.requests)} calls, every one GET over http to {', '.join(api.ALLOWED_HOSTS)} port 8585 on an "
            "allowed path; one sending function and one Authorization header; no proxy, no redirect")


@check("catalog", "offline mode and CI refuse an OpenMetadata read before .env is read, and no socket is touched")
def _():
    import os
    from unittest import mock
    import openmetadata_api as api
    fo = _fake_openmetadata()
    project = _om_project("om_offline")
    (project.root / ".env").write_text(f"{api.ENV_KEY}={fo.FAKE_TOKEN}\n", encoding="utf-8")
    opened = []
    real_read = Path.read_text

    def spy(self, *a, **k):
        if self.name == ".env":
            opened.append(str(self))
        return real_read(self, *a, **k)
    import contextlib
    import io
    import scan_catalog
    for variable in ("CI", "TF_BUILD", "COUNTERSIGN_OFFLINE"):
        clean = {k: v for k, v in os.environ.items() if k not in ("CI", "TF_BUILD", "COUNTERSIGN_OFFLINE")}
        with mock.patch.dict(os.environ, {**clean, variable: "1"}, clear=True), mock.patch.object(Path, "read_text", spy), \
                mock_network_refused():
            try:
                api.connect(project, scan_catalog.load_setting(project, "catalog"))
            except api.Offline as e:
                assert ".env was not read" in str(e)
            else:
                raise AssertionError(f"with {variable} the client was built")
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = scan_catalog.main(["--read", "--live"], project=project)
            assert code == 1, f"with {variable} a live read didn't stop"
            with contextlib.redirect_stdout(io.StringIO()):
                scan_catalog.main(["--read", "--dry-run"], project=project)
    assert not opened, f".env was opened in offline mode or CI ({len(opened)} times)"
    return ("with CI, TF_BUILD or COUNTERSIGN_OFFLINE set, connect() refuses, --read --live stops and the dry run says "
            ".env not read: a planted .env was never opened and no socket was touched")


@check("catalog", "the OpenMetadata token never appears: not printed, not in an error, a saved read, responses_seen, the "
                  "Status screen or the generated reports")
def _():
    import json as _json
    import openmetadata_api as api
    from countersign_core import catalog_store
    from countersign_core.status import _catalog
    fo = _fake_openmetadata()
    token = fo.FAKE_TOKEN
    planted = fo.make_token(fo.NOW)                                 # a JWT-shaped string inside a 401's message
    project = _om_project("om_token")
    texts = []
    code, out, err = _om_cli(project, fo.FakeOpenMetadata(), "--read", "--live")
    assert code == 0, err[-300:]
    texts += [out, err]
    texts += [_om_cli(project, fo.FakeOpenMetadata(), *argv)[1] for argv in (("--read",), ("--compare-fixture",),
                                                                           ("--list",), ("--checks",))]
    fake = fo.FakeOpenMetadata()
    body = _json.dumps({"code": 401, "message": f"token {planted} / {token} refused"}).encode()
    fake.send = lambda r: (fake.requests.append(r), api.Response(401, {"WWW-Authenticate": token}, body))[1]
    code, out, err = _om_cli(project, fake, "--read", "--live")
    assert code == 1, "a 401 didn't stop the read"
    texts += [out, err]
    for run_id in catalog_store.runs(project):
        texts.append((project.root / catalog_store.CATALOG_DIR / f"{run_id}.json").read_text(encoding="utf-8"))
    section = _catalog(project, fo.NOW)
    texts.append("\n".join([section.headline, *section.lines, *section.check_lines]))
    for name in ("report.json", "ai_exposure_report.md", "ai_gateway_log.jsonl"):
        path = PROJECT_ROOT / "governance" / name
        if path.is_file():
            texts.append(path.read_text(encoding="utf-8"))
    joined = "\n".join(texts)
    assert token not in joined and planted not in joined, "the token or a JWT-shaped string appeared"
    try:
        catalog_store.save(project, {**catalog_store.load(project, catalog_store.runs(project)[0]), "note": token,
                                     "started_at": "2026-12-19T10:00:00Z"}, (token,))
    except catalog_store.CatalogStoreError as e:
        assert token not in str(e)
    else:
        raise AssertionError("a read holding the token was saved")
    return (f"{len(texts)} outputs, saved reads, Status screen lines and reports hold neither the made-up token nor a "
            "JWT-shaped string from a 401's message; the store refuses a read holding the token")


@check("catalog", "scan_catalog.py --compare-fixture prints no value: planted names, definitions, IDs, extension keys and a "
                  "token-shaped string never appear")
def _():
    import copy
    fo = _fake_openmetadata()
    planted = ("Plantedperson Example", "planted.person" + "@" + "contoso.example", "A planted definition of revenue",
               "PLANTED-ID-0042", "plantedSecretProperty", "planted-after-cursor", fo.make_token(fo.NOW),
               "planted-version-text", "Planted.Tag", "planted old owner", "planted rule text")
    pages = copy.deepcopy(fo.list_pages("metrics"))
    for page in pages:
        page.setdefault("paging", {})
        for item in page["data"]:
            item["description"] = planted[2]
            item["extension"]["metricId"] = planted[3]
            item["extension"][planted[4]] = planted[6]
            item["owners"] = [{"id": "x", "type": "user", "name": planted[0], "displayName": planted[0],
                               "email": planted[1]}]
            item["tags"] = [{"tagFQN": planted[8], "name": planted[8], "source": planted[8]}]
            item["changeDescription"] = {"fieldsUpdated": [{"name": "owners", "oldValue": planted[9],
                                                            "newValue": planted[0]}]}
    perms = copy.deepcopy(fo.RESPONSES["permissions_200"]["body"])
    perms["data"][0]["permissions"][0]["rule"] = {"name": planted[10], "description": planted[10], planted[4]: planted[10]}
    bodies = {"permissions": perms,
              "whoami": {**fo.RESPONSES["whoami_200"]["body"], "displayName": planted[0], "email": planted[1]},
              "version": {"version": "2.1.2", "revision": planted[7]}}
    project = _om_project("om_compare")
    code, _, err = _om_cli(project, fo.FakeOpenMetadata(lists={"metrics": pages}, bodies=bodies), "--read", "--live")
    assert code == 0, err[-300:]
    code, out, _ = _om_cli(project, fo.FakeOpenMetadata(), "--compare-fixture")
    assert code == 0 and "Structure check" in out, "the comparison didn't run"
    shown = [p for p in planted if p in out]
    assert not shown, f"--compare-fixture printed {len(shown)} planted value(s)"
    assert "(unlisted key)" in out, "the planted extension key wasn't shown as unlisted"
    return (f"{len(planted)} planted values (a person's name and address, a definition, an ID, an extension key, a "
            "paging cursor, a JWT-shaped string, a revision, a tag, an old owner, a rule) are in the read's answers and none is printed; the unknown "
            "key shows as (unlisted key)")


@check("catalog", "people in a real-shaped OpenMetadata read stay restricted: hashed refs and counts only, nothing from "
                  "whoami or permissions kept")
def _():
    import copy
    import re as _re
    from countersign_core import catalog_store
    fo = _fake_openmetadata()
    names = ("Plantedowner Person", "planted.owner" + "@" + "contoso.example", "Plantedreviewer Person", "Planted Team Name",
             "planted-updater", "Planted Role Name", "Planted Policy Name", "Plantedformer Owner", "Planted Rule Text")
    pages = copy.deepcopy(fo.list_pages("metrics"))
    for page in pages:
        for item in page["data"]:
            item["owners"] = [{"id": "planted-owner-id", "type": "user", "name": "plantedowner", "displayName": names[0],
                               "email": names[1]}]
            item["reviewers"] = [{"id": "planted-team-id", "type": "team", "name": "plantedteam",
                                  "displayName": names[3]}, {"id": "r", "type": "user", "displayName": names[2]}]
            item["updatedBy"] = names[4]
            change = {"fieldsUpdated": [{"name": "owners", "oldValue": json.dumps([{"displayName": names[7]}]),
                                         "newValue": json.dumps(item["owners"])}],
                      "madeUpSummary": {"owners": {"madeUpBy": names[7]}}}
            item["changeDescription"] = item["incrementalChangeDescription"] = change
    perms = copy.deepcopy(fo.RESPONSES["permissions_edit"]["body"])
    for item in perms["data"]:
        for permission in item["permissions"]:
            permission.update(role=names[5], policy=names[6], rule={"name": names[8], "description": names[8]})
    project = _om_project("om_people")
    code, out, err = _om_cli(project, fo.FakeOpenMetadata(lists={"metrics": pages}, bodies={"permissions": perms}),
                             "--read", "--live")
    assert code == 0, err[-300:]
    saved_text = (project.root / catalog_store.CATALOG_DIR / f"{catalog_store.runs(project)[0]}.json").read_text(encoding="utf-8")
    shown = [n for n in (*names, "countersign-reader", "Countersign Reader", "planted-owner-id") if n in saved_text + out]
    assert not shown, f"{len(shown)} person or role value(s) kept or printed"
    saved = catalog_store.load(project, catalog_store.runs(project)[0])
    refs = {r for m in saved["read"]["metrics"] for v in m["attributes"].values() if isinstance(v, list) for r in v
            if isinstance(r, str) and r.split(":")[0] in ("user", "team")}
    assert refs and all(_re.fullmatch(r"(user|team):[0-9a-f]{12}", r) for r in refs), "a person isn't a hashed ref"
    assert set(saved["openmetadata"]["bot"]) == {"is_bot", "is_admin"}, "more than two values kept from whoami"
    assert saved["openmetadata"]["rights"] == {"view_only": False, "beyond_view": {"EditOwners": 3}}, \
        "more than operation names kept from permissions"
    return (f"{len(names)} planted names, addresses, roles, policies and rules in owners, reviewers, updatedBy, both change descriptions and the "
            f"permissions answer: none saved or printed; {len(refs)} people and teams kept as hashed refs; whoami kept as "
            "two true or false values, permissions as operation counts")


# ---------------------------------------------------------------- generated reports

QUIET_REPORTS = {   # writer -> (file it writes, the call that must guard it)
    "check_governance.py": ("governance/report.json", 'write_json_if_changed(report_path, report, ignore_keys=("checked_at",))'),
    "check_ai_safety.py": ("governance/ai_safety_report.json", 'ignore_keys=("checked_at",)'),
    "ai_exposure_report.py": ("governance/ai_exposure_report.md", "write_text_if_changed(Path(args.out), report, ignore_prefixes=(GENERATED,))"),
    "profile_data.py": ("profiles/main.fct_independent_expenditures.json", "write_if_changed(out, profile)"),
}


@check("reports", "generated reports aren't rewritten when only their time would change, and a real change is written")
def _():
    from countersign_core.quiet_write import write_json_if_changed, write_text_if_changed
    for script, (_, call) in QUIET_REPORTS.items():
        text = (SCRIPTS / script).read_text(encoding="utf-8")
        assert call in text, f"{script} must write through its quiet writer ({call})"
        direct = ("REPORT" + ".write_text(", "report_path" + ".write_text(", "args.out" + ").write_text(")
        assert not any(d in text for d in direct), f"{script} writes its report directly"
    folder = TMP / "quiet_reports"
    folder.mkdir()
    report, exposure = folder / "report.json", folder / "exposure.md"
    assert write_json_if_changed(report, {"checked_at": "2026-12-04T10:00:00", "passed": 3}, ["checked_at"])
    first = report.read_bytes()
    assert not write_json_if_changed(report, {"checked_at": "2026-12-04T11:00:00", "passed": 3}, ["checked_at"]), \
        "a JSON report was rewritten when only checked_at changed"
    assert report.read_bytes() == first and b"\r\n" not in first, "the JSON report's bytes changed"
    assert write_json_if_changed(report, {"checked_at": "2026-12-04T12:00:00", "passed": 2}, ["checked_at"]), \
        "a real change to a JSON report was not written"
    assert json.loads(report.read_text(encoding="utf-8"))["checked_at"] == "2026-12-04T12:00:00"
    assert write_text_if_changed(exposure, "# R\nGenerated 1\nbody\n", ["Generated "])
    assert not write_text_if_changed(exposure, "# R\nGenerated 2\nbody\n", ["Generated "]), \
        "the exposure report was rewritten when only its Generated line changed"
    assert write_text_if_changed(exposure, "# R\nGenerated 3\nnew body\n", ["Generated "]), \
        "a real change to the exposure report was not written"
    source = (SCRIPTS / "ai_exposure_report.py").read_text(encoding="utf-8")
    assert "latest['run_id']" not in source, "the exposure report shows the scan's random run ID"
    assert "content_fingerprint(latest)" in source, "the exposure report must show the scan's content fingerprint"
    safety = result_of("the sign-off ledger is append-only across git history")
    assert not re.search(r"\d+\s+commit", safety["detail"]), "the append-only detail still carries a commit count"
    return (f"{len(QUIET_REPORTS)} writers guarded; time-only changes leave JSON and Markdown byte-identical; real "
            "changes are written; no run ID or commit count in a saved report")


@check("reports", "running the pipeline's file-writing steps twice in a row leaves git status clean")
def _():
    import shutil
    import subprocess
    from countersign_core.quiet_write import write_json_if_changed

    def git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
        env = {k: v for k, v in __import__("os").environ.items() if not k.upper().startswith("GIT_")}
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=120, env=env)

    listed = git(PROJECT_ROOT, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if listed.returncode != 0:
        raise NotChecked("git ls-files failed, so the project can't be copied: run this inside the git checkout")
    copy = TMP / "twice"
    for rel in filter(None, listed.stdout.split("\0")):
        source = PROJECT_ROOT / rel
        if source.is_file() and source.name != ".env":          # .env is git-ignored anyway; never copied
            (copy / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, copy / rel)
    for rel in ("fec_semantic/target/manifest.json", "fec_semantic/target/run_results.json"):   # what dbt built here
        if (PROJECT_ROOT / rel).is_file():
            (copy / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(PROJECT_ROOT / rel, copy / rel)
    assert git(copy, "init", "-q").returncode == 0, "git init failed in the temporary copy"
    steps = [["scripts/scan_service.py", "--if-configured"], ["scripts/check_governance.py"],
             ["scripts/ai_exposure_report.py"]]
    safety = copy / "governance" / "ai_safety_report.json"

    def run_steps() -> None:
        for step in steps:
            subprocess.run([sys.executable, *step], cwd=copy, capture_output=True, text=True, timeout=600)
        if safety.exists():                                        # the safety report, as main() writes it
            data = json.loads(safety.read_text(encoding="utf-8"))
            write_json_if_changed(safety, {**data, "checked_at": dt.datetime.now().isoformat(timespec="seconds")},
                                  ["checked_at"])

    run_steps()
    assert git(copy, "add", "-A").returncode == 0, "git add failed in the temporary copy"
    run_steps()
    changed = [f for f in git(copy, "diff", "--name-only").stdout.splitlines() if f]
    added = [f for f in git(copy, "ls-files", "--others", "--exclude-standard").stdout.splitlines() if f]
    assert not changed and not added, ("the second run changed " + ", ".join(changed + added))
    return ("scan, governance check, exposure report and safety report run twice in a temporary copy: the second run "
            "changed nothing git tracks")


def safety_report(passed: int, failed: int, not_checked: int) -> dict:
    """What governance/ai_safety_report.json holds. Only checked_at changes from run to run; every detail is
    worded so it changes only when what it describes does."""
    return {
        "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
        "policy_sha256": hashlib.sha256(json.dumps(REAL_POLICY, sort_keys=True).encode()).hexdigest()[:16],
        "passed": passed, "failed": failed, "not_checked": not_checked, "total": len(RESULTS), "results": RESULTS,
    }


def list_checks() -> None:
    names = [(group, name) for name, (group, _, _) in CHECKS.items() if selected(name)]
    for group, name in names:
        print(f"{group}: {name}")
    if not names:
        no_match()
    print(f"\n{len(names)} checks listed; none were run.")


def no_match() -> None:
    print("No check's name contains " + " or ".join(f'"{text}"' for text in OPTIONS.only)
          + ". Nothing was run; --list prints every name.", file=sys.stderr)
    sys.exit(1)



# ---------------------------------------------------------------- writing to the catalog (Connectors C8d)

# The seven calls the owner approved on 2026-12-22 (docs/plans/catalog_writes.md section 2.2), written out here on purpose:
# a change to the client's own list fails this check until the owner has approved it and this list says so too.
APPROVED_CATALOG_CALLS = {
    "version": ("GET", "/api/v1/system/version"), "whoami": ("GET", "/api/v1/users/loggedInUser"),
    "permissions": ("GET", "/api/v1/permissions"), "metricById": ("GET", "/api/v1/metrics/{id}"),
    "metricByName": ("GET", "/api/v1/metrics/name/{name}"), "createMetric": ("POST", "/api/v1/metrics"),
    "patchMetric": ("PATCH", "/api/v1/metrics/{id}"),
}
CATALOG_WRITE_COMMAND = "apply_catalog.py"          # commit 2: the only script that may load the write client


_WRITE_PROJECT = None


def _write_client(fake):
    """A write client on the remembering fake, its checks still to run. No network, no .env."""
    global _WRITE_PROJECT
    import openmetadata_write_api as write_api
    from countersign_core.service_scan import SimulatedClock
    from countersign_core.settings import load_setting
    fo = _fake_openmetadata()
    if _WRITE_PROJECT is None:
        _WRITE_PROJECT = _om_project("om_write")
    return write_api.connect(_WRITE_PROJECT, load_setting(_WRITE_PROJECT, "catalog"), transport=fake, env=fo.WRITER_ENV,
                             now=fo.NOW, clock=SimulatedClock())


@check("catalog", "the OpenMetadata write client sends only the seven approved calls: five GET, one POST and one PATCH on "
                  "metrics, http, localhost or 127.0.0.1, port 8585, no redirect, no proxy, one sending function; no PUT or "
                  "DELETE")
def _():
    import urllib.request
    import openmetadata_write_api as write_api
    calls = {name: (c.method, c.path) for name, c in write_api.ALLOWED_CALLS.items()}
    assert calls == APPROVED_CATALOG_CALLS, "the write client's calls aren't the seven the owner approved"
    write_api.self_check()
    text = (SCRIPTS / "openmetadata_write_api.py").read_text(encoding="utf-8")
    tree = ast.parse(text)
    words = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert not words & {"PUT", "DELETE"}, "the write client names a PUT or a DELETE"
    senders = {fn.name for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)
               for node in ast.walk(fn) if isinstance(node, ast.Attribute) and node.attr == "send"
               and isinstance(node.value, ast.Attribute) and node.value.attr == "_transport"}
    assert senders == {"_send"}, f"the transport is called outside _send: {sorted(senders)}"
    assert len([1 for n in ast.walk(tree) if isinstance(n, ast.Constant) and n.value == "Bearer "]) == 1, \
        "the Authorization header is built in more than one place"
    transport = write_api.UrllibWriteTransport()
    assert not [h for h in transport._opener.handlers if isinstance(h, urllib.request.ProxyHandler) and h.proxies] \
        and any(isinstance(h, write_api._NoRedirects) for h in transport._opener.handlers), \
        "the write transport would use a proxy or follow a redirect"
    base, uid = "http://localhost:8585/api/v1/metrics", "3f2b6c1e-0000-4000-8000-0000000000a6"
    good = json.dumps([{"op": "add", "path": "/description", "value": "x"}]).encode()
    refused = [("patchMetric", "DELETE", f"{base}/{uid}", None), ("createMetric", "PUT", base, b"{}"),
               ("patchMetric", "PATCH", f"{base}/{uid}/vote", good), ("patchMetric", "PATCH", f"{base}/name/x", good),
               ("patchMetric", "PATCH", f"http://catalog.contoso.example:8585/api/v1/metrics/{uid}", good),
               ("patchMetric", "PATCH", f"https://localhost:8585/api/v1/metrics/{uid}", good),
               ("patchMetric", "PATCH", f"http://localhost:8586/api/v1/metrics/{uid}", good),
               ("workflow", "PUT", "http://localhost:8585/api/v1/governance/workflowDefinitions/name/x/resume", None)]
    for name, method, url, body in refused:
        try:
            write_api.check_request(name, method, url, body, {"description": "/description"})
        except write_api.NotAllowedCall:
            continue
        raise AssertionError(f"{method} {name} was allowed")
    fo = _fake_openmetadata()
    fake = fo.RememberingOpenMetadata()
    with fo.network_blocked():
        client = _write_client(fake)
        client.preflight()
        client.metric(uid)
        client.metric_named("made_up_name")
        client.create({"name": "made_up_name", "displayName": "Made up", "description": "Made up."})
        client.patch(uid, json.loads(good))
    sent = [(r.method, re.sub(r"/[0-9a-f-]{36}$", "/{id}", r.url.split("?")[0].replace("/name/made_up_name", "/name/{name}")))
            for r in fake.requests]
    assert sorted(sent) == sorted((m, "http://127.0.0.1:8585" + p) for m, p in APPROVED_CATALOG_CALLS.values()), \
        "the seven calls weren't sent as approved"
    return (f"{len(calls)} calls, each one the owner approved; {len(refused)} others refused before the transport; one sending "
            "function, one Authorization header, no proxy, no redirect, no PUT or DELETE in the module")


@check("catalog", "a catalog write can't hold a status, a person, a tag, a domain, an ID, coverage, a rename or a whole "
                  "extension, whatever the settings say, and no adapter says a status is writable")
def _():
    import copy
    import openmetadata_write_api as write_api
    from countersign_core import catalog
    from countersign_core.catalog_openmetadata import ReadStopped
    from countersign_core.settings import load_setting
    block = load_setting(_om_project("om_write_paths"), "catalog")
    paths = write_api.writable_paths(block)
    assert set(paths.values()) == {"/description", "/extension/exclusions", "/extension/numerator", "/extension/denominator",
                                   "/extension/dataSource"}, "the demo's writable fields aren't the five the owner approved"
    never = ("entityStatus", "owners", "reviewers", "domains", "tags", "extension", "certification")
    shell = {"name": "made_up", "displayName": "Made up", "description": "Made up."}
    tries = 0
    for key in (*never, "status", "experts", "provider", "lifeCycle"):
        tries += 1
        try:
            write_api.check_create({**shell, key: "Approved"})
        except write_api.NotAllowedCall:
            continue
        raise AssertionError(f"a new metric could carry {key}")
    for path in (*(f"/{k}" for k in never), "/extension/metricId", "/extension/models", "/name", "/displayName", "/metricType",
                 "/owners/0", "/extension/"):
        for op in ("add", "replace", "remove", "test"):
            tries += 1
            change = {"op": op, "path": path, **({} if op == "remove" else {"value": "x"})}
            try:
                write_api.check_patch([change], paths, undo=True)
            except write_api.NotAllowedCall:
                continue
            raise AssertionError(f"a patch could {op} {path}")
    for field in ("entityStatus", "owners", "extension", "extension.metricId", "extension.models", "extension.entityStatus",
                  "extension.owners", "displayName"):
        tries += 1
        twisted = copy.deepcopy(block)
        twisted["attribute_map"]["numerator"]["name"] = field
        try:
            write_api.writable_paths(twisted)
        except ReadStopped:
            continue
        raise AssertionError(f"a setting could make {field} writable")
    for capabilities in (catalog.NO_CATALOG, catalog.FIXTURE_CAPABILITIES, catalog.OPENMETADATA_CAPABILITIES):
        assert not capabilities.status_writable, "an adapter says Countersign may set a status"
    return f"{tries} attempts refused before anything was sent; only the description and four custom properties can be patched"


@check("catalog", "offline mode and CI refuse a catalog write before .env is read; the writer's and the reader's tokens never "
                  "mix, and neither ever appears")
def _():
    import os
    from unittest import mock
    import openmetadata_api as read_api
    import openmetadata_write_api as write_api
    from countersign_core.catalog_openmetadata import PartFailed, ReadStopped
    from countersign_core.settings import load_setting
    fo = _fake_openmetadata()
    project = _om_project("om_write_offline")
    block = load_setting(project, "catalog")
    (project.root / ".env").write_text(f"{read_api.ENV_KEY}={fo.FAKE_TOKEN}\n{write_api.ENV_KEY}={fo.WRITER_TOKEN}\n",
                                       encoding="utf-8")
    opened, real_read = [], Path.read_text

    def spy(self, *a, **k):
        if self.name == ".env":
            opened.append(str(self))
        return real_read(self, *a, **k)
    texts = []
    for variable in ("CI", "TF_BUILD", "COUNTERSIGN_OFFLINE"):
        clean = {k: v for k, v in os.environ.items() if k not in ("CI", "TF_BUILD", "COUNTERSIGN_OFFLINE")}
        with mock.patch.dict(os.environ, {**clean, variable: "1"}, clear=True), mock.patch.object(Path, "read_text", spy), \
                mock_network_refused():
            try:
                write_api.connect(project, block)
            except write_api.Offline as e:
                texts.append(str(e))
            else:
                raise AssertionError(f"with {variable} the write client was built")
    assert not opened, "offline mode or CI opened .env"
    assert read_api.read_env_file(project.root / ".env") == {read_api.ENV_KEY: fo.FAKE_TOKEN}, \
        "the read client picks up the writer's token"
    try:
        write_api.connect(project, block, transport=fo.RememberingOpenMetadata(), now=fo.NOW,
                          env={read_api.ENV_KEY: fo.FAKE_TOKEN, write_api.ENV_KEY: fo.FAKE_TOKEN})
    except ReadStopped as e:
        texts.append(str(e))
    else:
        raise AssertionError("the read bot's token was accepted for writing")
    shell = {"name": "made_up", "displayName": "Made up", "description": "Made up."}
    with fo.network_blocked():
        for step in (400, 401, 403, 404, 409, 500, "timeout", "refused", "not_json"):
            fake = fo.RememberingOpenMetadata({"createMetric": [step]})
            client = _write_client(fake)
            client.preflight()
            try:
                client.create(shell)
            except (write_api.WriteRefused, write_api.WriteUnknown, ReadStopped, PartFailed) as e:
                texts.append(str(e))
            else:
                raise AssertionError(f"a create that met {step} passed as written")
            assert fake.calls.count("createMetric") == 1, f"a write was sent again after {step}"
            used = {r.headers["Authorization"] for r in fake.requests}
            assert used == {"Bearer " + fo.WRITER_TOKEN}, "a write used another token"
            texts += [repr(client), *map(repr, fake.requests)]
    joined = "\n".join(texts)
    for secret in (fo.WRITER_TOKEN, fo.FAKE_TOKEN, "Jordan Sample", "Planted text"):
        assert secret not in joined, "a token, a person or a server's message appeared"
    return (f"refused with CI, TF_BUILD and COUNTERSIGN_OFFLINE, .env unopened; the read bot's token is refused for writing; "
            f"{len(texts)} messages hold no token and nothing from a server's message; no write is sent twice")


@check("catalog", "only apply_catalog.py may load the catalog write client: not an AI-side script, the MCP server, the review "
                  "app, scan_catalog.py, the pipeline or CI")
def _():
    module = "openmetadata_write_api"
    users = [f.relative_to(SCRIPTS).as_posix() for f in sorted(SCRIPTS.rglob("*.py"))
             if "__pycache__" not in f.parts and module in f.read_text(encoding="utf-8")
             and f.name not in (f"{module}.py", Path(__file__).name)]
    assert set(users) <= {CATALOG_WRITE_COMMAND}, f"{', '.join(users)} name the catalog write client"
    loaded = _loaded_by(*AI_SCRIPTS, "scan_catalog", "openmetadata_api")
    assert module not in loaded, "an AI-side script, scan_catalog.py or the read client loads the catalog write client"
    homes, everywhere = _import_homes(CATALOG_WRITE_COMMAND, {module})
    assert homes == ["__init__"] and everywhere == 1, f"{CATALOG_WRITE_COMMAND} loads the client before a real write ({homes})"
    writers = {"apply_catalog", "review_catalog", "countersign_core.catalog_writes", "countersign_core.catalog_openmetadata_write"}
    reached = _loaded_by(*AI_SCRIPTS, "ai_exposure_report", "countersign_core.status", "scan_catalog") & writers
    assert not reached, f"an AI-side script, a report or the Status screen's core loads {', '.join(sorted(reached))}"
    bad = _loaded_by("apply_catalog", "review_catalog") & {*AI_SCRIPTS, "streamlit", "requests", "httpx", "anthropic", "google.genai",
                                                           "http.client", "urllib.request", "powerbi_admin_api", module}
    assert not bad, f"the catalog commands load {', '.join(sorted(bad))} before a real write"
    workflows = sorted((PROJECT_ROOT / ".github" / "workflows").glob("*.yml"))
    for path in (PROJECT_ROOT / "run_pipeline.ps1", PROJECT_ROOT / "run_app.ps1", *workflows):
        text = path.read_text(encoding="utf-8")
        assert module not in text and "OPENMETADATA_WRITE_JWT" not in text, f"{path.name} names the catalog write client"
        assert not [x for x in text.splitlines() if CATALOG_WRITE_COMMAND in x and re.search(r"--(write|undo)\b", x)], \
            f"{path.name} writes to a catalog"
    return (f"{len(users)} command(s) load it; {', '.join(AI_SCRIPTS)}, scan_catalog.py and the read client don't, and the "
            f"pipeline, the app's launcher and {len(workflows)} workflow file(s) never name it")


ENTRY_TEXT = "Total order value after discounts and returns, in US dollars. Orders that were cancelled are not counted."
ENTRY_METRICS = {"MET-0101": ("description", ENTRY_TEXT), "MET-0103": ("denominator", "Completed orders")}


def _type_entry(project, ref: str, attribute: str, text: str) -> None:
    """What a person does: prepare an entry and type its text in the file."""
    import yaml
    from countersign_core import catalog_entries as ce
    done = ce.prepare(ce.load(project), ref, [attribute], "typed")
    data = yaml.safe_load(done.path.read_text(encoding="utf-8"))
    data["fields"][attribute]["value"] = text
    done.path.write_text(yaml.safe_dump(data), encoding="utf-8")


def _made_up_accepted(check_function):
    """Only a test run accepts the made-up catalog; for these checks, in throwaway projects, this answers for it."""
    import functools
    from unittest import mock

    @functools.wraps(check_function)
    def run():
        from countersign_core import pbi_links
        with mock.patch.object(pbi_links, "stand_in_accepted", side_effect=lambda p: p.root.resolve() != PROJECT_ROOT.resolve()):
            return check_function()
    return run


def _entry_project(name: str, sign: bool = True):
    """A throwaway project with two catalog entries a made-up person signed, and a made-up catalog that remembers writes."""
    from countersign_core import signing
    project, sam = _link_project(name)
    for ref, (attribute, text) in ENTRY_METRICS.items():
        _type_entry(project, ref, attribute, text)
    if sign:
        plan = signing.plan_catalog(project, list(ENTRY_METRICS), "sam-sample", identity=sam)
        assert plan.ok, f"test setup: the entries weren't signed ({plan.problems} {[c.problems for c in plan.checks]})"
        signing.commit(plan)
    return project, sam, _fake_openmetadata().RememberingOpenMetadata()


def _catalog_write(project, plan, fake, at=None):
    import datetime as dt
    import apply_catalog
    from countersign_core import catalog_writes as cw
    from countersign_core.service_scan import SimulatedClock
    fo = _fake_openmetadata()
    token = fo.make_token(dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=5), "countersign-writer", "countersign-writer" + "@" + "contoso.example")
    with fo.network_blocked():
        target = apply_catalog.OpenMetadataTarget(project, plan.catalog.key, transport=fake, clock=SimulatedClock(),
                                                  env={**fo.WRITER_ENV, "OPENMETADATA_WRITE_JWT": token})
        return cw.run(plan, plan.total, target, (lambda: at) if at else cw._now)


def _edit_catalog_read(project, change) -> None:
    path = max((project.root / "scans" / "catalog").glob("*.json"))
    saved = json.loads(path.read_text(encoding="utf-8"))
    change(saved)
    path.write_text(json.dumps(saved), encoding="utf-8")


@check("catalog", "only signed values are written to the catalog: an unsigned, revoked or altered entry writes nothing, and an edited "
                  "draft never changes what is written")
@_made_up_accepted
def _():
    from countersign_core import catalog_entries as ce, catalog_writes as cw
    from countersign_core.signing import revoke
    project, sam, fake = _entry_project("entry_unsigned", sign=False)
    assert not cw.plan_write(project, identity=sam).metrics, "an unsigned entry would be written"
    project, sam, fake = _entry_project("entry_signed")
    _type_entry(project, "MET-0101", "description", ENTRY_TEXT + " Edited after signing, and not signed again.")
    before = {k: dict(m) for k, m in fake.metrics.items()}
    plan = cw.plan_write(project, identity=sam)
    assert {(c.attribute, c.after) for m in plan.metrics for c in m.changes} == set(ENTRY_METRICS.values()), \
        "something else than the signed text would be written"
    assert _catalog_write(project, plan, fake).ok, "test setup: the write failed"
    changed = {k for k, m in fake.metrics.items() for f in m if f != "version" and m[f] != before[k].get(f)}
    assert len(changed) == 2, f"{len(changed)} metrics changed, not the two signed ones"
    project, sam, fake = _entry_project("entry_altered")
    for path in project.signed_dir.glob("*.json"):
        text = path.read_bytes()
        path.write_bytes(text.replace(b"Total order value", b"Altered order value").replace(b"Completed orders", b"Altered orders"))
    plan = cw.plan_write(project, identity=sam)
    assert not plan.metrics and {o.reason.code for o in plan.left_out} == {"not_checked"}, "an altered signed text would be written"
    project, sam, fake = _entry_project("entry_revoked")
    for item in list(ce.latest_entries(project)):
        revoke(project, item, "sam-sample", "a check", identity=sam)
    assert not cw.plan_write(project, identity=sam).metrics, "a revoked entry would be written"
    return "unsigned, altered and revoked entries plan no write; the signed text is written though its draft was edited since"


@check("catalog", "a catalog metric that changed after the diff was shown is refused alone, and the others are written")
@_made_up_accepted
def _():
    from countersign_core import catalog_writes as cw
    net = "3f2b6c1e-0000-4000-8000-0000000000a1"
    moves = {"its text": {"description": "Somebody else's text."}, "its version": {"version": 9.9}, "its status": {"entityStatus": "In Review"},
             "its unit": {"unitOfMeasurement": "COUNT"}}
    for what, change in moves.items():
        project, sam, fake = _entry_project("entry_moved_" + what[4:])
        plan = cw.plan_write(project, identity=sam)
        fake.metrics[net].update(change)
        held = json.dumps(fake.metrics[net], sort_keys=True)
        result = _catalog_write(project, plan, fake)
        assert [d.result for d in result.done] == [cw.REFUSED, cw.WRITTEN], f"{what} moved: {[d.result for d in result.done]}"
        assert json.dumps(fake.metrics[net], sort_keys=True) == held, f"{what} moved, and the metric was written anyway"
    return f"{len(moves)} kinds of change between the diff and the write: that metric is left alone, the other one is written"


@check("catalog", "the catalog write log holds no text, name, formula or catalog person, and backups are git-ignored")
@_made_up_accepted
def _():
    from countersign_core import catalog_writes as cw, scan_store
    project, sam, fake = _entry_project("entry_log")
    names = {str(m.get(k)) for m in fake.metrics.values() for k in ("name", "displayName", "description") if m.get(k)}
    formulas = {m["metricExpression"]["code"] for m in fake.metrics.values() if (m.get("metricExpression") or {}).get("code")}
    people = {p.get("name") for m in fake.metrics.values() for k in ("owners", "reviewers") for p in m.get(k) or []} - {None}
    assert formulas and people, "test setup: the made-up catalog has no formula or person to look for"
    plan = cw.plan_write(project, identity=sam)
    fake.metrics["3f2b6c1e-0000-4000-8000-0000000000a1"].update(version=9.9)      # one refusal, one write
    result = _catalog_write(project, plan, fake)
    text = project.catalog_writes_log.read_text(encoding="utf-8")
    events = [json.loads(x)["event"] for x in text.splitlines()]
    assert events == ["refused", "written"], f"the log holds {events}"
    found = [x for x in (*names, *formulas, *people, *(t for _, t in ENTRY_METRICS.values())) if x in text]
    assert not found, f"{len(found)} texts, names, formulas or people are in the write log"
    backup = project.catalog_backups_dir / f"{result.backup_id}.json"
    assert backup.exists() and scan_store.is_git_ignored(project, backup), "a backup isn't git-ignored"
    assert "backups/" in (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8"), "backups/ isn't in .gitignore"
    return f"{len(names)} names and texts, {len(formulas)} formulas and {len(people)} people looked for in the log: none; backups git-ignored"


@check("catalog", "undoing a catalog write puts back the previous values, never deletes a metric and adds no ledger entry")
@_made_up_accepted
def _():
    import datetime as dt
    from countersign_core import catalog_writes as cw
    project, sam, fake = _entry_project("entry_undo")
    now = dt.datetime.now(dt.timezone.utc)

    def read_at(when, texts=False):
        from countersign_core.catalog import config_for
        from countersign_core.catalog_openmetadata_write import metric_now

        def change(saved):
            saved["finished_at"] = when.strftime("%Y-%m-%dT%H:%M:%SZ")
            if texts:
                known = {m["uid"]: m for m in saved["read"]["metrics"]}
                saved["read"]["metrics"] = [metric_now(m, config_for(project), saved["catalog_key"])
                                            | {k: known[m["id"]][k] for k in ("models", "terms")} for m in fake.metrics.values()]
        _edit_catalog_read(project, change)
    read_at(now - dt.timedelta(minutes=30))

    def governed():
        return {k: json.dumps({f: v for f, v in m.items() if f != "version"}, sort_keys=True) for k, m in fake.metrics.items()}
    before, ledger_bytes = governed(), (project.root / "governance" / "signoffs.jsonl").read_bytes()
    result = _catalog_write(project, cw.plan_write(project, identity=sam), fake, now - dt.timedelta(minutes=20))
    assert result.ok and governed() != before, "test setup: nothing was written"
    read_at(now - dt.timedelta(minutes=10), texts=True)
    undo = _catalog_write(project, cw.plan_undo(project, result.backup_id, identity=sam), fake, now - dt.timedelta(minutes=5))
    assert undo.ok and governed() == before, "an undo left the catalog different from before the write"
    assert (project.root / "governance" / "signoffs.jsonl").read_bytes() == ledger_bytes, "a write or an undo changed the ledger"
    assert {r.method for r in fake.requests} == {"GET", "PATCH"}, "an undo sent something else than a GET or a PATCH"
    return f"two fields written and put back, one of them empty before; all {len(before)} metrics still there; the ledger unchanged"


@check("catalog", "a made-up, old, partial or non-public catalog is never written outside a test project")
@_made_up_accepted
def _():
    from unittest import mock
    from countersign_core import catalog_writes as cw, pbi_links, runtime, settings_edit
    project, sam, fake = _entry_project("entry_never")

    def codes() -> set[str]:
        return {r.code for r in cw.plan_write(project, identity=sam).stops}
    assert not codes(), f"test setup: a test project is refused ({codes()})"
    with mock.patch.object(pbi_links, "stand_in_accepted", return_value=False):
        assert {"made_up", "adapter"} <= codes(), "a made-up catalog could be written outside a test project"
    with mock.patch.object(runtime, "in_ci", return_value=True), mock.patch.object(cw, "DEFAULT_ROOT", project.root):
        assert "ci" in codes(), "CI could write to a catalog"
    settings = project.settings.read_text(encoding="utf-8")
    for key, value, code in (("catalog.sensitivity", "internal", "not_public"), ("catalog.writeback.enabled", False, "off")):
        settings_edit.set_value(project.settings, key, value)
        plan = cw.plan_write(project, identity=sam)
        assert code in {r.code for r in plan.stops}, f"{key} {value} doesn't stop a write"
        try:
            cw.run(plan, len(plan.metrics), None)
        except cw.WritesError:
            pass
        else:
            raise AssertionError(f"{key} {value}: it was written")
        project.settings.write_text(settings, encoding="utf-8")
    path = max((project.root / "scans" / "catalog").glob("*.json"))
    good = path.read_text(encoding="utf-8")
    for what, change in (("old", lambda s: s.update(finished_at="2020-01-01T00:00:00Z")),
                         ("partial", lambda s: s["parts"].update(metrics={"state": "partial", "why": "made up"}))):
        _edit_catalog_read(project, change)
        plan = cw.plan_write(project, identity=sam)
        assert plan.problems and not plan.metrics, f"a write from an {what} read isn't stopped"
        path.write_text(good, encoding="utf-8")
    assert not fake.requests, "something was sent"
    return "made up, another adapter, CI, not public, switched off, old and partial: each stops every write before a call"


NEW_MEASURE = "pbi:contoso-sales:measure:Sales:Average Net Order Value"
NEW_MEASURE_TEXT = "Average amount of one order after returns, in US dollars. Orders that were cancelled before shipping are not counted."


def _shell_project(name: str):
    """A throwaway project whose model has one measure the made-up catalog has no metric for, with its description signed."""
    from countersign_core import signing
    project, sam = _link_project(name)
    sales = next((project.root / "fixtures" / "powerbi_model" / "contoso").glob("*/definition/tables/Sales.tmdl"))
    text, at = sales.read_text(encoding="utf-8"), "\tmeasure 'Order Count'"
    assert text.count(at) == 1, "test setup: the made-up model has no Order Count"
    sales.write_bytes(text.replace(at, f"\t/// {NEW_MEASURE_TEXT}\n\tmeasure 'Average Net Order Value' = AVERAGE(Sales[Amount])\n"
                                       "\t\tformatString: \\$#,0.00\n\t\tlineageTag: 0c0a0000-0000-4000-8000-000000000109\n\n"
                                       + at).encode("utf-8"))
    plan = signing.plan_sign(project, [NEW_MEASURE], "sam-sample", identity=sam, from_model=True)
    assert plan.ok, f"test setup: the measure wasn't signed ({plan.problems} {[c.problems for c in plan.checks]})"
    signing.commit(plan)
    return project, sam


@check("catalog", "no new catalog metric is prepared, signed or made for a measure with the same name in the catalog, or a near match nobody "
                  "turned down")
@_made_up_accepted
def _():
    import yaml
    from countersign_core import catalog_entries as ce, catalog_shells as shells, catalog_writes as cw, signing
    project, sam = _shell_project("shell_match")

    def refused(turned_down, measure=NEW_MEASURE) -> str:
        try:
            shells.prepare(ce.load(project), measure, turned_down)
        except ce.EntryError as e:
            return str(e)
        raise AssertionError(f"a new metric was prepared for {measure}")
    assert "nobody turned down" in refused([]), "a near match was passed over in silence"
    assert "with this name already" in refused(["MET-0101", "MET-0103"], "pbi:contoso-sales:measure:Sales:Net Revenue"), \
        "a same name was passed over once it was turned down"
    done = shells.prepare(ce.load(project), NEW_MEASURE, ["MET-0103"])
    good = yaml.safe_load(done.path.read_text(encoding="utf-8"))
    for what, change in (("a taken name", {"name": "NET_REVENUE"}), ("a taken display name", {"display_name": "net revenue"}),
                         ("a near match taken out of the file", {"turned_down": []})):
        done.path.write_text(yaml.safe_dump(good | change), encoding="utf-8")
        plan = signing.plan_catalog(project, [NEW_MEASURE], "sam-sample", identity=sam)
        assert not plan.ok, f"{what} could be signed"
    done.path.write_text(yaml.safe_dump(good), encoding="utf-8")
    plan = signing.plan_catalog(project, [NEW_MEASURE], "sam-sample", identity=sam)
    assert plan.ok, f"test setup: the new metric wasn't signed ({plan.problems} {[c.problems for c in plan.checks]})"
    signing.commit(plan)
    assert len(cw.plan_write(project, identity=sam).creates) == 1, "test setup: nothing to make"
    fake = _fake_openmetadata().RememberingOpenMetadata()
    fake.metrics["3f2b6c1e-0000-4000-8000-0000000000a1"]["name"] = "average_net_order_value"        # taken since the read
    _catalog_write(project, cw.plan_write(project, identity=sam), fake)
    assert "createMetric" not in fake.calls, "a metric was made although its name was taken since the read"
    return "a same name, a near match nobody turned down, a file edited afterwards and a name taken since the read: each refused"


def _policy_with_log(project) -> Path:
    """The real policy, with its audit log in the throwaway project."""
    import yaml
    policy = yaml.safe_load((PROJECT_ROOT / "governance" / "ai_policy.yml").read_text(encoding="utf-8"))
    policy["audit_log"] = str(project.root / "audit.jsonl")
    path = project.root / "check_ai_policy.yml"
    path.write_text(yaml.safe_dump(policy), encoding="utf-8")
    return path


@check("catalog", "no AI-side script can prepare, sign or write a catalog entry: draft_catalog.py only drafts empty fields into an unsigned "
                  "file, and the pipeline never drafts for real")
@_made_up_accepted
def _():
    import contextlib
    import io
    from unittest import mock
    import draft_catalog
    from countersign_core import catalog_evidence, catalog_writes as cw, signing
    from countersign_core.catalog_entry_file import entry_path, read_entry
    assert {"catalog_entries", "catalog_shells", "catalog_writes", "signing"} <= PERSON_MODULES, "the entry code isn't on the person's side"
    reached = _loaded_by(*AI_SCRIPTS) & ({f"countersign_core.{m}" for m in PERSON_MODULES}
                                         | {"review_catalog", "apply_catalog", "sign", "openmetadata_write_api"})
    assert not reached, f"an AI-side script loads {', '.join(sorted(reached))}"
    project, sam = _link_project("draft_entry")
    net = "3f2b6c1e-0000-4000-8000-0000000000a1"

    def empty(saved):
        next(m for m in saved["read"]["metrics"] if m["uid"] == net)["attributes"].pop("exclusion_rules", None)
    _edit_catalog_read(project, empty)
    from countersign_core import settings_edit
    settings_edit.set_value(project.settings, "model_drafting.evidence.dbt", "off")
    key = json.loads(max((project.root / "scans" / "catalog").glob("*.json")).read_text(encoding="utf-8"))["catalog_key"]
    ledger = project.root / "governance" / "signoffs.jsonl"
    before = ledger.read_bytes() if ledger.exists() else None
    answer = ("- field: exclusion_rules\n  text: Cancelled orders are left out.\n  best_guess: true\n"
              "- field: status\n  text: Approved\n  best_guess: true\n")
    gateway = draft_catalog.Gateway(policy_path=_policy_with_log(project), env={}, responder=lambda system, prompt, model: answer)
    with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(catalog_evidence.dbt_state, "stand_ins_accepted", return_value=True):
        code = draft_catalog.main(["draft", "--where", "MET-0101", "--field", "exclusion_rules", "--provider", "claude"], project, gateway)
    assert code == 0, "test setup: nothing was drafted"
    fields = read_entry(entry_path(project, key, net))["fields"]
    assert {a: f["from"] for a, f in fields.items()} == {"exclusion_rules": "best_guess"}, f"the file holds {sorted(fields)}"
    assert (ledger.read_bytes() if ledger.exists() else None) == before, "drafting changed the ledger"
    plan = cw.plan_write(project, identity=sam)
    assert not plan.metrics and not plan.creates, "an unsigned draft would be written"
    assert not signing.plan_catalog(project, ["MET-0101"], "sam-sample", identity=sam).ok, "a best guess can be signed unconfirmed"
    for rel in ("run_pipeline.ps1", ".github/workflows/checks.yml"):
        calls = [x for x in (PROJECT_ROOT / rel).read_text(encoding="utf-8").splitlines() if "draft_catalog.py" in x]
        assert all("--dry-run" in x for x in calls), f"{rel} drafts for real"
    return f"{', '.join(AI_SCRIPTS)} load nothing that prepares, signs or writes; a draft stays unsigned, unwritten and flagged"


@check("catalog", "\"signed and approved by the same person\" names no one, is never in the ledger, and is never 0 when nothing could be read")
@_made_up_accepted
def _():
    from countersign_core import catalog_approvals as ca, settings_edit, status
    from countersign_core.catalog import person_ref
    project, _, _ = _entry_project("approvals")
    sam_id = "9d0c0000-0000-4000-8000-0000000000a1"
    ref = person_ref("user", sam_id)
    ledger = project.root / "governance" / "signoffs.jsonl"
    before, shown = ledger.read_bytes(), []

    def says(approvals) -> list[str]:
        _edit_catalog_read(project, lambda saved: saved.update(approvals=approvals))
        found = [x for x in status._catalog(project).lines if "pproved by" in x or "approval" in x]
        shown.extend(found)
        assert found, "the Status screen says nothing about approvals"
        return found
    step = {"finished": True, "outcome": "Approved", "at": "2100-01-01T00:00:00Z", "by": {"id": sam_id, "type": "user", "name": "Sam Sample"}}
    metrics = ["3f2b6c1e-0000-4000-8000-0000000000a1", "3f2b6c1e-0000-4000-8000-0000000000a3"]
    zero = re.compile(r"same person: 0")
    assert "isn't set" in says([])[0], "with no signers set, a count is shown"
    settings_edit.set_value(project.settings, "catalog.approvals.signers", {"sam-sample": ref})
    unread = ([], [{**step, "metric": m, "by": None} for m in metrics], [{**step, "metric": m, "finished": False} for m in metrics],
              [{**step, "metric": metrics[0], "by": {"id": "someone-else", "type": "user"}}])
    for approvals in unread:
        said = says(approvals)
        assert "not checked" in said[0] and not any(zero.search(x) for x in said), f"an unread approval counts: {said}"
    assert "same person: 2 (separation of duties is off)" in says([{**step, "metric": m} for m in metrics])[0], "the count is wrong"
    joined = "\n".join(shown)
    for secret in ("Sam", "sam-sample", sam_id, ref, ref.split(":")[1], "someone-else"):
        assert secret not in joined, "a person appears in the approval lines"
    assert ledger.read_bytes() == before, "counting approvals changed the ledger"
    assert ref.encode() not in before and "catalog_approvals" not in (SCRIPTS / "countersign_core" / "ledger.py").read_text(encoding="utf-8")
    return f"{len(shown)} lines hold counts only; {len(unread) + 1} unread cases say not checked, never 0; the ledger is unchanged"


@check("catalog", "the Collibra payloads name no host, hold no status or person, and are loaded by tests only")
def _():
    module = "catalog_collibra_write"
    text = (SCRIPTS / "countersign_core" / f"{module}.py").read_text(encoding="utf-8")
    assert not re.search(r"https?://", text), "a host is named"
    tree = ast.parse(text)
    loaded = {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} \
        | {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert loaded <= {"__future__", "dataclasses", "typing"}, f"the payload builder loads {', '.join(sorted(loaded))}"
    users = [f.name for f in SCRIPTS.rglob("*.py") if "__pycache__" not in f.parts and f.name not in (f"{module}.py", Path(__file__).name)
             and module in f.read_text(encoding="utf-8")]
    assert not users, f"{', '.join(users)} name the Collibra payloads"
    from countersign_core import catalog_collibra_write as cc
    from countersign_core.catalog_writes import FieldChange, MetricChange, NewMetric
    ids = cc.Ids("domain", "type", "workflow", {"Definition": "t1", "Status": "t2", "owner": "t3"})
    new = NewMetric("s", "l", {a: {"field": f, "value": "x"} for a, f in (("name", "name"), ("display_name", "displayName"),
                                                                       ("description", "Definition"))}, "f")
    calls = [cc.new_metric(new, ids), *cc.new_metric_fields("a", new, ids), cc.submit("a", ids),
             *cc.changed_fields(MetricChange("a", "l", None, {}, [FieldChange("description", "Definition", None, "x")], "f"), ids, [])]
    allowed = {"name", "displayName", "domainId", "typeId", "assetId", "value", "workflowDefinitionId", "businessItemIds", "businessItemType"}
    for call in calls:
        assert set(call.body) <= allowed and call.path.startswith("/rest/2.0/") and call.method in ("POST", "PATCH"), f"{call.path} holds more"
    refused = [lambda k=k: cc.not_built(k) for k in ("owner", "status", "relation")]
    refused += [lambda n=n: cc.changed_fields(MetricChange("a", "l", None, {}, [FieldChange("numerator", n, None, "x")], "f"), ids, [])
                for n in ("Status", "owner")]
    for attempt in refused:
        try:
            attempt()
        except cc.CannotSend:
            continue
        raise AssertionError("a status or a person could be put in a payload")
    return f"{len(calls)} payloads hold no status, person or host; {len(refused)} attempts refused; no script names the module"


@check("catalog", "a status Countersign's own create caused is never shown as a person's approval: a problem in the write report and the checks, "
                  "not certified, until a read sees it changed")
@_made_up_accepted
def _():
    import datetime as dt
    from countersign_core import catalog_default, catalog_entries as ce, catalog_rules, catalog_shells as shells, catalog_store
    from countersign_core import catalog_writes as cw, signing
    from countersign_core.catalog import config_for
    from countersign_core.catalog_openmetadata_write import metric_now
    fo = _fake_openmetadata()
    project, sam = _shell_project("default_status")
    shells.prepare(ce.load(project), NEW_MEASURE, ["MET-0103"])
    signing.commit(signing.plan_catalog(project, [NEW_MEASURE], "sam-sample", identity=sam))
    fake = fo.RememberingOpenMetadata(new_status="Approved")
    result = _catalog_write(project, cw.plan_write(project, identity=sam), fake)
    assert len(result.done) == 1 and not result.ok, "the write report passes a metric nobody approved"
    assert (result.done[0].problem or "").startswith("Approved by catalog default, nobody signed off"), "the words changed"
    moment = dt.datetime.now(dt.timezone.utc)

    def read_as(word):
        """The next saved read, with this status, carrying over what the one before saw."""
        nonlocal moment
        moment += dt.timedelta(seconds=2)
        fake.metrics[fo.NEW_ID]["entityStatus"] = word
        previous = catalog_store.latest_for(project, "fixture")

        def change(saved):
            saved["started_at"] = saved["finished_at"] = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
            others = [m for m in saved["read"]["metrics"] if m["uid"] != fo.NEW_ID]
            now = metric_now(fake.metrics[fo.NEW_ID], config_for(project), saved["catalog_key"]) | {"models": [], "terms": []}
            saved["read"]["metrics"] = [*others, now]
            saved["counts"]["metrics_certified"] = sum(1 for m in saved["read"]["metrics"] if m["certified"])
            for part in ("created", "created_problem"):
                saved.pop(part, None)
            saved["counts"].pop("metrics_not_approved", None)
            catalog_default.carry(project, saved, previous)
        _edit_catalog_read(project, change)
        saved = catalog_store.latest_for(project, "fixture")
        report = catalog_rules.run(project, moment, entries=shells.signed_facts(project, moment))
        line = next(f for f in report.findings if f.rule_id == catalog_rules.STATUS and "Average net order value" in f.subject)
        others = sum(1 for m in saved["read"]["metrics"] if m["certified"] and m["uid"] != fo.NEW_ID)
        return line, saved["counts"]["metrics_certified"] - others
    for _again in range(2):
        line, certified = read_as("Approved")
        assert line.status == "failed" and line.reasons == ["Approved by catalog default, nobody signed off"] and certified == 0, "the catalog's default passes as approval"
    line, certified = read_as("In Review")
    assert line.status == "passed" and certified == 0, "a changed status doesn't clear the problem"
    line, certified = read_as("Approved")
    assert line.status == "passed" and catalog_default.CLEARED_WORDS in line.notes and certified == 1, "a later approval isn't told apart"
    assert not {r.method for r in fake.requests} - {"GET", "POST"}, "something else than the create was sent"
    assert all(b"Status" not in (r.body.encode() if isinstance(r.body, str) else r.body or b"") for r in fake.requests), "a status was sent"
    return "the write fails, two reads fail it and leave it uncertified; it passes only after a read saw another status, and says so"


# ---------------------------------------------------------------- lineage: the activity capture (L1, commit 1)

@check("lineage", "the activity call is sent only as approved: a GET for one whole UTC day inside Microsoft's 28 days, or exactly its own "
                  "next page's token")
def _():
    import datetime as dt
    import re
    import powerbi_admin_api as api
    fp = _fake_powerbi()
    base = "https://api.powerbi.com/v1.0/myorg/admin/activityevents"
    now = dt.datetime.now(dt.timezone.utc)
    today = now.date()
    day = api.activity_day_query(today)
    token = "%2BRID%3Amade-up%3D"
    refused = {
        "no query": ("GET", base, None), "a POST": ("POST", f"{base}?{day}", None), "a body": ("GET", f"{base}?{day}", b"{}"),
        "a filter by person": ("GET", f"{base}?{day}&$filter=UserId eq 'x'", None),
        "28 days back": ("GET", f"{base}?{api.activity_day_query(today - dt.timedelta(days=28))}", None),
        "tomorrow": ("GET", f"{base}?{api.activity_day_query(today + dt.timedelta(days=1))}", None),
        "two days": ("GET", f"{base}?{api.activity_day_query(today - dt.timedelta(days=1)).split('&')[0]}&{day.split('&')[1]}", None),
        "a token decoded": ("GET", f"{base}?continuationToken='+RID:made-up='", None),
        "a token encoded again": ("GET", f"{base}?continuationToken='{token.replace('%', '%25')}'", None),
        "a token and more": ("GET", f"{base}?continuationToken='{token}'&{day}", None),
        "another host": ("GET", f"https://api.powerbi.example/v1.0/myorg/admin/activityevents?{day}", None),
    }
    for label, (method, url, body) in refused.items():
        try:
            api.check_request(api.ACTIVITY_CALL, method, url, body, now=now, continuation=token)
            raise AssertionError(f"{label} was allowed")
        except api.NotAllowedCall:
            pass
    try:
        api.check_request(api.ACTIVITY_CALL, "GET", f"{base}?continuationToken='{token}'", None, now=now)
        raise AssertionError("a token no page returned was allowed")
    except api.NotAllowedCall:
        pass
    fake = fp.FakeTransport()
    saved = _real_activity(fake, days=28)
    assert saved["complete"], "test setup: the capture wasn't complete"
    given = {p["continuationToken"] for pages in fake.activity.values() for p in pages if p["continuationToken"]}
    sent = [r for r in fake.requests if fake.identify(r) == api.ACTIVITY_CALL]
    for request in sent:
        query = request.url.partition("?")[2]
        whole_day = re.fullmatch(r"startDateTime='(\d{4}-\d\d-\d\d)T00:00:00\.000Z'&endDateTime='(\d{4}-\d\d-\d\d)T23:59:59\.999Z'", query)
        assert (whole_day and whole_day[1] == whole_day[2]) or query in {f"continuationToken='{t}'" for t in given}, \
            "a request wasn't in the approved form"
        assert request.method == "GET" and request.body is None and request.url.startswith(base + "?")
    assert len(given) == 2 and len(sent) == 30, f"{len(sent)} calls for 28 days and {len(given)} next pages"
    return f"{len(refused) + 1} other forms refused before sending; 28 days took {len(sent)} calls, {len(given)} of them next pages, all as approved"


@check("lineage", "no person reaches a saved activity capture, the output or an error, whatever field Microsoft puts them in")
def _():
    import contextlib
    import io
    import os
    from unittest import mock
    from countersign_core import activity_capture as ac
    from countersign_core import scan_shape
    from countersign_core import service_scan as scan
    from countersign_core.project import ROOT_VARIABLE
    import scan_service
    fp = _fake_powerbi()
    report = "00000000-0000-4000-8000-000000000301"
    words = sorted(scan_shape.load_vocabulary(PROJECT_ROOT).fields)
    fields = [w for w in words if w not in ac.READ_FIELDS] + ["SomethingMicrosoftAddsLater", "planted.key" + "@" + "contoso.example"]
    planted: list[str] = []

    def person() -> str:
        planted.append(f"planted{len(planted):04d}zq")
        return planted[-1] + "@" + "contoso.example"

    def nested() -> dict:
        return {field: person() for field in fields} | {"Nested": [{"UserId": person(), "Deep": {"Name": person()}}]}
    events = [{**nested(), "Activity": "ViewReport", "ReportId": report}]
    events += [{**nested(), "Activity": "ViewReport", "ReportId": report, field: person()} for field in ac.READ_FIELDS]
    events += [{"Activity": person()}, person(), [person()]]
    normal = {0: [{"activityEventEntities": events, "continuationToken": None, person(): person()}]}
    broken = {0: [{"activityEventEntities": person(), "continuationToken": None}],
              1: [{"activityEventEntities": [], "continuationToken": f"{person()}'"}]}
    project = _scan_project("activity_people")
    settings_edit.set_value(project.settings, "adapters.service_scanner", "powerbi_admin_api")
    shown: dict[str, str] = {}
    with fp.network_blocked(), mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root), "COUNTERSIGN_OFFLINE": "1"}):
        for label, activity in (("normal", normal), ("broken", broken)):
            for args in (["--live"], ["--activity-names"], ["--compare-fixture"], ["--list"]):
                out = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    scan_service.main(["--activity", *args], env=fp.FAKE_ENV, clock=scan.SimulatedClock(),
                                      transport=fp.FakeTransport(activity=activity))
                shown[f"{label} {args[0]}"] = out.getvalue()
    runs = ac.runs(project)
    assert len(runs) == 2, f"test setup: {len(runs)} captures saved, not 2"
    first = ac.load(project, runs[1])["days"][-1]
    assert first["events"] == len(events) and first["counts"], "test setup: the planted events weren't counted"
    for path in (project.root / "scans").rglob("*"):
        if path.is_file():
            shown[path.name] = path.read_text(encoding="utf-8")
    leaks = [where for where, text in shown.items() if "contoso.example" in text or any(p in text for p in planted)]
    assert not leaks, f"a planted person showed in: {', '.join(leaks)}"
    assert not {f for f in ac.READ_FIELDS if any(w in f.lower() for w in ("user", "ip", "agent", "name", "email", "recipient"))}, \
        "a field that can name a person is read"
    return (f"{len(planted)} made-up people planted in {len(fields) + len(ac.READ_FIELDS)} fields, a key, the answer itself and a token: none in "
            f"{len(runs)} saved captures or {len(shown) - len(runs)} outputs; only {len(ac.READ_FIELDS)} fields are ever read")


@check("lineage", "the activity capture refuses CI and offline mode before .env is read, and the pipeline never reaches a tenant")
def _():
    import contextlib
    import io
    import os
    from unittest import mock
    import powerbi_admin_api as api
    from countersign_core import activity_capture as ac
    from countersign_core.project import ROOT_VARIABLE
    import scan_service
    fp = _fake_powerbi()
    project = _scan_project("activity_offline")
    settings_edit.set_value(project.settings, "adapters.service_scanner", "powerbi_admin_api")
    for variable in ("CI", "TF_BUILD", "COUNTERSIGN_OFFLINE"):
        env = {k: v for k, v in os.environ.items() if k not in ("CI", "TF_BUILD", "COUNTERSIGN_OFFLINE")}
        env.update({ROOT_VARIABLE: str(project.root), variable: "true" if variable != "COUNTERSIGN_OFFLINE" else "1"})
        out = io.StringIO()
        with fp.network_blocked(), mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(api, "read_env_file", side_effect=AssertionError(".env was read")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            assert scan_service.main(["--activity", "--live"]) == 1, f"a live capture ran with {variable} set"
            assert ".env was not read" in out.getvalue(), "the refusal doesn't say .env wasn't read"
            assert scan_service.main(["--activity", "--live", "--if-configured"]) == 0
            assert scan_service.main(["--activity", "--dry-run"]) == 0
    assert "run only by hand" in out.getvalue() and not ac.runs(project), "the pipeline form didn't stop"
    pipeline = (PROJECT_ROOT / "run_pipeline.ps1").read_text(encoding="utf-8")
    workflow = (PROJECT_ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    for name, text in (("run_pipeline.ps1", pipeline), ("checks.yml", workflow)):
        lines = [line for line in text.splitlines() if "scan_service.py --activity" in line]
        assert lines and all("--if-configured" in line and "--live" not in line for line in lines), \
            f"{name} must run the activity capture with --if-configured and never --live"
    return "CI, TF_BUILD and offline mode each refused a live capture with .env unread; the pipeline and CI steps use --if-configured"


@check("lineage", "a partial or missing day of activity never counts as complete or as zero use")
def _():
    import datetime as dt
    from countersign_core import activity_capture as ac
    fp = _fake_powerbi()
    call = "activityEvents"
    cases = {
        "a day that failed": (fp.FakeTransport(script={call: ["error_503"] * 4}), 100, {ac.MISSING}),
        "a day that failed on page 2": (fp.FakeTransport(script={call: ["ok"] + ["error_503"] * 4}), 100, {ac.PARTIAL}),
        "the limit of calls": (fp.FakeTransport(), 3, {ac.PARTIAL, ac.MISSING}),
        "access refused half way": (fp.FakeTransport(script={call: ["ok", "ok", "error_403"]}), 100, {ac.MISSING}),
        "an answer with no list": (fp.FakeTransport(activity={0: [{"value": []}]}), 100, {ac.MISSING}),
    }
    project = _scan_project("activity_days")
    now = dt.datetime.now(dt.timezone.utc)
    for label, (fake, limit, expected) in cases.items():
        saved = _real_activity(fake, max_calls=limit)
        states = {d["state"] for d in saved["days"]}
        assert expected <= states, f"{label}: states {sorted(states)}"
        assert saved["complete"] is False, f"{label}: the capture counted as complete"
        for d in saved["days"]:
            assert d["complete"] == (d["state"] == ac.PRESENT) and (d["state"] == ac.PRESENT or d.get("reason")), label
            assert d["state"] != ac.MISSING or not {"events", "counts", "activities", "pages"} & set(d), \
                f"{label}: a missing day holds numbers"
        text = "\n".join(ac.summary_lines(saved))
        assert "INCOMPLETE" in text and "never shown as zero use" in text, f"{label}: the summary reads as complete"
        ac.save(project, saved)
        days = ac.best_days(project, saved["adapter"], saved["tenant_key"], 90, now)
        assert all(record["state"] != ac.MISSING for _, record in days.values()), f"{label}: a missing day was handed on"
    whole = _real_activity(fp.FakeTransport())
    ac.save(project, whole)
    ac.save(project, _real_activity(fp.FakeTransport(), max_calls=3))
    days = ac.best_days(project, whole["adapter"], whole["tenant_key"], 90, now + dt.timedelta(minutes=1))
    assert len(days) == 3 and all(record["complete"] for _, record in days.values()), "a partial day replaced a complete one"
    return f"{len(cases)} ways a day can fail: each partial or missing with its reason, no numbers on a missing day; a complete day is never replaced by a partial one"


# ---- lineage, upstream (L1, commit 2)

LINEAGE_MODULES = ("countersign_core/lineage_graph.py", "countersign_core/lineage_readers.py", "countersign_core/lineage_rules.py",
                   "countersign_core/lineage_store.py", "countersign_core/lineage_service.py", "countersign_core/lineage_usage.py",
                   "countersign_core/lineage_outside.py", "countersign_core/report_files.py", "countersign_core/lineage_layout.py", "countersign_core/lineage_view.py",
                   "countersign_core/lineage_draw.py", "scan_lineage.py")


def _lineage(name: str, tables: dict[str, str], **options):
    """(the project, {table: row}, the report) for one made-up model and its records in a throwaway project."""
    _fake_powerbi()                                          # puts the project folder on the path, for tests/
    from tests import fake_lineage as fl
    from countersign_core import lineage_rules as lr
    project = _scan_project(name)
    fl.set_up(project, settings_edit.set_value, tables, **options)
    report = lr.run(project)
    return project, {r.table: r for r in report.rows}, report


@check("lineage", "an unknown function, warehouse, record or loop is never Traced")
def _():
    _fake_powerbi()
    from tests import fake_lineage as fl
    good = fl.db("Good")
    exec_sql = f'Value.NativeQuery(Sql.Database("{fl.SERVER}", "DW"), "EXEC dbo.Good")'
    built = f'Sql.Database(Text.Lower("{fl.SERVER}"), "DW"){{[Schema="dbo",Item="Good"]}}[Data]'
    bad = {"unknown function": 'Contoso.Feed("x")', "other warehouse": fl.db("Good", server="other.contoso.example"),
           "other database": fl.db("Good", database="Other"), "procedure": exec_sql, "server from parts": built,
           "nothing builds it": fl.db("Nowhere"), "undeclared address": 'Web.Contents("https://x.contoso.example/a")',
           "query loop": "LoopA", "missing query": "NotThere"}
    tables = {"control": good, **bad, **{f"{k}, merged": f"Table.Combine({{{good}, {v}}})" for k, v in bad.items()},
              "formula loop 1": "dax:UNION('formula loop 2', control)", "formula loop 2": "dax:UNION('formula loop 1', control)"}
    _, rows, _ = _lineage("lineage_unknown", tables, queries={"LoopA": "LoopB", "LoopB": "LoopA"})
    assert rows["control"].lineage == "Traced", f"the control isn't traced ({rows['control'].reasons}): this proves nothing"
    for table, row in rows.items():
        assert table == "control" or (row.lineage not in ("Traced", "Declared source", "No source") and row.status != "passed"), \
            f"{table}: {row.lineage}, {row.status}"
    _, rows, _ = _lineage("lineage_no_records", {"T": good}, nodes=[], loads=[])
    assert rows["T"].status == "failed", "a table no record names passed"
    project, _, _ = _lineage("lineage_no_files", {"T": good})
    from countersign_core import lineage_rules as lr
    for name in ("manifest.json", "loads.jsonl"):
        (project.root / "records" / name).unlink()
    row, = lr.run(project).rows
    assert row.status == "not checked", f"with its records missing the table shows {row.status}"
    deep = settings_edit.set_value
    project, _, _ = _lineage("lineage_deep", {"T": good})
    deep(project.settings, "lineage.max_hops", 1)
    assert lr.run(project).rows[0].status == "not checked", "a chain longer than max_hops passed"
    return f"{len(tables) - 1} unknown, broken and looping tables, alone and merged with a good one: none traced; missing records " \
           "and a chain over max_hops are not checked"


@check("lineage", "every source of a merged table is followed: a bad second branch is never hidden")
def _():
    _fake_powerbi()
    from tests import fake_lineage as fl
    good, bad = fl.db("Good"), fl.db("Nowhere")
    sql = f'Value.NativeQuery(Sql.Database("{fl.SERVER}", "DW"), "SELECT * FROM {{}}")'
    pairs = {"append": "Table.Combine({{{0}, {1}}})", "join": 'Table.NestedJoin({0}, "k", {1}, "k", "n")',
             "steps": 'let A = {0}, B = {1}, C = Table.Join(A, "k", B, "k") in C',
             "inside each": 'Table.AddColumn({0}, "n", each {1})', "nested": "let Q = let Z = {1} in Z in Table.Combine({{{0}, Q}})"}
    tables = {}
    for name, shape in pairs.items():
        tables[f"{name} good"] = shape.format(good, good)
        tables[f"{name} bad second"], tables[f"{name} bad first"] = shape.format(good, bad), shape.format(bad, good)
        tables[f"{name} other queries"] = shape.format("GoodQuery", "BadQuery")
    tables["sql good"] = sql.format("dbo.Good")
    for name, text in {"join": "dbo.Good g JOIN dbo.Nowhere n ON 1=1", "in": "dbo.Good WHERE k IN (SELECT k FROM dbo.Nowhere)",
                       "union": "dbo.Good UNION ALL SELECT * FROM dbo.Nowhere"}.items():
        tables[f"sql {name} bad"] = sql.format(text)
    _, rows, _ = _lineage("lineage_merged", tables, queries={"GoodQuery": good, "BadQuery": bad})
    for table, row in rows.items():
        wanted = "Traced" if table.endswith("good") else "Partly traced"
        assert row.lineage == wanted, f"{table}: {row.lineage}, expected {wanted}"
        assert wanted == "Traced" or "dbo.Nowhere" in " ".join(row.reasons), f"{table}: the bad branch isn't named"
    return f"{len(rows)} tables: appends, joins, nested queries and SQL; the bad branch is found first, second or inside another query"


@check("lineage", "a personal path is never shown, hashed, labelled or declared; tokens in a web address never appear")
def _():
    import contextlib
    import hashlib
    import io
    import os
    from unittest import mock
    from countersign_core import lineage_rules as lr
    from countersign_core.project import ROOT_VARIABLE
    import scan_lineage
    people = {"user folder": "C:\\Users\\jordan.sample\\Budget\\plan.csv", "local drive": "D:\\private-folder\\plan.csv",
              "home share": "\\\\files.contoso.example\\home\\jordan.sample\\plan.csv"}
    onedrive = "https://contoso-my.sharepoint.com/personal/jordan_contoso_example/Documents/plan.csv"
    address = "https://feed.contoso.example/made-up-path/rates?key=made-up-key#made-up-part"
    tables = {**{k: f'Csv.Document(File.Contents("{v}"))' for k, v in people.items()},
              "onedrive": f'Csv.Document(Web.Contents("{onedrive}"))', "feed": f'Json.Document(Web.Contents("{address}"))',
              "signed-in feed": 'Json.Document(Web.Contents("' + "https://made-up-user:made-up-pass" + "@" + 'other.contoso.example/x"))'}
    greedy = {"id": "greedy", "label": "Greedy label", "kind": "anything", "owner": "Greedy team",
              "matches": [{"path": "*plan*"}, {"host": "contoso-my*"}, {"path": "*jordan*"}]}
    project, rows, report = _lineage("lineage_personal", tables, declared_sources=[greedy],
                                     labels=[{"label": "Greedy word", "type": ["File", "Web"]}],
                                     loads=[{"table": "dbo.Loaded", "file": people["user folder"], "at": "2026-01-01"}])
    out = io.StringIO()
    with mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root)}), contextlib.redirect_stdout(out):
        assert scan_lineage.run(project, True, None, False, False) == 0
        assert scan_lineage.run(project, True, "Test", False, False) == 0
    shown = out.getvalue() + json.dumps(report.as_dict(), ensure_ascii=False)
    for word in ("jordan", "private-folder", "plan.csv", "contoso-my", "made-up-"):
        assert word not in shown, f"{word} is shown"
    for path in (*people.values(), onedrive):
        forms = {path, path.lower(), path.replace("\\", "/"), path.replace("\\", "/").lower()}
        forms |= {f.rpartition("/")[0] for f in forms} | {f.strip("/") for f in forms}
        for form in forms - {""}:
            assert hashlib.sha256(form.encode()).hexdigest()[:12] not in shown, "a personal path is hashed"
    for table in (*people, "onedrive"):
        row = rows[table]
        assert (row.lineage, row.status, row.personal, row.sources) == ("Broken chain", "failed", True, []), f"{table}: {row}"
        assert row.owner == lr.NO_OWNER, f"{table} took the declared source's owner"
    assert "feed.contoso.example" in shown, "the feed's host isn't shown; this check would prove nothing"
    from tests import fake_lineage as fl
    _, rows, report = _lineage("lineage_personal_load", {"T": fl.db("Loaded")},
                               loads=[{"table": "dbo.Loaded", "file": people["user folder"], "at": "2026-01-01"}])
    assert rows["T"].personal and "jordan" not in json.dumps(report.as_dict()), "a personal file in a load record is shown"
    return f"{len(people) + 1} personal locations and one in a load record: masked, unhashed, unlabelled, undeclared, failed; only a " \
           "web address's host is shown"


@check("lineage", "the lineage code has no network import, opens no data file and loads nothing from the AI side")
def _():
    opens = []
    for rel in LINEAGE_MODULES:
        tree = ast.parse((SCRIPTS / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or "", *(a.name for a in node.names)] if isinstance(node, ast.ImportFrom) else []
            for n in names:
                top = n.split(".")[0]
                assert not (top in DATA_LIBRARIES or n in NETWORK_IMPORTS or top in ("urllib", "http", "ai_gateway", "streamlit",
                            "export_marts", "load_fec", "draft_model", "model_drafting", "ai_policy", "signing")), f"{rel} imports {n}"
            if isinstance(node, ast.Call):
                name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
                if name in ("open", "read_text", "read_bytes", "fdopen", "urlopen"):
                    opens.append((rel, name))
    assert opens == [("countersign_core/lineage_readers.py", "read_bytes"), ("countersign_core/lineage_store.py", "read_text"),
                     ("countersign_core/lineage_store.py", "read_text"), ("countersign_core/lineage_store.py", "read_text")], \
        f"file reads: {opens}"
    from countersign_core import lineage_readers as readers
    project = _scan_project("lineage_files")
    outside = TMP / "lineage_outside.json"
    outside.write_text("{}", encoding="utf-8")
    (project.root / "data.duckdb").write_bytes(b"x")
    for rel in ("data.duckdb", "../lineage_outside.json", str(outside), "governance/organization.yml"):
        try:
            readers.read_record(project, rel)
        except readers.RecordProblem:
            continue
        raise AssertionError(f"read_record opened {rel}")
    return f"{len(LINEAGE_MODULES)} modules: records only through read_record (JSON files inside the project), and the store's own files"


@check("lineage", "the same inputs give byte-identical graphs, whatever the order they are read in")
def _():
    _fake_powerbi()
    from tests import fake_lineage as fl
    from countersign_core import lineage_rules as lr
    from countersign_core.quiet_write import json_text
    tables = {"A": fl.db("Good"), "B": f'Table.Combine({{{fl.db("GOOD", "DBO")}, {fl.db("Nowhere")}, {fl.db("NOWHERE", "DBO")}}})',
              "C": "dax:UNION(A, B)", "D": fl.db("Loaded"), "E": 'Web.Contents("https://x.contoso.example/a")'}
    loads = fl.GOOD_LOADS + [{"table": "dbo.Loaded", "file": f, "at": "2026-01-01T00:00:00Z"} for f in ("b.csv", "c.csv")]
    made = set()
    for i, turn in enumerate((lambda x: list(x), lambda x: list(x)[::-1])):
        project, _, _ = _lineage(f"lineage_order_{i}", dict(turn(tables.items())), nodes=turn(fl.GOOD_NODES), loads=turn(loads),
                                 exports=turn([{"file": f"o/{m}.parquet", "schema": "dbo", "mart": m} for m in ("Good", "Loaded")]))
        records = project.root / "records"
        for ending in ("\n", "\r\n"):                       # Linux and Windows checkouts
            path = records / "loads.jsonl"
            path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", ending.encode()))
            for _ in range(2):
                made.add(json_text(lr.run(project).content()))
    assert len(made) == 1, f"{len(made)} different graphs from the same inputs"
    assert "generated_at" not in next(iter(made)) and "built_at" not in next(iter(made)), "a time is inside the graph's content"
    return "8 builds with the tables, records and line endings in different orders: one graph; times stay outside it"


@check("lineage", "a second organization works from settings alone, and no organization's names are in the code")
def _():
    import shutil
    from countersign_core import lineage_rules as lr
    root = TMP / "lineage_second_org"
    shutil.copytree(PROJECT_ROOT / "fixtures" / "lineage" / "second_org", root)
    kinds = {p.suffix for p in root.rglob("*") if p.is_file()}
    assert kinds <= {".yml", ".jsonl", ".tmdl", ".pbism"}, f"the second organization holds more than settings and data: {kinds}"
    found = sorted(r.lineage for r in lr.run(_Project(root)).rows)
    assert found == ["Broken chain", "Couldn't check", "Declared source", "Traced"], f"the second organization gave {found}"
    words: set[str] = set()
    for path in (PROJECT_ROOT / "governance" / "organization.yml", root / "governance" / "organization.yml"):
        block = yaml.safe_load(path.read_text(encoding="utf-8"))["lineage"]
        for w in block["warehouses"]:
            words |= {w["name"], w["label"], *(str(v) for s in w["sources"] for k, v in s.items() if k != "type")}
        for d in block["declared_sources"]:
            words |= {d["id"], d["label"], d["owner"]}
        words |= {c[k] for c in block["consumers"] for k in ("id", "name", "owner")}
        words |= {o["owner"] for o in block["owners"]} | {e["label"] for e in block["labels"] if set(e) - {"label", "type"}}
    code = {}
    for p in SCRIPTS.rglob("*.py"):
        if "__pycache__" in p.parts:
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        explained = {id(n.body[0].value) for n in ast.walk(tree)                      # docstrings only explain
                     if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body and isinstance(n.body[0], ast.Expr)}
        code[p] = "\n".join(n.value.lower() for n in ast.walk(tree)
                            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in explained)
    # This file plants the made-up organization's server in other checks' tests, so only the scripts it checks are searched.
    bad = [f"{p.relative_to(SCRIPTS).as_posix()} has {w!r}" for p, text in code.items() if p.name != "check_ai_safety.py"
           for w in sorted(words) if w.lower() in text]
    assert not bad, "; ".join(bad)
    return f"4 tables, 4 statuses from its own settings; {len(words)} warehouse, source and team names looked for in {len(code) - 1} scripts"

# ---- lineage, the Service side and downstream (L1, commit 3)

def _downstream(name: str, workspaces: list[dict], tables: dict[str, str] | None = None, **options):
    """(the project, the report) for one made-up model on disk and one made-up scan, in a throwaway project."""
    from datetime import datetime, timedelta, timezone
    _fake_powerbi()
    from tests import fake_lineage as fl
    from countersign_core import lineage_rules as lr
    project = _scan_project(name)
    fl.set_up(project, settings_edit.set_value, tables or {"T": fl.db("Good")}, **options)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    fl.save_scan(project, workspaces, now - timedelta(hours=1))
    return project, lr.run(project, now), now


@check("lineage", "reports are joined to their model across workspaces, app copies count once, and unseen reports are always named as such")
def _():
    _fake_powerbi()
    from tests import fake_lineage as fl
    from countersign_core import lineage_rules as lr
    model = fl.scan_model(10, "Model", {"A": fl.db("Good")})
    spaces = [{"id": fl.guid(1), "name": "One", "datasets": [model], "reports": [
                  fl.scan_report(20, "Same name", 10), fl.scan_report(21, "[App] Same name", 10, originalReportId=fl.guid(20), appId=fl.guid(40)),
                  fl.scan_report(25, "[App] Only a name", 10)]},
              {"id": fl.guid(2), "name": "Two", "reports": [
                  fl.scan_report(22, "Same name", 10), fl.scan_report(23, "Outside", 99, datasetWorkspaceId=fl.guid(98)),
                  fl.scan_report(24, "Paginated", None), fl.scan_report(26, "Gone", 97)]}]
    project, report, now = _downstream("lineage_reports", spaces)
    built = [u for u in report.usage[f"svc:model:{fl.guid(10)}"].built if u.kind == "report"]
    assert sorted((u.name, u.where) for u in built) == [("Same name", "One"), ("Same name", "Two"), ("[App] Only a name", "One")], built
    assert sum("1 app copy" in u.note for u in built) == 1, "the app copy isn't under its original"
    unseen = " | ".join(report.scanned.unseen)
    for words in ("(Outside)", "(Paginated)", "(Gone)", "Personal workspaces: not scanned", "Apps: no tenant capture"):
        assert words in unseen, f"{words} isn't said"
    fl.save_activity(project, now, {1: [("report", 77, 10, "ViewReport", 1)]})
    assert lr.run(project, now).usage[f"svc:model:{fl.guid(10)}"].seen_only == 1, "a report only the activity log knows isn't said"
    settings_edit.set_value(project.settings, "adapters.service_scanner", "none")
    lost = lr.run(project, now).usage["pbi:test"].not_listed
    for others, words in ((1, "1 app copy (1 matched by name)"), (2, "")):
        reports = [fl.scan_report(20 + n, "R", 10) for n in range(others)] + [fl.scan_report(30, "[App] R", 10, appId=fl.guid(40))]
        _, by_name, _ = _downstream(f"lineage_by_name_{others}", [{"id": fl.guid(1), "name": "One", "datasets": [model], "reports": reports}])
        notes = [u.note for u in by_name.usage[f"svc:model:{fl.guid(10)}"].built if u.kind == "report"]
        assert notes == ([words] if words else [""] * 3), f"a copy matched by name isn't said, or a guess was made: {notes}"
    assert any(x.startswith("Reports in the Service:") for x in lost), "with no scan, the empty list says nothing"
    return "3 reports on one model in 2 workspaces, a copy counted under its original, by link or, said so, by name; 5 kinds of report or app the lists can't hold are each said"


@check("lineage", "built on, seen and declared are never added together")
def _():
    import contextlib
    import io
    _fake_powerbi()
    from tests import fake_lineage as fl
    from countersign_core import lineage_rules as lr
    import scan_lineage
    key = f"svc:model:{fl.guid(10)}"
    space = {"id": fl.guid(1), "name": "One", "datasets": [fl.scan_model(10, "Model", {"A": fl.db("Nowhere")})],
             "reports": [fl.scan_report(20, "Report", 10)]}
    consumer = {"id": "tool", "name": "Declared tool", "kind": "outside tool", "uses": "data", "owner": "Some team", "models": [key]}
    seen = {"built": [], "declared": [], "seen": []}
    for i, (consumers, days) in enumerate((([], {}), ([consumer], {}), ([consumer], {1: [("report", 20, 10, "ViewReport", 4321)]}))):
        project, report, now = _downstream(f"lineage_apart_{i}", [json.loads(json.dumps(space))], consumers=consumers)
        if days:
            fl.save_activity(project, now, days)
            report = lr.run(project, now)
        usage = report.usage[key]
        seen["built"].append([u.as_dict() for u in usage.built])
        seen["declared"].append(len(usage.declared))
        seen["seen"].append(usage.seen.counts.get("viewed"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            scan_lineage.print_usage(usage)
        text = out.getvalue()
        assert usage.line().startswith("One / Model: built on it: 1 report (0 at risk, 1 possibly). Declared: "), usage.line()
        assert "4321" not in usage.line() and "4322" not in text and "4323" not in text, "two kinds of evidence were added"
        assert "4321" not in json.dumps(report.content()), "a count of use is in the graph's content"
        assert text.index("Built on it") < text.index("Seen using it") and ("Declared in settings" in text) == bool(consumers)
    assert seen["built"][0] == seen["built"][1] == seen["built"][2], "a declared or seen use changed what is built on the model, or its risk"
    assert seen["declared"] == [0, 1, 1] and seen["seen"] == [None, None, 4321], seen
    return "a declared consumer and 4321 views change neither what is built on the model nor its risk; three lists, no total"


@check("lineage", "report files: only allow-listed files are opened, and no filter value is kept")
def _():
    import builtins
    from unittest import mock
    _fake_powerbi()
    from tests import fake_lineage as fl
    from countersign_core import lineage_rules as lr, model_files
    project = _scan_project("lineage_report_files")
    marker = "PlantedFilterValue"
    literal = {"Literal": {"Value": f"'{marker}'"}}
    column = {"Column": {"Expression": {"SourceRef": {"Source": "s"}}, "Property": "k"}}
    filters = {"filters": [{"filter": {"From": [{"Name": "s", "Entity": "T"}], "Where": [{"Condition": {"In": {
        "Expressions": [column], "Values": [[literal]]}}}, {"Condition": {"Comparison": {"Left": column, "Right": literal}}}]}}]}
    visual = {"query": fl.fld("Column", "T", "k"), "filterConfig": filters, "title": literal}
    fl.set_up(project, settings_edit.set_value, {"T": fl.db("Good")}, report_folders=["models/R.Report"])
    fl.add_formulas(project.root, 0, "column k")
    fl.write_report(project.root, "R", {"Page": [visual]}, extra={
        "definition/report.json": {"filterConfig": filters}, ".pbi/localSettings.json": {"x": marker}, ".pbi/cache.abf": marker,
        "definition/pages/p0/visuals/v0/mobile.json": {"x": marker}, "StaticResources/RegisteredResources/x.json": {"x": marker},
        "definition/bookmarks/b.bookmark.json": {"x": marker}, "definition/pages/p0/data.csv": marker})
    outside = project.root / "outside" / "v1"
    fl.write(outside / "visual.json", json.dumps({"visual": fl.fld("Column", "Nowhere", marker)}))
    _make_directory_link(project.root / "models" / "R.Report" / "definition" / "pages" / "p0" / "visuals" / "v1", outside)
    opened: list[str] = []
    real_open = builtins.open

    def spy(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)
    with mock.patch("builtins.open", spy), mock.patch("io.open", spy):
        report = lr.run(project)
    root = (project.root / "models" / "R.Report").resolve()
    mine = [Path(p).resolve().relative_to(root).as_posix() for p in opened if root in Path(p).resolve().parents]
    assert len(set(mine)) == 5, f"opened {sorted(set(mine))}: this check would prove nothing"
    bad = [rel for rel in mine if not model_files.allowed(rel, report=True)] + [p for p in opened if "outside" in Path(p).parts]
    assert not bad, f"opened off the allow-list: {bad}"
    assert marker not in json.dumps(report.as_dict(), default=str) + repr(report), "a filter's value was kept"
    page = next(u for u in report.usage["pbi:test"].built if u.kind == "report page")
    assert "isn't followed" in page.note, "the visual behind a link wasn't said"
    return f"{len(set(mine))} report files opened, all on the list; .pbi/, bookmarks, a data file and a linked folder never; filter values never kept"


@check("lineage", "--scan-counts prints numbers and fixed words only, whatever a scan holds")
def _():
    import contextlib
    import io
    _fake_powerbi()
    from tests import fake_lineage as fl
    import scan_lineage
    mark = "Zqx"                                               # inside every name, path, address, query and formula
    server = f"{mark}srv.contoso.example"
    queries = {f"{mark}{i}": m for i, m in enumerate((
        fl.db(f"{mark}Item", f"{mark}Schema", f"{mark}Db", server), fl.db(f"{mark}Item"), f'{mark}.Feed("{mark}")', f"{mark}Query",
        f'Web.Contents("https://{server}/{mark}?{mark}=1")', f'File.Contents("C:\\Users\\{mark}\\{mark}.csv")',
        f'Value.NativeQuery(Sql.Database("{server}", "{mark}"), "EXEC {mark}.{mark}")', f"let {mark} = {mark}b, {mark}b = {mark} in {mark}",
        f'AnalysisServices.Database("powerbi://x/{mark}", "{mark}")', f'Sql.Database(Text.Lower("{mark}"), "{mark}")',
        f'Csv.Document(File.Contents("\\\\{server}\\{mark}\\{mark}.csv"))', "#table({}, {})"))}
    model = fl.scan_model(10, f"{mark} model", queries, {f"{mark} measure": f"SUM({mark}0[{mark}])", f"{mark} fine": "1"},
                          upstreamDataflows=[{"targetDataflowId": mark}], configuredBy=mark, description=mark)
    space = {"id": fl.guid(1), "name": f"{mark} space", "datasets": [model, fl.scan_model(11, f"{mark} bad", {}, schemaRetrievalError=mark)],
             "reports": [fl.scan_report(20, f"{mark} report", 10), fl.scan_report(21, f"{mark} lost", 99, datasetWorkspaceId=mark)],
             "dashboards": [{"id": mark, "displayName": mark, "tiles": [{"title": mark}]}],
             "dataflows": [{"objectId": mark, "name": mark}]}
    project, report, now = _downstream("lineage_counts", [space])
    fl.save_apps(project, now, {40: f"{mark} app"})
    fl.save_activity(project, now, {1: [("report", 20, 10, f"{mark}Activity", 3), ("report", 20, 10, "ViewReport", 2)]})
    assert mark in json.dumps(report.as_dict(), default=str), "nothing was planted: this proves nothing"
    run_id = report.scanned.run_id
    printed = []
    for argument in (None, run_id, f"{mark}-no-such-run"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            scan_lineage.scan_counts(project, argument)
        printed.append(out.getvalue())
    for text in printed:
        assert mark.lower() not in text.lower(), "a name, path, address or formula from the scan is printed"
        assert "contoso" not in text and "0000-4000" not in text and str(project.root) not in text and run_id not in text, "an ID or place is printed"
        for line in text.splitlines():
            for bad in ("://", "\\", "@", "[", "'"):
                assert bad not in line.replace("couldn't", "").replace("can't", ""), f"{bad} is printed"
    assert "Tables 12" in printed[0] and "not mapped 3" in printed[0], f"the counts aren't there: {printed[0]}"
    settings_edit.set_value(project.settings, "adapters.service_scanner", "none")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert scan_lineage.scan_counts(project, None) == 1, "no scan isn't a failure"
    return f"{len(queries)} queries, 2 models, reports, a dashboard, an app and an activity, each with a planted name: only numbers and fixed words printed"


# ---- lineage, what a warehouse says about itself (L2, commits 1 and 2)

WAREHOUSE_MODULES = ("warehouse", "warehouse_answers", "warehouse_sql", "warehouse_sqlserver", "warehouse_snowflake", "warehouse_store",
                     "warehouse_files")
# Every catalog view and function a statement may read, and nothing else.
WAREHOUSE_VIEWS = {"sys.objects", "sys.schemas", "sys.sql_expression_dependencies", "sys.synonyms", "sys.dm_sql_referenced_entities"}
# Where SQL Server keeps the text of code. No script may name one, not even to refuse it (this file does).
WAREHOUSE_CODE = ("object_definition", "sql_modules", "syscomments", "sp_helptext", "dm_exec_sql_text", "query_store_query_text",
                  "routine_definition")


@check("lineage", "every SQL Server statement is one fixed SELECT of named columns, never a query's text, code or a row")
def _():
    import sqlglot
    from sqlglot import exp
    from countersign_core import warehouse_sql
    statements = list(warehouse_sql.STATEMENTS["sqlserver"].values())
    assert len(statements) == 4, f"{len(statements)} statements: this check knows 4"
    for s in statements:
        parsed = sqlglot.parse(s.text, read="tsql")
        assert len(parsed) == 1 and isinstance(parsed[0], exp.Select), f"{s.part}: not one SELECT"
        tree = parsed[0]
        assert not list(tree.find_all(exp.Star)), f"{s.part}: SELECT *"
        assert tuple(e.alias_or_name for e in tree.expressions) == s.columns, f"{s.part}: other columns than it says"
        read = set()
        for t in tree.find_all(exp.Table):
            read.add(f"{t.db}.{t.name or t.this.name}".lower())
        assert read and read <= WAREHOUSE_VIEWS, f"{s.part} reads {read}"
        for column in tree.find_all(exp.Column):
            assert not re.search(r"text|definition|sql$|message|principal|login|user", column.name, re.IGNORECASE), f"{s.part}: {column.name}"
        assert {p.name for p in tree.find_all(exp.Parameter)} == ({"procedure"} if s.each == "procedure" else {"max_rows"}), \
            f"{s.part}: other values than its limit or its procedure"
        assert s.each == "procedure" or s.text.rstrip().endswith("FETCH NEXT @max_rows ROWS ONLY"), f"{s.part}: no row limit"
    grants = [line for line in warehouse_sql.GRANTS["sqlserver"].splitlines() if not line.startswith("--")]
    assert [g for g in grants if g.startswith("GRANT")] == ["GRANT VIEW DEFINITION TO countersign_reader;",
        "GRANT SELECT ON sys.sql_expression_dependencies TO countersign_reader;"], f"other grants: {grants}"
    named = [f"{p.relative_to(SCRIPTS).as_posix()} names {word}" for p in sorted(SCRIPTS.rglob("*.py")) if p.name != "check_ai_safety.py"
             and "__pycache__" not in p.parts for word in WAREHOUSE_CODE if word in p.read_text(encoding="utf-8").lower()]
    assert not named, "; ".join(named)
    return f"{len(statements)} statements, each with its own columns and a limit, from {len(WAREHOUSE_VIEWS)} catalog views; no script " \
           "names a place that holds code; two grants, neither of which opens a table"


# The one place each of the admin's five views reads, and every column it may name. Nothing else in ACCOUNT_USAGE, and nothing else in these.
SNOWFLAKE_READS = {
    "OBJECTS": ("tables", {"table_catalog", "table_schema", "table_name", "table_type", "is_dynamic", "created", "last_altered", "deleted"}),
    "DATABASE_KINDS": ("databases", {"database_name", "type", "deleted"}),
    "DEPENDENCIES": ("object_dependencies", {f"{side}_{what}" for side in ("referencing", "referenced")
                                             for what in ("database", "schema", "object_name", "object_domain")}),
    "WRITES": ("access_history", {"objects_modified", "base_objects_accessed", "query_start_time", "value"}),
    "LOADS": ("copy_history", {"table_catalog_name", "table_schema_name", "table_name", "stage_location", "last_load_time"})}
SNOWFLAKE_FIELDS = {"objectName", "objectDomain", "stageKind", "location"}          # inside ACCESS_HISTORY's lists
SNOWFLAKE_NEVER = ("query_history", "query_text", "view_definition", "user_name", "file_name", "error_message", "invoker", "governance_viewer",
                   "additional_properties", "agents_info", "comment", "last_ddl_by", "_owner")


@check("lineage", "every Snowflake statement and admin's view is one fixed SELECT of named columns, never a query's text or a person")
def _():
    import sqlglot
    from sqlglot import exp
    from countersign_core import warehouse_sql as ws

    def select(name: str, text: str):
        parsed = sqlglot.parse(text, read="snowflake")
        assert len(parsed) == 1 and isinstance(parsed[0], exp.Select), f"{name}: not one SELECT"
        stars = [x for x in parsed[0].find_all(exp.Star) if not isinstance(x.parent, exp.Count)]
        assert not stars, f"{name}: SELECT *"
        return parsed[0]

    def reads(tree) -> set[str]:
        return {f"{t.catalog}.{t.db}.{t.name}".lower() for t in tree.find_all(exp.Table) if t.name}

    assert set(ws.SNOWFLAKE_VIEWS) == set(SNOWFLAKE_READS), "other views than this check knows"
    for name, body in ws.SNOWFLAKE_VIEWS.items():
        tree = select(name, body)
        source, columns = SNOWFLAKE_READS[name]
        assert reads(tree) == {f"snowflake.account_usage.{source}"}, f"{name} reads {reads(tree)}"
        named = {c.name.lower() for c in tree.find_all(exp.Column)}
        assert named <= columns, f"{name} names {sorted(named - columns)}"
        fields = {str(k.this) for k in tree.find_all(exp.JSONPathKey)} | set(re.findall(r"value:(\w+)", body))
        assert fields <= SNOWFLAKE_FIELDS and (fields or name != "WRITES"), f"{name} opens {sorted(fields)}"
    views = {f"{ws.SNOWFLAKE_PLACE}.{n}".lower() for n in ws.SNOWFLAKE_VIEWS}
    system = {f"snowflake.account_usage.{source}" for source, _ in SNOWFLAKE_READS.values()}
    count = 0
    for through, allowed in (("views", views), ("account_usage", system)):
        statements = ws.statements_for("snowflake", through)
        assert len(statements) == 5, f"{len(statements)} statements: this check knows 5"
        for part, s in statements.items():
            count += 1
            tree = select(part, s.text)
            assert tuple(e.alias_or_name.lower() for e in tree.expressions) == s.columns, f"{part}: other columns than it says"
            assert reads(tree) and reads(tree) <= allowed, f"{part}, {through}: reads {reads(tree)}"
            assert set(re.findall(r"(?<![:\w]):([a-z_]+)", s.text)) <= {"databases", "max_rows", "history_days"}, f"{part}: other values than its limits"
            assert s.text.rstrip().endswith("LIMIT :max_rows"), f"{part}: no row limit"
    script = ws.GRANTS["snowflake"]
    code = "\n".join(line for line in script.splitlines() if not line.startswith("--"))
    for text in (code, *(s.text for through in ("views", "account_usage") for s in ws.statements_for("snowflake", through).values())):
        found = [word for word in SNOWFLAKE_NEVER if word in text.lower()]
        assert not found and "account_usage.views" not in text.lower(), f"named: {found or 'ACCOUNT_USAGE.VIEWS'}"
    place = ws.SNOWFLAKE_PLACE
    assert sorted(line for line in code.splitlines() if line.startswith("GRANT")) == sorted([
        "GRANT USAGE ON DATABASE COUNTERSIGN TO ROLE COUNTERSIGN_READER;", f"GRANT USAGE ON SCHEMA {place} TO ROLE COUNTERSIGN_READER;",
        *(f"GRANT SELECT ON VIEW {place}.{n} TO ROLE COUNTERSIGN_READER;" for n in SNOWFLAKE_READS),
        "GRANT USAGE ON WAREHOUSE COUNTERSIGN_WH TO ROLE COUNTERSIGN_READER;", "GRANT ROLE COUNTERSIGN_READER TO USER COUNTERSIGN_SERVICE;"]), \
        "other grants than the expected ones"
    return f"{count} statements (both ways to read) and {len(SNOWFLAKE_READS)} views: named columns and a limit, from {len(system)} system views; " \
           "no query text, view text, file name or person; the role can read the five views only"


def _snow_project(name: str, answers: dict, tables: dict[str, str], **options):
    from tests import fake_lineage as fl, fake_warehouse as fw
    project = _scan_project(name)
    fw.write_account(project.root, answers)
    fl.set_up(project, settings_edit.set_value, tables, **{"warehouses": [fw.SNOW], "nodes": [], "loads": [], **options})
    return project


@check("lineage", "a user's own stage or database, a user's name and a stage's path are never shown, saved or hashed")
def _():
    import contextlib
    import io
    import os
    from unittest import mock
    _fake_powerbi()
    from tests import fake_warehouse as fw
    from countersign_core import lineage_draw, lineage_rules as lr, lineage_view, warehouse_store
    from countersign_core.project import ROOT_VARIABLE
    import scan_lineage
    import scan_warehouse
    seen = []
    for person in ("jane.planted", "omar.planted"):                      # the same account, but for the people in it
        stage, folder = f"{person} (User stage)", f"s3://bucket.example/{person}@contoso.example/in.csv"
        answers = fw.account(["dbo.A", "dbo.B", "dbo.C", "dbo.D", "dbo.E", "dbo.F"],
                             writes=[("dbo.A", stage, "Stage"), ("dbo.B", f"USER${person.split('.')[0]}.PUBLIC.T"), ("dbo.F", "@~/" + person, "Stage")],
                             loads=[("dbo.C", stage), ("dbo.D", folder), ("dbo.E", f"DW.dbo.FILES/{person}/x.csv")])
        project = _snow_project(f"snow_people_{len(seen)}", answers, {t: fw.sf(t) for t in "ABCDEF"})
        out = io.StringIO()
        with mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root)}), contextlib.redirect_stdout(out):
            with mock.patch("sys.argv", ["scan_warehouse.py", "--read"]), contextlib.suppress(SystemExit):
                scan_warehouse.main()
            scan_lineage.run(project, True, "Test", False, False)
        report = lr.run(project)
        states = {r.table: (r.lineage, r.personal) for r in report.rows}
        assert states == {**{t: ("Broken chain", True) for t in "ABCDF"}, "E": ("Traced", False)}, states
        read = {k: v for k, v in warehouse_store.load(project, warehouse_store.runs(project)[0]).items()
                if k not in ("run_id", "started_at", "finished_at")}
        shown = json.dumps(read) + json.dumps(report.built.graph.as_dict()) + json.dumps([r.as_dict() for r in report.rows])
        everything = (shown + lineage_draw.page(lineage_view.build(report)) + out.getvalue()).lower()
        assert not any(word in everything for word in ("planted", "jane", "omar")), "a person or a path is shown or saved"
        seen.append(shown)
    assert seen[0] == seen[1], "the saved read or the graph differs with the person, so a name is in it, hashed or not"
    return "6 tables from users' stages, a user's database and folders named after a person: nothing shown or saved, and two accounts that " \
           "differ only in the people give the same bytes"


@check("lineage", "what a warehouse says can add a branch to a dbt table, and never takes one away")
def _():
    _fake_powerbi()
    from tests import fake_lineage as fl, fake_warehouse as fw
    from countersign_core import lineage_rules as lr
    nodes = [fl.dbt_node("model.p.t", "dbo", "T", "model.p.stg", "source.p.raw.u"), fl.dbt_node("model.p.stg", "dbo", "STG", "source.p.raw.s"),
             fl.dbt_node("source.p.raw.s", "dbo", "S"), fl.dbt_node("source.p.raw.u", "dbo", "U")]
    tables = ["dbo.T", "dbo.STG", "dbo.S", "dbo.U", "dbo.FIX"]
    loads = [("dbo.S", "DW.dbo.FILES"), ("dbo.U", "DW.dbo.FILES")]
    same = [("dbo.T", "dbo.STG"), ("dbo.T", "dbo.U"), ("dbo.STG", "dbo.S")]
    cases = {"nothing": [], "the same": same, "only one of them": same[:1], "one more, broken": [*same, ("dbo.T", "dbo.FIX")],
             "only another": [("dbo.T", "dbo.FIX")], "a user's stage": [("dbo.T", fw.USER, "Stage")], "itself": [("dbo.T", "dbo.T")],
             "another stage": [("dbo.T", "DW.dbo.OTHER", "Stage")], "no name": [("dbo.T", None)], "a function": [("dbo.T", "dbo.f", "Function")]}
    base, added = None, {}
    for i, (name, writes) in enumerate(cases.items()):
        project = _snow_project(f"snow_dbt_{i}", fw.account(tables, writes=writes, loads=loads), {"T": fw.sf("T")}, nodes=nodes)
        report = lr.run(project)
        graph = report.built.graph.as_dict()
        edges = {(e["from"], e["to"]) for e in graph["edges"]}
        base = base or (edges, {n["key"] for n in graph["nodes"]})
        assert base[0] <= edges and base[1] <= {n["key"] for n in graph["nodes"]}, f"{name}: a branch is gone"
        added[name] = (len(edges - base[0]), report.rows[0].lineage)
    broken = {"one more, broken", "only another", "a user's stage"}
    assert added == {n: (1, "Partly traced") if n in broken else (1, "Traced") if n == "another stage" else (0, "Traced") for n in cases}, added
    return f"{len(cases)} histories beside the same dbt project: every dbt branch stays in each, and only a source dbt doesn't have is added"


@check("lineage", "a share is never Traced, and a table changed before the history is never Broken")
def _():
    _fake_powerbi()
    from tests import fake_warehouse as fw
    from countersign_core import lineage_rules as lr
    share = [{"id": "d", "label": "Shared", "kind": "share", "owner": "Team", "matches": [{"warehouse": "test-dw", "database": "SHARED"}]}]
    filled = {"nothing": {}, "a write": {"writes": [("SHARED.dbo.T", "dbo.S")]}, "a load": {"loads": [("SHARED.dbo.T", "DW.dbo.FILES")]}}
    seen = 0
    for name, history in filled.items():
        for declared, want in (([], "Couldn't check"), (share, "Declared source")):
            answers = fw.account(["dbo.S", "SHARED.dbo.T"], **{**history, "loads": [("dbo.S", "DW.dbo.FILES"), *history.get("loads", [])]})
            project = _snow_project(f"snow_share_{seen}", answers, {"T": fw.sf("T", database="SHARED"), "S": fw.sf("S")}, declared_sources=declared)
            found = {r.table: r.lineage for r in lr.run(project).rows}
            assert found == {"T": want, "S": "Traced"}, f"a share with {name}: {found}"
            seen += 1
    old = {"changed before": (fw.BEFORE, fw.BEFORE), "made before, changed since": (fw.BEFORE, fw.IN_WINDOW), "only just changed": (fw.IN_WINDOW, fw.JUST_NOW),
           "no dates": (None, None), "control": (fw.IN_WINDOW, fw.IN_WINDOW)}
    answers = fw.account([f"dbo.T{i}" for i in range(len(old))], dates={f"dbo.T{i}": d for i, d in enumerate(old.values())})
    project = _snow_project("snow_window", answers, {f"T{i}": fw.sf(f"T{i}") for i in range(len(old))})
    found = [r.lineage for r in sorted(lr.run(project).rows, key=lambda r: r.table)]
    assert found == ["Couldn't check"] * 4 + ["Broken chain"], dict(zip(old, found))
    return f"{seen} shared tables, written, loaded or not: declared or not checked; {len(old) - 1} tables the history can't answer for: not checked"


@check("lineage", "code, literals, names of people and error messages in a warehouse's answers go nowhere")
def _():
    import contextlib
    import io
    import os
    from unittest import mock
    _fake_powerbi()
    from tests import fake_lineage as fl, fake_warehouse as fw
    from countersign_core import lineage_draw, lineage_rules as lr, lineage_view, warehouse_store
    from countersign_core.project import ROOT_VARIABLE
    import scan_lineage
    import scan_warehouse
    answers = fw.database(["dbo.T", "dbo.U"], {"dbo.V": ["dbo.T"]}, {
        "dbo.p": ["dbo.T"], "dbo.q": {"error": 2020, "message": fw.PLANTED[2], "text": fw.PLANTED[1]}}, planted=True)
    out = io.StringIO()
    for i, broken in enumerate(({}, {"dependencies": {"error": fw.PLANTED[2], "message": fw.PLANTED[2]}},
                                {"objects": {"columns": [fw.PLANTED[0]], "rows": [[fw.PLANTED[1]]]}}, None,
                                {"writes": {"error": fw.PLANTED[2], "message": fw.PLANTED[2]}})):
        project = _scan_project(f"warehouse_planted_{i}")
        if i < 3:
            fw.write(project.root, {"DW": {**answers, **broken}})
            fl.set_up(project, settings_edit.set_value, {"T": fl.db("T"), "V": fl.db("V")}, warehouses=[fw.WAREHOUSE])
        else:
            snow = fw.account(["dbo.T", "dbo.U"], {"dbo.V": ["dbo.T"]}, [("dbo.T", "dbo.U")], [("dbo.U", "DW.dbo.FILES")], planted=True)
            snow["note"] = fw.PLANTED[1]
            fw.write_account(project.root, {**snow, **(broken or {})})
            fl.set_up(project, settings_edit.set_value, {"T": fw.sf("T"), "V": fw.sf("V")}, warehouses=[fw.SNOW], nodes=[], loads=[])
        source = (project.root / fw.READ["recorded"] / "answers.json").read_text(encoding="utf-8")
        assert all(word in source for word in fw.PLANTED), "nothing is planted: this check would prove nothing"
        with mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root)}), contextlib.redirect_stdout(out):
            for args in (["--read"], ["--dry-run"], ["--list"]):
                with mock.patch("sys.argv", ["scan_warehouse.py", *args]), contextlib.suppress(SystemExit):
                    scan_warehouse.main()
            scan_lineage.run(project, True, None, False, False)
            scan_lineage.run(project, True, "Test", False, False)
        report = lr.run(project)
        saved = json.dumps([warehouse_store.load(project, r) for r in warehouse_store.runs(project)])
        assert '"dbo"' in saved or i == 2, "nothing was saved"
        shown = saved + json.dumps(report.as_dict()) + lineage_draw.page(lineage_view.build(report)) + out.getvalue()
        for word in fw.PLANTED:
            assert word not in shown, f"{word} is saved or shown"
    assert "error 2020" not in out.getvalue() or fw.PLANTED[2] not in out.getvalue()
    return f"{len(fw.PLANTED)} planted texts in unasked columns, errors and broken answers: none in a saved read, the graph, the page or the output"


@check("lineage", "a procedure that could change a table is only a note: never an edge, never Traced")
def _():
    _fake_powerbi()
    from tests import fake_lineage as fl, fake_warehouse as fw
    from countersign_core import lineage_rules as lr
    graphs = []
    for i, procedures in enumerate(({}, {"dbo.p": ["dbo.T", "dbo.S"], "dbo.q": ["dbo.T"]})):
        project = _scan_project(f"warehouse_builders_{i}")
        fw.write(project.root, {"DW": fw.database(["dbo.T", "dbo.S"], {"dbo.V": ["dbo.S"]}, procedures)})
        fl.set_up(project, settings_edit.set_value, {"T": fl.db("T"), "V": fl.db("V")}, warehouses=[fw.WAREHOUSE])
        report = lr.run(project)
        assert [(r.lineage, r.status) for r in report.rows] == [("Broken chain", "failed")] * 2, [r.lineage for r in report.rows]
        graphs.append(report.built.graph.as_dict())
        notes = [n for r in report.rows for n in r.builders]
    assert graphs[0] == graphs[1], "a procedure changed the graph"
    assert len(notes) == 2 and all("Nothing shows that" in n and "(read 2 of 2 procedures)" in n for n in notes), notes
    return "two tables, one behind a view, that procedures change: still a broken chain, the same graph with and without them, and each " \
           "note says that nothing shows they ran and how many procedures were read"


@check("lineage", "each warehouse table is counted once, not checked is never inside nothing recorded, and --counts prints no name")
def _():
    import contextlib
    import io
    import os
    from unittest import mock
    _fake_powerbi()
    from tests import fake_lineage as fl, fake_warehouse as fw
    from countersign_core import lineage_outside as lo, lineage_rules as lr
    from countersign_core.project import ROOT_VARIABLE
    import scan_warehouse
    mark = "ZQPLANT"                                 # inside every name there is
    names = [f"{mark}_S.{mark}_{c}" for c in "ABCDE"]
    a, b, c, d, e = names
    view = f"{mark}_S.{mark}_V"
    sql = fw.database(names, {view: [a]}, {f"{mark}_S.{mark}_P": [c, d]})
    snow = fw.account(names, {view: [a]}, [(b, a), (d, None)], [(a, f"DW.{mark}_S.{mark}_FILES")], dates={e: (fw.BEFORE, fw.BEFORE)})
    nodes = [fl.dbt_node("model.p.b", f"{mark}_S", f"{mark}_B", "source.p.raw.a"), fl.dbt_node("source.p.raw.a", f"{mark}_S", f"{mark}_A")]
    log = [{"table": f"DW.{a}", "file": f"{mark}.csv", "at": "2026-01-01"}]
    refused = {"error": 1, "message": mark}
    said = {"id": "d", "label": mark, "kind": mark, "owner": mark, "matches": [{"warehouse": mark.lower(), "table": f"{mark}_C"}]}
    cases = {}                                       # name -> (warehouse, answers, the counts expected in KINDS' order)
    for name, answers, want in (("whole", sql, (1, 1, 1, 0, 3, 0)), ("objects refused", {**sql, "objects": refused}, None),
                                ("builders refused", {**sql, "possible_builders": {k: refused for k in sql["possible_builders"]}}, (1, 1, 1, 0, 3, 0)),
                                ("reads refused", {**sql, "dependencies": refused}, (1, 1, 1, 0, 3, 0))):
        cases[f"SQL Server, {name}"] = (fw.WAREHOUSE, answers, want)
    for name, answers, want in (("whole", snow, (1, 1, 1, 0, 2, 1)), ("objects refused", {**snow, "objects": refused}, None),
                                ("writes refused", {**snow, "writes": refused}, (1, 1, 1, 0, 0, 3)),
                                ("loads refused", {**snow, "loads": refused}, (1, 1, 1, 0, 0, 3)),
                                ("databases refused", {**snow, "databases": refused}, (1, 1, 1, 0, 0, 3))):
        cases[f"Snowflake, {name}"] = (fw.SNOW, answers, want)
    cases["no reader"] = (fl.WAREHOUSE, {}, None)
    cases["no manifest"] = (fw.WAREHOUSE, sql, (0, 0, 0, 0, 0, 6))
    text = ""
    for i, (case, (warehouse, answers, want)) in enumerate(cases.items()):
        project = _scan_project(f"warehouse_counts_{i}")
        snowflake = warehouse["reader"] == "snowflake"
        (fw.write_account(project.root, answers) if snowflake else fw.write(project.root, {"DW": answers}))
        warehouse = {**warehouse, "name": mark.lower(), "label": mark}
        query = fw.sf if snowflake else fl.db
        fl.set_up(project, settings_edit.set_value, {f"{mark}{n}": query(f"{mark}_{n}", f"{mark}_S") for n in "CD"},
                  warehouses=[warehouse], nodes=nodes, loads=log, declared_sources=[said])
        if case == "no manifest":
            (project.root / "records" / "manifest.json").unlink()
        report = lr.run(project)
        one, = lo.count(report.built, report.scanned)
        read = report.built.builder.warehouses[0].read
        if read is not None:
            listed = sum(k in ("table", "view") for k in read.objects.values())
            assert one.total == listed, f"{case}: {one.total} counted, {listed} listed"
        assert len(one.unexplained) == one.kinds[lo.NOTHING], f"{case}: the names and the number differ"
        if want is not None:
            assert tuple(one.kinds[k] for k in lo.KINDS) == want, f"{case}: {dict(one.kinds)}"
        else:
            assert one.kinds[lo.NOTHING] == 0, f"{case}: something with no answer is called nothing recorded"
        assert mark in "".join(one.lines()), f"{case}: nothing is planted, so this check would prove nothing"
        out = io.StringIO()
        with mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root)}), contextlib.redirect_stdout(out), \
                mock.patch("sys.argv", ["scan_warehouse.py", "--counts"]):
            try:
                scan_warehouse.main()
            except SystemExit as stop:
                assert stop.code == 0, f"{case}: exit code {stop.code}"
        printed = out.getvalue()
        assert "Warehouse 1" in printed and "Built by dbt" in printed, f"{case}: no counts"
        text += printed + one.short()
    assert mark.lower() not in text.lower(), "a name is printed"
    return f"{len(cases)} sets of answers, whole, refused and with no reader: every listed table counted once, none without an answer called " \
           "nothing recorded, and no planted name in --counts or on the Status screen"


@check("lineage", "a warehouse answer that is old, missing, refused or cut off never gives Traced, Declared or Broken")
def _():
    from datetime import datetime, timedelta, timezone
    _fake_powerbi()
    from tests import fake_lineage as fl, fake_warehouse as fw
    from countersign_core import lineage_rules as lr, warehouse_sqlserver, warehouse_store
    good = fw.database(["dbo.Loaded", "dbo.T"], {"dbo.V": ["dbo.Loaded"]})
    declared = [{"id": "d", "label": "Any", "kind": "any", "owner": "Team", "matches": [{"warehouse": "test-dw", "schema": "dbo"}]}]
    many = fw.rows("objects", [["dbo", f"T{i}", "U"] for i in range(1001)])
    cases = {"control": good, "no answers": {}, "objects refused": {**good, "objects": {"error": 229}}, "objects cut off": {**good, "objects": many},
             "objects missing": {k: v for k, v in good.items() if k != "objects"}, "not listed": fw.database(["dbo.Loaded"]),
             "reads refused": {**good, "dependencies": {"error": 229}}, "reads missing": {k: v for k, v in good.items() if k != "dependencies"},
             "reads cut off": {**good, "dependencies": fw.rows("dependencies", [fw.dep("dbo.V", "dbo.Loaded")] * 1001)}}
    seen = 0
    for sources in ([], declared):
        for name, answers in cases.items():
            project = _scan_project(f"warehouse_unknown_{seen}")
            seen += 1
            fw.write(project.root, {"DW": answers})
            fl.set_up(project, settings_edit.set_value, {"V": fl.db("V")}, warehouses=[fw.WAREHOUSE], declared_sources=sources)
            row, = lr.run(project).rows
            if name == "control":
                assert row.lineage == "Traced", f"the control is {row.lineage}: this check would prove nothing"
            else:
                assert (row.lineage, row.status) == ("Couldn't check", "not checked"), f"{name}: {row.lineage}"
    # Snowflake: V reads S, S is loaded, T is written from S, and nothing fills N. Each part, and the tables whose answer needs it.
    snow = fw.account(["dbo.S", "dbo.T", "dbo.N"], {"dbo.V": ["dbo.S"]}, [("dbo.T", "dbo.S")], [("dbo.S", "DW.dbo.FILES")])
    control = {"S": "Traced", "T": "Traced", "V": "Traced", "N": "Broken chain"}
    needs = {"objects": "STVN", "databases": "N", "dependencies": "V", "writes": "TN", "loads": "STVN"}
    for sources in ([], declared):
        for part, tables in {"nothing": "", **needs}.items():
            full = snow.get(part, {}).get("rows", [])
            for how, answer in (("refused", {"error": 3001}), ("missing", None), ("cut off", {**snow.get(part, {}), "rows": full * 1001})):
                if part == "nothing" and how != "missing":
                    continue
                answers = snow if part == "nothing" else {**{k: v for k, v in snow.items() if k != part}, **({part: answer} if answer else {})}
                project = _snow_project(f"snow_unknown_{seen}", answers, {t: fw.sf(t) for t in "STVN"}, declared_sources=sources)
                seen += 1
                got = {r.table: r.lineage for r in lr.run(project).rows}
                if sources and part == "databases":
                    tables = ""                                          # a declared table is that, whether or not it's a share
                want = {**control, **({"N": "Declared source"} if sources else {}), **{t: "Couldn't check" for t in tables}}
                assert got == want, f"Snowflake, {part} {how}, {'declared' if sources else 'not declared'}: {got}"
    now = datetime.now(timezone.utc)
    project = _scan_project("warehouse_old")
    entry = {**fw.WAREHOUSE, "read": {**fw.READ, "from": "saved", "recorded": None}}
    fl.set_up(project, settings_edit.set_value, {"V": fl.db("V"), "T": fl.db("T")}, warehouses=[entry])
    read = warehouse_sqlserver.parse({"DW": good}, ["DW"], fw.AT, 1000, 50)
    found = []
    for stand_in, hours in ((None, 0), (True, 0), (False, 25), (False, 1)):
        if stand_in is not None:
            record = warehouse_store.record_of("test-dw", read, stand_in=stand_in)
            record["read"]["read_at"] = warehouse_store.now_text(now - timedelta(hours=hours))       # saved now: only the answers are old
            warehouse_store.save(project, record)
        found.append(sorted(r.lineage for r in lr.run(project, now).rows))
    assert found == [["Couldn't check"] * 2] * 3 + [["Broken chain", "Traced"]], found
    return f"{len(cases) - 1} ways an answer can fall short, and {len(needs) * 3} on Snowflake, each with and without a declared source, and " \
           "no read, a made-up one and an old one: always not checked"


@check("lineage", "the warehouse code can't connect to anything, and nothing on the AI side loads it")
def _():
    import subprocess
    drivers = {"pyodbc", "pymssql", "mssql_python", "pytds", "snowflake", "sqlalchemy", "adbc_driver_manager", "duckdb", "ctypes", "subprocess"}
    files = [f"countersign_core/{m}.py" for m in WAREHOUSE_MODULES] + ["scan_warehouse.py"]
    opened = []
    for rel in files:
        for node in ast.walk(ast.parse((SCRIPTS / rel).read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for n in names:
                assert n not in NETWORK_IMPORTS and n.split(".")[0] not in {*drivers, *DATA_LIBRARIES, "urllib", "http", "ssl", "asyncio"}, \
                    f"{rel} imports {n}"
            if isinstance(node, ast.Call):
                name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
                if name == "open" and rel == "countersign_core/warehouse_files.py":        # an exported file, read only
                    opened.append(ast.unparse(node))
                    continue
                assert name not in ("open", "read_text", "read_bytes", "write_text", "write_bytes", "unlink", "urlopen", "getenv", "import_module",
                                    "__import__"), f"{rel} calls {name}"
    assert opened == ["open(path, 'r', encoding='utf-8-sig', errors='strict', newline='')"], f"exported files are opened by {opened}"
    loaded = _loaded_by("scan_warehouse")
    bad = loaded & {*AI_SCRIPTS, *drivers - {"ctypes", "subprocess"}, "anthropic", "google.genai", "requests", "httpx", "http.client", "streamlit",
                    *(f"countersign_core.{m}" for m in PERSON_MODULES)}
    assert not bad, f"scan_warehouse.py loads {sorted(bad)}"
    reached = _loaded_by(*AI_SCRIPTS) & {"scan_warehouse", *(f"countersign_core.{m}" for m in WAREHOUSE_MODULES)}
    assert not reached, f"the AI side loads {sorted(reached)}"
    run = subprocess.run([sys.executable, str(SCRIPTS / "scan_warehouse.py"), "--read", "--live"], capture_output=True, text=True, timeout=120)
    assert run.returncode == 2 and "--live" in run.stderr, "scan_warehouse.py knows --live before the owner agreed to it"
    return f"{len(files)} files: no driver or network library, no --live, and one place that opens a file: an admin's export, read only; {', '.join(AI_SCRIPTS)} load none of them"


@check("lineage", "the SQL an admin runs by hand is the same fixed statements in one fixed wrapper, and its note says what they never read")
def _():
    import sqlglot
    from sqlglot import exp
    _fake_powerbi()
    from tests import fake_warehouse as fw
    from countersign_core import warehouse_sql as ws
    system = {f"snowflake.account_usage.{source}" for source, _ in SNOWFLAKE_READS.values()}
    count = 0
    for entry, dialect, places in ((fw.WAREHOUSE, "tsql", WAREHOUSE_VIEWS), (fw.SNOW, "snowflake", system)):
        exports, fixed = ws.exports_for(entry), ws.statements_for(entry["reader"], "account_usage")
        assert tuple(exports) == ws.EXPORTED_PARTS[entry["reader"]] and ws.BUILDERS not in exports, f"other statements: {list(exports)}"
        script = ws.export_script(entry)
        code = "\n".join(line for line in script.splitlines() if not line.startswith("--")).strip()
        assert re.sub(r"\s+", " ", code) == re.sub(r"\s+", " ", " ".join(e.text for e in exports.values())), "the script holds other SQL"
        note = script[:script.index("SELECT '")]
        for words in ("rows of your tables", "the text of queries", "the code of views", "error messages", "people: no user names", "Open them"):
            assert words in note, f"the note doesn't say: {words}"
        for part, e in exports.items():
            count += 1
            parsed = [p for p in sqlglot.parse(e.text, read=dialect) if p is not None]
            assert len(parsed) == 1 and isinstance(parsed[0], exp.Select), f"{part}: not one SELECT"
            tree = parsed[0]
            assert not [x for x in tree.find_all(exp.Star) if not isinstance(x.parent, exp.Count)], f"{part}: SELECT *"
            assert tuple(c.alias_or_name.lower() for c in tree.expressions) == e.columns == (*ws.ABOUT, *fixed[part].columns), f"{part}: columns"
            read = {".".join(x for x in (t.catalog, t.db, t.name or t.this.name) if x).lower() for t in tree.find_all(exp.Table)}
            assert read and read <= places, f"{part} reads {read}"
            assert not re.search(r"(?<![:\w])[:@](databases|max_rows|history_days|procedure)", e.text), f"{part}: a limit isn't filled in"
            inner = e.text[e.text.index("LEFT JOIN (") + len("LEFT JOIN ("):e.text.rindex(") AS r")].strip()
            assert inner.count(",\n       COUNT(*) OVER () AS total_rows") == 1, f"{part}: no total"
            given = {"max_rows": "1001", "history_days": "90", "databases": ", ".join(f"'{d}'" for d in entry["read"]["databases"])}
            again = re.sub(r"(?<![:\w])[:@](databases|max_rows|history_days)\b", lambda m: given[m.group(1)], fixed[part].text)
            assert inner.replace(",\n       COUNT(*) OVER () AS total_rows", "") == again, f"{part}: not the fixed statement"
            for word in (*SNOWFLAKE_NEVER, *WAREHOUSE_CODE):
                assert word not in e.text.lower(), f"{part} names {word}"
    return f"{count} printed statements: each the fixed one with its limits filled in, a total and four columns that say what it is; the note is comments only"


@check("lineage", "an exported file that holds more than was asked for is refused, and nothing in it is saved or shown")
def _():
    import contextlib
    import datetime as dt
    import io
    import os
    from unittest import mock
    _fake_powerbi()
    from tests import fake_lineage as fl, fake_warehouse as fw
    from countersign_core import lineage_draw, lineage_rules as lr, lineage_view, warehouse_files, warehouse_store
    from countersign_core.project import ROOT_VARIABLE
    import scan_warehouse
    at = warehouse_store.now_text(dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1))
    entry = fw.saved_by_admin(fw.WAREHOUSE)
    project = _scan_project("warehouse_files_planted")
    fl.set_up(project, settings_edit.set_value, {"T": fl.db("T"), "V": fl.db("V")}, warehouses=[entry])
    folder = project.root / warehouse_files.FILES_DIR / entry["name"]
    code, literal, person = fw.PLANTED[0], f"UPDATE t SET x = '{fw.PLANTED[1]}'", fw.PLANTED[3]

    def extra(lines):
        for i, line in enumerate(lines):
            line.append("query_text" if not i else code)

    def put(row, column, value):
        return lambda lines: lines[row].__setitem__(column, value)
    broken = {"an extra column": extra, "an extra column named after data": lambda lines: [line.append(person) for line in lines],
              "no header": lambda lines: (lines.pop(0), lines[0].__setitem__(5, code)), "text as a kind": put(1, 6, literal),
              "a line break": put(1, 5, f"{code}\n{literal}"), "a long value": put(1, 5, f"{literal} " * 9), "another question": put(1, 0, code),
              "another database": put(1, 1, person), "a date in words": put(1, 2, code), "text as a total": put(1, 3, literal),
              "one more value": lambda lines: lines[1].append(literal), "cut off": lambda lines: (lines[1].__setitem__(5, code), lines.pop())}
    out = io.StringIO()
    with mock.patch.dict(os.environ, {ROOT_VARIABLE: str(project.root), "CI": "", "TF_BUILD": ""}), contextlib.redirect_stdout(out):
        for name, change in broken.items():
            files = fw.exported(entry, {"DW": fw.database(["dbo.T"], {"dbo.V": ["dbo.T"]})}, at)
            change(files["objects", "DW"])
            fw.save_export(folder, files)
            assert any(word in (folder / "DW-objects.csv").read_text(encoding="utf-8-sig") for word in fw.PLANTED), f"{name}: nothing is planted"
            with mock.patch("sys.argv", ["scan_warehouse.py", "--import", "--where", entry["name"]]):
                try:
                    scan_warehouse.main()
                except SystemExit as e:
                    assert e.code == 1, f"{name}: imported"
            assert not warehouse_store.runs(project), f"{name}: something was saved"
    report = lr.run(project)
    shown = out.getvalue() + json.dumps(report.as_dict()) + lineage_draw.page(lineage_view.build(report))
    assert out.getvalue().count("nothing was saved") == len(broken), "a file wasn't refused for what is in it"
    for word in fw.PLANTED:
        assert word not in shown, f"{word} is shown"
    assert "query_text" not in out.getvalue(), "a column's name is shown"
    return f"{len(broken)} files with code, literals or a person planted in them: each refused, nothing saved, and no message, graph or page repeats any of it"


# ---- lineage, the view (L1, commit 4)

HOSTILE = ("</title><script>steal()</script>", "\"><img src=x onerror=steal()>", "'-steal()-'", "</style><svg onload=steal()>",
           "]]><a href=//evil.example>x</a>", "javascript:steal()", "&lt;b&gt;&#60;")


def _hostile_view(name: str):
    """(the project, its page, the two kinds of picture) for a model, a scan and settings whose every name is markup or code."""
    _fake_powerbi()
    from tests import fake_lineage as fl
    from countersign_core import lineage_draw, lineage_view
    consumers = [{"id": "c", "name": HOSTILE[0], "kind": HOSTILE[1], "uses": "metadata", "owner": HOSTILE[2],
                  "models": ["pbi:*", "svc:*"]}]
    model = fl.scan_model(10, HOSTILE[0], {HOSTILE[1]: fl.db(HOSTILE[2]), HOSTILE[3]: fl.db("Good")}, {HOSTILE[4]: "SUM(x[k])"})
    space = {"id": fl.guid(1), "name": HOSTILE[5], "datasets": [model], "reports": [fl.scan_report(20, HOSTILE[6] + HOSTILE[0], 10)]}
    project, report, _ = _downstream(name, [space], consumers=consumers, owners=[{"match": "svc:*", "owner": HOSTILE[1]}],
                                     warehouses=[{**fl.WAREHOUSE, "label": HOSTILE[0]}])
    view = lineage_view.build(report)
    boxes = {str(i): lineage_view.Box(str(i), [h], h, "plain", h, kind=h) for i, h in enumerate(HOSTILE)}
    story = lineage_view.Story(HOSTILE[0], HOSTILE[1], boxes, {("0", "1"): "solid"}, {k: min(int(k), 1) for k in boxes}, [HOSTILE[2], HOSTILE[3]],
                               ["1"], [lineage_view.Measure(h, h) for h in HOSTILE], 0, {"1"}, [lineage_view.OnModel(HOSTILE[4], {"1"}, False)])
    return project, lineage_draw.page(view), [lineage_draw.picture(view.models[-1].picture), lineage_draw.story(story)]


@check("lineage", "the lineage page makes no request: no outside address, and a content policy that refuses everything else")
def _():
    from html.parser import HTMLParser
    from countersign_core import lineage_draw
    _, page, _ = _hostile_view("lineage_view_requests")
    asks: list[str] = []

    class Look(HTMLParser):
        policy = None

        def handle_starttag(self, tag, attrs):
            got = dict(attrs)
            if got.get("http-equiv", "").lower() == "content-security-policy":
                Look.policy = got["content"]
            asks.extend(f"{tag} {k}" for k, v in attrs if k in ("src", "href", "xlink:href", "action", "data", "srcset", "poster",
                                                                "formaction", "background", "ping") or k.startswith("on") or k == "style")
            if tag in ("link", "img", "iframe", "object", "embed", "base", "a", "image", "use", "audio", "video", "foreignobject"):
                asks.append(tag)
            if got.get("http-equiv", "").lower() == "refresh":
                asks.append("refresh")
    Look().feed(page)
    assert not asks, f"the page has {sorted(set(asks))}"
    parts = dict(p.strip().split(" ", 1) for p in Look.policy.split(";"))
    assert parts["default-src"] == "'none'" and parts["base-uri"] == "'none'" and parts["form-action"] == "'none'", parts
    assert set(parts) == {"default-src", "style-src", "script-src", "base-uri", "form-action"}, f"policy: {parts}"
    for name, text in (("script-src", lineage_draw.SCRIPT), ("style-src", lineage_draw.PAGE_CSS)):
        assert parts[name] == f"'{lineage_draw._hash(text)}'", f"{name} isn't exactly the page's own"
    assert page.index("Content-Security-Policy") < page.index("<style>"), "the policy comes after what it governs"
    own = lineage_draw.SCRIPT + lineage_draw.PAGE_CSS
    for word in ("fetch", "XMLHttpRequest", "WebSocket", "sendBeacon", "import(", "@import", "http:", "https:", "//", "url(", "eval", "innerHTML",
                 "insertAdjacentHTML", "document.write", "location", "localStorage"):
        assert word not in own, f"the page's own script or style has {word}"
    return "no element or attribute that loads anything; policy default-src 'none', with the one style and script named by hash"


@check("lineage", "names in the lineage page and picture are escaped, so a table's name can't run as code")
def _():
    import xml.etree.ElementTree as ET
    from html.parser import HTMLParser
    from countersign_core import lineage_draw
    _, page, pictures = _hostile_view("lineage_view_escaped")
    seen: list[str] = []
    said: list[str] = []

    class Look(HTMLParser):
        def handle_starttag(self, tag, attrs):
            seen.append(tag)

        def handle_data(self, data):
            said.append(data)
    Look().feed(page)
    assert seen.count("script") == 1 and "img" not in seen and "a" not in seen, "a name became an element"
    assert page.count("<script>") == 1 and page.count("</style>") == 1
    everything = "".join(said)
    for name in HOSTILE[:4]:
        assert name in everything, f"{name!r} isn't shown as text, so this proves nothing"
    assert not any(h in lineage_draw.SCRIPT for h in HOSTILE)
    every = [e for svg in pictures for e in ET.fromstring(svg).iter()]        # broken markup would stop here
    tags = {e.tag.rpartition("}")[2] for e in every}
    assert tags <= {"svg", "g", "rect", "path", "text", "title", "style"}, f"the picture has {tags}"
    keys = {k for e in every for k in e.attrib}
    assert not {k for k in keys if k.startswith("on") or "href" in k}, keys
    odd = lineage_draw.esc("a\u202eb\x00c\x1b")
    assert odd == "a b c ", f"direction and control characters stay: {odd!r}"
    return f"{len(HOSTILE)} hostile names as tables, models, reports, owners and labels: shown as text, never as markup"


@check("lineage", "a committed lineage picture holds only a public model, with no path, person or database name")
def _():
    import contextlib
    import io
    from countersign_core import model_levels
    from countersign_core.identity import GitSigners
    from countersign_core.pbip_model import models_from_settings, read_model
    from countersign_core.settings import load_setting
    from countersign_core.service_scan import identity_patterns_for
    import scan_lineage
    project = _Project(PROJECT_ROOT)
    plan, patterns = models_from_settings(project), identity_patterns_for(project)
    read = {c: read_model(c, f, plan.max_bytes, patterns) for c, f in plan.folders}
    public = {read[c].key for c, level in model_levels.levels(project, plan, read).items() if level.effective == "public"}
    folder = PROJECT_ROOT / "docs" / "lineage"
    pictures = sorted(folder.glob("*")) if folder.is_dir() else []
    assert pictures, "there is no committed picture to check"
    block = load_setting(project, "lineage")
    hidden = {str(s[k]) for w in block["warehouses"] for s in w["sources"] for k in ("server", "database") if s.get(k)}
    manifest = project.manifest
    if manifest.is_file():
        nodes = json.loads(manifest.read_text(encoding="utf-8"))
        hidden |= {str(n["database"]) for part in ("nodes", "sources") for n in nodes[part].values() if n.get("database")}
    hidden |= {word for p in GitSigners(project).people().values() for word in (p.name, p.email) if word}
    for path in pictures:
        assert path.name.endswith("_lineage.svg"), f"{path.name} isn't a lineage picture"
        assert path.name.removesuffix("_lineage.svg") in public, f"{path.name}: that model isn't public"
        text = path.read_text(encoding="utf-8")
        words = " ".join(re.findall(r">([^<>]+)</t(?:ext|itle)>", text)) + " " + " ".join(re.findall(r'aria-label="([^"]*)"', text))
        assert len(words) > 200, "no words were found in it, so this proves nothing"
        assert not re.search(r"\\|[A-Za-z]:/|\w+/\w+/|://|@", words), f"{path.name} has a path or an address"
        assert not patterns.found_in(words), f"{path.name} has a person in it"
        own = path.name.removesuffix("_lineage.svg")        # the public model may share its name with a database: the name stays
        found = [h for h in hidden - {own} if re.search(rf"(?<![\w-]){re.escape(h)}(?![\w-])", words, re.IGNORECASE)]
        assert not found, f"{path.name} names a person, a server or a database"
    private, _, _ = _lineage("lineage_svg_private", {"T": "Contoso.Feed(1)"})
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        code = scan_lineage.svg(private, "Test", False)
    assert code == 1 and "isn't a public model" in said.getvalue() and not (private.root / "docs").exists(), "a private model was drawn"
    return f"{len(pictures)} picture: {', '.join(p.name for p in pictures)}; a model with no level is refused and nothing is written"


def main() -> None:
    if OPTIONS.list:
        return list_checks()
    if not RESULTS:
        no_match()
    passed = sum(1 for r in RESULTS if r["status"] == PASSED and r["passed"] is True)
    failed = sum(1 for r in RESULTS if r["status"] == FAILED)
    not_checked = sum(1 for r in RESULTS if r["status"] == NOT_CHECKED)
    group = None
    for r in RESULTS:
        if r["group"] != group:
            group = r["group"]
            print(f"\n{group}")
        mark = {PASSED: "PASS", FAILED: "FAIL", NOT_CHECKED: "NOT CHECKED"}[r["status"]]
        print(f"  {mark}  {r['check']}\n        {r['detail']}")
    print(f"\n{passed} of {len(RESULTS)} AI safety checks pass ({failed} failed, {not_checked} not checked).")
    if not_checked:
        print("Not checked never counts as passing: do what each NOT CHECKED line says, then run this again.")
    if OPTIONS.only:
        print(f"Partial run ({len(RESULTS)} of {len(CHECKS)} checks): {REPORT.relative_to(PROJECT_ROOT).as_posix()} "
              "was not rewritten.")
        if passed < len(RESULTS):
            sys.exit(1)
        return
    from countersign_core.quiet_write import write_json_if_changed
    written = write_json_if_changed(REPORT, safety_report(passed, failed, not_checked), ignore_keys=("checked_at",))
    print(f"Report {'written to' if written else 'unchanged (nothing but the time would change):'} "
          f"{REPORT.relative_to(PROJECT_ROOT).as_posix()}")
    if passed < len(RESULTS):
        sys.exit(1)


if __name__ == "__main__":
    main()
