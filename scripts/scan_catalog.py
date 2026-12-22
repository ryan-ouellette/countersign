"""Read the governance catalog, read only (Connectors C8a, commit 2, and C8b; docs/plans/catalog.md and
docs/plans/catalog_openmetadata.md).

Which catalog comes only from governance/organization.yml (adapters.governance_catalog and the catalog: block); no
option or environment variable changes it. Built: none (nothing read), fixture (the made-up catalog in
fixtures/catalog/contoso/, in OpenMetadata's or Collibra's answer shape, catalog.fixture_shape; no network) and, from
C8b, openmetadata (the owner's local OpenMetadata at catalog.openmetadata.base_url, read only through
scripts/openmetadata_api.py, by hand only, with --live). Nothing is sent to AI, written to the ledger or written to the
catalog. People in the catalog are kept only as hashed references, counted and never named; a text with a person
inside it is withheld.

Usage (from the project root):
    python scripts/scan_catalog.py                 the same as --read
    python scripts/scan_catalog.py --read          read the catalog and save the read in the git-ignored scans/catalog/;
                                                   prints counts only, and what changed since the last read of the same
                                                   catalog (R-063)
        --dry-run                                  say what would be read and where it would be saved; read nothing
        --live                                     openmetadata only: really read it (without --live, --read is the
                                                   dry run). Never in CI or offline mode
        --fixture-previous                         the fixture only: read its copy from one read earlier
                                                   (fixtures/catalog/contoso/previous/), so a --read after it shows what
                                                   changed
    python scripts/scan_catalog.py --checks        the catalog checks on the newest saved read and the configured Power BI
                                                   models (countersign_core/catalog_rules.py): R-061, R-056, R-060 checks 1 to
                                                   4 (check 3: types and units only), R-052, R-059, R-053, and R-063 as notes.
                                                   Worked out each time, never saved; nothing is read from the catalog
        --where MODEL                              only that model's checks (its key, such as contoso-sales)
        --expect-fixture                           compare with fixtures/catalog/contoso/expected_checks.json (the
                                                   pipeline); a difference exits 3
    python scripts/scan_catalog.py --metrics       the metrics in the newest saved read (ID, name, status, stable ID), for
                                                   sign.py sign --link; no person and no description
    python scripts/scan_catalog.py --compare-fixture [RUN_ID]   a saved live OpenMetadata read's answers against the
                                                   made-up catalog's: field paths, types and counts only, never a value
                                                   (fixtures/catalog/field_names.json); the newest read by default
    python scripts/scan_catalog.py --list          saved reads, newest first
    python scripts/scan_catalog.py --show RUN_ID   one saved read (a run ID or its last six characters)
    python scripts/scan_catalog.py --if-configured for the pipeline: with adapter none, say so and exit 0; with
                                                   openmetadata, say real reads run only by hand and exit 0

In CI only the none and fixture adapters run. Exit code 1 when the settings are invalid, no catalog is configured
(without --if-configured), or a read is incomplete (a part partial or missing: saved, and every check needing that part
shows not checked). With --checks, findings aren't errors (0), and 3 when --expect-fixture finds a difference.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path
from typing import Mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))

from countersign_core import catalog, catalog_default, catalog_fixture, catalog_openmetadata, catalog_rules  # noqa: E402
from countersign_core import catalog_store, runtime  # noqa: E402
from countersign_core.project import Project  # noqa: E402
from countersign_core.settings import SettingsError, load_setting  # noqa: E402

HEADER = "Governance catalog (adapters.governance_catalog: {adapter}; read only, {network}, nothing sent to AI)"
OFFLINE_ADAPTERS = ("none", "fixture")
SAVED_SETTINGS = ("fixture_shape", "metric_id", "status", "statuses", "certified_by", "certified_attribute", "coverage",
                  "model_metric_table")
BY_HAND = ("Adapter openmetadata: real catalog reads run only by hand (scan_catalog.py --read --live); the pipeline "
           "and CI never reach a catalog. Nothing was read.")


def _client_module():
    """scripts/openmetadata_api.py, the one module that may reach OpenMetadata: loaded only here, for the live read and
    its dry run (a safety check holds scan_catalog.py to that)."""
    import openmetadata_api
    return openmetadata_api


def _signed(project: Project) -> dict:
    """Which metric links (C8c) and catalog entries (C8d) are signed. That is in the ledger, which is loaded only here, to
    read it, for --checks (a safety check holds scan_catalog.py to that)."""
    from countersign_core import catalog_shells, pbi_links
    return {"links": pbi_links.facts(project), "entries": catalog_shells.signed_facts(project)}


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def model_keys(project: Project) -> tuple[set[str] | None, str | None]:
    """The model keys of the folders in model_source.folders (from their names: no model file is opened)."""
    from countersign_core import pbip_model
    try:
        plan = pbip_model.models_from_settings(project)
    except SettingsError as e:
        return None, e.problems[0] if e.problems else str(e)
    if plan.problem:
        return None, plan.problem
    return {pbip_model.model_key(folder.name) for _, folder in plan.folders}, None


def main(argv: list[str] | None = None, project: Project | None = None, *, transport=None,
         env: Mapping[str, str] | None = None, clock=None, now: dt.datetime | None = None) -> int:
    """transport, env, clock and now exist for tests only (a fake OpenMetadata, a fake token, a simulated clock)."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--read", action="store_true", help="read the catalog and save the read (the default)")
    parser.add_argument("--dry-run", action="store_true", help="say what would be read; read and save nothing")
    parser.add_argument("--fixture-previous", action="store_true",
                        help="fixture only: read its copy from one read earlier (fixtures/catalog/contoso/previous/)")
    parser.add_argument("--live", action="store_true", help="openmetadata only: really read it (by hand, never in CI)")
    parser.add_argument("--compare-fixture", nargs="?", const="", metavar="RUN_ID",
                        help="a saved live OpenMetadata read's answer shapes against the made-up catalog's")
    parser.add_argument("--checks", action="store_true", help="the catalog checks on the newest saved read")
    parser.add_argument("--where", metavar="MODEL", help="with --checks: only this model")
    parser.add_argument("--expect-fixture", action="store_true",
                        help="with --checks: compare with the made-up catalog's expected_checks.json")
    parser.add_argument("--metrics", action="store_true",
                        help="list the metrics in the newest saved read: ID, name, status and stable ID")
    parser.add_argument("--list", action="store_true", help="list saved reads, newest first")
    parser.add_argument("--show", metavar="RUN_ID", help="show one saved read")
    parser.add_argument("--if-configured", action="store_true", help="for the pipeline: adapter none exits 0")
    args = parser.parse_args(argv)
    project = project or Project()

    try:
        adapter = load_setting(project, "adapters.governance_catalog")
        block = load_setting(project, "catalog")
        config = catalog.config_for(project)
    except SettingsError as e:
        print(f"Catalog read stopped before anything was read.\n{e}", file=sys.stderr)
        return 1

    if args.checks:
        return checks_command(project, args.where, args.expect_fixture, args.if_configured)
    if args.where or args.expect_fixture:
        print("--where and --expect-fixture go with --checks.", file=sys.stderr)
        return 1
    try:
        if args.compare_fixture is not None:
            return compare_command(project, args.compare_fixture or None)
        if args.metrics:
            return metrics_command(project, adapter)
        if args.show:
            saved = catalog_store.load(project, catalog_store.resolve(project, args.show))
            for line in catalog_store.summary_lines(saved, *model_keys(project)):
                print(line)
            return 0
        if args.list:
            found = catalog_store.runs(project)
            if not found:
                print("No saved catalog reads yet.")
            for run_id in found:
                saved = catalog_store.load(project, run_id)
                missing = [p for p, i in (saved.get("parts") or {}).items() if i.get("state") != catalog_store.PRESENT]
                print(f"{run_id}  {'complete' if saved.get('complete') is True else 'INCOMPLETE'}  "
                      f"metrics {(saved.get('counts') or {}).get('metrics', 0)}  "
                      f"not present: {', '.join(missing) if missing else 'none'}")
            return 0
    except catalog_store.scan_store.ScanStoreError as e:
        print(e, file=sys.stderr)
        return 1

    print(HEADER.format(adapter=adapter, network="no network" if adapter in OFFLINE_ADAPTERS
                        else "this machine only, GET only"))
    if adapter == "openmetadata" and args.if_configured:
        print(BY_HAND)
        return 0
    if args.live and adapter != "openmetadata":
        print(f"--live reads a real catalog; adapter {adapter} needs no --live.", file=sys.stderr)
        return 1
    if adapter == "none":
        print(f"No catalog is configured (adapters.governance_catalog is none in {project.rel(project.settings)}): "
              "every catalog check shows not checked.")
        return 0 if args.if_configured else 1
    if runtime.in_ci() and adapter not in OFFLINE_ADAPTERS:
        print(f"Adapter {adapter}: a real catalog is never read in CI. Only none and fixture run here.", file=sys.stderr)
        return 1
    if args.fixture_previous and adapter != "fixture":
        print("--fixture-previous reads the made-up catalog's earlier copy, so it works only with the fixture adapter.",
              file=sys.stderr)
        return 1

    if adapter == "openmetadata":
        if args.dry_run or not args.live:
            client = _client_module()
            for line in catalog_openmetadata.dry_run_lines(block["openmetadata"]["base_url"], block,
                                                           client.token_status(project, env, now)):
                print(line)
            return 0
        return live_read(project, block, config, transport=transport, env=env, clock=clock, now=now)

    folder = project.root / catalog_fixture.FIXTURE_DIR
    copy = None
    if args.fixture_previous:
        folder, copy = folder / "previous", "previous"
        if not (folder / config.fixture_shape).is_dir():
            print(f"The fixture's earlier copy is in OpenMetadata's shape only; catalog.fixture_shape is "
                  f"{config.fixture_shape}.", file=sys.stderr)
            return 1
    try:
        source = (catalog_fixture.FixtureCatalog(folder, config) if adapter == "fixture"
                  else catalog_fixture.source_for(project, config))
    except catalog.CatalogError as e:
        print(f"Catalog read stopped before anything was read: {e}", file=sys.stderr)
        return 1

    if args.dry_run:
        files = catalog_fixture.FILES.get(config.fixture_shape, {})
        print(f"Dry run, catalog read, adapter {adapter} ({config.fixture_shape} shape): nothing will be read or saved.")
        print(f"It would read {', '.join(files)} from {project.rel(source.folder)}/ (the fixture answers these itself; "
              "no network).")
        print(f"It would save to {project.rel(project.root / catalog_store.CATALOG_DIR)}/ (git-ignored) and keep the "
              f"newest {block['keep_runs']} reads of each adapter and catalog. Nothing is sent to AI; nothing goes to "
              "the ledger.")
        return 0

    try:
        with catalog_store.lock(project):
            started = _now()
            read = source.read()
            settings = {k: block[k] for k in SAVED_SETTINGS}
            record = catalog_store.record_of(read, started, _now(), settings,
                                             stand_in=bool(getattr(source, "stand_in", False)), fixture_copy=copy)
            previous = catalog_store.latest_for(project, read.adapter, read.catalog_key)
            record["changes"] = catalog_store.changes_since(record, previous)
            catalog_default.carry(project, record, previous)
            path = catalog_store.save(project, record)
            saved = catalog_store.load(project, record["run_id"])     # every count printed comes from the saved file
            removed = catalog_store.prune(project, int(block["keep_runs"]))
    except (catalog.CatalogError, catalog_store.scan_store.ScanStoreError) as e:
        print(f"Catalog read stopped: {e}\nNothing was saved.", file=sys.stderr)
        return 1
    for line in catalog_store.summary_lines(saved, *model_keys(project)):
        print(line)
    print(f"Saved {project.rel(path)} (git-ignored). Nothing was sent to AI; nothing went to the ledger."
          + (f" Removed {len(removed)} older read{'' if len(removed) == 1 else 's'} (keep_runs {block['keep_runs']})."
             if removed else ""))
    return 0 if saved.get("complete") is True else 1


def live_read(project: Project, block: Mapping, config: catalog.CatalogConfig, *, transport=None,
              env: Mapping[str, str] | None = None, clock=None, now: dt.datetime | None = None) -> int:
    """--read --live with adapter openmetadata: the owner's local OpenMetadata, by hand only. Nothing is saved when
    the read stops; an incomplete read is saved and exits 1."""
    api = _client_module()
    secrets: tuple[str, ...] = ()
    try:
        client = api.connect(project, block, transport=transport, env=env, clock=clock, now=now, notify=print)
        secrets = client.secrets()
        base_url = block["openmetadata"]["base_url"]
        with catalog_store.lock(project):
            started = _now()
            read, info = catalog_openmetadata.read(client, config, block,
                                                   catalog.catalog_key_for(config.catalog_id, "openmetadata", base_url),
                                                   notify=print)
            record = catalog_store.record_of(read, started, _now(), {k: block[k] for k in SAVED_SETTINGS})
            record["openmetadata"] = {**info, "base_url": base_url.rstrip("/"),
                                      "token_expires": client.token_expires.date().isoformat()
                                      if client.token_expires else None,
                                      "calls": dict(client.counts)}
            record["responses_seen"] = client.responses_seen()      # shapes only; outside the content fingerprint
            previous = catalog_store.latest_for(project, read.adapter, read.catalog_key)
            record["changes"] = catalog_store.changes_since(record, previous)
            catalog_default.carry(project, record, previous)
            path = catalog_store.save(project, record, secrets)
            saved = catalog_store.load(project, record["run_id"])
            removed = catalog_store.prune(project, int(block["keep_runs"]))
    except (catalog.CatalogError, api.NotAllowedCall, catalog_store.scan_store.ScanStoreError) as e:
        print(api.scrub(f"Catalog read stopped: {e}", secrets) + "\nNothing was saved.", file=sys.stderr)
        return 1
    for line in catalog_store.summary_lines(saved, *model_keys(project)):
        print(api.scrub(line, secrets))
    print(f"Saved {project.rel(path)} (git-ignored). Nothing was sent to AI; nothing went to the ledger; nothing was "
          "written to the catalog."
          + (f" Removed {len(removed)} older read{'' if len(removed) == 1 else 's'} (keep_runs {block['keep_runs']})."
             if removed else ""))
    return 0 if saved.get("complete") is True else 1


def compare_command(project: Project, run_id: str | None) -> int:
    """--compare-fixture: a saved live OpenMetadata read's answer shapes against the made-up catalog's."""
    from countersign_core.scan_shape import VocabularyError
    try:
        vocabulary = catalog_openmetadata.load_vocabulary(project.root)
    except VocabularyError as e:
        print(f"Nothing was compared: {e}", file=sys.stderr)
        return 1
    saved = (catalog_store.load(project, catalog_store.resolve(project, run_id)) if run_id
             else catalog_store.latest_for(project, "openmetadata"))
    if saved is None or saved.get("adapter") != "openmetadata":
        print("No saved OpenMetadata read to compare: run scan_catalog.py --read --live first (adapter openmetadata).",
              file=sys.stderr)
        return 1
    for line in catalog_openmetadata.compare_lines(saved, project.root, vocabulary):
        print(line)
    return 0


def metrics_command(project: Project, adapter: str) -> int:
    """The metrics a link can name (sign.py sign --link ... --metric). No description, no person, no catalog call."""
    saved = catalog_store.latest_for(project, adapter) if adapter != "none" else None
    if saved is None:
        print("No catalog is configured (adapters.governance_catalog is none)." if adapter == "none"
              else "No saved catalog read yet: run python scripts/scan_catalog.py --read")
        return 1
    part = (saved.get("parts") or {}).get("metrics") or {}
    print(f"Metrics in catalog read {saved['run_id']} ({adapter}{', the made-up catalog' if saved.get('stand_in') else ''}; "
          f"catalog key {saved['catalog_key']})")
    if part.get("state") != catalog_store.PRESENT:
        print(f"Not the whole list: part metrics is {part.get('state', 'missing')}")
    metrics = (saved.get("read") or {}).get("metrics") or []
    rows = [(m.get("display_id") or "(no ID yet)", m.get("display_name") or m.get("name") or "(name withheld)",
             m.get("status") or "(no status)", m["uid"]) for m in metrics]
    rows.sort(key=lambda r: (r[0].startswith("("), r[0], r[1]))
    for row in [("ID", "Name", "Status", "Stable ID"), *rows]:
        print("  " + "  ".join(cell.ljust(max(len(r[i]) for r in [("ID", "Name", "Status", ""), *rows]))
                               for i, cell in enumerate(row)).rstrip())
    return 0


def checks_command(project: Project, where: str | None, expect: bool, if_configured: bool) -> int:
    try:
        report = catalog_rules.run(project, where=where, **_signed(project))
    except SettingsError as e:
        print(f"Catalog checks stopped before anything was checked.\n{e}", file=sys.stderr)
        return 1
    if report.problem and report.adapter == "none":
        print(report.rollup_line())
        return 0 if if_configured else 1
    for line in report.lines():
        print(line)
    if not expect:
        return 0
    if report.adapter != "fixture":
        print(f"Not compared with {catalog_rules.FIXTURE_EXPECTED.as_posix()}: its results are the made-up catalog's, "
              f"and adapters.governance_catalog is {report.adapter}.")
        return 0
    expected = catalog_rules.expected_rows(project)
    groups = {r["group"] for r in expected["rows"]} | set(report.groups())
    diffs = ([f"no checks ran: {report.problem}"] if report.problem
             else catalog_rules.compare_expected(report, expected, groups))
    if diffs:
        print(f"The catalog checks differ from {catalog_rules.FIXTURE_EXPECTED.as_posix()}:")
        for d in diffs:
            print(f"  {d}")
        return 3
    print(f"The catalog checks match {catalog_rules.FIXTURE_EXPECTED.as_posix()} ({len(expected['rows'])} rows; the R-063 "
          "notes aren't compared, as they depend on the reads saved before).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
