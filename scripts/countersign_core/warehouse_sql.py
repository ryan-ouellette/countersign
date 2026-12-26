"""Every SQL statement Countersign may ever send to a warehouse (lineage step L2), as fixed text with its exact columns.

    SQLSERVER          the four reads of a SQL Server database's catalog: names, kinds and flags only
    SQLSERVER_GRANTS   what its admin runs first, in each database, printed by scan_warehouse.py --setup-sql
    SNOWFLAKE          the five reads of a Snowflake account's own history, through views its admin makes (through: views)
    SNOWFLAKE_ACCOUNT  the same five, straight from Snowflake's system views (through: account_usage)
    SNOWFLAKE_VIEWS    what each of the admin's views holds: only the columns the five reads use
    SNOWFLAKE_GRANTS   what a Snowflake admin runs once
    statements_for(reader, through)   the statements one warehouse in settings would get

Nothing sends these yet: a live client is a later step. Hard rule (R-100): no statement asks for the text of a query, a view or a
procedure, for an error message, for a person's name or for a row of a table. So every statement lists its columns by name, reads
catalog views only, and stops at a row limit. The limit asked for is one more than the setting, so that a cut-off answer is
noticed. A safety check parses each statement and compares it with these rules.

Text only: no file, no network, nothing from the AI side.
"""

from __future__ import annotations

from dataclasses import dataclass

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
WHERE deleted IS NULL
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
