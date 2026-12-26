"""The organization settings file, governance/organization.yml (R-091, R-092): every choice an admin makes.

Every key is required. A missing file, missing key, unknown key, duplicate key, wrong type or bad value
raises SettingsError listing every problem at once; nothing falls back to a default.

Two kinds of setting:
    toggles and adapters   claim behaviour, so they must hold their default or a built value. A known but
                           unbuilt choice (power_bi, azure_openai, ...) is refused as "not built yet", so the
                           file never claims a protection Countersign doesn't give (decision N3).
    recorded only          conventions, retention and notices: validated, may be changed, used by nothing yet.

Read by: scripts/check_settings.py, the safety checks, from step 4 the identity core (identity.py), which
reads adapters.identity and signing.allowed_roles, from step 5 the ledger store (ledger_store.py), which
reads adapters.ledger_store alone (load_setting), and from step 6 the AI gateway (scripts/ai_gateway.py),
which reads adapters.ai_providers alone on every call, and the Status screen. From Connectors step C1a the
Service scan (service_scan.py, scan_store.py, scripts/scan_service.py) reads adapters.service_scanner and the
service_scan block. From Connectors step C3 the Service rules (service_rules.py) read the service_rules block, plus
sensitivity.unclassified_as and service_scan.full_scan_every_hours. From step 8 the sensitivity block
(sensitivity.*) is read as a whole by countersign_core/ai_policy.py, which joins it with the gateway's mechanics
from ai_policy.yml into the one policy the gateway uses. Its safe floors (unclassified at least confidential, no
ceiling above confidential, gemini always public-only, sample values for public columns only) are rules here,
so no file can loosen them.

    load_settings(project) -> Settings     raises SettingsError
    load_setting(project, dotted)          one setting, or one block such as "sensitivity", checked alone
    settings_problems(path, project)       the problems in one file, without raising (for the checks)
    describe(settings)                     (setting, value, note) rows for check_settings.py

Plain YAML reading only: no network, no Streamlit, nothing from the AI side.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable

import yaml

from .ledger import ROLES
from .metric_ending import template_problem
from .project import Project

SETTINGS_VERSION = 1

# Adapter choices: what is built, and what is known but not built yet.
BUILT = {
    "identity": ("git_signers",),
    "ledger_store": ("jsonl",),
    "semantic_model_platform": ("dbt",),
    "governance_catalog": ("none", "fixture", "openmetadata"),
    "service_scanner": ("none", "fixture", "powerbi_admin_api"),
    "model_source": ("none", "pbip_folder"),
}
LATER = {
    "identity": ("sso",),
    "ledger_store": ("postgres",),
    "semantic_model_platform": ("power_bi",),
    "governance_catalog": ("collibra",),
    "service_scanner": (),
    "model_source": ("repo_api", "powerbi_modeling_mcp"),
}
# Known ways in that Countersign must not use, with the reason (Connectors C5, docs/plans/model_pbip.md section 3).
NOT_ALLOWED = {
    "model_source": {
        "fabric_definition": "not allowed: Fabric's Get Semantic Model Definition call needs read and write "
                             "permission on the model and a ReadWrite scope, which breaks the read-only rule",
    },
}
# Must match ai_gateway.PROVIDERS (a safety check compares them; the core never imports the gateway).
AI_PROVIDERS = ("claude", "gemini", "ollama")
LATER_AI_PROVIDERS = ("azure_openai",)
LATER_SOURCE_SYSTEMS = ("snowflake", "fabric")
# The governance catalog (Connectors C8a; docs/plans/catalog.md). countersign_core/catalog.py uses the same words.
CATALOG_MEANINGS = ("candidate", "in_progress", "accepted", "retired")   # what a catalog status means (R-052)
ATTRIBUTE_RULES = ("required", "optional", "required_for_ratios")         # an attribute map field's rule (R-049, R-059)
ATTRIBUTE_FILLED_BY = ("ai_drafts", "people", "countersign")             # who fills an attribute map field
CATALOG_SHAPES = ("openmetadata", "collibra")
METRIC_ID_FROM = ("id", "name", "attribute")
CERTIFIED_BY = ("status", "attribute")
COVERAGE_FROM = ("property", "relation")
LATER_COVERAGE_FROM = ("lineage",)
ATTRIBUTE_MAP_NEEDS = ("name", "description")
MAX_CATALOG_WORD = 200
STATUS_FROM = ("native", "property")                 # where a metric's status comes from (C8b)
MODEL_METRIC_TABLE_FROM = ("columns", "property")    # how a model record says it has a metric table (C8b, R-061)
# The local OpenMetadata (Connectors C8b): the only addresses scripts/openmetadata_api.py may reach. A safety check
# compares these with the client's ALLOWED_HOSTS and with check_ai_safety.py's NON_AI_NETWORK.
OPENMETADATA_HOSTS = ("localhost", "127.0.0.1")
OPENMETADATA_PORT = 8585
OPENMETADATA_SCHEME = "http"
_RELEASE = re.compile(r"\d{1,3}\.\d{1,3}\.\d{1,3}")
_FIELD_KEY = re.compile(r"[a-z][a-z0-9_]{0,63}")
_CATALOG_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,49}")
_STATUS_WORD = re.compile(r"[A-Za-z][A-Za-z0-9 _\-]{0,63}")
# Settings that moved, so an old file gets a pointer instead of "unknown key".
MOVED = {"conventions.metric_table": "catalog.metric_table", "conventions.catalog_statuses": "catalog.statuses",
         "conventions.catalog_attribute_map": "catalog.attribute_map"}

# Sensitivity (R-091, R-033, R-004). The four levels, lowest to highest, and the floors no setting can loosen.
LEVELS = ("public", "internal", "confidential", "restricted")
HIGHEST_CEILING = "confidential"           # restricted content never goes to AI, whatever a ceiling says
UNCLASSIFIED_FLOOR = "confidential"        # content with no level counts as at least this (R-004)
ALWAYS_PUBLIC_ONLY = ("gemini",)           # free tiers that may train on prompts: public content only, always
SAMPLE_VALUE_LEVELS = ("public",)          # sample values may only ever go out for these levels
MCP_AUDIENCES = ("mcp_agent",)             # any agent that calls Countersign's MCP server (R-094 comes later)
SENSITIVITY_KEYS = ("max_sensitivity_sent", "unclassified_as", "user_input_as", "sample_values_allowed_for",
                    "public_only_providers", "audience_ceilings")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,31}")

# People's identities inside text (R-037, Connectors C1c): any Service scan value one of these matches is restricted
# as a whole and never sent to AI. Always on: an organization adds its own in service_scan.identity_patterns, and
# can't remove or replace these (their names are reserved), the same way the sensitivity floors work.
IDENTITY_PATTERNS_BUILT_IN = {
    "onedrive_personal": r"(?i)/personal/[^/\s\"'?#]+",            # OneDrive for Business: /personal/<user>
    "email": r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+",                       # an address, also inside longer text
    "windows_user_folder": r"(?i)\b[a-z]:[\\/]+users[\\/]+[^\\/\s\"']+",   # C:\Users\<name>, either slash
    "mac_user_folder": r"(?<![\w.:-])/Users/[^/\s\"']+",           # /Users/<name>, not a folder in a web address
    "linux_home_folder": r"(?<![\w.:-])/home/[^/\s\"']+",          # /home/<name>, not a folder in a web address
    "onedrive_consumer": r"(?i)d\.docs\.live\.net/[0-9a-f]{8,16}",  # personal OneDrive: the account's ID
}
IDENTITY_PATTERN_MAX = 300                 # characters; a guard against patterns that run very long on big M text


class SettingsError(Exception):
    """The settings file is missing or invalid. str() lists every problem."""

    def __init__(self, where: str, problems: list[str]):
        self.where, self.problems = where, problems
        count = f"{len(problems)} problem{'s' if len(problems) != 1 else ''}"
        super().__init__(f"{where} has {count}; nothing that reads it will start until they are fixed:\n"
                         + "\n".join(f"  - {p}" for p in problems))


class MissingSettings(SettingsError):
    def __init__(self, where: str, template: str):
        self.where, self.problems = where, [f"{where} is missing"]
        Exception.__init__(self, f"{where} is missing. Copy the starter template and edit it:\n"
                                 f"    Copy-Item {template.replace('/', chr(92))} {where.replace('/', chr(92))}")


@dataclass(frozen=True)
class Settings:
    path: Path
    data: dict

    def get(self, dotted: str) -> Any:
        value: Any = self.data
        for part in dotted.split("."):
            value = value[part]
        return value


# ---------------------------------------------------------------- reading YAML, refusing duplicate keys

class _Loader(yaml.SafeLoader):
    """SafeLoader that records duplicate keys instead of silently keeping the last one."""

    def __init__(self, stream):
        super().__init__(stream)
        self.duplicates: list[str] = []

    def construct_mapping(self, node, deep=False):
        if isinstance(node, yaml.MappingNode):
            self.flatten_mapping(node)
            seen = set()
            for key_node, _ in node.value:
                key = self.construct_object(key_node, deep=deep)
                try:
                    if key in seen:
                        self.duplicates.append(f"line {key_node.start_mark.line + 1}: {key!r} is written twice")
                    seen.add(key)
                except TypeError:
                    pass                      # an unhashable key fails in the parent constructor below
        return super().construct_mapping(node, deep)


def _read(path: Path) -> tuple[Any, list[str]]:
    return _parse(path.read_text(encoding="utf-8"))


def _parse(text: str) -> tuple[Any, list[str]]:
    loader = _Loader(text)
    try:
        return loader.get_single_data(), loader.duplicates
    finally:
        loader.dispose()


# ---------------------------------------------------------------- value rules

Check = Callable[[str, Any, Project], list[str]]


@dataclass(frozen=True)
class Leaf:
    check: Check
    note: str                 # what the setting does today, for check_settings.py


def _kind(value: Any) -> str:
    if value is None:
        return "nothing (null)"
    if isinstance(value, bool):
        return f"true/false ({str(value).lower()})"
    if isinstance(value, int):
        return f"a number ({value})"
    if isinstance(value, str):
        return f'text "{value}"'
    if isinstance(value, list):
        return "a list"
    if isinstance(value, dict):
        return "a map"
    return type(value).__name__


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _version(key: str, value: Any, _: Project) -> list[str]:
    if not _is_int(value):
        return [f"{key}: must be a whole number, found {_kind(value)}"]
    if value != SETTINGS_VERSION:
        return [f"{key}: is {value}, but this version of Countersign reads settings_version {SETTINGS_VERSION}"]
    return []


def _file(expected: Callable[[Project], Path]) -> Check:
    def check(key: str, value: Any, project: Project) -> list[str]:
        if not isinstance(value, str) or not value.strip():
            return [f"{key}: must be a path relative to the project folder, found {_kind(value)}"]
        rel = PurePosixPath(value)
        if rel.is_absolute() or ":" in value or "\\" in value or ".." in rel.parts:
            return [f"{key}: {value} must be a relative path with forward slashes, inside the project folder"]
        if not (project.root / rel).is_file():
            return [f"{key}: {value} does not exist"]
        wanted = project.rel(expected(project))
        if rel.as_posix() != wanted:
            return [f"{key}: Countersign reads {wanted}; other paths aren't supported yet"]
        return []
    return check


def _adapter(name: str) -> Check:
    def check(key: str, value: Any, _: Project) -> list[str]:
        built = BUILT[name]
        if not isinstance(value, str):
            return [f"{key}: must be one adapter name, found {_kind(value)}"]
        if value in built:
            return []
        if value in NOT_ALLOWED.get(name, {}):
            return [f"{key}: {value} is {NOT_ALLOWED[name][value]}; must be {' or '.join(built)}"]
        if value in LATER[name]:
            return [f"{key}: {value} isn't built yet; must be {' or '.join(built)}"]
        return [f'{key}: unknown adapter "{value}"; built: {", ".join(built)}']
    return check


# A provider name is short, lowercase letters, digits and underscores. Anything else is never repeated in a
# message, so a key or endpoint pasted into the list by mistake doesn't end up in a log (keys belong in .env).
PROVIDER_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")


def _ai_providers(key: str, value: Any, _: Project | None) -> list[str]:
    if not isinstance(value, list):
        if isinstance(value, str) and not PROVIDER_NAME.fullmatch(value.lower()):
            return [f"{key}: must be a list of provider names (empty for none), found text (value not shown; "
                    "keys and endpoints belong in .env)"]
        return [f"{key}: must be a list of provider names (empty for none), found {_kind(value)}"]
    problems = []
    for i, name in enumerate(value):
        if not isinstance(name, str):
            problems.append(f"{key}[{i}]: must be a provider name, found {_kind(name)}")
        elif not PROVIDER_NAME.fullmatch(name.lower()):
            problems.append(f"{key}[{i}]: not a provider name (value not shown; keys and endpoints belong in .env)")
        elif name in LATER_AI_PROVIDERS:
            problems.append(f"{key}: {name} isn't built yet; choose from {', '.join(AI_PROVIDERS)}")
        elif name not in AI_PROVIDERS:
            close = difflib.get_close_matches(name.lower(), AI_PROVIDERS, n=1)
            hint = f" (did you mean {close[0]}?)" if close else ""
            problems.append(f'{key}: unknown provider "{name}"; choose from {", ".join(AI_PROVIDERS)}{hint}')
    names = [n for n in value if isinstance(n, str) and PROVIDER_NAME.fullmatch(n.lower())]
    repeated = sorted({n for n in names if names.count(n) > 1})
    if repeated:
        problems.append(f"{key}: lists {', '.join(repeated)} more than once")
    return problems


def _shown_value(value: Any) -> str:
    """A value as it may appear in a message: a short word is shown, anything else never is (a key pasted into
    the wrong place must not reach a log or a CI message)."""
    return f'"{value}"' if isinstance(value, str) and _WORD.fullmatch(value) else "(value not shown)"


def _level_problems(key: str, value: Any) -> list[str]:
    if not isinstance(value, str):
        return [f"{key}: must be one of {', '.join(LEVELS)}, found {_kind(value)}"]
    if value in LEVELS:
        return []
    close = difflib.get_close_matches(value.lower(), LEVELS, n=1) if _WORD.fullmatch(value) else []
    hint = f" (did you mean {close[0]}?)" if close else ""
    return [f"{key}: unknown level {_shown_value(value)}{hint}; choose from {', '.join(LEVELS)}"]


def _any_level(key: str, value: Any, _: Project | None) -> list[str]:
    return _level_problems(key, value)


def _ceiling_level(key: str, value: Any, _: Project | None) -> list[str]:
    problems = _level_problems(key, value)
    if not problems and LEVELS.index(value) > LEVELS.index(HIGHEST_CEILING):
        problems.append(f"{key}: restricted content never goes to AI; the highest ceiling is {HIGHEST_CEILING}")
    return problems


def _unclassified(key: str, value: Any, _: Project | None) -> list[str]:
    problems = _level_problems(key, value)
    if not problems and LEVELS.index(value) < LEVELS.index(UNCLASSIFIED_FLOOR):
        problems.append(f"{key}: is {value}, but content with no level always counts as at least "
                        f"{UNCLASSIFIED_FLOOR} (R-004); use confidential or restricted")
    return problems


def _sample_levels(key: str, value: Any, _: Project | None) -> list[str]:
    if not isinstance(value, list):
        return [f"{key}: must be a list of levels, [] or [public], found {_kind(value)}"]
    problems = []
    for i, level in enumerate(value):
        found = _level_problems(f"{key}[{i}]", level)
        problems += found
        if not found and level not in SAMPLE_VALUE_LEVELS:
            problems.append(f"{key}: sample values may only ever go out for public columns; must be [] or [public]")
    if len(value) != len(set(map(str, value))):
        problems.append(f"{key}: lists a level more than once")
    return problems


def _public_only(key: str, value: Any, project: Project | None) -> list[str]:
    problems = _ai_providers(key, value, project)
    if isinstance(value, list):
        for name in ALWAYS_PUBLIC_ONLY:
            if name not in value:
                problems.append(f"{key}: {name} is always public-only (its free tier may train on prompts) and "
                                f"can't be removed; add providers, don't remove {name}")
    return problems


def _audience_ceilings(key: str, value: Any, project: Project | None) -> list[str]:
    if not isinstance(value, dict):
        return [f"{key}: must be a map of audience to level, found {_kind(value)}"]
    audiences = (*MCP_AUDIENCES, *AI_PROVIDERS)
    problems = []
    for audience, level in value.items():
        where = f"{key}.{audience}" if isinstance(audience, str) and _WORD.fullmatch(audience) else f"{key}.(name not shown)"
        if audience in LATER_AI_PROVIDERS:
            problems.append(f"{where}: {audience} isn't built yet; choose from {', '.join(audiences)}")
            continue
        if audience not in audiences:
            close = (difflib.get_close_matches(audience.lower(), audiences, n=1)
                     if isinstance(audience, str) and _WORD.fullmatch(audience) else [])
            hint = f" (did you mean {close[0]}?)" if close else ""
            problems.append(f"{where}: unknown audience{hint}; choose from {', '.join(audiences)}")
            continue
        found = _ceiling_level(where, level, project)
        problems += found
        if not found and audience in ALWAYS_PUBLIC_ONLY and level != "public":
            problems.append(f"{where}: {audience} is public-only; its ceiling can only be public")
    return problems


def _sensitivity_block(key: str, value: dict, _: Project | None) -> list[str]:
    """Rules across the block's keys: a provider on the public-only list can't be given a higher ceiling."""
    ceilings, public_only = value.get("audience_ceilings"), value.get("public_only_providers")
    if not isinstance(ceilings, dict) or not isinstance(public_only, list):
        return []
    return [f"{key}.audience_ceilings.{audience}: {audience} is on public_only_providers; its ceiling can only be public"
            for audience, level in ceilings.items()
            if audience in public_only and audience not in ALWAYS_PUBLIC_ONLY and level in LEVELS and level != "public"]


def _allowed_roles(key: str, value: Any, _: Project) -> list[str]:
    if not isinstance(value, list):
        return [f"{key}: must be a list of roles, found {_kind(value)}"]
    if not value:
        return [f"{key}: is empty, so nobody could sign; list at least one of {', '.join(ROLES)}"]
    problems = []
    for i, role in enumerate(value):
        if not isinstance(role, str):
            problems.append(f"{key}[{i}]: must be a role, found {_kind(role)}")
        elif role not in ROLES:
            problems.append(f'{key}: unknown role "{role}"; only {", ".join(ROLES)} can ever sign')
    names = [r for r in value if isinstance(r, str)]
    repeated = sorted({r for r in names if names.count(r) > 1})
    if repeated:
        problems.append(f"{key}: lists {', '.join(repeated)} more than once")
    return problems


def _bulk_roles(key: str, value: Any, project: Project) -> list[str]:
    return [] if value == [] else _allowed_roles(key, value, project)      # nobody: what the template starts with


def _signing_block(key: str, value: dict, _: Project) -> list[str]:
    """A role that may sign in bulk must be one that may sign at all."""
    bulk, allowed = value.get("bulk"), value.get("allowed_roles")
    roles = bulk.get("roles") if isinstance(bulk, dict) else None
    if not isinstance(roles, list) or not isinstance(allowed, list):
        return []
    nobody = [f"{key}.bulk.enabled: bulk sign-off is on, but {key}.bulk.roles is empty, so nobody could use it"] \
        if bulk.get("enabled") is True and not roles else []
    return nobody + [f"{key}.bulk.roles: {r} isn't in {key}.allowed_roles, so it can't sign in bulk either"
            for r in roles if r in ROLES and r not in allowed]


def _source_systems(key: str, value: Any, _: Project) -> list[str]:
    if not isinstance(value, list):
        return [f"{key}: must be a list, found {_kind(value)}"]
    problems = []
    for name in value:
        if name in LATER_SOURCE_SYSTEMS:
            problems.append(f"{key}: {name} isn't built yet; must stay []")
        else:
            problems.append(f"{key}: unknown source system {_kind(name)}; source systems aren't built yet, must stay []")
    return problems


def _toggle_off(feature: str) -> Check:
    def check(key: str, value: Any, _: Project) -> list[str]:
        if not isinstance(value, bool):
            return [f"{key}: must be true or false, found {_kind(value)}"]
        if value:
            return [f"{key}: {feature} isn't built yet; it must stay false"]
        return []
    return check


def _per_model_empty(feature: str) -> Check:
    def check(key: str, value: Any, _: Project) -> list[str]:
        if not isinstance(value, dict):
            return [f"{key}: must be a map of model name to true or false, found {_kind(value)}"]
        if value:
            return [f"{key}: {feature} isn't built yet; per-model settings must stay {{}}"]
        return []
    return check


def _naming(key: str, value: Any, _: Project) -> list[str]:
    if not isinstance(value, dict):
        return [f"{key}: must be a map of object type to regular expression, found {_kind(value)}"]
    problems = []
    for kind, pattern in value.items():
        if not isinstance(kind, str) or not isinstance(pattern, str):
            problems.append(f"{key}.{kind}: must be a regular expression as text, found {_kind(pattern)}")
            continue
        try:
            re.compile(pattern)
        except re.error as e:
            problems.append(f"{key}.{kind}: not a valid regular expression ({e})")
    return problems


def _identity_patterns(key: str, value: Any, _: Project | None) -> list[str]:
    if not isinstance(value, dict):
        return [f"{key}: must be a map of name to regular expression ({{}} for none), found {_kind(value)}"]
    problems = []
    for name, pattern in value.items():
        if not isinstance(name, str) or not _WORD.fullmatch(name):
            problems.append(f"{key}: a name must be letters, digits and _ (one name not shown)")
            continue
        where = f"{key}.{name}"
        if name in IDENTITY_PATTERNS_BUILT_IN:
            problems.append(f"{where}: is built in and always on; it can't be replaced or switched off. Use another "
                            "name for your own pattern")
            continue
        if not isinstance(pattern, str) or not pattern:
            problems.append(f"{where}: must be a regular expression as text, found {_kind(pattern)}")
            continue
        if len(pattern) > IDENTITY_PATTERN_MAX:
            problems.append(f"{where}: longer than {IDENTITY_PATTERN_MAX} characters")
            continue
        try:
            compiled = re.compile(pattern)
        except re.error as e:
            problems.append(f"{where}: not a valid regular expression ({e})")
            continue
        if compiled.search(""):
            problems.append(f"{where}: matches empty text, so every value would be restricted")
    return problems


def _optional_text(key: str, value: Any, _: Project) -> list[str]:
    if value is None or (isinstance(value, str) and value.strip()):
        return []
    return [f"{key}: must be null or a name, found {_kind(value)}"]


def _catalog_statuses(key: str, value: Any, _: Project | None) -> list[str]:
    if not isinstance(value, dict):
        return [f"{key}: must be a map of the catalog's status name to what it means "
                f"({', '.join(CATALOG_MEANINGS)}), found {_kind(value)}"]
    problems = []
    for word, meaning in value.items():
        shown = word if isinstance(word, str) and _STATUS_WORD.fullmatch(word) else None
        if shown is None:
            problems.append(f"{key}: a status name must be letters, digits, spaces, _ or - (one name not shown)")
            continue
        if meaning not in CATALOG_MEANINGS:
            problems.append(f'{key}."{shown}": must be one of {", ".join(CATALOG_MEANINGS)}, found '
                            f"{_shown_value(meaning) if isinstance(meaning, str) else _kind(meaning)}")
    return problems


def _catalog_word(key: str, value: Any, _: Project | None) -> list[str]:
    if isinstance(value, str) and value.strip() and len(value) <= MAX_CATALOG_WORD and "\n" not in value:
        return []
    return [f"{key}: must be a catalog field or type name on one line, up to {MAX_CATALOG_WORD} characters, "
            f"found {_kind(value) if not isinstance(value, str) else 'text that is empty, too long or on several lines'}"]


def _catalog_id(key: str, value: Any, _: Project | None) -> list[str]:
    if value is None or (isinstance(value, str) and _CATALOG_ID.fullmatch(value)):
        return []
    return [f"{key}: must be null or a short name of up to 50 lowercase letters, digits and hyphens, starting with a letter or "
            f"digit, found {_kind(value) if not isinstance(value, str) else 'other text'}"]


def _ending_template(key: str, value: Any, _: Project | None) -> list[str]:
    problem = template_problem(value)
    return [f"{key}: {problem}"] if problem else []


def _optional_catalog_word(key: str, value: Any, project: Project | None) -> list[str]:
    return [] if value is None else _catalog_word(key, value, project)


def _attribute_map(key: str, value: Any, project: Project | None) -> list[str]:
    if not isinstance(value, dict):
        return [f"{key}: must be a map of field to {{name, rule, filled_by}}, found {_kind(value)}"]
    problems = []
    for fieldname, entry in value.items():
        if not isinstance(fieldname, str) or not _FIELD_KEY.fullmatch(fieldname):
            problems.append(f"{key}: a field must be lowercase letters, digits and _ (one field not shown)")
            continue
        where = f"{key}.{fieldname}"
        if not isinstance(entry, dict) or set(entry) != {"name", "rule", "filled_by"}:
            problems.append(f"{where}: must be a map with exactly name, rule and filled_by, found "
                            f"{_kind(entry) if not isinstance(entry, dict) else 'other keys'}")
            continue
        problems += _catalog_word(f"{where}.name", entry["name"], project)
        if entry["rule"] not in ATTRIBUTE_RULES:
            problems.append(f"{where}.rule: must be one of {', '.join(ATTRIBUTE_RULES)}, found "
                            f"{_shown_value(entry['rule']) if isinstance(entry['rule'], str) else _kind(entry['rule'])}")
        if entry["filled_by"] not in ATTRIBUTE_FILLED_BY:
            problems.append(f"{where}.filled_by: must be one of {', '.join(ATTRIBUTE_FILLED_BY)}, found "
                            f"{_shown_value(entry['filled_by']) if isinstance(entry['filled_by'], str) else _kind(entry['filled_by'])}")
    for needed in ATTRIBUTE_MAP_NEEDS:
        if needed not in value:
            problems.append(f"{key}: must map {needed} (every metric has one)")
    return problems


def _optional_regex(key: str, value: Any, _: Project | None) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, str) or not value or len(value) > MAX_REGEX:
        return [f"{key}: must be null or a regular expression up to {MAX_REGEX} characters, found {_kind(value)}"]
    try:
        compiled = re.compile(value)
    except re.error as e:
        return [f"{key}: not a valid regular expression ({e})"]
    if compiled.search(""):
        return [f"{key}: matches empty text, so it would accept any ID"]
    return []


def _coverage_from(key: str, value: Any, project: Project | None) -> list[str]:
    if value in LATER_COVERAGE_FROM:
        return [f"{key}: {value} isn't built yet; must be {' or '.join(COVERAGE_FROM)}"]
    return _one_of(COVERAGE_FROM)(key, value, project)


def openmetadata_url_problem(value: Any) -> str | None:
    """Why a base URL isn't one Countersign may reach, or None: http, localhost or 127.0.0.1, port 8585, nothing
    after the port. Never repeats the value (it may be anything)."""
    import urllib.parse
    if not isinstance(value, str) or not value.strip() or len(value) > 100:
        return "must be text such as http://127.0.0.1:8585"
    try:
        parts = urllib.parse.urlsplit(value.strip())
        port = parts.port
    except ValueError:
        return "isn't a URL"
    if parts.scheme != OPENMETADATA_SCHEME:
        return "must start with http:// (only this machine is allowed, so there is no https branch)"
    if parts.hostname not in OPENMETADATA_HOSTS or parts.username or parts.password:
        return f"must name {' or '.join(OPENMETADATA_HOSTS)}: Countersign reads only an OpenMetadata on this machine"
    if port != OPENMETADATA_PORT:
        return f"must give port {OPENMETADATA_PORT}"
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return "must end after the port (no path, query or fragment)"
    return None


def _openmetadata_url(key: str, value: Any, _: Project | None) -> list[str]:
    problem = openmetadata_url_problem(value)
    return [f"{key}: {problem}"] if problem else []


def _release(key: str, value: Any, _: Project | None) -> list[str]:
    if isinstance(value, str) and _RELEASE.fullmatch(value):
        return []
    return [f"{key}: must be a release number in quotes, such as \"2.1.2\", found {_kind(value)}"]


def _catalog_block(key: str, value: dict, _: Project | None) -> list[str]:
    """Settings that need each other: an attribute the metric ID or certification is read from, and the property
    a status or a metric table is read from (C8b)."""
    problems = []
    for block in ("status", "model_metric_table"):
        part = value.get(block)
        if isinstance(part, dict) and part.get("from") == "property" and part.get("property") is None:
            problems.append(f"{key}.{block}.property: must name the property when {key}.{block}.from is property")
    mid = value.get("metric_id")
    if isinstance(mid, dict) and mid.get("from") == "attribute" and mid.get("attribute") is None:
        problems.append(f"{key}.metric_id.attribute: must name the attribute when {key}.metric_id.from is attribute")
    if value.get("certified_by") == "attribute" and value.get("certified_attribute") is None:
        problems.append(f"{key}.certified_attribute: must name the attribute when {key}.certified_by is attribute")
    return problems


def _flag(key: str, value: Any, _: Project) -> list[str]:
    if isinstance(value, bool):
        return []
    return [f"{key}: must be true or false, found {_kind(value)}"]


def _keep_runs(key: str, value: Any, _: Project) -> list[str]:
    if _is_int(value) and 1 <= value <= 1000:
        return []
    return [f"{key}: must be a whole number from 1 to 1000, found {_kind(value)}"]


def _whole_number(low: int, high: int) -> Check:
    def check(key: str, value: Any, _: Project) -> list[str]:
        if _is_int(value) and low <= value <= high:
            return []
        return [f"{key}: must be a whole number from {low} to {high}, found {_kind(value)}"]
    return check


def _catalog_signers(key: str, value: Any, _: Project) -> list[str]:
    """{signer ID: user:<12 hex>}. Only the hash: a catalog's own ID for a person never goes in a file."""
    if not isinstance(value, dict):
        return [f"{key}: must be a map from a signer ID to user:<12 hex digits>, or {{}}, found {_kind(value)}"]
    bad = sum(1 for who, ref in value.items() if not isinstance(who, str) or not _SIGNER_ID.fullmatch(who)
              or not isinstance(ref, str) or not re.fullmatch(r"user:[0-9a-f]{12}", ref))
    problems = [f"{key}: {bad} line(s) aren't a signer ID with user:<12 hex digits> (python scripts/review_catalog.py person makes the "
                "hash)"] if bad else []
    if not bad and len(set(value.values())) != len(value):
        problems.append(f"{key}: two signers have the same catalog user")
    return problems


def _days(key: str, value: Any, _: Project) -> list[str]:
    if _is_int(value) and value >= 1:
        return []
    return [f"{key}: must be a whole number of at least 1, found {_kind(value)}"]


# ---------------------------------------------------------------- Power BI model files (Connectors C5)

MODEL_FOLDER_SUFFIX = ".SemanticModel"
MAX_MODEL_FOLDERS = 100
_DRIVE_PATH = re.compile(r"^[A-Za-z]:[\\/]")


MODEL_ENTRY_KEYS = ("folder", "sensitivity", "lowered_because", "owner")   # a folder entry written as a map (C6)
MAX_REASON_CHARS = 500
_SIGNER_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")


def _model_entry_problems(where: str, entry: dict) -> list[str]:
    """The keys of a folder entry written as a map: its level for AI drafting (C6), the reason for a level below
    Countersign's suggestion, and the model's owner. Whether the level is below the suggestion needs the model and the
    dbt manifest, so it is worked out where the level is used (countersign_core/model_levels.py), never here."""
    problems = []
    for k in entry:
        if k not in MODEL_ENTRY_KEYS:
            close = difflib.get_close_matches(str(k), MODEL_ENTRY_KEYS, n=1)
            name = k if isinstance(k, str) and _WORD.fullmatch(k) else "(name not shown)"
            problems.append(f"{where}.{name}: unknown key" + (f" (did you mean {close[0]}?)" if close else "")
                            + f"; a folder entry has {', '.join(MODEL_ENTRY_KEYS)}")
    if "folder" not in entry:
        problems.append(f"{where}: a folder entry written as a map needs folder:")
    if "sensitivity" in entry and entry["sensitivity"] not in LEVELS:
        problems.append(f"{where}.sensitivity: must be one of {', '.join(LEVELS)} (leave it out for unclassified), "
                        f"found {_shown_value(entry['sensitivity'])}")
    if "lowered_because" in entry:
        reason = entry["lowered_because"]
        if "sensitivity" not in entry:
            problems.append(f"{where}.lowered_because: only goes with a sensitivity level")
        elif not isinstance(reason, str) or len(reason.strip()) < 10:
            problems.append(f"{where}.lowered_because: must be a sentence saying why the level is below "
                            f"Countersign's suggestion (at least 10 characters)")
        elif len(reason) > MAX_REASON_CHARS:
            problems.append(f"{where}.lowered_because: at most {MAX_REASON_CHARS} characters")
    if "owner" in entry and (not isinstance(entry["owner"], str) or not _SIGNER_ID.fullmatch(entry["owner"])):
        problems.append(f"{where}.owner: must be a signer ID from governance/signers.yml")
    return problems


def model_entry(entry: Any) -> dict:
    """A folder entry as a map with every key: folder, sensitivity (None: unclassified), lowered_because, owner.
    A plain string is a folder with no level. Call only on a value the settings check accepted."""
    if isinstance(entry, str):
        return {"folder": entry, "sensitivity": None, "lowered_because": None, "owner": None}
    return {"folder": entry["folder"], "sensitivity": entry.get("sensitivity"),
            "lowered_because": (entry.get("lowered_because") or "").strip() or None, "owner": entry.get("owner")}


def _model_folders(key: str, value: Any, _: Project | None) -> list[str]:
    """model_source.folders: PBIP semantic model folders. Relative to the project folder (forward slashes, never ..) or
    absolute (a drive path). Whether a folder exists is worked out when the models are read (not checked, with the
    reason), so a clone missing on one machine doesn't make the whole file invalid.

    An entry is a folder, or (from C6) a map with folder:, and optionally sensitivity: (the level of the model's
    metadata for AI drafting), lowered_because: (needed when that level is below Countersign's suggestion) and
    owner: (the signer ID who signs the model's items)."""
    if not isinstance(value, list):
        return [f"{key}: must be a list of *{MODEL_FOLDER_SUFFIX} folders ([] for none), found {_kind(value)}"]
    if len(value) > MAX_MODEL_FOLDERS:
        return [f"{key}: at most {MAX_MODEL_FOLDERS} folders"]
    problems: list[str] = []
    seen: list[str] = []
    for i, folder in enumerate(value):
        where = f"{key}[{i}]"
        if isinstance(folder, dict):
            entry_problems = _model_entry_problems(where, folder)
            if entry_problems:
                problems += entry_problems
                continue
            folder = folder["folder"]
        if not isinstance(folder, str) or not folder.strip():
            problems.append(f"{where}: must be a folder path, found {_kind(folder)}")
            continue
        absolute = bool(_DRIVE_PATH.match(folder)) or folder.startswith(("/", "\\\\"))
        if not absolute and "\\" in folder:
            problems.append(f"{where}: a relative path uses forward slashes")
            continue
        parts = [p for p in re.split(r"[\\/]+", folder) if p]
        if ".." in parts or "." in parts:
            problems.append(f"{where}: may not contain . or .. parts")
            continue
        if any(p.lower() == ".pbi" for p in parts):
            problems.append(f"{where}: may not be inside a .pbi folder (the data cache and local settings)")
            continue
        if not parts or not parts[-1].lower().endswith(MODEL_FOLDER_SUFFIX.lower()):
            problems.append(f"{where}: must be a PBIP semantic model folder, whose name ends in {MODEL_FOLDER_SUFFIX}")
            continue
        norm = "/".join(parts).lower()
        for other in seen:
            if norm == other:
                problems.append(f"{where}: listed twice")
            elif norm.startswith(other + "/") or other.startswith(norm + "/"):
                problems.append(f"{where}: is inside another listed folder, or holds one")
        seen.append(norm)
    return problems


DRAFT_KINDS = ("table", "column", "measure")                # Power BI items an AI may draft a description for (C6)
DRAFT_DBT_CHOICES = ("by_lineage", "off")

SUMMARIZE_CHOICES = ("none", "count", "distinctCount")     # summarize settings an ID or year column may have
SUMMARIZE_FLOOR = ("none",)                                 # Don't summarize always passes
NO_SOURCE_CHOICES = ("note", "fail")
PERSONAL_STORAGE_CHOICES = ("fail", "note")
DBT_LINK_CHOICES = ("by_name", "off")
MAX_REGEX = 300
MAX_PHRASES = 200


def _regex_list(may_be_empty: bool, what: str) -> Check:
    """A list of regular expressions (Python syntax), each compiled here so a broken one stops the file."""
    def check(key: str, value: Any, _: Project | None) -> list[str]:
        if not isinstance(value, list) or (not value and not may_be_empty):
            return [f"{key}: must be a {'' if may_be_empty else 'non-empty '}list of {what}, found {_kind(value)}"]
        if len(value) > MAX_PATTERNS:
            return [f"{key}: lists {len(value)} patterns; at most {MAX_PATTERNS}"]
        problems = []
        for i, pattern in enumerate(value):
            if not isinstance(pattern, str) or not pattern or len(pattern) > MAX_REGEX:
                problems.append(f"{key}[{i}]: must be a regular expression of 1 to {MAX_REGEX} characters")
                continue
            try:
                re.compile(pattern)
            except re.error as e:
                problems.append(f"{key}[{i}]: not a valid regular expression ({e})")
        return problems
    return check


def _phrases(key: str, value: Any, _: Project | None) -> list[str]:
    if not isinstance(value, list):
        return [f"{key}: must be a list of phrases ([] for none), found {_kind(value)}"]
    if len(value) > MAX_PHRASES:
        return [f"{key}: lists {len(value)} phrases; at most {MAX_PHRASES}"]
    return [f"{key}[{i}]: must be a phrase of 1 to 100 characters" for i, v in enumerate(value)
            if not isinstance(v, str) or not v.strip() or len(v) > 100]


# ---------------------------------------------------------------- Service rules (Connectors C3)

LABEL_ID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
MAX_LABELS = 1000
ROLE_LEVELS_FLOOR = ("confidential", "restricted")   # R-075 is about confidential models: these always need a role


def _label_map(key: str, value: Any, _: Project | None) -> list[str]:
    if not isinstance(value, dict):
        return [f"{key}: must be a map of Power BI label ID to level ({{}} for none), found {_kind(value)}"]
    if len(value) > MAX_LABELS:
        return [f"{key}: lists {len(value)} labels; at most {MAX_LABELS}"]
    problems, seen = [], set()
    for label, level in value.items():
        if not isinstance(label, str) or not LABEL_ID.fullmatch(label):
            problems.append(f"{key}: a label ID must be a GUID such as 00000000-0000-4000-8000-000000000801 "
                            "(one key not shown)")
            continue
        if label.lower() in seen:
            problems.append(f"{key}: label {label} is listed twice")
        seen.add(label.lower())
        problems += _level_problems(f"{key}.{label}", level)
    return problems


def _levels_needing_role(key: str, value: Any, _: Project | None) -> list[str]:
    if not isinstance(value, list):
        return [f"{key}: must be a list of levels, found {_kind(value)}"]
    problems = []
    for i, level in enumerate(value):
        problems += _level_problems(f"{key}[{i}]", level)
    if len(value) != len(set(map(str, value))):
        problems.append(f"{key}: lists a level more than once")
    missing = [lvl for lvl in ROLE_LEVELS_FLOOR if lvl not in value]
    if missing:
        problems.append(f"{key}: must include {' and '.join(ROLE_LEVELS_FLOOR)} (R-075: confidential models have a "
                        f"role); missing {', '.join(missing)}. To stop the rule, set enabled: false")
    return problems


def _member_types(key: str, value: Any, _: Project | None) -> list[str]:
    if not isinstance(value, list) or not value:
        return [f"{key}: must be a non-empty list of member types such as [Group], found {_kind(value)}"]
    problems = []
    for i, kind in enumerate(value):
        if not isinstance(kind, str) or not _WORD.fullmatch(kind):
            problems.append(f"{key}[{i}]: must be a member type word such as Group, found {_kind(kind)}")
        elif kind.lower() == "user":
            problems.append(f"{key}: can't allow User: R-076 says members are groups, not individuals. To stop the "
                            "rule, set enabled: false")
    words = [str(k).lower() for k in value]
    if len(words) != len(set(words)):
        problems.append(f"{key}: lists a member type more than once")
    return problems


IDENTITY_FUNCTIONS = ("USERPRINCIPALNAME", "USEROBJECTID", "USERNAME", "CUSTOMDATA")   # the DAX identity functions
OTHER_FUNCTION_CHOICES = ("fail", "note")
STATIC_FILTER_CHOICES = ("pass_with_note", "fail")
INDIVIDUAL_CHOICES = ("fail", "not_checked")
WORKSPACE_RIGHTS = ("Admin", "Member", "Contributor", "Viewer")                       # GroupUserAccessRight
BYPASS_RIGHTS_FLOOR = ("Admin", "Member", "Contributor")                              # Microsoft: these skip RLS
MODEL_RIGHTS = ("Read", "ReadWrite", "ReadReshare", "ReadWriteReshare", "ReadExplore", "ReadReshareExplore",
                "ReadWriteExplore", "ReadWriteReshareExplore")                         # DatasetUserAccessRight
MODEL_WRITE_FLOOR = tuple(r for r in MODEL_RIGHTS if "Write" in r)                    # Microsoft: Write skips RLS
MAX_OWNING_TEAMS = 500


def _one_of(choices: tuple[str, ...]) -> Check:
    def check(key: str, value: Any, _: Project | None) -> list[str]:
        if value in choices:
            return []
        return [f"{key}: must be one of {', '.join(choices)}, found {_shown_value(value) if isinstance(value, str) else _kind(value)}"]
    return check


def _words_from(known: tuple[str, ...], floor: tuple[str, ...], what: str, may_be_empty: bool,
                why: str = "Microsoft: they skip or define RLS") -> Check:
    """A list of words from a closed list, compared ignoring case, without repeats, holding at least `floor`."""
    def check(key: str, value: Any, _: Project | None) -> list[str]:
        if not isinstance(value, list) or (not value and not may_be_empty):
            return [f"{key}: must be a {'' if may_be_empty else 'non-empty '}list of {what}, found {_kind(value)}"]
        lowered = {k.lower(): k for k in known}
        problems = [f"{key}[{i}]: unknown {what[:-1] if what.endswith('s') else what} "
                    f"{_shown_value(v) if isinstance(v, str) else _kind(v)}; choose from {', '.join(known)}"
                    for i, v in enumerate(value) if not isinstance(v, str) or v.lower() not in lowered]
        words = [str(v).lower() for v in value]
        if len(words) != len(set(words)):
            problems.append(f"{key}: lists one more than once")
        missing = [f for f in floor if f.lower() not in words]
        if missing:
            problems.append(f"{key}: must include {', '.join(floor)} ({why}); missing {', '.join(missing)}")
        return problems
    return check


def _person_columns(key: str, value: Any, _: Project | None) -> list[str]:
    if not isinstance(value, str) or not value:
        return [f"{key}: must be a regular expression as text, found {_kind(value)}"]
    if len(value) > IDENTITY_PATTERN_MAX:
        return [f"{key}: longer than {IDENTITY_PATTERN_MAX} characters"]
    try:
        compiled = re.compile(value)
    except re.error as e:
        return [f"{key}: not a valid regular expression ({e})"]
    if compiled.fullmatch(""):
        return [f"{key}: matches an empty column name"]
    return []


def _owning_teams(key: str, value: Any, _: Project | None) -> list[str]:
    if not isinstance(value, list):
        return [f"{key}: must be a list of {{workspaces: [...], groups: [...]}} ([] for none), found {_kind(value)}"]
    if len(value) > MAX_OWNING_TEAMS:
        return [f"{key}: lists {len(value)} teams; at most {MAX_OWNING_TEAMS}"]
    problems = []
    for i, team in enumerate(value):
        where = f"{key}[{i}]"
        if not isinstance(team, dict) or set(team) != {"workspaces", "groups"}:
            problems.append(f"{where}: must have exactly workspaces and groups")
            continue
        for part in ("workspaces", "groups"):
            items = team[part]
            if not isinstance(items, list) or not items or not all(isinstance(t, str) and t.strip() for t in items):
                problems.append(f"{where}.{part}: must be a non-empty list of names")
    return problems


# ---------------------------------------------------------------- data sources and environments (Connectors C4a)

ENDORSEMENTS = ("Certified", "Promoted")                                                # Microsoft's endorsement values
ENDORSEMENTS_FLOOR = ("Certified",)
ENVIRONMENT_FIELDS = ("type", "server", "database", "host", "path")                  # source_key.FIELDS
ADDRESS_FIELDS = ("server", "database", "host", "path")
MAX_ENVIRONMENTS = 100
MAX_SOURCES = 500
MAX_PATTERN = 200
UNKNOWN_SOURCE_CHOICES = ("fail", "note")
NO_SOURCES_CHOICES = ("not_checked", "pass_with_note")


def _only_wildcards(text: str) -> bool:
    return not text.replace("*", "").replace("?", "").strip()


def _environments(key: str, value: Any, _: Project | None) -> list[str]:
    if not isinstance(value, list):
        return [f"{key}: must be a list of {{name: ..., sources: [...]}} ([] for no map), found {_kind(value)}"]
    if len(value) > MAX_ENVIRONMENTS:
        return [f"{key}: lists {len(value)} environments; at most {MAX_ENVIRONMENTS}"]
    problems, names, total = [], set(), 0
    for i, env in enumerate(value):
        where = f"{key}[{i}]"
        if not isinstance(env, dict) or set(env) != {"name", "sources"}:
            problems.append(f"{where}: must have exactly name and sources")
            continue
        name = env["name"]
        if not isinstance(name, str) or not _WORD.fullmatch(name):
            problems.append(f"{where}.name: must be a plain word (letters, digits and _), found {_kind(name)}")
        elif name.lower() in names:
            problems.append(f"{where}.name: {name} is listed twice")
        else:
            names.add(name.lower())
        sources = env["sources"]
        if not isinstance(sources, list) or not sources:
            problems.append(f"{where}.sources: must be a non-empty list of sources")
            continue
        total += len(sources)
        for j, source in enumerate(sources):
            at = f"{where}.sources[{j}]"
            if not isinstance(source, dict) or not source:
                problems.append(f"{at}: must be a map of {', '.join(ENVIRONMENT_FIELDS)}")
                continue
            extra = sorted(str(k) for k in source if k not in ENVIRONMENT_FIELDS)
            if extra:
                problems.append(f"{at}: unknown key {', '.join(extra)}; choose from {', '.join(ENVIRONMENT_FIELDS)}")
            for field, pattern in source.items():
                if field in ENVIRONMENT_FIELDS and (not isinstance(pattern, str) or not pattern.strip()
                                                    or len(pattern) > MAX_PATTERN):
                    problems.append(f"{at}.{field}: must be a pattern of 1 to {MAX_PATTERN} characters")
            if not any(f in source for f in ADDRESS_FIELDS):
                problems.append(f"{at}: must give at least one of {', '.join(ADDRESS_FIELDS)} (type alone would match "
                                "every source of that type)")
    if total > MAX_SOURCES:
        problems.append(f"{key}: lists {total} sources; at most {MAX_SOURCES}")
    return problems


def _production(key: str, value: Any, _: Project | None) -> list[str]:
    if not isinstance(value, list) or not value:
        return [f"{key}: must be a non-empty list of environment names, found {_kind(value)}"]
    problems = [f"{key}[{i}]: must be a plain word, found {_kind(v)}" for i, v in enumerate(value)
                if not isinstance(v, str) or not _WORD.fullmatch(v)]
    words = [str(v).lower() for v in value]
    if len(words) != len(set(words)):
        problems.append(f"{key}: lists one more than once")
    return problems


def _connections_block(key: str, value: dict, _: Project | None) -> list[str]:
    """Across keys: every production name is an environment in the map (when there is a map), and no production
    source is so loose that it marks everything production."""
    envs = value.get("environments")
    production = value.get("production")
    if not isinstance(envs, list) or not isinstance(production, list) or not envs:
        return []
    known = {str(e.get("name")).lower(): e for e in envs if isinstance(e, dict)}
    problems = [f"{key}.production: {p} isn't an environment in {key}.environments"
                for p in production if isinstance(p, str) and p.lower() not in known]
    for p in production:
        env = known.get(str(p).lower())
        for j, source in enumerate((env or {}).get("sources") or []):
            if not isinstance(source, dict):
                continue
            pinned = [f for f in ("server", "host", "path")
                      if isinstance(source.get(f), str) and not _only_wildcards(source[f])]
            if not pinned:
                problems.append(f"{key}.environments ({p}).sources[{j}]: a production source must name a server, host "
                                "or path that isn't only * and ? (it would mark every source production)")
    return problems


# ---------------------------------------------------------------- workspace and report rules (Connectors C4a)

VIEWER_CHOICES = ("groups", "owning_team", "anyone")
SAME_WORKSPACE_CHOICES = ("note", "fail")
LABEL_LEVELS_FLOOR = ("confidential", "restricted")   # R-082: reports on confidential models always need a label
MAX_PATTERNS = 200


def _patterns(may_be_empty: bool, wildcards_alone: bool, what: str) -> Check:
    """A list of name patterns (* and ?, ignoring case). wildcards_alone: whether a pattern made only of * and ? is
    allowed (it matches every name: stricter for required_in, a quiet switch-off for naming)."""
    def check(key: str, value: Any, _: Project | None) -> list[str]:
        if not isinstance(value, list) or (not value and not may_be_empty):
            return [f"{key}: must be a {'' if may_be_empty else 'non-empty '}list of {what}, found {_kind(value)}"]
        if len(value) > MAX_PATTERNS:
            return [f"{key}: lists {len(value)} patterns; at most {MAX_PATTERNS}"]
        problems = []
        for i, pattern in enumerate(value):
            if not isinstance(pattern, str) or not pattern.strip() or len(pattern) > MAX_PATTERN:
                problems.append(f"{key}[{i}]: must be a pattern of 1 to {MAX_PATTERN} characters")
            elif not wildcards_alone and _only_wildcards(pattern):
                problems.append(f"{key}[{i}]: a pattern of only * and ? matches every name (to switch the rule off, "
                                "set its enabled to false)")
        return problems
    return check


# ---------------------------------------------------------------- tenant settings rules (Connectors C4b, commit 2)

TENANT_SETTING_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.\-]{0,127}")     # tenant_capture.SETTING_WORD
TENANT_SCOPES = ("whole_organization", "specific_groups", "any")          # tenant_rules.SCOPES
TENANT_EXCLUDED = ("allowed", "not_allowed")
TENANT_DELEGATION = ("capacity", "domain", "workspace")
TENANT_CHANGE_CHOICES = ("note", "fail")
MAX_TENANT_EXPECTED = 500


def _tenant_expected(key: str, value: Any, _: Project | None) -> list[str]:
    """service_rules.tenant_settings.expected: what the organization expects of named tenant settings (R-083)."""
    if not isinstance(value, list):
        return [f"{key}: must be a list of {{setting: ..., enabled: ...}} ([] = nothing to check), found {_kind(value)}"]
    if len(value) > MAX_TENANT_EXPECTED:
        return [f"{key}: lists {len(value)} settings; at most {MAX_TENANT_EXPECTED}"]
    problems, seen = [], set()
    allowed = ("setting", "enabled", "scope", "excluded_groups", "delegation")
    for i, entry in enumerate(value):
        where = f"{key}[{i}]"
        if not isinstance(entry, dict):
            problems.append(f"{where}: must be a map with setting and enabled, found {_kind(entry)}")
            continue
        extra = sorted(str(k) for k in entry if k not in allowed)
        if extra:
            problems.append(f"{where}: unknown key {', '.join(extra)}; choose from {', '.join(allowed)}")
        for needed in ("setting", "enabled"):
            if needed not in entry:
                problems.append(f"{where}.{needed}: missing")
        name = entry.get("setting")
        if "setting" in entry:
            if not isinstance(name, str) or not TENANT_SETTING_NAME.fullmatch(name):
                problems.append(f"{where}.setting: must be Microsoft's settingName, a plain word, found {_kind(name)}")
            elif name.lower() in seen:
                problems.append(f"{where}.setting: {name} is listed twice")
            else:
                seen.add(name.lower())
        enabled = entry.get("enabled")
        if "enabled" in entry and not isinstance(enabled, bool):
            problems.append(f"{where}.enabled: must be true or false, found {_kind(enabled)}")
        for field, choices in (("scope", TENANT_SCOPES), ("excluded_groups", TENANT_EXCLUDED)):
            if field not in entry:
                continue
            if enabled is False:
                problems.append(f"{where}.{field}: only goes with enabled: true (a setting expected off has no scope)")
            elif entry[field] not in choices:
                shown = _shown_value(entry[field]) if isinstance(entry[field], str) else _kind(entry[field])
                problems.append(f"{where}.{field}: must be one of {', '.join(choices)}, found {shown}")
        if "delegation" in entry:
            d = entry["delegation"]
            if not isinstance(d, dict) or not d:
                problems.append(f"{where}.delegation: must be a map of {', '.join(TENANT_DELEGATION)} to true or false")
                continue
            for k, v in d.items():
                if k not in TENANT_DELEGATION:
                    problems.append(f"{where}.delegation: unknown key {k}; choose from {', '.join(TENANT_DELEGATION)}")
                elif not isinstance(v, bool):
                    problems.append(f"{where}.delegation.{k}: must be true or false, found {_kind(v)}")
    return problems


# ---------------------------------------------------------------- the rest of the capture's rules (C4b, commit 3)

NO_PATTERN_CHOICES = ("fail", "note")


def _name_patterns(key: str, value: Any, project: Project | None) -> list[str]:
    """service_rules.connections.names.patterns: environment -> connection name patterns ({} = nothing to check)."""
    if not isinstance(value, dict):
        return [f"{key}: must be a map of environment -> list of name patterns ({{}} = nothing to check), found "
                f"{_kind(value)}"]
    problems = []
    each = _patterns(False, False, "name patterns")
    for env, patterns in value.items():
        if not isinstance(env, str) or not env.strip():
            problems.append(f"{key}: an environment name must be text")
            continue
        problems += each(f"{key}.{env}", patterns, project)
    return problems


RECORDED = "recorded only"

# Rules across one block's keys, run after each key's own rule: {block name: check(block name, value, project)}.
BLOCK_RULES: dict[str, Callable[[str, dict, Project | None], list[str]]] = {}


# ---------------------------------------------------------------- lineage (lineage step L1, R-051)

LINEAGE_READERS = ("none", "sqlserver", "snowflake")        # warehouse readers (L2)
_READ_KEYS = {"from", "recorded", "address", "databases", "secret", "max_rows", "max_age_hours"}
READ_KEYS = {"sqlserver": _READ_KEYS | {"max_procedures"}, "snowflake": _READ_KEYS | {"through", "warehouse", "role", "history_days"}}
_SNOWFLAKE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_$]{0,127}")
_ENV_NAME = re.compile(r"COUNTERSIGN_WH_[A-Z0-9_]{1,40}")
_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*")
ADDRESS_PATTERN_FIELDS = ("type", "server", "database", "host", "path")
DECLARED_FIELDS = ADDRESS_PATTERN_FIELDS + ("warehouse", "schema", "table", "stage", "loaded_file")
_SHORT_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_UNC = re.compile(r"^(?:\\\\|//)([^\\/]+)(.*)$", re.S)
MAX_LINEAGE_ENTRIES = 500
_GUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


def lineage_pattern(entry: dict) -> dict:
    """One set of patterns as source_key.matches reads them: a path given as a share (\\\\server\\folder\\*) becomes the
    share's host and the path on it."""
    out = dict(entry)
    if isinstance(out.get("path"), str):
        share = _UNC.match(out["path"])
        if share:
            out.setdefault("host", share.group(1))
            out["path"] = share.group(2) or "*"
        out["path"] = out["path"].replace("\\", "/")
    return out


def _entries(key: str, value: Any, needed: set[str], optional: set[str] = frozenset()) -> tuple[list[tuple[str, dict]], list[str]]:
    """The entries of a list of maps that have the right keys, and the problems with the others."""
    if not isinstance(value, list):
        return [], [f"{key}: must be a list ([] for none), found {_kind(value)}"]
    if len(value) > MAX_LINEAGE_ENTRIES:
        return [], [f"{key}: lists {len(value)}; at most {MAX_LINEAGE_ENTRIES}"]
    good, problems = [], []
    for i, entry in enumerate(value):
        where = f"{key}[{i}]"
        if not isinstance(entry, dict):
            problems.append(f"{where}: must be a map with {', '.join(sorted(needed))}")
            continue
        missing, extra = sorted(needed - set(entry)), sorted(str(k) for k in set(entry) - needed - set(optional))
        if missing:
            problems.append(f"{where}: missing {', '.join(missing)}")
        if extra:
            problems.append(f"{where}: unknown key {', '.join(extra)}")
        if not missing and not extra:
            good.append((where, entry))
    return good, problems


def _short_text(where: str, value: Any) -> list[str]:
    if isinstance(value, str) and value.strip() and len(value) <= 80 and "\n" not in value:
        return []
    return [f"{where}: must be text of 1 to 80 characters on one line, found {_kind(value)}"]


def _short_name(where: str, value: Any, seen: set[str]) -> list[str]:
    if not isinstance(value, str) or not _SHORT_NAME.fullmatch(value):
        return [f"{where}: must be a short name (lowercase letters, digits and -), found {_kind(value)}"]
    if value in seen:
        return [f"{where}: {value} is listed twice"]
    seen.add(value)
    return []


def _pattern_map(where: str, value: Any, fields: tuple[str, ...], needs: tuple[str, ...]) -> list[str]:
    """A map of patterns (* and ? wildcards). At least one of `needs` must be there and not only wildcards, so one line can't
    match everything."""
    if not isinstance(value, dict) or not value:
        return [f"{where}: must be a map of {', '.join(fields)}"]
    problems = [f"{where}: unknown key {k}; choose from {', '.join(fields)}" for k in value if k not in fields]
    problems += [f"{where}.{k}: must be a pattern of 1 to {MAX_PATTERN} characters" for k, v in value.items()
                 if k in fields and (not isinstance(v, str) or not v.strip() or len(v) > MAX_PATTERN)]
    if not problems and not any(k in value and not _only_wildcards(value[k]) for k in needs):
        problems.append(f"{where}: must give at least one of {', '.join(needs)} that isn't only * and ?")
    return problems


def _record_file(where: str, value: Any, suffixes: tuple[str, ...]) -> list[str]:
    """A JSON file inside the project folder: relative, forward slashes, no .., never in .pbi/ or scans/."""
    if not isinstance(value, str) or not value.strip():
        return [f"{where}: must be a file in the project folder, found {_kind(value)}"]
    parts = value.split("/")
    if "\\" in value or value.startswith("/") or _DRIVE_PATH.match(value) or any(p in ("", ".", "..") for p in parts):
        return [f"{where}: must be a relative path with forward slashes and no . or .. parts"]
    if any(p.lower() in (".pbi", "scans", ".git") for p in parts):
        return [f"{where}: may not be inside .pbi, scans or .git"]
    if not value.lower().endswith(suffixes):
        return [f"{where}: must end in {' or '.join(suffixes)}"]
    return []


def _extra_folders(key: str, value: Any, project: Project | None) -> list[str]:
    problems = [f"{key}[{i}]: must be a folder path (a level or an owner goes in model_source.folders)"
                for i, v in enumerate(value) if isinstance(v, dict)] if isinstance(value, list) else []
    return problems or _model_folders(key, value, project)


def _warehouse_read(where: str, reader: str, value: Any) -> list[str]:
    """How one warehouse is read (L2). A message never repeats a value: a secret or a real address may have been typed here."""
    if not isinstance(value, dict):
        return [f"{where}: must be a map with {', '.join(sorted(READ_KEYS[reader]))}, because reader is {reader}"]
    missing, extra = sorted(READ_KEYS[reader] - set(value)), sorted(str(k) for k in set(value) - READ_KEYS[reader])
    if missing or extra:
        return ([f"{where}: missing {', '.join(missing)}"] if missing else []) + (
            [f"{where}: has {len(extra)} key{'' if len(extra) == 1 else 's'} it doesn't know; it takes "
             f"{', '.join(sorted(READ_KEYS[reader]))}"] if extra else [])
    problems = []
    if value["from"] not in ("recorded", "saved"):
        problems.append(f"{where}.from: must be recorded (made-up answers in a folder) or saved (the newest read in scans/warehouse/)")
    if value["recorded"] is not None:
        problems += _record_file(f"{where}.recorded", f"{value['recorded']}/answers.json" if isinstance(value["recorded"], str)
                                 and value["recorded"].strip() else None, (".json",))
    elif value["from"] == "recorded":
        problems.append(f"{where}.recorded: must be the folder that holds answers.json, because from is recorded")
    address = value["address"]
    if address is not None and (not isinstance(address, str) or len(address) > 253 or not _HOST.fullmatch(address)):
        problems.append(f"{where}.address: must be null or one exact host name: no wildcard, port, path or https://")
    names = value["databases"]
    if not isinstance(names, list) or not names or not all(
            isinstance(n, str) and n.strip() == n and 0 < len(n) <= 128 and not set(n) & set("*?\n") for n in names):
        problems.append(f"{where}.databases: must list at least one database by its exact name, the main one first")
    elif len({n.lower() for n in names}) < len(names):
        problems.append(f"{where}.databases: one is listed twice")
    secret = value["secret"]
    if secret is not None and (not isinstance(secret, str) or not _ENV_NAME.fullmatch(secret)):
        problems.append(f"{where}.secret: must be null or the NAME of a key in .env that starts with COUNTERSIGN_WH_, never the "
                        "secret itself")
    if reader == "snowflake":
        if value["through"] not in ("views", "account_usage"):
            problems.append(f"{where}.through: must be views (the admin's own, which hold no query text) or account_usage")
        for name in ("warehouse", "role"):
            if value[name] is not None and (not isinstance(value[name], str) or not _SNOWFLAKE_NAME.fullmatch(value[name])):
                problems.append(f"{where}.{name}: must be null or one plain Snowflake name")
    for name, low, high in (("max_rows", 1000, 1_000_000), ("max_procedures", 1, 100_000), ("max_age_hours", 1, 8760),
                            ("history_days", 1, 365)):
        if name not in value:
            continue
        problems += _whole_number(low, high)(f"{where}.{name}", value[name], None)
    return problems


def _warehouses(key: str, value: Any, _: Project | None) -> list[str]:
    good, problems = _entries(key, value, {"name", "label", "reader", "sources", "dbt_manifest", "load_records",
                                           "export_records"}, {"read"})
    names: set[str] = set()
    for where, w in good:
        problems += _short_name(f"{where}.name", w["name"], names) + _short_text(f"{where}.label", w["label"])
        if w["reader"] not in LINEAGE_READERS:
            problems.append(f"{where}.reader: must be {' or '.join(LINEAGE_READERS)} (reading another warehouse "
                            f"isn't built yet), found {_kind(w['reader'])}")
        elif w["reader"] == "none":
            if "read" in w:
                problems.append(f"{where}.read: goes only with a reader; reader is none")
        else:
            problems += _warehouse_read(f"{where}.read", w["reader"], w.get("read"))
        if not isinstance(w["sources"], list):
            problems.append(f"{where}.sources: must be a list ([]: reached only through records)")
        else:
            for j, s in enumerate(w["sources"]):
                problems += _pattern_map(f"{where}.sources[{j}]", s, ADDRESS_PATTERN_FIELDS, ("server", "database", "host"))
        if w["dbt_manifest"] is not None:
            problems += _record_file(f"{where}.dbt_manifest", w["dbt_manifest"], (".json",))
        loads, more = _entries(f"{where}.load_records", w["load_records"], {"file", "fields"}, {"table_from"})
        problems += more
        for at, load in loads:
            problems += _record_file(f"{at}.file", load["file"], (".jsonl",))
            fields = load["fields"]
            if (not isinstance(fields, dict) or not {"table", "file"} <= set(fields) <= {"table", "file", "at"}
                    or not all(isinstance(v, str) and v.strip() for v in fields.values())):
                problems.append(f"{at}.fields: must say which field holds the table and the file, and optionally at (the time)")
            made = load.get("table_from", {})
            if not isinstance(made, dict) or not all(
                    isinstance(k, str) and isinstance(v, dict) and v and all(isinstance(t, str) and "." in t for t in v.values())
                    for k, v in made.items()):
                problems.append(f"{at}.table_from: must be a map from a field to its values and the schema.table each one means")
        if not isinstance(w["export_records"], list):
            problems.append(f"{where}.export_records: must be a list ([] for none)")
        else:
            for j, f in enumerate(w["export_records"]):
                problems += _record_file(f"{where}.export_records[{j}]", f, (".json",))
    return problems


def _declared_sources(key: str, value: Any, _: Project | None) -> list[str]:
    good, problems = _entries(key, value, {"id", "label", "kind", "owner", "matches"})
    ids: set[str] = set()
    for where, d in good:
        problems += _short_name(f"{where}.id", d["id"], ids)
        for name in ("label", "kind", "owner"):
            problems += _short_text(f"{where}.{name}", d[name])
        if not isinstance(d["matches"], list) or not d["matches"]:
            problems.append(f"{where}.matches: must be a non-empty list")
            continue
        for j, m in enumerate(d["matches"]):
            problems += _pattern_map(f"{where}.matches[{j}]", m, DECLARED_FIELDS,
                                     ("server", "database", "host", "path", "warehouse", "stage", "loaded_file"))
    return problems


def _source_labels(key: str, value: Any, _: Project | None) -> list[str]:
    good, problems = _entries(key, value, {"label"}, set(ADDRESS_PATTERN_FIELDS))
    for where, entry in good:
        problems += _short_text(f"{where}.label", entry["label"])
        kinds = entry.get("type", [])
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if not isinstance(kinds, list) or not all(isinstance(k, str) and k.strip() for k in kinds):
            problems.append(f"{where}.type: must be a source type or a list of them")
        rest = {k: v for k, v in entry.items() if k not in ("label", "type")}
        if rest:
            problems += _pattern_map(where, rest, ADDRESS_PATTERN_FIELDS[1:], ADDRESS_PATTERN_FIELDS[1:])
        elif not kinds:
            problems.append(f"{where}: must say which sources it names: a type, or a server, database, host or path")
    return problems


def _lineage_owners(key: str, value: Any, _: Project | None) -> list[str]:
    good, problems = _entries(key, value, {"match", "owner"})
    for where, entry in good:
        problems += _short_text(f"{where}.owner", entry["owner"])
        if not isinstance(entry["match"], str) or _only_wildcards(entry["match"]) or len(entry["match"]) > MAX_PATTERN:
            problems.append(f"{where}.match: must be a lineage key or a pattern of one, for example pbi:sales")
    return problems


def _report_folders(key: str, value: Any, _: Project | None) -> list[str]:
    """PBIP report folders (*.Report), as model_source.folders are written: relative with forward slashes, or absolute."""
    if not isinstance(value, list) or len(value) > MAX_MODEL_FOLDERS:
        return [f"{key}: must be a list of at most {MAX_MODEL_FOLDERS} *.Report folders ([] for none)"]
    problems, seen = [], set()
    for i, folder in enumerate(value):
        where = f"{key}[{i}]"
        if not isinstance(folder, str) or not folder.strip():
            problems.append(f"{where}: must be a folder path, found {_kind(folder)}")
            continue
        absolute = bool(_DRIVE_PATH.match(folder)) or folder.startswith(("/", "\\\\"))
        parts = [p for p in re.split(r"[\\/]+", folder) if p]
        if not absolute and "\\" in folder:
            problems.append(f"{where}: a relative path uses forward slashes")
        elif ".." in parts or "." in parts or any(p.lower() == ".pbi" for p in parts):
            problems.append(f"{where}: may not contain ., .. or .pbi parts")
        elif not parts or not parts[-1].lower().endswith(".report"):
            problems.append(f"{where}: must be a PBIP report folder, whose name ends in .Report")
        elif "/".join(parts).lower() in seen:
            problems.append(f"{where}: listed twice")
        seen.add("/".join(parts).lower())
    return problems


def _consumers(key: str, value: Any, _: Project | None) -> list[str]:
    good, problems = _entries(key, value, {"id", "name", "kind", "uses", "owner", "models"})
    ids: set[str] = set()
    for where, c in good:
        problems += _short_name(f"{where}.id", c["id"], ids)
        for name in ("name", "kind", "owner"):
            problems += _short_text(f"{where}.{name}", c[name])
        if c["uses"] not in ("data", "metadata"):
            problems.append(f"{where}.uses: must be data or metadata, found {_kind(c['uses'])}")
        if not isinstance(c["models"], list) or not c["models"] or not all(
                isinstance(m, str) and len(m) <= MAX_PATTERN and not _only_wildcards(m) for m in c["models"]):
            problems.append(f"{where}.models: must list the models it uses, for example [\"pbi:sales\"]")
    return problems


def _same_model(key: str, value: Any, _: Project | None) -> list[str]:
    good, problems = _entries(key, value, {"folder", "model_id"})
    for where, entry in good:
        if not isinstance(entry["folder"], str) or not entry["folder"].lower().endswith(MODEL_FOLDER_SUFFIX.lower()):
            problems.append(f"{where}.folder: must be one of the model folders in settings")
        if not isinstance(entry["model_id"], str) or not _GUID.fullmatch(entry["model_id"]):
            problems.append(f"{where}.model_id: must be the model's ID in the Power BI Service")
    return problems


def _lineage_block(key: str, value: dict, project: Project | None) -> list[str]:
    """Owners and labels are teams and roles. One that names a listed signer, or has a person inside it by the identity
    patterns, is refused: lineage is shown to people who shouldn't be handed names. The message never repeats it."""
    if project is None:
        return []
    from .service_scan import identity_patterns_for
    texts = [(f"{key}.{part}[{i}].{name}", entry[name])
             for part, names in (("warehouses", ("name", "label")), ("declared_sources", ("id", "label", "kind", "owner")),
                                 ("labels", ("label",)), ("owners", ("owner",)),
                                 ("consumers", ("id", "name", "kind", "owner")))
             for i, entry in enumerate(value.get(part) if isinstance(value.get(part), list) else [])
             for name in names if isinstance(entry, dict) and isinstance(entry.get(name), str)]
    for i, entry in enumerate(value.get("warehouses") if isinstance(value.get("warehouses"), list) else []):
        read = entry.get("read") if isinstance(entry, dict) else None
        names = read.get("databases") if isinstance(read, dict) else None
        texts += [(f"{key}.warehouses[{i}].read.databases[{j}]", n) for j, n in enumerate(names if isinstance(names, list) else [])
                  if isinstance(n, str)]
        texts += [(f"{key}.warehouses[{i}].read.{name}", read[name]) for name in ("warehouse", "role")
                  if isinstance(read, dict) and isinstance(read.get(name), str)]
    try:
        patterns = identity_patterns_for(project)
    except SettingsError:
        return []                                            # that setting's own problem is reported where it is
    people: list[str] = []
    try:
        listed = (yaml.safe_load(project.signers.read_text(encoding="utf-8")) or {}).get("signers") or {}
        people = [str(p).lower() for sid, s in listed.items() for p in (sid, s.get("name"), s.get("email")) if p]
    except (OSError, yaml.YAMLError, AttributeError):
        pass                                                 # a broken signers.yml stops signing, with its own message
    return [f"{where}: names a person; use a team or role" for where, text in texts
            if patterns.found_in(text) or any(p in text.lower() for p in people)]


def _per_model_toggle(feature: str) -> dict:
    return {"default": Leaf(_toggle_off(feature), "not built: must stay false"),
            "per_model": Leaf(_per_model_empty(feature), "not built: must stay {}")}


SHAPE: dict = {
    "settings_version": Leaf(_version, "the shape of this file"),
    "files": {
        "signers": Leaf(_file(lambda p: p.signers), "fixed path for now"),
        "ai_policy": Leaf(_file(lambda p: p.ai_policy), "fixed path for now"),
        "rubric": Leaf(_file(lambda p: p.rubric), "fixed path for now"),
    },
    "adapters": {
        "identity": Leaf(_adapter("identity"), "built; read from step 4"),
        "ledger_store": Leaf(_adapter("ledger_store"), "built; read from step 5"),
        "ai_providers": Leaf(_ai_providers, "built; enforced by the AI gateway (not agents over MCP)"),
        "semantic_model_platform": Leaf(_adapter("semantic_model_platform"), "only dbt is built"),
        "governance_catalog": Leaf(_adapter("governance_catalog"), "built: none, fixture (the made-up catalog in "
                                                                   "fixtures/catalog/, no network; C8a), openmetadata "
                                                                   "(the owner's local OpenMetadata, read by hand only; "
                                                                   "C8b); read only"),
        "source_systems": Leaf(_source_systems, "not built: must stay []"),
        "service_scanner": Leaf(_adapter("service_scanner"), "built: none, fixture, powerbi_admin_api; read by scan_service.py"),
        "model_source": Leaf(_adapter("model_source"), "built: none, pbip_folder (Power BI model files on disk, read "
                                                       "only, no network); read by scan_model.py"),
    },
    "signing": {
        "allowed_roles": Leaf(_allowed_roles, "built; read by signing from step 4"),
        "bulk": {
            "enabled": Leaf(_flag, "built; sign.py sign --batch (R-093)"),
            "roles": Leaf(_bulk_roles, "built; who may sign in bulk"),
            "max_items": Leaf(_whole_number(2, 1000), "built; the largest batch"),
        },
    },
    "sensitivity": {
        "max_sensitivity_sent": Leaf(_ceiling_level, "built; read by the AI gateway: ceiling for model providers"),
        "unclassified_as": Leaf(_unclassified, "built; read by the AI gateway: confidential or restricted only"),
        "user_input_as": Leaf(_any_level, "built; read by the AI gateway: level of text people type"),
        "sample_values_allowed_for": Leaf(_sample_levels, "built; read by the AI gateway: [] or [public] only"),
        "public_only_providers": Leaf(_public_only, "built; read by the AI gateway: always includes gemini"),
        "audience_ceilings": Leaf(_audience_ceilings, "built; read by the AI gateway: ceiling per audience"),
    },
    "service_scan": {
        "lineage": Leaf(_flag, "built; asked of the Service scan"),
        "datasource_details": Leaf(_flag, "built; asked of the Service scan (confidential)"),
        "dataset_schema": Leaf(_flag, "built; asked of the Service scan"),
        "dataset_expressions": Leaf(_flag, "built; asked of the Service scan (confidential, RLS filters restricted)"),
        "artifact_users": Leaf(_flag, "built; asked of the Service scan (restricted: never sent to AI)"),
        "exclude_personal_workspaces": Leaf(_flag, "built; which workspaces the Service scan lists"),
        "exclude_inactive_workspaces": Leaf(_flag, "built; which workspaces the Service scan lists"),
        "keep_runs": Leaf(_keep_runs, "built; saved Service scans kept in scans/service/"),
        "poll_seconds": Leaf(_whole_number(30, 60), "built; seconds between scan status checks (Microsoft: 30 to 60)"),
        "batch_minutes": Leaf(_whole_number(5, 120), "built; a batch not Succeeded after this long is failed"),
        "scans_in_flight": Leaf(_whole_number(1, 16), "built; batches scanning at once (Microsoft's cap is 16)"),
        "full_scan_every_hours": Leaf(_whole_number(1, 720), "built; a changed-only run becomes a full scan when the "
                                      "last full scan is this old (720 hours: Microsoft's 30-day modifiedSince limit)"),
        "identity_patterns": Leaf(_identity_patterns, "built; added to the built-in identity patterns ("
                                  + ", ".join(IDENTITY_PATTERNS_BUILT_IN) + "), which are always on"),
    },
    "model_source": {
        "folders": Leaf(_model_folders, "built; the *.SemanticModel folders scan_model.py reads (C5); an entry may also set " "the model's sensitivity, lowered_because and owner (C6)"),
        "max_file_kb": Leaf(_whole_number(16, 10240), "built; a bigger model file isn't read: not checked"),
        "keep_runs": Leaf(_keep_runs, "built; saved model check results kept in scans/model/ (git-ignored)"),
    },
    "model_checks": {
        "descriptions": {
            "enabled": Leaf(_flag, "built; model.table/column/measure.description (R-047); off shows not checked"),
            "hidden_columns_need_description": Leaf(_flag, "built; whether hidden columns and tables need one"),
            "vague": {
                "phrases": Leaf(_phrases, "built; a description that is only one of these says nothing: fails"),
                "same_as_name": Leaf(_one_of(("fail", "note")), "built; a description that only repeats the name: "
                                                                "fail or note"),
            },
        },
        "supporting_measures": {
            "hidden": Leaf(_flag, "built; a hidden measure is a supporting measure (R-057)"),
            "display_folders": Leaf(_patterns(True, False, "display folder patterns"),
                                    "built; folders whose measures are supporting ([] = none)"),
            "supporting_min_length": Leaf(_whole_number(1, 500), "built; a supporting measure needs only a description "
                                                                 "this long"),
        },
        "id_columns": {
            "enabled": Leaf(_flag, "built; model.id_columns.summarize (R-074); off shows not checked"),
            "name_patterns": Leaf(_regex_list(True, "regular expressions"), "built; ID column names"),
            "year_patterns": Leaf(_regex_list(True, "regular expressions"), "built; year column names, checked the "
                                                                            "same way and named year columns ([] = none)"),
            "relationship_columns": Leaf(_flag, "built; a column at either end of a relationship is an ID column"),
            "summarize_allowed": Leaf(_words_from(SUMMARIZE_CHOICES, SUMMARIZE_FLOOR, "summarize settings", False,
                                                  "Don't summarize always passes"),
                                      "built; what passes: always none; may add count, distinctCount"),
        },
        "lineage": {
            "enabled": Leaf(_flag, "built; model.table.source (R-051, first phase); off shows not checked"),
            "no_source": Leaf(_one_of(NO_SOURCE_CHOICES), "built; calculated tables and entered data: note or fail"),
            "personal_storage": Leaf(_one_of(PERSONAL_STORAGE_CHOICES), "built; a source with a person inside its "
                                                                        "path: fail or note"),
            "dbt_link": Leaf(_one_of(DBT_LINK_CHOICES), "built; link a traced source to a dbt model of the same name"),
            "max_reference_depth": Leaf(_whole_number(1, 10), "built; how far references to other queries are followed"),
        },
    },
    "lineage": {
        "enabled": Leaf(_flag, "built; model.table.lineage (R-051): every table traced to its sources; off shows not checked"),
        "max_hops": Leaf(_whole_number(1, 100), "built; a branch with more steps back than this can't be checked"),
        "keep_runs": Leaf(_keep_runs, "built; saved graphs kept in scans/lineage/, and reads of each warehouse in scans/warehouse/ (git-ignored)"),
        "extra_folders": Leaf(_extra_folders, "built; model folders traced here but left out of the other model checks"),
        "report_folders": Leaf(_report_folders, "built; report files on disk: the fields each page uses, never a filter's value"),
        "same_model": Leaf(_same_model, "built; a model folder and the Service model it is published as; never joined by name"),
        "warehouses": Leaf(_warehouses, "built; each warehouse, how a source is recognized as it, and its records"),
        "declared_sources": Leaf(_declared_sources, "built; sources with no record behind them, each with an owning team"),
        "labels": Leaf(_source_labels, "built; your words for kinds of source; the first match wins"),
        "owners": Leaf(_lineage_owners, "built; the team or role to ask about a model or table; the first match wins"),
        "consumers": Leaf(_consumers, "built; what uses a model that Countersign can't see, each with an owning team"),
    },
    "model_drafting": {
        "enabled": Leaf(_flag, "built; AI drafts of Power BI descriptions (C6, draft_model.py); false: nothing is drafted"),
        "kinds": Leaf(_words_from(DRAFT_KINDS, (), "item kinds", False), "built; which items may be drafted"),
        "requests_per_minute": Leaf(_whole_number(1, 60), "built; draft_model.py waits between requests"),
        "max_items_per_request": Leaf(_whole_number(1, 50), "built; a table's items are split into requests this size"),
        "max_requests_per_run": Leaf(_whole_number(1, 1000), "built; one run stops after this many requests"),
        "neighbour_names": Leaf(_whole_number(0, 200), "built; names of other columns and measures sent with a table"),
        "evidence": {
            "dbt": Leaf(_one_of(DRAFT_DBT_CHOICES), "built; dbt descriptions reached through lineage are evidence"),
            "same_model_descriptions": Leaf(_flag, "built; good descriptions elsewhere in the model are evidence"),
            "reference_documents": Leaf(_flag, "built; passages from reference/ are evidence"),
        },
        "description": {
            "max_chars": Leaf(_whole_number(100, 2000), "built; a longer draft fails its check"),
            "first_sentence_max_chars": Leaf(_whole_number(50, 2000), "built; a longer first sentence is a warning "
                                                                      "(Copilot reads the first 200 characters)"),
        },
    },
    "model_writeback": {
        "enabled": Leaf(_flag, "built; writing signed descriptions into model files (C7, apply_model.py); false: dry runs only"),
        "keep_backups": Leaf(_whole_number(1, 1000), "built; backups kept per model in backups/model/ (git-ignored)"),
    },
    "tenant_capture": {
        "tenant_settings": Leaf(_flag, "built; asked of the tenant capture (C4b): tenant settings (groups restricted)"),
        "connections": Leaf(_flag, "built; asked of the tenant capture: connections shared with the scanner"),
        "gateways": Leaf(_flag, "built; asked of the tenant capture: gateways shared with the scanner"),
        "capacities": Leaf(_flag, "built; asked of the tenant capture: capacities (admins restricted)"),
        "pipelines": Leaf(_flag, "built; asked of the tenant capture: deployment pipelines (users restricted)"),
        "apps": Leaf(_flag, "built; asked of the tenant capture: apps (publisher restricted)"),
        "app_users": Leaf(_flag, "built; asked of the tenant capture: each app's users (restricted); needs apps"),
        "max_pages": Leaf(_whole_number(1, 500), "built; pages read per tenant call before the part is partial"),
        "max_app_user_calls": Leaf(_whole_number(0, 1000), "built; app user calls per capture"),
        "keep_runs": Leaf(_keep_runs, "built; captures kept in scans/tenant/ per adapter and tenant"),
        "max_age_hours": Leaf(_whole_number(1, 720), "built; the tenant rules show not checked on an older capture"),
    },
    "activity_capture": {
        "days": Leaf(_whole_number(1, 28), "built; UTC days one activity capture reads, today included (L1)"),
        "max_calls": Leaf(_whole_number(1, 180), "built; activity calls per capture; a day cut short is partial"),
        "settle_hours": Leaf(_whole_number(1, 48), "built; hours after a UTC day ends before it counts as settled"),
        "keep_days": Leaf(_whole_number(1, 400), "built; days of daily counts kept in scans/activity/"),
    },
    "service_rules": {
        "sensitivity_labels": Leaf(_label_map, "built; Power BI label ID -> level, for the Service rules (C3)"),
        "owning_teams": Leaf(_owning_teams, "built; which groups own which workspaces (service.rls.bypass, "
                                            "service.workspace.roles, service.report.owner)"),
        "rls": {
            "has_role": {
                "enabled": Leaf(_flag, "built; service.rls.has_role (R-075); off shows not checked"),
                "levels_needing_role": Leaf(_levels_needing_role, "built; always includes confidential and restricted"),
            },
            "members_are_groups": {
                "enabled": Leaf(_flag, "built; service.rls.members_are_groups (R-076); off shows not checked"),
                "allowed_member_types": Leaf(_member_types, "built; never User"),
            },
            "filters": {
                "enabled": Leaf(_flag, "built; service.rls.filters (R-077); off shows not checked"),
                "identity_functions": Leaf(_words_from(IDENTITY_FUNCTIONS, (), "identity functions", True),
                                           "built; approved from " + ", ".join(IDENTITY_FUNCTIONS) + "; may be []"),
                "other_identity_functions": Leaf(_one_of(OTHER_FUNCTION_CHOICES), "built; fail or note"),
                "static_filters": Leaf(_one_of(STATIC_FILTER_CHOICES), "built; pass_with_note or fail"),
                "person_columns": Leaf(_person_columns, "built; matched against the whole column name"),
            },
            "bypass": {
                "enabled": Leaf(_flag, "built; service.rls.bypass (R-078); off shows not checked"),
                "access_rights": Leaf(_words_from(WORKSPACE_RIGHTS, BYPASS_RIGHTS_FLOOR, "access rights", False),
                                      "built; always Admin, Member, Contributor"),
                "model_write_rights": Leaf(_words_from(MODEL_RIGHTS, MODEL_WRITE_FLOOR, "model rights", False),
                                           "built; always the four Write rights"),
                "individuals": Leaf(_one_of(INDIVIDUAL_CHOICES), "built; fail or not_checked"),
            },
        },
        "connections": {
            "environments": Leaf(_environments, "built; which environment each data source is in, first match wins "
                                                "([] = no map: R-079 and R-080 not checked)"),
            "production": Leaf(_production, "built; which environments count as production; never empty"),
            "environment": {
                "enabled": Leaf(_flag, "built; service.connections.environment (R-079); off shows not checked"),
                "unknown": Leaf(_one_of(UNKNOWN_SOURCE_CHOICES), "built; a source matching no environment: fail or note"),
                "personal_storage": Leaf(_one_of(UNKNOWN_SOURCE_CHOICES), "built; a source in personal storage: fail "
                                                                          "or note"),
            },
            "names": {
                "enabled": Leaf(_flag, "built; service.connections.names (R-079, names) on the tenant capture"),
                "patterns": Leaf(_name_patterns, "built; environment -> connection name patterns ({} = nothing to "
                                                 "check)"),
                "no_pattern": Leaf(_one_of(NO_PATTERN_CHOICES), "built; a name matching no pattern: fail or note"),
            },
            "production_only": {
                "enabled": Leaf(_flag, "built; service.connections.production_only (R-080); off shows not checked"),
                "endorsements_checked": Leaf(_words_from(ENDORSEMENTS, ENDORSEMENTS_FLOOR, "endorsements", False,
                                                         "R-080 is about certified models"),
                                             "built; always Certified; may add Promoted"),
                "no_sources": Leaf(_one_of(NO_SOURCES_CHOICES), "built; a checked model with no listed sources: "
                                                                "not_checked or pass_with_note"),
            },
        },
        "workspaces": {
            "admins": {
                "enabled": Leaf(_flag, "built; service.workspace.admins (R-081); off shows not checked"),
                "min_admins": Leaf(_whole_number(1, 20), "built; admins each workspace needs (1 to 20)"),
                "a_group_is_enough": Leaf(_flag, "built; one Admin group meets min_admins on its own"),
                "admins_must_be_groups": Leaf(_flag, "built; an individual, guest or app holding Admin fails"),
            },
            "roles": {
                "enabled": Leaf(_flag, "built; service.workspace.roles (R-081); off shows not checked"),
                "viewers": Leaf(_one_of(VIEWER_CHOICES), "built; who may hold Viewer: groups, owning_team or anyone"),
            },
            "naming": {
                "enabled": Leaf(_flag, "built; service.workspace.naming (R-081); off shows not checked"),
                "patterns": Leaf(_patterns(False, False, "name patterns"),
                                 "built; never empty, never a pattern of only * and ?"),
            },
            "separation": {
                "enabled": Leaf(_flag, "built; service.workspace.separation (R-081); off shows not checked"),
                "same_workspace": Leaf(_one_of(SAME_WORKSPACE_CHOICES), "built; a report reading a model in its own "
                                                                        "workspace: note or fail"),
            },
        },
        "reports": {
            "owner": {
                "enabled": Leaf(_flag, "built; service.report.owner (R-082): the workspace has an owning team"),
            },
            "endorsement": {
                "enabled": Leaf(_flag, "built; service.report.endorsement (R-082); off shows not checked"),
                "required_in": Leaf(_patterns(True, True, "workspace patterns"),
                                    "built; workspaces whose reports must be endorsed ([] = nowhere)"),
                "accepted": Leaf(_words_from(ENDORSEMENTS, ENDORSEMENTS_FLOOR, "endorsements", False,
                                             "a certified report is always endorsed"),
                                 "built; always Certified; may add Promoted"),
            },
            "label": {
                "enabled": Leaf(_flag, "built; service.report.label (R-082); off shows not checked"),
                "levels_needing_label": Leaf(_words_from(LEVELS, LABEL_LEVELS_FLOOR, "levels", False,
                                                         "R-082: reports on confidential models carry a label"),
                                             "built; always confidential and restricted"),
                "at_least_model_level": Leaf(_flag, "built; a report's label is at least its model's level"),
            },
            "source_model": {
                "enabled": Leaf(_flag, "built; service.report.source_model (R-082); off shows not checked"),
                "model_endorsement": Leaf(_words_from(ENDORSEMENTS, (), "endorsements", True),
                                          "built; endorsements the report's model needs ([] = any model in the scan)"),
            },
            "visuals": {
                "enabled": Leaf(_toggle_off("service.report.visuals"), "not built: must stay false"),
            },
        },
        "tenant_settings": {
            "baseline": {
                "enabled": Leaf(_flag, "built; service.tenant.baseline (R-070); off shows not checked"),
                "new_settings": Leaf(_one_of(TENANT_CHANGE_CHOICES), "built; a setting not in the baseline: note or "
                                                                     "fail"),
                "removed_settings": Leaf(_one_of(TENANT_CHANGE_CHOICES), "built; a baseline setting no longer "
                                                                         "returned: note or fail"),
            },
            "expected": Leaf(_tenant_expected, "built; service.tenant.settings (R-083): expected tenant settings by "
                                               "Microsoft's settingName ([] = nothing to check)"),
        },
        "capacities": {
            "state": {"enabled": Leaf(_flag, "built; service.capacity.state (R-083) on the tenant capture")},
            "admins": {
                "enabled": Leaf(_flag, "built; service.capacity.admins (R-083) on the tenant capture"),
                "min_admins": Leaf(_whole_number(1, 20), "built; admins each capacity lists (1 to 20)"),
            },
        },
        "pipelines": {
            "users": {
                "enabled": Leaf(_flag, "built; service.pipeline.users (R-083) on the tenant capture"),
                "users_must_be_groups": Leaf(_flag, "built; an individual or app pipeline user fails (guests always)"),
            },
            "stages": {"enabled": Leaf(_flag, "built; service.pipeline.stages (R-083) on the tenant capture")},
        },
        "apps": {
            "users": {
                "enabled": Leaf(_flag, "built; service.app.users (R-083) on the tenant capture"),
                "users_must_be_groups": Leaf(_flag, "built; an individual or app user fails (guests always)"),
            },
        },
        "gateways": {
            "setup": {
                "enabled": Leaf(_flag, "built; service.gateway.setup (R-083) on the tenant capture"),
                "allow_personal": Leaf(_flag, "built; whether personal gateways are allowed"),
                "min_members": Leaf(_whole_number(1, 11), "built; member gateways each on-premises cluster has (1 to "
                                                          "11)"),
            },
        },
        "security_groups": {
            "enabled": Leaf(_toggle_off("service.security_groups"), "not built: must stay false (needs Microsoft "
                                                                    "Graph, which Countersign doesn't use)"),
        },
    },
    "toggles": {
        "separation_of_duties": _per_model_toggle("separation of duties"),
        "product_owner_sign_and_approve": _per_model_toggle("Product Owner sign and approve"),
        "emergency_admin_signing": Leaf(_toggle_off("emergency admin signing"), "not built: must stay false"),
        "built_in_catalog": Leaf(_toggle_off("the built-in catalog"), "not built: must stay false"),
        "governed_renames": _per_model_toggle("governed renames"),
        "publish_owner_roles": Leaf(_toggle_off("publishing owner roles"), "not built: must stay false"),
        "role_names_to_ai": Leaf(_toggle_off("sending role names to AI"), "not built: must stay false"),
    },
    "catalog": {
        "sensitivity": Leaf(_any_level, "built; the level of what the catalog holds (names, definitions); people are "
                                        "always restricted"),
        "id": Leaf(_catalog_id, "built (C8c); this catalog's short name in Countersign. Signed metric links hold a hash of it, "
                                "never the catalog's address, so changing it voids them. null: links can't be signed"),
        "fixture_shape": Leaf(_one_of(CATALOG_SHAPES), "built; which recorded shape the fixture catalog answers in"),
        "keep_runs": Leaf(_keep_runs, "built; saved catalog reads kept in scans/catalog/ per adapter and catalog"),
        "max_age_hours": Leaf(_whole_number(1, 720), "built; the catalog checks show not checked on an older read"),
        "metric_id": {
            "from": Leaf(_one_of(METRIC_ID_FROM), "built; where a metric's ID comes from: id, name or attribute"),
            "attribute": Leaf(_optional_catalog_word, "built; the attribute holding the ID, when from is attribute"),
            "pattern": Leaf(_optional_regex, "built; an ID that doesn't match counts as no ID yet"),
        },
        "ending": Leaf(_ending_template, "built (C8c); the last line Countersign writes under a linked measure's signed description. "
                                         "Changing it makes every ending out of date, and voids no signature"),
        "status": {
            "from": Leaf(_one_of(STATUS_FROM), "built (C8b); native (the catalog's own status) or property"),
            "property": Leaf(_optional_catalog_word, "built (C8b); the property holding the status, when from is property"),
        },
        "statuses": Leaf(_catalog_statuses, "built; the catalog's status names -> candidate, in_progress, accepted, "
                                            "retired (R-052); a status not listed is not checked"),
        "certified_by": Leaf(_one_of(CERTIFIED_BY), "built; certified means accepted (status), or an attribute"),
        "certified_attribute": Leaf(_optional_catalog_word, "built; the attribute holding certification"),
        "attribute_map": Leaf(_attribute_map, "built; the catalog's fields for each metric attribute (R-049)"),
        "metric_table": {
            "name": Leaf(_optional_text, "built; R-061: the metric table's name (null: any table)"),
            "id_column": Leaf(_optional_text, "built; R-061: the column of metric IDs (null: R-061 not checked)"),
        },
        "model_metric_table": {
            "from": Leaf(_one_of(MODEL_METRIC_TABLE_FROM), "built (C8b); R-061 for a record with no model on disk: "
                                                           "columns (the record's tables) or property (true or false)"),
            "property": Leaf(_optional_catalog_word, "built (C8b); the property, when from is property"),
        },
        "coverage": {
            "from": Leaf(_coverage_from, "built; where the catalog says which metrics a model covers"),
            "name": Leaf(_optional_catalog_word, "built; the property or relation that holds it"),
            "model_key": Leaf(_optional_catalog_word, "built; the field on a model record holding its model key"),
        },
        "asset_types": {
            "metric": Leaf(_optional_catalog_word, "built; Collibra: the asset type of a metric"),
            "term": Leaf(_optional_catalog_word, "built; Collibra: the asset type of a business term"),
            "model": Leaf(_optional_catalog_word, "built; Collibra: the asset type of a Power BI model"),
        },
        "openmetadata": {
            "base_url": Leaf(_openmetadata_url, "built (C8b); http://127.0.0.1:8585 or http://localhost:8585 only"),
            "version": Leaf(_release, "built (C8b); the release the reader was checked against: another patch of it "
                                      "warns, another major or minor release stops"),
            "max_pages": Leaf(_whole_number(1, 500), "built (C8b); pages read per list before the part is partial"),
            "max_calls": Leaf(_whole_number(10, 5000), "built (C8b); calls per read, a guard against a loop"),
        },
        "checks": {
            "metric_table": Leaf(_flag, "built; R-061"),
            "consistency": Leaf(_flag, "built; R-060 checks 1, 2 and 4"),
            "definition_fit": Leaf(_flag, "built; R-060 check 3: the formula and format against the metric's type and unit"),
            "required_attributes": Leaf(_flag, "built; R-059"),
            "weak_descriptions": Leaf(_flag, "built; R-053"),
            "changed_since_last_read": Leaf(_flag, "built; R-063"),
        },
        "writeback": {
            "enabled": Leaf(_flag, "built; writing signed entries into the catalog (C8d, apply_catalog.py); false: dry runs only"),
            "keep_backups": Leaf(_whole_number(1, 1000), "built; backups kept in backups/catalog/ (git-ignored)"),
        },
        "approvals": {
            "signers": Leaf(_catalog_signers, "built on made-up answers; signer ID to a hash of their catalog user ID (R-019, C8d)"),
        },
    },
    "conventions": {
        "naming": Leaf(_naming, RECORDED),
    },
    "retention": {
        "backup_days": Leaf(_days, RECORDED),
    },
    "notices": {
        "naming_notice_every_days": Leaf(_days, RECORDED),
        "admin_alert_after": Leaf(_days, RECORDED),
    },
}


BLOCK_RULES["signing"] = _signing_block
BLOCK_RULES["catalog"] = _catalog_block
BLOCK_RULES["sensitivity"] = _sensitivity_block
BLOCK_RULES["service_rules.connections"] = _connections_block
BLOCK_RULES["lineage"] = _lineage_block


def _tenant_capture_block(key: str, value: dict, _: Project | None) -> list[str]:
    """App users are read per app, so asking for them without the apps list can't work (C4b)."""
    if value.get("app_users") is True and value.get("apps") is False:
        return [f"{key}.app_users: needs {key}.apps to be true (app users are read for each app listed)"]
    return []


BLOCK_RULES["tenant_capture"] = _tenant_capture_block


def _draft_description_block(key: str, value: dict, _: Project | None) -> list[str]:
    """The first sentence can't be allowed to run longer than the whole description (C6)."""
    first, whole = value.get("first_sentence_max_chars"), value.get("max_chars")
    if _is_int(first) and _is_int(whole) and first > whole:
        return [f"{key}.first_sentence_max_chars: may not be above {key}.max_chars ({whole})"]
    return []


BLOCK_RULES["model_drafting.description"] = _draft_description_block


# ---------------------------------------------------------------- walking the file against the shape

def _walk(shape: dict, value: Any, prefix: str, project: Project) -> list[str]:
    where = prefix or "the file"
    if not isinstance(value, dict):
        return [f"{where}: must be a map of settings, found {_kind(value)}"]
    problems = []
    for key in value:
        if key not in shape:
            path = f"{prefix}.{key}" if prefix else str(key)
            if path in MOVED:
                problems.append(f"{path}: moved to {MOVED[path]}")
                continue
            close = difflib.get_close_matches(str(key), list(shape), n=1)
            hint = f" (did you mean {close[0]}?)" if close else ""
            problems.append(f"{path}: unknown key{hint}")
    for key, rule in shape.items():
        path = f"{prefix}.{key}" if prefix else key
        if key not in value:
            problems.append(f"{path}: missing")
        elif isinstance(rule, Leaf):
            problems += rule.check(path, value[key], project)
        else:
            problems += _walk(rule, value[key], path, project)
            if path in BLOCK_RULES and isinstance(value[key], dict):
                problems += BLOCK_RULES[path](path, value[key], project)
    return problems


def settings_problems(path: Path, project: Project) -> list[str]:
    """Every problem in one settings file. An empty list means it is valid and complete."""
    try:
        data, duplicates = _read(path)
    except yaml.YAMLError as e:
        return [f"not valid YAML: {e}"]
    return duplicates + _walk(SHAPE, data, "", project)


def load_settings(project: Project | None = None) -> Settings:
    project = project or Project()
    where = project.rel(project.settings)
    if not project.settings.exists():
        raise MissingSettings(where, project.rel(project.settings_template))
    problems = settings_problems(project.settings, project)
    if problems:
        raise SettingsError(where, problems)
    data, _ = _read(project.settings)
    return Settings(project.settings, data)


def load_setting(project: Project | None, dotted: str) -> Any:
    """One setting, checked by the same rule load_settings uses for it, without needing the rest of the file
    to be valid (sign.py status and verify read adapters.ledger_store this way, so a broken toggle doesn't
    hide the ledger). A block name (for example "sensitivity") returns the whole block, every key checked. A missing file, unreadable YAML, duplicate key, missing key or bad value still raises
    SettingsError: nothing falls back to a default."""
    project = project or Project()
    where = project.rel(project.settings)
    if not project.settings.exists():
        raise MissingSettings(where, project.rel(project.settings_template))
    try:
        data, duplicates = _read(project.settings)
    except yaml.YAMLError as e:
        raise SettingsError(where, [f"not valid YAML: {e}"]) from None
    if duplicates:
        raise SettingsError(where, duplicates)
    rule: Any = SHAPE
    value: Any = data
    for part in dotted.split("."):
        rule = rule[part]                      # KeyError: not a setting Countersign knows (a coding error)
        if not isinstance(value, dict) or part not in value:
            raise SettingsError(where, [f"{dotted}: missing"])
        value = value[part]
    if isinstance(rule, Leaf):
        problems = rule.check(dotted, value, project)
    else:                                      # a whole block, such as sensitivity: every key, and the block rule
        problems = _walk(rule, value, dotted, project)
        if not problems and dotted in BLOCK_RULES:
            problems = BLOCK_RULES[dotted](dotted, value, project)
    if problems:
        raise SettingsError(where, problems)
    return value


def value_problems(dotted: str, value: Any, project: Project | None = None) -> list[str]:
    """The problems the file's rule for one setting finds in a value given in code (the AI gateway's
    test-only provider list). Only for rules that don't need the project folder."""
    rule: Any = SHAPE
    for part in dotted.split("."):
        rule = rule[part]
    return rule.check(dotted, value, project)


def _leaves(shape: dict, prefix: str = ""):
    for key, rule in shape.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(rule, Leaf):
            yield path, rule
        else:
            yield from _leaves(rule, path)


def keys() -> list[str]:
    """Every setting's full name, in file order."""
    return [path for path, _ in _leaves(SHAPE)]


def describe(settings: Settings) -> list[tuple[str, Any, str]]:
    """(setting, value, what it does today) for every setting, in file order."""
    return [(path, settings.get(path), leaf.note) for path, leaf in _leaves(SHAPE)]
