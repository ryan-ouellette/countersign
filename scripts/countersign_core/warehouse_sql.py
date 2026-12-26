"""Every SQL statement Countersign may ever send to a warehouse (lineage step L2), as fixed text with its exact columns.

    SQLSERVER          the four reads of a SQL Server database's catalog: names, kinds and flags only
    SQLSERVER_GRANTS   what its admin runs first, in each database, printed by scan_warehouse.py --setup-sql
    SNOWFLAKE          the five reads of a Snowflake account's own history, through views its admin makes (through: views)
    SNOWFLAKE_ACCOUNT  the same five, straight from Snowflake's system views (through: account_usage)
    SNOWFLAKE_VIEWS    what each of the admin's views holds: only the columns the five reads use
    SNOWFLAKE_GRANTS   what a Snowflake admin runs once
    statements_for(reader, through)   the statements one warehouse in settings would get
    exports_for(entry)                the same reads for a warehouse's own admin to run by hand, limits filled in, each in one fixed
                                      wrapper that makes a result file say what it is, when it was true and how many rows it should have
    export_script(entry)              what scan_warehouse.py --export-sql prints: a note for the admin, how to save the files, the SQL

Countersign sends none of these: a live client is a later step. Hard rule (R-100): no statement asks for the text of a query, a view or a
procedure, for an error message, for a person's name or for a row of a table. So every statement lists its columns by name, reads
catalog views only, and stops at a row limit. The limit asked for is one more than the setting, so that a cut-off answer is
noticed. A safety check parses each statement and compares it with these rules.

Text only: no file, no network, nothing from the AI side.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

from .fingerprint import sha256_text

OBJECTS, DEPENDENCIES, SYNONYMS, BUILDERS = "objects", "dependencies", "synonyms", "possible_builders"
DATABASES, WRITES, LOADS = "databases", "writes", "loads"
USER_STAGE = "(a user's own stage)"          # what the SQL puts in place of a user's stage, whose name holds the person's


@dataclass(frozen=True)
class Statement:
    part: str                          # the part of a read it answers
    text: str
    columns: tuple[str, ...]           # exactly what it returns, in order. A parser reads these and no other column
    each: str = "database"             # sent once for each database, for each procedure, or for the whole account


SQLSERVER: dict[str, Statement] = {s.part: s for s in (
    Statement(OBJECTS, """\
SELECT s.name AS schema_name, o.name AS object_name, RTRIM(o.type) AS object_type
FROM sys.objects AS o JOIN sys.schemas AS s ON s.schema_id = o.schema_id
WHERE o.is_ms_shipped = 0 AND o.type IN ('U', 'V', 'P', 'FN', 'IF', 'TF', 'SN')
ORDER BY s.name, o.name OFFSET 0 ROWS FETCH NEXT @max_rows ROWS ONLY""", ("schema_name", "object_name", "object_type")),
    Statement(DEPENDENCIES, """\
SELECT s.name AS schema_name, o.name AS object_name, d.referenced_server_name, d.referenced_database_name,
       d.referenced_schema_name, d.referenced_entity_name, d.is_caller_dependent, d.is_ambiguous,
       CASE WHEN d.referenced_id IS NULL THEN 0 ELSE 1 END AS found
FROM sys.sql_expression_dependencies AS d
JOIN sys.objects AS o ON o.object_id = d.referencing_id JOIN sys.schemas AS s ON s.schema_id = o.schema_id
WHERE d.referencing_class = 1 AND d.referenced_class = 1 AND d.referenced_minor_id = 0 AND o.type IN ('V', 'FN', 'IF', 'TF')
ORDER BY 1, 2, 3, 4, 5, 6 OFFSET 0 ROWS FETCH NEXT @max_rows ROWS ONLY""",
              ("schema_name", "object_name", "referenced_server_name", "referenced_database_name", "referenced_schema_name",
               "referenced_entity_name", "is_caller_dependent", "is_ambiguous", "found")),
    Statement(SYNONYMS, """\
SELECT s.name AS schema_name, n.name AS synonym_name, n.base_object_name
FROM sys.synonyms AS n JOIN sys.schemas AS s ON s.schema_id = n.schema_id
ORDER BY 1, 2 OFFSET 0 ROWS FETCH NEXT @max_rows ROWS ONLY""", ("schema_name", "synonym_name", "base_object_name")),
    # One procedure per call: one that names a missing table raises an error that could end the whole answer.
    Statement(BUILDERS, """\
SELECT r.referenced_database_name, r.referenced_schema_name, r.referenced_entity_name, r.is_selected, r.is_updated
FROM sys.dm_sql_referenced_entities(@procedure, 'OBJECT') AS r
WHERE r.referenced_minor_id = 0 AND r.referenced_class = 1""",
              ("referenced_database_name", "referenced_schema_name", "referenced_entity_name", "is_selected", "is_updated"),
              "procedure"),
)}

# ---------------------------------------------------------------- Snowflake

SNOWFLAKE_PLACE = "COUNTERSIGN.LINEAGE"

# A user's stage is named after the person, so its name never leaves Snowflake. How COPY_HISTORY writes one isn't documented, so
# both known forms are masked here, and the parser refuses them again. An outside address loses its file name here too.
SNOWFLAKE_VIEWS: dict[str, str] = {
    "OBJECTS": """\
SELECT table_catalog, table_schema, table_name, table_type, is_dynamic, created, last_altered, deleted
FROM SNOWFLAKE.ACCOUNT_USAGE.TABLES""",
    "DATABASE_KINDS": """\
SELECT database_name, type, deleted
FROM SNOWFLAKE.ACCOUNT_USAGE.DATABASES""",
    "DEPENDENCIES": """\
SELECT referencing_database, referencing_schema, referencing_object_name, referencing_object_domain,
       referenced_database, referenced_schema, referenced_object_name, referenced_object_domain
FROM SNOWFLAKE.ACCOUNT_USAGE.OBJECT_DEPENDENCIES""",
    "WRITES": """\
SELECT m.value:objectName::varchar AS target_name, m.value:objectDomain::varchar AS target_domain,
       IFF(b.value:stageKind::varchar ILIKE 'user%' OR b.value:objectName::varchar ILIKE '%(user stage)%', '(a user''s own stage)',
           COALESCE(b.value:objectName::varchar, REGEXP_REPLACE(b.value:location::varchar, '([^/])/[^/]*$', '\\\\1/'))) AS source_name,
       b.value:objectDomain::varchar AS source_domain, h.query_start_time AS written_at
FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY AS h,
     LATERAL FLATTEN(input => h.objects_modified) AS m,
     LATERAL FLATTEN(input => h.base_objects_accessed, outer => TRUE) AS b""",
    "LOADS": """\
SELECT table_catalog_name, table_schema_name, table_name,
       IFF(stage_location ILIKE '%(user stage)%' OR stage_location LIKE '%~%', '(a user''s own stage)', stage_location) AS stage,
       last_load_time
FROM SNOWFLAKE.ACCOUNT_USAGE.COPY_HISTORY""",
}

SNOWFLAKE: dict[str, Statement] = {s.part: s for s in (
    Statement(OBJECTS, """\
SELECT table_catalog, table_schema, table_name, table_type, is_dynamic, created, last_altered
FROM COUNTERSIGN.LINEAGE.OBJECTS
WHERE table_catalog IN (:databases) AND deleted IS NULL
ORDER BY 1, 2, 3 LIMIT :max_rows""",
              ("table_catalog", "table_schema", "table_name", "table_type", "is_dynamic", "created", "last_altered"), "account"),
    Statement(DATABASES, """\
SELECT database_name, type
FROM COUNTERSIGN.LINEAGE.DATABASE_KINDS
WHERE database_name IN (:databases) AND deleted IS NULL
ORDER BY 1 LIMIT :max_rows""", ("database_name", "type"), "account"),
    Statement(DEPENDENCIES, """\
SELECT referencing_database, referencing_schema, referencing_object_name, referencing_object_domain,
       referenced_database, referenced_schema, referenced_object_name, referenced_object_domain
FROM COUNTERSIGN.LINEAGE.DEPENDENCIES
WHERE referencing_database IN (:databases)
ORDER BY 1, 2, 3, 4, 5, 6, 7, 8 LIMIT :max_rows""",
              ("referencing_database", "referencing_schema", "referencing_object_name", "referencing_object_domain",
               "referenced_database", "referenced_schema", "referenced_object_name", "referenced_object_domain"), "account"),
    # One line for each pair of objects, never one for each query.
    Statement(WRITES, """\
SELECT target_name, target_domain, source_name, source_domain, COUNT(*) AS writes, MAX(written_at) AS last_written
FROM COUNTERSIGN.LINEAGE.WRITES
WHERE written_at >= DATEADD(day, -:history_days, CURRENT_TIMESTAMP())
GROUP BY 1, 2, 3, 4
ORDER BY 1, 2, 3, 4 LIMIT :max_rows""",
              ("target_name", "target_domain", "source_name", "source_domain", "writes", "last_written"), "account"),
    Statement(LOADS, """\
SELECT table_catalog_name, table_schema_name, table_name, stage, COUNT(*) AS files, MAX(last_load_time) AS last_loaded
FROM COUNTERSIGN.LINEAGE.LOADS
WHERE last_load_time >= DATEADD(day, -:history_days, CURRENT_TIMESTAMP()) AND table_catalog_name IN (:databases)
GROUP BY 1, 2, 3, 4
ORDER BY 1, 2, 3, 4 LIMIT :max_rows""",
              ("table_catalog_name", "table_schema_name", "table_name", "stage", "files", "last_loaded"), "account"),
)}


def _straight(text: str) -> str:
    """The same statement with each of the admin's views written out where it is read."""
    for name, body in SNOWFLAKE_VIEWS.items():
        text = text.replace(f"FROM {SNOWFLAKE_PLACE}.{name}\n", f"FROM (\n{body}\n) AS {name.lower()}_read\n")
    return text


SNOWFLAKE_ACCOUNT: dict[str, Statement] = {p: Statement(p, _straight(s.text), s.columns, s.each) for p, s in SNOWFLAKE.items()}

SNOWFLAKE_GRANTS = """\
-- Run once, as an admin who may read SNOWFLAKE.ACCOUNT_USAGE. The views hold names, kinds and times only: never a query's text,
-- a user's name or a row of a table. Countersign's role can read these views and nothing else.
CREATE DATABASE COUNTERSIGN;
CREATE SCHEMA COUNTERSIGN.LINEAGE;
""" + "\n".join(f"CREATE SECURE VIEW {SNOWFLAKE_PLACE}.{name} AS\n{body};" for name, body in SNOWFLAKE_VIEWS.items()) + """
CREATE ROLE COUNTERSIGN_READER;
GRANT USAGE ON DATABASE COUNTERSIGN TO ROLE COUNTERSIGN_READER;
GRANT USAGE ON SCHEMA COUNTERSIGN.LINEAGE TO ROLE COUNTERSIGN_READER;
""" + "\n".join(f"GRANT SELECT ON VIEW {SNOWFLAKE_PLACE}.{name} TO ROLE COUNTERSIGN_READER;" for name in SNOWFLAKE_VIEWS) + """
-- The smallest size, off after a minute without work.
CREATE WAREHOUSE COUNTERSIGN_WH WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 60;
GRANT USAGE ON WAREHOUSE COUNTERSIGN_WH TO ROLE COUNTERSIGN_READER;
-- A service user, never a person's login. Then make it an access token limited to COUNTERSIGN_READER, and a network policy.
-- Keep the token out of this script.
CREATE USER COUNTERSIGN_SERVICE TYPE = SERVICE DEFAULT_ROLE = COUNTERSIGN_READER DEFAULT_WAREHOUSE = COUNTERSIGN_WH;
GRANT ROLE COUNTERSIGN_READER TO USER COUNTERSIGN_SERVICE;
-- Nothing else: no GOVERNANCE_VIEWER (it also opens every query's text), and no SELECT on a table."""

STATEMENTS = {"sqlserver": SQLSERVER, "snowflake": SNOWFLAKE, "snowflake, account_usage": SNOWFLAKE_ACCOUNT}


def statements_for(reader: str, through: str | None = None) -> dict[str, Statement]:
    return SNOWFLAKE_ACCOUNT if reader == "snowflake" and through == "account_usage" else STATEMENTS[reader]


SQLSERVER_GRANTS = """\
-- Run in each database Countersign may read. First make a login for Countersign only, never a person's, and keep its password
-- out of this script.
CREATE USER countersign_reader FOR LOGIN countersign_reader;
-- To see objects and what views read. Said plainly: it also lets the account open the code of views and procedures.
-- Countersign never asks for that code.
GRANT VIEW DEFINITION TO countersign_reader;
-- By default only db_owner may read this catalog view. It opens no table's rows.
GRANT SELECT ON sys.sql_expression_dependencies TO countersign_reader;
-- Nothing else: no db_datareader, and no SELECT on a schema or a table."""

GRANTS = {"sqlserver": SQLSERVER_GRANTS, "snowflake": SNOWFLAKE_GRANTS}


# ---------------------------------------------------------------- for an admin to run by hand

FLAGS = ("is_caller_dependent", "is_ambiguous", "found")
COUNTS = ("writes", "files")
TIMES = ("created", "last_altered", "last_written", "last_loaded")
ABOUT = ("asked", "asked_in", "exported_at", "total_rows")               # what the wrapper adds, in front of the statement's own columns
EXPORTED_PARTS = {"sqlserver": (OBJECTS, DEPENDENCIES, SYNONYMS), "snowflake": (OBJECTS, DATABASES, DEPENDENCIES, WRITES, LOADS)}
_VALUE = re.compile(r"(?<![:\w])[:@](databases|max_rows|history_days)\b")


@dataclass(frozen=True)
class Export:
    part: str
    asked: str                         # the part, and a hash of the exact SQL and the warehouse's name in settings
    text: str
    columns: tuple[str, ...]           # the file's columns, in order


def _wrapped(reader: str, column: str) -> str:
    """One column as a file should hold it: never NULL, and a time as fixed text, because each tool writes those its own way."""
    if column in FLAGS:
        value = f"COALESCE(CAST(r.{column} AS int), 0)"
    elif column in COUNTS:
        value = f"COALESCE(r.{column}, 0)"
    elif column in TIMES:
        value = f"""COALESCE(TO_VARCHAR(CONVERT_TIMEZONE('UTC', r.{column}), 'YYYY-MM-DD"T"HH24:MI:SS"Z"'), '')"""
    else:
        value = f"COALESCE(r.{column}, '')"
    return f"{value} AS {column}"


def exports_for(entry: Mapping[str, Any]) -> dict[str, Export]:
    """The reads one warehouse's admin runs by hand. For Snowflake straight from its system views, so that nothing has to be made.
    An empty answer still gives one row, with total_rows 0. Procedures are left out: they need one call each."""
    reader, settings = entry["reader"], entry["read"]
    given = {"max_rows": str(int(settings["max_rows"]) + 1), "history_days": str(int(settings.get("history_days") or 0)),
             "databases": ", ".join("'" + d.replace("\\", "\\\\").replace("'", "''") + "'" for d in settings["databases"])}
    where, clock = ("DB_NAME()", "CONVERT(varchar(19), SYSUTCDATETIME(), 126) + 'Z'") if reader == "sqlserver" else \
        ("''", """TO_VARCHAR(CONVERT_TIMEZONE('UTC', CURRENT_TIMESTAMP()), 'YYYY-MM-DD"T"HH24:MI:SS"Z"')""")
    out = {}
    for part in EXPORTED_PARTS[reader]:
        statement = statements_for(reader, "account_usage")[part]
        inner = _VALUE.sub(lambda m: given[m.group(1)], statement.text).replace(
            "\nFROM ", ",\n       COUNT(*) OVER () AS total_rows\nFROM ", 1)
        rest = (f"{where} AS asked_in,\n       {clock} AS exported_at,\n       COALESCE(r.total_rows, 0) AS total_rows,\n       "
                + ",\n       ".join(_wrapped(reader, c) for c in statement.columns)
                + f"\nFROM (SELECT 1 AS one) AS always_one_row LEFT JOIN (\n{inner}\n) AS r ON 1 = 1;")
        asked = f"{part}:{sha256_text(chr(10).join((reader, entry['name'], part, rest)))[len('sha256:'):][:12]}"
        out[part] = Export(part, asked, f"SELECT '{asked}' AS asked, {rest}", (*ABOUT, *statement.columns))
    return out


_READS = {
    "sqlserver": {OBJECTS: "the names and kinds of tables, views, procedures, functions and synonyms",
                  DEPENDENCIES: "which objects each view and function reads, by name",
                  SYNONYMS: "each synonym, and the name of the object it stands for"},
    "snowflake": {OBJECTS: "the names and kinds of tables and views, and when each was made and last changed",
                  DATABASES: "of the databases in settings, whether each is this account's own or a share",
                  DEPENDENCIES: "which objects each view reads, by name",
                  WRITES: "which table was written from which, how many times, and when last ({days} days, the whole account)",
                  LOADS: "which stage each table was loaded from, how many files, and when last ({days} days)"}}


def _plain(text: str) -> str:
    """One line of a comment: nothing that could end it and start a statement."""
    return "".join(c if c.isprintable() else "?" for c in text)


def _saving_sqlserver(databases: list[str]) -> list[str]:
    def quoted(text: str) -> str:
        return "'" + _plain(text).replace("'", "''") + "'"
    return [
        f"Run each statement in {'this database' if len(databases) == 1 else 'each of these databases'}: {', '.join(databases)}",
        f"That makes {len(databases) * len(EXPORTED_PARTS['sqlserver'])} files. Pick one way:", "",
        "A. PowerShell, with Microsoft's SqlServer module (to confirm: this command hasn't been run on a real server yet).",
        "   It quotes every value and saves UTF-8, so it is the safer way. Save each statement in C:\\export as UTF-8:",
        "   " + ", ".join(f"{p}.sql" for p in EXPORTED_PARTS["sqlserver"]) + ". Put your server's name in, and run:", "",
        f"     foreach ($database in {', '.join(map(quoted, databases))}) {{",
        f"       foreach ($part in {', '.join(map(quoted, EXPORTED_PARTS['sqlserver']))}) {{",
        "         Invoke-Sqlcmd -ServerInstance 'YOUR-SERVER' -Database $database -InputFile \"C:\\export\\$part.sql\" |",
        "           Export-Csv -Path \"C:\\export\\$database-$part.csv\" -NoTypeInformation -Encoding UTF8",
        "       }", "     }", "",
        "   It signs in with your Windows account. Version 22 and later of the module also checks the server's certificate.", "",
        "B. SQL Server Management Studio. First turn on Tools > Options > Query Results > SQL Server > Results to Grid >",
        "   \"Include column headers when copying or saving the results\", and open a new query window. Run one statement,",
        "   right-click the result, and choose \"Save Results As\" (CSV)."]


def export_script(entry: Mapping[str, Any]) -> str:
    """Everything the admin gets, as one text. Every line that isn't SQL is a comment."""
    reader, settings, exports = entry["reader"], entry["read"], exports_for(entry)
    databases = [_plain(d) for d in settings["databases"]]
    note = [f"For the admin of: {_plain(entry['label'])}", "",
            "WHAT THIS IS", f"{len(exports)} SELECT statements that show where tables come from. They change nothing and create nothing.", "",
            "WHAT EACH ONE READS: names, kinds, times and counts",
            *(f"  {i}. {part}: {_READS[reader][part].format(days=settings.get('history_days'))}" for i, part in enumerate(exports, 1)), "",
            "WHAT NONE OF THEM READS",
            "  - rows of your tables",
            "  - the text of queries",
            "  - the code of views, procedures or functions",
            "  - error messages",
            "  - people: no user names and no owners. But names are kept as they are, so a table, a folder or a personal database that is",
            "    itself named after a person shows that name. Look for it when you check the files", "",
            "CHECK BEFORE YOU SEND",
            "  The results are plain CSV files. Open them in a text editor and read everything in them before you send them.",
            "  Leave out a whole file if you'd rather not share it: what it would have shown is then \"not checked\".",
            "  Please don't change a file or save it from Excel, which can turn a name into a date: it would be refused.", "",
            "HOW TO SAVE THE RESULTS",
            *(_saving_sqlserver(databases) if reader == "sqlserver" else [
                "Run each statement in a Snowflake worksheet, with a role that can read SNOWFLAKE.ACCOUNT_USAGE, and download each result as CSV.",
                f"That makes {len(exports)} files. The history needs Enterprise edition: on Standard, leave out {WRITES}.",
                "Some accounts save only the first 10,000 rows. Such a file is noticed and refused."]),
            "File names don't matter: each file says what it is."]
    out = "\n".join(f"-- {line}".rstrip() for line in note)
    for i, (part, export) in enumerate(exports.items(), 1):
        out += f"\n\n-- {i} of {len(exports)}: {part}\n{export.text}"
    return out
