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

No network, nothing from the AI side. sqlglot only parses text.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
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

def sql_tables(sql: str, dialect: str | None) -> tuple[tuple[str, ...], str | None]:
    """(tables, reason it couldn't be checked). Stored procedures and anything but a query can't be checked."""
    import sqlglot
    from sqlglot import exp
    from sqlglot.errors import SqlglotError

    head = sql.strip().split(None, 1)[0].upper() if sql.strip() else ""
    if head in ("EXEC", "EXECUTE", "CALL"):
        return (), f"a stored procedure ({head}) can't be traced"
    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except SqlglotError:
        return (), "the SQL couldn't be parsed"
    except Exception as e:  # noqa: BLE001 - a parser crash must never look like a traced source
        return (), f"the SQL couldn't be parsed ({e.__class__.__name__})"
    if not statements:
        return (), "no SQL statement found"
    tables: list[str] = []
    for st in statements:
        if not isinstance(st, (exp.Select, exp.Union, exp.Subquery)) and not isinstance(st, exp.Query):
            return (), f"not a query ({st.key.upper()}): only SELECT can be traced"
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
