"""Where a Power BI table's data comes from, read from its own Power Query (M) text (Connectors C5, R-051 first phase).

The M text is read, never run. A small tokenizer finds function calls and their arguments, and the source is the first
match of these, in order:

    entered data      Table.FromRows(Json.Document(Binary.Decompress(...))) or #table(...): rows inside the model,
                      never decoded
    native SQL        Value.NativeQuery(..., "SQL"), Odbc.Query(..., "SQL"), or a [Query="SQL"] option. The SQL is
                      parsed with sqlglot for the tables it reads; SELECT * gives the table only. A stored procedure
                      (EXEC, CALL), SQL built from parts, or SQL sqlglot can't parse: couldn't check
    database table    Sql.Database, Snowflake.Databases, Odbc.DataSource and the like, then a navigation step such as
                      Source{[Schema="dbo",Item="Orders"]}[Data]
    file              File.Contents inside Csv.Document, Parquet.Document, Excel.Workbook...; Folder.Files. Only the
                      file's name is kept as the object, never its folder
    web               Web.Contents, OData.Feed, SharePoint.Files: the host only
    another query     the query names another table or shared query: followed, up to max_depth levels
    couldn't check    anything else (an unknown function, a loop, too deep, no source function)

Text values built from Power Query parameters (DataFolder & "\\file.csv") are worked out from the parameters' values.
Calculated tables (DAX) are worked out by the caller (pbip_model.py), not here.

source_of gives one answer per table: the first match above. A table that merges or appends queries has more than one
source, so sources_of (lineage step L1) gives every one, each with its server, database, schema and table, and a reason
for each one that couldn't be worked out. The model checks (C5) keep source_of; lineage and a model's drafting level use
sources_of.

No network, nothing from the AI side. sqlglot only parses text.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from pathlib import PureWindowsPath
from urllib.parse import urlsplit

DATABASE = "database table"
NATIVE_SQL = "native SQL"
FILE = "file"
WEB = "web"
CALCULATED = "calculated table"
ENTERED = "entered data"
UNKNOWN = "couldn't check"
KINDS = (DATABASE, NATIVE_SQL, FILE, WEB, CALCULATED, ENTERED, UNKNOWN)
TRACED = (DATABASE, NATIVE_SQL, FILE, WEB)
NO_SOURCE = (CALCULATED, ENTERED)

# Database connectors, and the sqlglot dialect for their SQL (None: generic).
DATABASE_FUNCTIONS = {
    "Sql.Database": "tsql", "Sql.Databases": "tsql", "AzureSQL.Database": "tsql",
    "Snowflake.Databases": "snowflake", "Databricks.Catalogs": "databricks", "Databricks.Contents": "databricks",
    "PostgreSQL.Database": "postgres", "Oracle.Database": "oracle", "MySQL.Database": "mysql",
    "AmazonRedshift.Database": "redshift", "GoogleBigQuery.Database": "bigquery", "Teradata.Database": "teradata",
    "DB2.Database": None, "Odbc.DataSource": None, "Odbc.Query": None, "OleDb.DataSource": None,
    "Sql.Database.Query": "tsql", "Lakehouse.Contents": None, "Fabric.Warehouse": "tsql", "AnalysisServices.Database": None,
}
FILE_FUNCTIONS = ("File.Contents", "Folder.Files", "Folder.Contents")
WEB_FUNCTIONS = ("Web.Contents", "OData.Feed", "SharePoint.Files", "SharePoint.Contents", "SharePoint.Tables",
                 "AzureStorage.Blobs", "AzureStorage.DataLake", "AzureStorage.Tables")
# Standard library namespaces: calls to these don't read data by themselves.
STANDARD = {
    "Table", "List", "Text", "Number", "Date", "DateTime", "DateTimeZone", "Duration", "Time", "Record", "Value",
    "Binary", "BinaryFormat", "BinaryEncoding", "BinaryOccurrence", "Byte", "Character", "Combiner", "Comparer",
    "Cube", "Expression", "Function", "Int8", "Int16", "Int32", "Int64", "Single", "Double", "Decimal", "Currency",
    "Percentage", "Logical", "Lines", "Splitter", "Replacer", "Uri", "Json", "Xml", "Csv", "Excel", "Parquet", "Pdf",
    "Type", "Precision", "Occurrence", "Order", "JoinKind", "JoinAlgorithm", "JoinSide", "MissingField",
    "Extraction", "QuoteStyle", "RelativePosition", "RoundingMode", "TextEncoding", "Compression", "Culture", "Day",
    "Diagnostics", "Error", "Action", "Geography", "Geometry", "WebMethod", "LimitClauseKind", "GroupKind",
    "ExtraValues", "CsvStyle", "Access", "Embedded", "Variable", "Graph", "Identity", "IdentityProvider", "SqlExpression",
    "DirectQueryCapabilities", "ODataOmitValues", "Progress", "RowExpression", "ItemExpression", "TraceLevel", "Character",
}
VALUE_FUNCTIONS_OK = {"Value.NativeQuery"}       # Value.* is standard, but NativeQuery is a source (above)

log = logging.getLogger("sqlglot")
log.setLevel(logging.ERROR)                       # sqlglot warns on syntax it parses as a command; we say so ourselves


@dataclass(frozen=True)
class Source:
    kind: str                                     # one of KINDS
    objects: tuple[str, ...] = ()                 # what it reads: schema.table, SQL tables, a file's name, a host
    location: str | None = None                   # server / database, or a file's folder: confidential, never shown
    reason: str | None = None                     # why it couldn't be checked
    via: tuple[str, ...] = ()                     # other queries followed to get here
    addresses: tuple[str, ...] = ()               # every address worked out (paths, URLs, servers): in memory only
    link_names: tuple[str, ...] = ()              # names to match with dbt models: table names, file names without
                                                  # their extension

    @property
    def traced(self) -> bool:
        return self.kind in TRACED


# ---------------------------------------------------------------- tokens

@dataclass(frozen=True)
class Tok:
    kind: str        # "str", "id", "p" (punctuation), "num", "other"
    text: str


_ESCAPES = {"lf": "\n", "cr": "\r", "tab": "\t", "#": "#("}


def _unescape(body: str) -> str:
    body = body.replace('""', '"')

    def one(m: re.Match) -> str:
        code = m.group(1)
        if code.lower() in _ESCAPES:
            return _ESCAPES[code.lower()]
        try:
            return "".join(chr(int(c, 16)) for c in code.split(","))
        except ValueError:
            return m.group(0)
    return re.sub(r"#\(([^)]*)\)", one, body)


def tokens(text: str) -> list[Tok]:
    out: list[Tok] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif ch == '"' or text.startswith('#"', i):
            start = i + (2 if ch == "#" else 1)
            j = start
            while j < n:
                if text[j] == '"':
                    if text[j + 1:j + 2] == '"':
                        j += 2
                        continue
                    break
                j += 1
            body = _unescape(text[start:j])
            out.append(Tok("id" if ch == "#" else "str", body))
            i = j + 1
        elif ch.isalpha() or ch == "_" or (ch == "#" and i + 1 < n and text[i + 1].isalpha()):
            m = re.compile(r"#?[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*").match(text, i)
            out.append(Tok("id", m.group(0)))
            i = m.end()
        elif ch.isdigit():
            m = re.compile(r"[0-9][0-9.eE+-]*").match(text, i)
            out.append(Tok("num", m.group(0)))
            i = m.end()
        else:
            for p in ("=>", "<>", "<=", ">=", "...", ".."):
                if text.startswith(p, i):
                    out.append(Tok("p", p))
                    i += len(p)
                    break
            else:
                out.append(Tok("p", ch))
                i += 1
    return out


OPEN, CLOSE = "([{", ")]}"


def _split_top(toks: list[Tok], sep: str = ",") -> list[list[Tok]]:
    parts: list[list[Tok]] = [[]]
    depth = 0
    for t in toks:
        if t.kind == "p" and t.text in OPEN:
            depth += 1
        elif t.kind == "p" and t.text in CLOSE:
            depth -= 1
        if depth == 0 and t.kind == "p" and t.text == sep:
            parts.append([])
        else:
            parts[-1].append(t)
    return parts if any(parts) else []


@dataclass
class Call:
    name: str
    args: list[list[Tok]]


def calls(toks: list[Tok]) -> list[Call]:
    """Every function call (name followed by "("), nested ones included, in text order."""
    found: list[Call] = []
    for i, t in enumerate(toks):
        if t.kind == "id" and i + 1 < len(toks) and toks[i + 1].kind == "p" and toks[i + 1].text == "(":
            depth, j = 0, i + 1
            while j < len(toks):
                if toks[j].kind == "p" and toks[j].text in OPEN:
                    depth += 1
                elif toks[j].kind == "p" and toks[j].text in CLOSE:
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            found.append(Call(t.text, _split_top(toks[i + 2:j])))
    return found


def _records(toks: list[Tok]) -> list[dict[str, str]]:
    """Every record of text fields: [Schema="dbo", Item="Orders"] -> {"Schema": "dbo", "Item": "Orders"}."""
    out = []
    for i, t in enumerate(toks):
        if t.kind == "p" and t.text == "[":
            fields: dict[str, str] = {}
            j = i + 1
            while j + 2 < len(toks) and toks[j].kind == "id" and toks[j + 1].text == "=" and toks[j + 2].kind == "str":
                fields[toks[j].text] = toks[j + 2].text
                j += 3
                if j < len(toks) and toks[j].text == ",":
                    j += 1
            if fields and j < len(toks) and toks[j].text == "]":
                out.append(fields)
    return out


# ---------------------------------------------------------------- text values

def text_value(arg: list[Tok], params: dict[str, str]) -> str | None:
    """A text argument worked out: "a" & Param & "b". None when any part isn't a text or a known text parameter."""
    parts = _split_top(arg, "&")
    if not parts:
        return None
    out = []
    for part in parts:
        if len(part) == 1 and part[0].kind == "str":
            out.append(part[0].text)
        elif len(part) == 1 and part[0].kind == "id" and part[0].text in params:
            out.append(params[part[0].text])
        else:
            return None
    return "".join(out)


def parameter_value(m_text: str) -> str | None:
    """The text value of a Power Query parameter ("C:\\Data" meta [IsParameterQuery=true, ...]), or None when the query
    isn't a text parameter."""
    toks = tokens(m_text)
    if toks and toks[0].kind == "str" and (len(toks) == 1 or (toks[1].kind == "id" and toks[1].text == "meta")):
        return toks[0].text
    return None


# ---------------------------------------------------------------- SQL

def _statements(sql: str, dialect: str | None) -> tuple[list, str | None]:
    """(the parsed queries, reason they can't be used)."""
    import sqlglot
    from sqlglot import exp
    from sqlglot.errors import SqlglotError

    head = sql.strip().split(None, 1)[0].upper() if sql.strip() else ""
    if head in ("EXEC", "EXECUTE", "CALL"):
        return [], f"a stored procedure ({head}) can't be traced"
    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except SqlglotError:
        return [], "the SQL couldn't be parsed"
    except Exception as e:  # noqa: BLE001 - a parser crash must never look like a traced source
        return [], f"the SQL couldn't be parsed ({e.__class__.__name__})"
    if not statements:
        return [], "no SQL statement found"
    for st in statements:
        if not isinstance(st, (exp.Select, exp.Union, exp.Subquery)) and not isinstance(st, exp.Query):
            return [], f"not a query ({st.key.upper()}): only SELECT can be traced"
    return statements, None


def sql_reads(sql: str, dialect: str | None) -> tuple[list[tuple[str | None, str | None, str]], list[str]]:
    """Everything a query reads: ([(database, schema, table)], [why some of it couldn't be worked out]). Unlike
    sql_tables, something that isn't a plain table (a table function, another server's table, a staged file) is a
    reason, never left out."""
    from sqlglot import exp

    statements, why = _statements(sql, dialect)
    if why:
        return [], [why]
    found: list[tuple[str | None, str | None, str]] = []
    reasons: list[str] = []
    for st in statements:
        ctes = {c.alias_or_name.lower() for c in st.find_all(exp.CTE)}
        recursive = any(w.args.get("recursive") for w in st.find_all(exp.With)) or dialect == "tsql"
        for t in st.find_all(exp.Table):
            if isinstance(t.parent, exp.Into):                    # what it writes to, not what it reads
                continue
            if not isinstance(t.this, exp.Identifier):
                reasons.append("the SQL reads something that isn't a plain table (a function, a staged file or a name "
                               "built when it runs)")
                continue
            if not t.db and not t.catalog and t.name.lower() in ctes:
                own = t.find_ancestor(exp.CTE)                     # WITH orders AS (SELECT * FROM orders): the table
                if recursive or own is None or own.alias_or_name.lower() != t.name.lower():
                    continue
            if t.this.args.get("temporary") or t.name.startswith("#"):
                reasons.append("the SQL reads a temporary table")
                continue
            part = (t.catalog or None, t.db or None, t.name)
            if part not in found:
                found.append(part)
        for lateral in st.find_all(exp.Lateral, exp.TableFromRows):
            if not isinstance(lateral.this, (exp.Subquery, exp.Unnest, exp.Explode, exp.Posexplode, exp.Inline)):
                reasons.append("the SQL reads a table function")
    if not found and not reasons:
        reasons.append("no table found in the SQL")
    return found, list(dict.fromkeys(reasons))


def sql_tables(sql: str, dialect: str | None) -> tuple[tuple[str, ...], str | None]:
    """(tables, reason it couldn't be checked). Stored procedures and anything but a query can't be checked."""
    from sqlglot import exp

    statements, why = _statements(sql, dialect)
    if why:
        return (), why
    tables: list[str] = []
    for st in statements:
        ctes = {c.alias_or_name.lower() for c in st.find_all(exp.CTE)}
        for t in st.find_all(exp.Table):
            if not t.name:
                continue
            if not t.db and not t.catalog and t.name.lower() in ctes:
                continue
            name = ".".join(p for p in (t.catalog, t.db, t.name) if p)
            if name not in tables:
                tables.append(name)
    if not tables:
        return (), "no table found in the SQL"
    return tuple(tables), None


# ---------------------------------------------------------------- the source of one query

def _namespace(name: str) -> str:
    return name.split(".", 1)[0] if "." in name else ""


def _file_name(path: str) -> str:
    return PureWindowsPath(path.replace("/", "\\")).name if path else ""


def _stem(name: str) -> str:
    return name.rsplit(".", 1)[0] if "." in name else name


def _host(url: str) -> str | None:
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None


def source_of(m_text: str, queries: dict[str, str], params: dict[str, str], max_depth: int = 5,
              _seen: tuple[str, ...] = ()) -> Source:
    """The source of one M query. queries: the model's other queries by name (shared expressions and tables' M text),
    followed when this one names them; params: text parameters by name."""
    toks = tokens(m_text)
    found = calls(toks)
    names = [c.name for c in found]

    # entered data: rows inside the model, never decoded
    if "#table" in names or ("Table.FromRows" in names and any(n in names for n in ("Binary.Decompress",
                                                                                     "Binary.FromText"))):
        return Source(ENTERED)

    unknown = [n for n in names if "." in n and _namespace(n) not in STANDARD and n not in DATABASE_FUNCTIONS
               and n not in FILE_FUNCTIONS and n not in WEB_FUNCTIONS]
    if unknown:
        return Source(UNKNOWN, reason=f"unknown function {unknown[0]}")

    dialect = next((DATABASE_FUNCTIONS[n] for n in names if n in DATABASE_FUNCTIONS), None)
    db_calls = [c for c in found if c.name in DATABASE_FUNCTIONS]
    servers = []
    for c in db_calls:
        pieces = [text_value(a, params) for a in c.args[:2]]
        servers.append(" / ".join(p for p in pieces if p))
    location = "; ".join(s for s in servers if s) or None

    # native SQL
    sql_texts: list[tuple[str | None, str]] = []          # (sql or None when built from parts, where)
    for c in found:
        if c.name == "Value.NativeQuery" and len(c.args) >= 2:
            sql_texts.append((text_value(c.args[1], params), c.name))
        elif c.name == "Odbc.Query" and len(c.args) >= 2:
            sql_texts.append((text_value(c.args[1], params), c.name))
        elif c.name in DATABASE_FUNCTIONS:
            for arg in c.args[2:]:
                for i, t in enumerate(arg):
                    if t.kind == "id" and t.text == "Query" and i + 1 < len(arg) and arg[i + 1].text == "=":
                        value_toks: list[Tok] = []
                        depth = 0
                        for u in arg[i + 2:]:
                            if u.kind == "p" and u.text in OPEN:
                                depth += 1
                            elif u.kind == "p" and u.text in CLOSE:
                                if depth == 0:
                                    break
                                depth -= 1
                            if depth == 0 and u.kind == "p" and u.text == ",":
                                break
                            value_toks.append(u)
                        sql_texts.append((text_value(value_toks, params), c.name))
    if sql_texts:
        tables: list[str] = []
        for sql, _ in sql_texts:
            if sql is None:
                return Source(UNKNOWN, location=location, reason="the SQL is built from parts (dynamic SQL)",
                              addresses=tuple(servers))
            got, why = sql_tables(sql, dialect)
            if why:
                return Source(UNKNOWN, location=location, reason=why, addresses=tuple(servers))
            tables += [t for t in got if t not in tables]
        return Source(NATIVE_SQL, tuple(tables), location, addresses=tuple(servers),
                      link_names=tuple(t.rsplit(".", 1)[-1] for t in tables))

    # database table, by navigation
    if db_calls:
        objects: list[str] = []
        schema = None
        for rec in _records(toks):
            if "Item" in rec:
                obj = ".".join(p for p in (rec.get("Schema"), rec["Item"]) if p)
                objects.append(obj)
            elif rec.get("Kind") == "Schema" and "Name" in rec:
                schema = rec["Name"]
            elif rec.get("Kind") in ("Table", "View") and "Name" in rec:
                objects.append(".".join(p for p in (schema, rec["Name"]) if p))
        if not objects:
            return Source(UNKNOWN, location=location, reason="it connects to a database but names no table",
                          addresses=tuple(servers))
        return Source(DATABASE, tuple(dict.fromkeys(objects)), location, addresses=tuple(servers),
                      link_names=tuple(o.rsplit(".", 1)[-1] for o in dict.fromkeys(objects)))

    # files
    file_calls = [c for c in found if c.name in FILE_FUNCTIONS]
    if file_calls:
        files, paths = [], []
        for c in file_calls:
            path = text_value(c.args[0], params) if c.args else None
            if path is None:
                return Source(UNKNOWN, reason="the file path is built from parts Countersign can't work out")
            paths.append(path)
            files.append(_file_name(path) or "(folder)")
        return Source(FILE, tuple(dict.fromkeys(files)), location="; ".join(paths), addresses=tuple(paths),
                      link_names=tuple(_stem(f) for f in dict.fromkeys(files)))

    # web
    web_calls = [c for c in found if c.name in WEB_FUNCTIONS]
    if web_calls:
        hosts, urls = [], []
        for c in web_calls:
            url = text_value(c.args[0], params) if c.args else None
            host = _host(url) if url else None
            if not host:
                return Source(UNKNOWN, reason="the address is built from parts Countersign can't work out")
            hosts.append(host)
            urls.append(url)
        return Source(WEB, tuple(dict.fromkeys(hosts)), addresses=tuple(urls))

    # another query
    defined = {t.text for i, t in enumerate(toks)             # this query's own step names (and record fields)
               if t.kind == "id" and i + 1 < len(toks) and toks[i + 1].kind == "p" and toks[i + 1].text == "="}
    referenced = [t.text for t in toks
                  if t.kind == "id" and t.text in queries and t.text not in params and t.text not in defined]
    for name in dict.fromkeys(referenced):
        if name in _seen:
            return Source(UNKNOWN, reason=f"the queries refer to each other in a loop ({name})", via=_seen)
        if len(_seen) >= max_depth:
            return Source(UNKNOWN, reason=f"more than {max_depth} queries deep", via=_seen)
        inner = source_of(queries[name], queries, params, max_depth, _seen + (name,))
        return Source(inner.kind, inner.objects, inner.location, inner.reason, (name,) + inner.via,
                      inner.addresses, inner.link_names)

    return Source(UNKNOWN, reason="no known source function")


def describe(source: Source) -> str:
    """One line for output: the kind and objects; never a path, server or anything past a host."""
    if source.kind == UNKNOWN:
        return f"couldn't check its source: {source.reason}"
    if source.kind in NO_SOURCE:
        return f"no source ({source.kind})"
    via = f" (through {', '.join(source.via)})" if source.via else ""
    return f"{source.kind}: {', '.join(source.objects)}{via}"


# ---------------------------------------------------------------- every source of one query (lineage step L1)

MODEL = "another model"
_CONNECTION = "connection"                         # a database nobody has picked a table from yet: never an answer

# The words Power BI uses for a data source's type, which settings match on (as in service_rules.connections).
SOURCE_TYPES = {
    "Sql.Database": "Sql", "Sql.Databases": "Sql", "AzureSQL.Database": "Sql", "Fabric.Warehouse": "Sql",
    "Sql.Database.Query": "Sql", "PostgreSQL.Database": "PostgreSql", "MySQL.Database": "MySql", "Odbc.DataSource": "Odbc",
    "Odbc.Query": "Odbc", "OleDb.DataSource": "OleDb", "File.Contents": "File", "Folder.Files": "Folder",
    "Folder.Contents": "Folder", "Web.Contents": "Web", "OData.Feed": "OData", "SharePoint.Files": "SharePoint",
    "SharePoint.Contents": "SharePoint", "SharePoint.Tables": "SharePoint", "AzureStorage.Blobs": "AzureBlobs",
    "AzureStorage.DataLake": "AzureDataLakeStorage", "AzureStorage.Tables": "AzureTables",
}
# Functions whose second argument is the database. For the others it is something else (Snowflake's is a compute warehouse).
_DATABASE_SECOND = {"Sql.Database", "AzureSQL.Database", "PostgreSQL.Database", "MySQL.Database",
                    "AmazonRedshift.Database", "DB2.Database", "AnalysisServices.Database", "Sql.Database.Query"}
_KEYWORDS = {"and", "as", "each", "else", "error", "false", "if", "in", "is", "meta", "not", "null", "or",
             "otherwise", "section", "shared", "then", "true", "try", "type", "optional", "nullable", "_"}
_TYPE_NAMES = {"any", "anynonnull", "binary", "date", "datetime", "datetimezone", "duration", "function", "list",
               "logical", "none", "null", "number", "record", "table", "text", "time", "type", "action"}
_CONSTRUCTORS = {"#table", "#binary", "#date", "#datetime", "#datetimezone", "#duration", "#time", "#infinity", "#nan"}
# Standard names that run code or read data nothing here can see.
_CANT_FOLLOW = {"Expression.Evaluate", "Excel.CurrentWorkbook", "Embedded.Value", "#shared", "#sections"}
# Lists made from nothing but their own arguments (a date table's usual start).
_GENERATORS = {"List.Dates", "List.DateTimes", "List.DateTimeZones", "List.Durations", "List.Numbers", "List.Times"}
_ROWS_FROM = ("Table.FromRows", "Table.FromRecords", "Table.FromColumns", "Table.FromList")
_MAX_STEPS = 5000


@dataclass(frozen=True)
class Origin:
    """One source of a query. Addresses are confidential: lineage decides what may be shown."""
    kind: str                                      # DATABASE, FILE, WEB, MODEL, ENTERED or UNKNOWN
    type: str = ""                                 # Power BI's word for the source type: Sql, Snowflake, File, Web...
    server: str | None = None
    database: str | None = None
    schema: str | None = None
    name: str | None = None                        # the table; a file's name
    path: str | None = None
    url: str | None = None
    dialect: str | None = None
    native: bool = False                           # read through native SQL
    dax: str | None = None                         # the query sent to another model
    reason: str | None = None                      # why it couldn't be worked out
    via: tuple[str, ...] = ()                      # other queries followed to get here

    @property
    def link_name(self) -> str | None:
        """The name to match with a dbt model of the same name (C5's link), or None."""
        if self.kind == DATABASE:
            return self.name
        return _stem(self.name) if self.kind == FILE and self.name else None

    @property
    def texts(self) -> tuple[str, ...]:
        """Every text a person could be inside."""
        return tuple(t for t in (self.server, self.database, self.schema, self.name, self.path, self.url, self.dax) if t)


class _CantRead(Exception):
    pass


@dataclass
class _Step:
    toks: list[Tok]
    scope: dict
    busy: bool = False


_OPAQUE = object()                                 # a function's own parameter: its value comes from the caller


def _close_of(toks: list[Tok], start: int) -> int:
    depth = 0
    for j in range(start, len(toks)):
        if toks[j].kind == "p" and toks[j].text in OPEN:
            depth += 1
        elif toks[j].kind == "p" and toks[j].text in CLOSE:
            depth -= 1
            if depth == 0:
                return j
    raise _CantRead("the query's brackets don't match")


def _expression_end(toks: list[Tok], start: int) -> int:
    """Where the expression that starts here ends: a comma or closing bracket of what it sits in, or the end."""
    depth = lets = 0
    for j in range(start, len(toks)):
        t = toks[j]
        if t.kind == "id" and t.text == "let":
            lets += 1
        elif t.kind == "id" and t.text == "in" and lets:
            lets -= 1
        elif t.kind == "p" and t.text in OPEN:
            depth += 1
        elif t.kind == "p" and t.text in CLOSE:
            if depth == 0:
                return j
            depth -= 1
        elif t.kind == "p" and t.text == "," and depth == 0 and lets == 0:
            return j
    return len(toks)


def _is(toks: list[Tok], i: int, text: str, kind: str = "p") -> bool:
    return i < len(toks) and toks[i].kind == kind and toks[i].text == text


class _Reader:
    def __init__(self, queries: dict[str, str], params: dict[str, str], max_depth: int):
        self.queries, self.params, self.max_depth = queries, params, max_depth
        self.steps = 0
        self.generated = False                     # a list was made from its own arguments

    # ---- text values: "a" & Parameter & a step that is only text
    def text(self, arg: list[Tok], scope: dict, depth: int = 0) -> str | None:
        if depth > 20:
            return None
        parts = _split_top(arg, "&")
        out = []
        for part in parts:
            if len(part) != 1:
                return None
            t = part[0]
            if t.kind == "str":
                out.append(t.text)
            elif t.kind == "id" and t.text in scope:
                step = scope[t.text]
                value = self.text(step.toks, step.scope, depth + 1) if isinstance(step, _Step) else None
                if value is None:
                    return None
                out.append(value)
            elif t.kind == "id" and t.text in self.params:
                out.append(self.params[t.text])
            else:
                return None
        return "".join(out) if parts else None

    # ---- one expression
    def expression(self, toks: list[Tok], scope: dict, stack: tuple[str, ...]) -> list[Origin]:
        self.steps += 1
        if self.steps > _MAX_STEPS:
            raise _CantRead("the queries refer to each other too many times to follow")
        out: list[Origin] = []
        inside: list[str] = []
        i = 0
        while i < len(toks):
            t = toks[i]
            if t.kind == "p":
                if t.text == "(":
                    body = self._lambda(toks, i)
                    if body is not None:
                        names, start = body
                        end = _expression_end(toks, start)
                        out += self.expression(toks[start:end], {**scope, **{n: _OPAQUE for n in names}}, stack)
                        i = end
                        continue
                if t.text in OPEN:
                    inside.append(t.text)
                elif t.text in CLOSE:
                    if not inside:
                        raise _CantRead("the query's brackets don't match")
                    inside.pop()
                if inside and inside[-1] == "[" and t.text in ("[", ","):       # a field's name isn't a reference
                    k = i + 1
                    while k < len(toks) and toks[k].kind in ("id", "num"):
                        k += 1
                    if k > i + 1 and (_is(toks, k, "=") or _is(toks, k, "]")):
                        i = k
                        continue
                i += 1
            elif t.kind == "id" and t.text == "let":
                steps, start = self._let(toks, i, scope)
                end = _expression_end(toks, start)
                out += self.expression(toks[start:end], steps, stack)
                i = end
            elif t.kind == "id" and t.text in _KEYWORDS and t.text not in scope:
                i += 1
                if t.text in ("type", "as", "is", "nullable", "optional") and i < len(toks) and toks[i].kind == "id" \
                        and toks[i].text in _TYPE_NAMES:
                    i += 1
            elif t.kind == "id":
                found, i = self._primary(toks, i, scope, stack)
                out += found
            else:
                i += 1
        if inside:
            raise _CantRead("the query's brackets don't match")
        return out

    @staticmethod
    def _lambda(toks: list[Tok], i: int) -> tuple[list[str], int] | None:
        """(parameter names, where the body starts) when "(" opens a function's parameters."""
        j = _close_of(toks, i)
        k = j + 1
        if _is(toks, k, "as", "id"):
            k += 1
            while k < len(toks) and toks[k].kind == "id":
                k += 1
        if not _is(toks, k, "=>"):
            return None
        names = []
        for part in _split_top(toks[i + 1:j]):
            ids = [p.text for p in part if p.kind == "id" and p.text != "optional"]
            names += ids[:1]
        return names, k + 1

    @staticmethod
    def _let(toks: list[Tok], i: int, outer: dict) -> tuple[dict, int]:
        scope = dict(outer)
        j = i + 1
        while True:
            if not (j < len(toks) and toks[j].kind == "id" and _is(toks, j + 1, "=")):
                raise _CantRead("a step of the query couldn't be read")
            name, start = toks[j].text, j + 2
            depth = lets = 0
            j = start
            while j < len(toks):
                t = toks[j]
                if t.kind == "p" and t.text in OPEN:
                    depth += 1
                elif t.kind == "p" and t.text in CLOSE:
                    depth -= 1
                elif t.kind == "id" and t.text == "let":
                    lets += 1
                elif t.kind == "id" and t.text == "in" and lets:
                    lets -= 1
                elif t.kind == "id" and t.text == "in" and depth == 0:
                    break
                elif t.kind == "p" and t.text == "," and depth == 0 and lets == 0:
                    break
                if depth < 0:
                    raise _CantRead("the query's brackets don't match")
                j += 1
            if j >= len(toks):
                raise _CantRead("the query has a let without an in")
            scope[name] = _Step(toks[start:j], scope)              # steps may name each other in any order
            if toks[j].text == "in":
                return scope, j + 1
            j += 1

    # ---- a name, a call, and the {[...]}[Data] steps after it
    def _primary(self, toks: list[Tok], i: int, scope: dict, stack: tuple[str, ...]) -> tuple[list[Origin], int]:
        name, j = toks[i].text, i + 1
        args: list[list[Tok]] | None = None
        if _is(toks, j, "("):
            end = _close_of(toks, j)
            args = _split_top(toks[j + 1:end])
            j = end + 1
        found = self._call(name, args, scope, stack) if args is not None else self._name(name, scope, stack)
        while j < len(toks) and toks[j].kind == "p" and toks[j].text in "{[":
            end = _close_of(toks, j)
            inner = toks[j + 1:end]
            if toks[j].text == "{":
                record = self._record(inner, scope) if _is(inner, 0, "[") else None
                found = [self._pick(o, record) if o.kind == _CONNECTION else o for o in found]
                found += self.expression(inner, scope, stack)
            elif not (len(inner) == 1 and inner[0].text == "Data"):
                found = [replace(o, reason="a step on the connection isn't one Countersign knows")
                         if o.kind == _CONNECTION else o for o in found]
            j = end + 1
            if _is(toks, j, "?"):
                j += 1
        return found, j

    def _name(self, name: str, scope: dict, stack: tuple[str, ...]) -> list[Origin]:
        if name in scope:
            step = scope[name]
            if step is _OPAQUE:
                return []
            if step.busy:
                return [Origin(UNKNOWN, reason=f"the query's steps refer to each other in a loop ({name})")]
            step.busy = True
            try:
                return self.expression(step.toks, step.scope, stack)
            finally:
                step.busy = False
        if name in self.params:
            return []
        if name in self.queries:
            if name in stack:
                return [Origin(UNKNOWN, reason=f"the queries refer to each other in a loop ({name})")]
            if len(stack) > self.max_depth:
                return [Origin(UNKNOWN, reason=f"more than {self.max_depth} queries deep")]
            inner = self.expression(tokens(self.queries[name]), {}, stack + (name,))
            return [replace(o, via=(name,) + o.via) for o in inner]
        if name in _CANT_FOLLOW:
            return [Origin(UNKNOWN, reason=f"{name} can't be followed")]
        if name in DATABASE_FUNCTIONS or name in FILE_FUNCTIONS or name in WEB_FUNCTIONS or name == "Value.NativeQuery":
            return [Origin(UNKNOWN, reason=f"{name} is handed to another function, so what it reads isn't known")]
        if name in _CONSTRUCTORS or name in _KEYWORDS or ("." in name and _namespace(name) in STANDARD):
            return []
        if "." in name:
            return [Origin(UNKNOWN, reason=f"unknown function {name}")]
        return [Origin(UNKNOWN, reason=f"it names {name}, which isn't a query in this model")]

    def _call(self, name: str, args: list[list[Tok]], scope: dict, stack: tuple[str, ...]) -> list[Origin]:
        def inside(which: list[list[Tok]]) -> list[Origin]:
            return [o for a in which for o in self.expression(a, scope, stack)]
        if name in scope or name in self.queries:                  # a function written in the query or the model
            return self._name(name, scope, stack) + inside(args)
        if name == "Value.NativeQuery":
            sql = self.text(args[1], scope) if len(args) > 1 else None
            on = self.expression(args[0], scope, stack) if args else []
            out = []
            for o in on:
                out += self._sql(o, sql) if o.kind == _CONNECTION else [o]
            if not any(o.kind == _CONNECTION for o in on):
                out.append(Origin(UNKNOWN, native=True, reason="the connection its SQL runs on couldn't be worked out"))
            return out + inside(args[2:])
        if name in DATABASE_FUNCTIONS:
            return self._database(name, args, scope) + inside(args)
        if name in FILE_FUNCTIONS:
            path = self.text(args[0], scope) if args else None
            if path is None:
                return [Origin(UNKNOWN, SOURCE_TYPES[name],
                               reason="the file path is built from parts Countersign can't work out")] + inside(args)
            return [Origin(FILE, SOURCE_TYPES[name], path=path, name=_file_name(path) or "(folder)")] + inside(args[1:])
        if name in WEB_FUNCTIONS:
            url = self.text(args[0], scope) if args else None
            if not url or not _host(url):
                return [Origin(UNKNOWN, SOURCE_TYPES[name],
                               reason="the address is built from parts Countersign can't work out")] + inside(args)
            return [Origin(WEB, SOURCE_TYPES[name], url=url)] + inside(args[1:])
        if name == "#table":
            return [Origin(ENTERED)] + inside(args)
        if name in _ROWS_FROM:
            names = {t.text for a in args for t in a if t.kind == "id"}
            if names & {"Binary.Decompress", "Binary.FromText"}:   # Desktop's "Enter data": never decoded
                return [Origin(ENTERED)]
            found = inside(args)
            return found if found or names - _KEYWORDS - _TYPE_NAMES else [Origin(ENTERED)]
        self.generated = self.generated or name in _GENERATORS
        return self._name(name, scope, stack) + inside(args)

    def _database(self, name: str, args: list[list[Tok]], scope: dict) -> list[Origin]:
        kind = SOURCE_TYPES.get(name, name.split(".", 1)[0])
        plain = [None if a and _is(a, 0, "[") else a for a in args]          # an options record isn't a server
        server = self.text(plain[0], scope) if plain and plain[0] else None
        second = plain[1] if len(plain) > 1 and name in _DATABASE_SECOND else None
        database = self.text(second, scope) if second else None
        reason = None
        if (plain and plain[0] and server is None) or (second and database is None):
            reason = "the server or database is built from parts Countersign can't work out"
        conn = Origin(_CONNECTION, kind, server, database, dialect=DATABASE_FUNCTIONS[name], reason=reason)
        if name == "Odbc.Query":
            return self._sql(conn, self.text(args[1], scope) if len(args) > 1 else None)
        for arg in args:
            if _is(arg, 0, "["):
                for part in _split_top(arg[1:_close_of(arg, 0)]):
                    if len(part) > 2 and part[0].text == "Query" and _is(part, 1, "="):
                        return self._sql(conn, self.text(part[2:], scope))
        return [conn]

    @staticmethod
    def _sql(conn: Origin, sql: str | None) -> list[Origin]:
        """The tables a native query reads, on this connection."""
        if conn.type == "AnalysisServices":
            return [replace(conn, kind=MODEL, dax=sql, reason=conn.reason or (
                None if sql else "the query sent to the other model is built from parts"))]
        if conn.reason or sql is None:
            return [replace(conn, kind=UNKNOWN, native=True, reason=conn.reason or "the SQL is built from parts (dynamic SQL)")]
        reads, reasons = sql_reads(sql, conn.dialect)
        return ([replace(conn, kind=DATABASE, database=db or conn.database, schema=schema or conn.schema, name=table, native=True)
                 for db, schema, table in reads]
                + [replace(conn, kind=UNKNOWN, native=True, reason=why) for why in reasons])

    def _record(self, toks: list[Tok], scope: dict) -> dict[str, str | None] | None:
        """[Schema="dbo", Item=Name] -> its text fields; None for a field that couldn't be worked out."""
        out: dict[str, str | None] = {}
        for part in _split_top(toks[1:_close_of(toks, 0)]):
            if len(part) < 3 or part[0].kind != "id" or not _is(part, 1, "="):
                return None
            out[part[0].text] = self.text(part[2:], scope)
        return out

    @staticmethod
    def _pick(conn: Origin, record: dict[str, str | None] | None) -> Origin:
        """One navigation step: a database, a schema or the table itself."""
        if conn.reason:
            return conn
        if not record:
            return replace(conn, reason="a step on the connection isn't one Countersign knows")
        if any(v is None for k, v in record.items() if k in ("Schema", "Item", "Name", "Id", "Kind")):
            return replace(conn, reason="the table's name is built from parts Countersign can't work out")
        kind = (record.get("Kind") or record.get("ItemKind") or "").lower()
        name = record.get("Name") or record.get("Id")
        if record.get("Item"):
            return replace(conn, kind=DATABASE, schema=record.get("Schema") or conn.schema, name=record["Item"])
        if record.get("Schema") and name and kind in ("", "table", "view"):
            return replace(conn, kind=DATABASE, schema=record["Schema"], name=name)
        if kind == "schema" or (record.get("Schema") and not name):
            return replace(conn, schema=name or record["Schema"])
        if kind in ("table", "view") and name:
            return replace(conn, kind=DATABASE, schema=record.get("Schema") or conn.schema, name=name)
        if kind == "database" and name:
            return replace(conn, database=name)
        if name and not kind and conn.schema:
            return replace(conn, kind=DATABASE, name=name)
        if name and not kind and conn.database is None:
            return replace(conn, database=name)
        return replace(conn, reason="a step on the connection isn't one Countersign knows")


def _finished(o: Origin) -> Origin:
    if o.kind != _CONNECTION:
        return o
    if o.type == "AnalysisServices":
        return replace(o, kind=MODEL, reason=o.reason or "it reads another model, but not which of its tables")
    return replace(o, kind=UNKNOWN, reason=o.reason or "it connects to a database but names no table")


def entity_source(m_text: str, entity: str, schema: str | None, queries: dict[str, str], params: dict[str, str],
                  max_depth: int = 5) -> tuple[Origin, ...]:
    """The source of a table Desktop stores as a name on a shared connection (a DirectQuery or Direct Lake table): the
    table `entity` on the connection that m_text makes."""
    reader = _Reader(queries, params, max_depth)
    try:
        found = reader.expression(tokens(m_text), {}, ())
    except (_CantRead, RecursionError):
        found = []
    if len(found) != 1 or found[0].kind != _CONNECTION:
        return (Origin(UNKNOWN, reason="the connection the table is read through couldn't be worked out"),)
    conn = found[0]
    if conn.reason:
        return (_finished(conn),)
    kind = MODEL if conn.type == "AnalysisServices" else DATABASE
    return (replace(conn, kind=kind, schema=schema or conn.schema, name=entity),)


def sources_of(m_text: str, queries: dict[str, str], params: dict[str, str], max_depth: int = 5,
               _seen: tuple[str, ...] = ()) -> tuple[Origin, ...]:
    """Every source of one M query, in the order it is reached from the query's result. A step nothing uses isn't a source
    (M never runs it). A part that couldn't be worked out is an Origin of kind UNKNOWN with the reason, beside the ones that
    could: never left out. Same arguments as source_of."""
    reader = _Reader(queries, params, max_depth)
    try:
        found = [_finished(o) for o in reader.expression(tokens(m_text), {}, _seen)]
    except _CantRead as e:
        return (Origin(UNKNOWN, reason=str(e)),)
    except RecursionError:
        return (Origin(UNKNOWN, reason="the query is nested too deeply to follow"),)
    kept: dict[Origin, Origin] = {}
    for o in found:
        kept.setdefault(replace(o, via=()), o)
    if not kept and reader.generated:
        return (Origin(ENTERED, reason="a generated list"),)
    return tuple(kept.values()) or (Origin(UNKNOWN, reason="no known source function"),)
