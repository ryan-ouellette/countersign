"""Every SQL statement Countersign may ever send to a warehouse (lineage step L2), as fixed text with its exact columns.

    SQLSERVER          the four reads of a SQL Server database's catalog: names, kinds and flags only
    SQLSERVER_GRANTS   what its admin runs first, in each database, printed by scan_warehouse.py --setup-sql

Nothing sends these yet: a live client is a later step. Hard rule (R-100): no statement asks for the text of a query, a view or a
procedure, for an error message, for a person's name or for a row of a table. So every statement lists its columns by name, reads
catalog views only, and stops at a row limit. The limit asked for is one more than the setting, so that a cut-off answer is
noticed. A safety check parses each statement and compares it with these rules.

Text only: no file, no network, nothing from the AI side.
"""

from __future__ import annotations

from dataclasses import dataclass

OBJECTS, DEPENDENCIES, SYNONYMS, BUILDERS = "objects", "dependencies", "synonyms", "possible_builders"


@dataclass(frozen=True)
class Statement:
    part: str                          # the part of a read it answers
    text: str
    columns: tuple[str, ...]           # exactly what it returns, in order. A parser reads these and no other column
    each: str = "database"             # sent once for each database, or once for each procedure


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

STATEMENTS = {"sqlserver": SQLSERVER}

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

GRANTS = {"sqlserver": SQLSERVER_GRANTS}
