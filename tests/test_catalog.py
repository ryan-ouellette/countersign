"""The governance catalog, read side (Connectors C8a, commit 1; docs/plans/catalog.md): settings, the interface, both
answer shapes on the made-up catalog, people, paging, the status map, IDs and the metric ending's pattern."""

from __future__ import annotations

import copy
import glob
import json
import re
import unittest
from pathlib import Path

from tests.support import ROOT, ScanProject

from countersign_core import catalog as C
from countersign_core import catalog_fixture as F
from countersign_core import settings_edit
from countersign_core.service_scan import identity_patterns
from countersign_core.settings import SettingsError, load_setting, load_settings

FIXTURE = ROOT / F.FIXTURE_DIR
M = lambda n: f"3f2b6c1e-0000-4000-8000-0000000000a{n}"        # the fixture's metric IDs
SALES, FINANCE = "7a1d0000-0000-4000-8000-0000000000b1", "7a1d0000-0000-4000-8000-0000000000b2"


def demo_block() -> dict:
    """The demo's catalog block as committed (the owner's local file may differ; tests never read it)."""
    return copy.deepcopy(load_setting_from_repo())


_REPO_BLOCK: dict | None = None


def load_setting_from_repo() -> dict:
    global _REPO_BLOCK
    if _REPO_BLOCK is None:
        import subprocess
        text = subprocess.run(["git", "-C", str(ROOT), "show", "HEAD:governance/organization.yml"],
                              capture_output=True, text=True, encoding="utf-8").stdout
        import yaml
        committed = yaml.safe_load(text) or {}
        if "catalog" in committed:
            _REPO_BLOCK = committed["catalog"]
        else:                                    # before commit 1 is in git: the working copy's block
            _REPO_BLOCK = yaml.safe_load((ROOT / "governance" / "organization.yml").read_text(encoding="utf-8"))["catalog"]
    return _REPO_BLOCK


def config(shape: str = "openmetadata", **changes) -> C.CatalogConfig:
    block = demo_block()
    block["fixture_shape"] = shape
    if shape == "collibra":
        block.update(F.collibra_settings(ROOT))
    block.update(changes)
    return C.config_from(block, "fixture", identity_patterns())


def read(shape: str = "openmetadata", skip=(), **changes) -> C.CatalogRead:
    return F.FixtureCatalog(FIXTURE, config(shape, **changes)).read(skip)


class FixtureReadTest(unittest.TestCase):

    def test_openmetadata_shape_reads_every_part(self):
        r = read()
        self.assertEqual({p: s["state"] for p, s in r.parts.items()},
                         {"metrics": "present", "terms": "present", "models": "present", "stamps": "present"})
        c = C.counts(r)
        self.assertEqual(c["metrics"], 12)
        self.assertEqual(c["metrics_by_meaning"], {"candidate": 1, "in_progress": 4, "accepted": 4, "retired": 1})
        self.assertEqual((c["metrics_status_not_in_map"], c["metrics_no_status"]), (2, 0))
        self.assertEqual((c["metrics_with_id"], c["metrics_without_id"], c["metrics_certified"]), (11, 1, 4))
        self.assertEqual((c["terms"], c["terms_linked"], c["models"], c["coverage_pairs"]), (2, 1, 4, 9))
        self.assertEqual((c["people"], c["teams"], c["values_withheld"], c["unread_fields"]), (3, 2, 1, 0))

    def test_both_shapes_give_the_same_catalog(self):
        def essence(r: C.CatalogRead):
            metrics = sorted((m.uid, m.display_id, m.shown_name, m.description, m.meaning, m.certified,
                              json.dumps(m.attributes, sort_keys=True), tuple(sorted(m.models)), tuple(sorted(m.terms)),
                              tuple(sorted(m.withheld))) for m in r.metrics)
            terms = sorted((t.uid, t.name, t.description, t.meaning, tuple(sorted(t.owners)), tuple(t.metrics))
                           for t in r.terms)
            models = sorted((b.uid, b.name, b.model_key, tuple(sorted(b.metrics))) for b in r.models)
            return metrics, terms, models
        om, co = read("openmetadata"), read("collibra")
        self.assertEqual(co.parts["metrics"]["state"], "present")
        self.assertEqual(essence(om), essence(co))
        self.assertEqual(om.catalog_key, co.catalog_key)
        self.assertEqual(C.counts(om), C.counts(co))

    def test_coverage_terms_and_ids_are_joined(self):
        r = read()
        net = r.metric(M(1))
        self.assertEqual((net.display_id, net.shown_name, net.status, net.meaning, net.certified),
                         ("MET-0101", "Net revenue", "Approved", "accepted", True))
        self.assertEqual(net.models, [SALES])
        self.assertEqual(len(net.terms), 1)
        sales = next(b for b in r.models if b.uid == SALES)
        self.assertEqual((sales.model_key, sorted(sales.metrics)), ("contoso-sales", sorted([M(1), M(3)])))
        finance = next(b for b in r.models if b.uid == FINANCE)
        self.assertEqual((finance.model_key, sorted(finance.metrics)), ("contoso-finance", sorted([M(4), M(6)])))
        self.assertEqual(finance.tables, {"Ledger": ["Account", "Amount", "Posting Date"]})   # C8b: from its columns
        self.assertIsNone(sales.tables)                                    # it lists none (its model is on disk)
        self.assertIsNone(r.metric(M(5)).display_id)                 # a Candidate with no ID yet
        self.assertEqual(r.metric(M(3)).attributes["calculation_type"], "AVERAGE")
        self.assertIsNone(r.metric(M(6)).attributes["denominator"])  # a ratio missing its denominator
        self.assertEqual(r.metric(M(1)).attributes["domain"], "Sales")

    def test_a_status_not_in_the_map_has_no_meaning_and_no_certification(self):
        for shape in ("openmetadata", "collibra"):
            gross = read(shape).metric(M(4))
            self.assertIsNotNone(gross.status, shape)
            self.assertIsNone(gross.meaning, shape)
            self.assertIsNone(gross.certified, shape)

    def test_certification_can_be_an_attribute(self):
        r = read("collibra", certified_by="attribute", certified_attribute="Notes")
        self.assertIsNone(r.metric(M(1)).certified)                  # withheld (a person inside), so unknown
        self.assertFalse(r.metric(M(2)).certified)                   # no such attribute: not certified
        r = read("collibra", certified_by="attribute", certified_attribute="Metric ID")
        self.assertTrue(r.metric(M(2)).certified)

    def test_metric_id_from_id_name_or_attribute_and_the_pattern(self):
        self.assertEqual(read(metric_id={"from": "id", "attribute": None, "pattern": None}).metric(M(1)).display_id, M(1))
        self.assertEqual(read(metric_id={"from": "name", "attribute": None, "pattern": None}).metric(M(1)).display_id,
                         "net_revenue")
        strict = read(metric_id={"from": "attribute", "attribute": "extension.metricId", "pattern": r"^MET-01\d\d$"})
        self.assertEqual(strict.metric(M(2)).display_id, "MET-0109")
        none = read(metric_id={"from": "attribute", "attribute": "extension.metricId", "pattern": r"^KPI-\d+$"})
        self.assertEqual(C.counts(none)["metrics_with_id"], 0)

    def test_a_status_map_change_moves_meanings_only(self):
        r = read(statuses={"Approved": "accepted"})
        self.assertEqual(C.counts(r)["metrics_status_not_in_map"], 8)
        self.assertEqual(C.counts(r)["metrics_certified"], 4)


class PeopleTest(unittest.TestCase):

    def test_people_are_hashed_refs_only_and_never_named(self):
        for shape in ("openmetadata", "collibra"):
            r = read(shape)
            text = json.dumps(r.as_dict())
            for name in ("Jordan Sample", "Alex Example", "Taylor Placeholder", "Sales Analytics", '"jordan"',
                         '"alex"', '"taylor"', "9d0c0000-0000-4000-8000"):
                self.assertNotIn(name, text, shape)
            owners = r.metric(M(1)).attributes["business_owner"]
            self.assertEqual(len(owners), 1)
            self.assertRegex(owners[0], r"^user:[0-9a-f]{12}$")
            self.assertRegex(r.metric(M(3)).attributes["business_owner"][0], r"^team:[0-9a-f]{12}$")

    def test_a_person_inside_a_text_withholds_the_whole_value(self):
        for shape in ("openmetadata", "collibra"):
            net = read(shape).metric(M(1))
            self.assertIsNone(net.attributes["notes"])
            self.assertEqual(net.withheld, {"notes": "a person is inside it (email)"})
            self.assertNotIn("contoso.example", json.dumps(read(shape).as_dict()))

    def test_an_organizations_own_pattern_also_withholds(self):
        block = demo_block()
        cfg = C.config_from(block, "fixture", identity_patterns({"warehouse": r"SalesDW"}))
        r = F.FixtureCatalog(FIXTURE, cfg).read()
        self.assertIn("data_source", r.metric(M(1)).withheld)
        self.assertIsNone(r.metric(M(1)).attributes["data_source"])

    def test_person_ref_is_stable_and_short(self):
        self.assertEqual(C.person_ref("user", "x"), C.person_ref("user", "x"))
        self.assertNotEqual(C.person_ref("user", "x"), C.person_ref("team", "x"))
        self.assertRegex(C.person_ref("anything", 7), r"^user:[0-9a-f]{12}$")


class PagesTest(unittest.TestCase):

    def answers(self) -> dict:
        return {part: F.read_answers(FIXTURE / "openmetadata" / file)
                for part, file in F.FILES["openmetadata"].items()}

    def test_a_page_that_says_more_follow_with_none_after_is_partial(self):
        answers = self.answers()
        answers["metrics"] = answers["metrics"][:1]
        r = C.parse_openmetadata(answers, config(), "k")
        self.assertEqual(r.parts["metrics"], {"state": "partial", "why": "page 1 says more follow, but none came"})
        self.assertEqual(len(r.metrics), 4)

    def test_a_page_in_the_wrong_shape_stops_the_part(self):
        answers = self.answers()
        answers["metrics"][1] = {"items": []}
        r = C.parse_openmetadata(answers, config(), "k")
        self.assertEqual(r.parts["metrics"]["state"], "partial")
        self.assertIn("page 2 isn't in the expected shape", r.parts["metrics"]["why"])
        answers["metrics"] = [{"items": []}]
        r = C.parse_openmetadata(answers, config(), "k")
        self.assertEqual(r.parts["metrics"]["state"], "missing")
        self.assertEqual(r.parts["stamps"]["state"], "missing")

    def test_a_missing_answer_is_missing_never_empty(self):
        r = read(skip=("terms",))
        self.assertEqual(r.parts["terms"], {"state": "missing", "why": "no answer for this part"})
        self.assertEqual(r.parts["metrics"]["state"], "present")
        co = read("collibra", skip=("responsibilities",))
        self.assertEqual(co.parts["metrics"]["state"], "missing")
        self.assertIn("responsibilities", co.parts["metrics"]["why"])
        self.assertEqual(co.parts["terms"]["state"], "present")

    def test_collibra_pages_join_by_offset_and_total(self):
        answers = {part: F.read_answers(FIXTURE / "collibra" / file) for part, file in F.FILES["collibra"].items()}
        self.assertGreater(len(answers["assets"]), 1)
        answers["assets"] = answers["assets"][:-1]
        r = C.parse_collibra(answers, config("collibra"), "k")
        self.assertEqual(r.parts["metrics"]["state"], "partial")
        self.assertIn("assets: page", r.parts["metrics"]["why"])

    def test_unknown_fields_are_counted_and_left_out(self):
        answers = self.answers()
        answers["metrics"][0]["data"][0]["secretSauce"] = "jordan@contoso.example"
        r = C.parse_openmetadata(answers, config(), "k")
        self.assertEqual(r.unread_fields, 1)
        self.assertNotIn("secretSauce", json.dumps(r.as_dict()))

    def test_missing_stamps_make_the_stamps_part_partial(self):
        answers = self.answers()
        for key in ("version", "updatedAt"):
            answers["metrics"][0]["data"][0].pop(key)
        r = C.parse_openmetadata(answers, config(), "k")
        self.assertEqual(r.parts["stamps"], {"state": "partial", "why": "1 item(s) carry no version or modified stamp"})


class CapabilitiesTest(unittest.TestCase):

    def test_what_a_catalog_cant_do_is_not_checked_with_the_reason(self):
        onelake = C.Capabilities(models=True, stamps=True)
        self.assertEqual(onelake.cannot("metrics", "onelake"),
                         "not checked: the catalog (onelake) holds no metric definitions")
        self.assertIsNone(onelake.cannot("models", "onelake"))
        for what in C.Capabilities.WHAT:
            self.assertTrue(C.NO_CATALOG.cannot(what, "none").startswith("not checked: the catalog (none) "))
        self.assertFalse(C.FIXTURE_CAPABILITIES.write)
        self.assertIsNone(C.FIXTURE_CAPABILITIES.cannot("coverage", "fixture"))

    def test_the_catalog_key_hides_the_address(self):
        key = C.catalog_key_of("fixture", F.FIXTURE_ADDRESS)
        self.assertRegex(key, r"^[0-9a-f]{8}$")
        self.assertEqual(key, C.catalog_key_of("fixture", " CATALOG.contoso.example "))
        self.assertNotEqual(key, C.catalog_key_of("openmetadata", F.FIXTURE_ADDRESS))


class EndingPatternTest(unittest.TestCase):

    def test_the_ending_is_found_only_at_the_very_end(self):
        self.assertTrue(C.ends_like_ending("Revenue after returns.\n\nMetric: Net revenue (MET-0101)"))
        self.assertTrue(C.ends_like_ending("Revenue after returns. Metric: Net revenue (MET-0101)  \n"))
        self.assertTrue(C.ends_like_ending("Metric: Net revenue (MET-0101)"))
        self.assertFalse(C.ends_like_ending("Metric: Net revenue (MET-0101) and more text"))
        self.assertFalse(C.ends_like_ending("The Metric: Net revenue (MET 0101)"))
        self.assertFalse(C.ends_like_ending("Revenue (in dollars)."))
        self.assertFalse(C.ends_like_ending(None))
        self.assertTrue(C.ends_like_ending("X.\n\nKPI Net revenue [MET-0101]", "KPI {name} [{id}]"))
        self.assertFalse(C.ends_like_ending("X.\n\nMetric: Net revenue (MET-0101)", id_pattern=re.compile(r"^KPI-\d+$")))

    def test_none_of_the_signed_fec_descriptions_ends_like_a_metric_ending(self):
        """The owner's addition 4: the 45 signed FEC descriptions (their snapshots in governance/signed/) never end in
        the ending's pattern, with any ID, so signing them stays valid when C8c adds the ending."""
        texts: dict[str, str] = {}
        for path in glob.glob(str(ROOT / "governance" / "signed" / "*.json")):
            snapshot = json.loads(Path(path).read_text(encoding="utf-8"))
            if str(snapshot.get("kind", "")).startswith("pbi_") and snapshot.get("model") == "fec":
                texts[path] = snapshot["description"]
        self.assertGreaterEqual(len({json.loads(Path(p).read_text(encoding="utf-8"))["item"] for p in texts}), 45)
        ending = [p for p, text in texts.items() if C.ends_like_ending(text)]
        self.assertEqual(ending, [])


class CatalogSettingsTest(ScanProject):

    def problems(self) -> list[str]:
        with self.assertRaises(SettingsError) as raised:
            load_settings(self.project)
        return raised.exception.problems

    def test_the_demo_reads_the_fixture_in_openmetadatas_shape(self):
        s = load_settings(self.project)
        self.assertEqual(s.get("adapters.governance_catalog"), "fixture")
        self.assertEqual(s.get("catalog.fixture_shape"), "openmetadata")
        self.assertEqual(s.get("catalog.statuses"),
                         {"Draft": "candidate", "In Review": "in_progress", "Approved": "accepted", "Deprecated": "retired"})
        self.assertEqual(s.get("catalog.metric_table"), {"name": None, "id_column": "METRIC_ID"})
        cfg = C.config_for(self.project)
        self.assertEqual((cfg.adapter, cfg.coverage_from, cfg.metric_id_from), ("fixture", "property", "attribute"))
        self.assertIsInstance(F.source_for(self.project, cfg), F.FixtureCatalog)

    def test_none_reads_nothing_and_an_unbuilt_catalog_is_refused(self):
        settings_edit.set_value(self.project.settings, "adapters.governance_catalog", "none")
        self.assertIsNone(F.source_for(self.project, C.config_for(self.project)))
        settings_edit.set_value(self.project.settings, "adapters.governance_catalog", "collibra")
        self.assertIn("adapters.governance_catalog: collibra isn't built yet; must be none or fixture or openmetadata",
                      self.problems())
        settings_edit.set_value(self.project.settings, "adapters.governance_catalog", "openmetadata")   # C8b
        load_settings(self.project)
        with self.assertRaises(C.CatalogError) as raised:
            F.source_for(self.project, C.config_for(self.project))
        self.assertIn("read by scan_catalog.py --read --live", str(raised.exception))

    def test_bad_catalog_settings_are_refused_with_the_reason(self):
        settings_edit.set_value(self.project.settings, "catalog.statuses", {"Approved": "certified", "Draft": "candidate"})
        settings_edit.set_value(self.project.settings, "catalog.fixture_shape", "purview")
        settings_edit.set_value(self.project.settings, "catalog.metric_id", {"from": "attribute", "attribute": None,
                                                                             "pattern": "(("})
        settings_edit.set_value(self.project.settings, "catalog.coverage.from", "lineage")
        settings_edit.set_value(self.project.settings, "catalog.certified_by", "attribute")
        settings_edit.set_value(self.project.settings, "catalog.attribute_map",
                                {"name": {"name": "name", "rule": "maybe", "filled_by": "ai_drafts"},
                                 "Bad Field": {"name": "x", "rule": "optional", "filled_by": "people"},
                                 "notes": {"name": "", "rule": "optional", "filled_by": "robots"}})
        problems = self.problems()
        expected = [
            'catalog.statuses."Approved": must be one of candidate, in_progress, accepted, retired, found "certified"',
            'catalog.fixture_shape: must be one of openmetadata, collibra, found "purview"',
            "catalog.coverage.from: lineage isn't built yet; must be property or relation",
            "catalog.metric_id.attribute: must name the attribute when catalog.metric_id.from is attribute",
            "catalog.certified_attribute: must name the attribute when catalog.certified_by is attribute",
            'catalog.attribute_map.name.rule: must be one of required, optional, required_for_ratios, found "maybe"',
            "catalog.attribute_map: a field must be lowercase letters, digits and _ (one field not shown)",
            'catalog.attribute_map.notes.filled_by: must be one of ai_drafts, people, countersign, found "robots"',
            "catalog.attribute_map: must map description (every metric has one)",
        ]
        for message in expected:
            self.assertIn(message, problems)
        self.assertTrue(any(p.startswith("catalog.metric_id.pattern: not a valid regular expression") for p in problems))
        self.assertTrue(any(p.startswith("catalog.attribute_map.notes.name: must be a catalog field") for p in problems))

    def test_the_old_conventions_keys_point_to_their_new_place(self):
        settings_edit.set_value(self.project.settings, "conventions", {"naming": {}, "metric_table": {"name": None, "id_column": None},
                                                                       "catalog_statuses": {}})
        problems = self.problems()
        self.assertIn("conventions.metric_table: moved to catalog.metric_table", problems)
        self.assertIn("conventions.catalog_statuses: moved to catalog.statuses", problems)

    def test_the_template_starts_on_no_catalog_with_the_generic_statuses_and_the_default_map(self):
        import yaml
        template = yaml.safe_load((self.project.root / "governance" / "templates" / "organization.yml")
                                  .read_text(encoding="utf-8"))
        self.assertEqual(template["adapters"]["governance_catalog"], "none")
        block = template["catalog"]
        self.assertEqual(block["statuses"], {"Candidate": "candidate", "In Progress": "in_progress", "Accepted": "accepted"})
        self.assertEqual(block["metric_table"], {"name": None, "id_column": None})
        self.assertEqual(block["metric_id"], {"from": "id", "attribute": None, "pattern": None})
        self.assertEqual(set(block["attribute_map"]), set(C.DEFAULT_FIELDS))
        for fieldname, entry in block["attribute_map"].items():
            self.assertEqual(entry["filled_by"], C.DEFAULT_FIELDS[fieldname], fieldname)
        self.assertEqual(block["sensitivity"], "internal")
        self.assertEqual(block["asset_types"], {"metric": None, "term": None, "model": None})

    def test_the_collibra_fixture_settings_are_valid_settings(self):
        for key, value in F.collibra_settings(ROOT).items():
            settings_edit.set_value(self.project.settings, f"catalog.{key}", value)
        settings_edit.set_value(self.project.settings, "catalog.fixture_shape", "collibra")
        cfg = C.config_for(self.project)
        r = F.source_for(self.project, cfg).read()
        self.assertEqual(C.counts(r)["metrics"], 12)


if __name__ == "__main__":
    unittest.main()
