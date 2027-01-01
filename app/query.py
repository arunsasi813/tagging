"""Fields that lines can be shown, filtered and reported by, and running SQL over the lines."""
import threading
from dataclasses import dataclass

import duckdb
import numpy as np
import pyarrow as pa

from . import db, patterns, store
from .db import UserError, source_key
from .values import to_number, to_text

OPS = {
    "equals", "not_equals", "one_of", "starts_with", "ends_with", "contains", "not_contains", "matches",
    "greater", "at_least", "less", "at_most", "blank", "not_blank",
}


def column_types(con, dataset):
    types = {"row_no": pa.int64()} | {c["key"]: store.type_of(c["key"], c["dtype"]) for c in db.upload_columns(con)}
    for t in db.tag_columns(con, dataset):
        types[t["key"]] = types[source_key(t["key"])] = store.REPEATING
    return types


def lines_of(con, dataset, batches, keys=None):
    """One table with the lines of these batches and a period column, holding just `keys` when given."""
    types = {k: v for k, v in column_types(con, dataset).items() if keys is None or k == "row_no" or k in keys}
    parts = []
    for batch, found in zip(batches, store.columns_of(batches, set(types))):
        n = batch["line_count"]
        arrays = [found[k] if k in found else pa.nulls(n, t) for k, t in types.items()]
        period = pa.DictionaryArray.from_arrays(np.zeros(n, np.int32), [batch["period"]])
        parts.append(pa.table([*arrays, period], names=[*types, "period"]))
    if not parts:
        return pa.table({k: pa.nulls(0, t) for k, t in (types | {"period": store.REPEATING}).items()})
    return pa.concat_tables(parts)


_engine, _engine_lock = [], threading.Lock()


def engine():
    """A connection to the one SQL engine. Starting it is slow, so that is done once; a cursor has its own tables."""
    with _engine_lock:
        if not _engine:
            _engine.append(duckdb.connect())
        return _engine[0].cursor()


class Sql:
    """Runs queries over one or more tables: with Sql(l=table) as sql: sql.rows("SELECT ... FROM l")."""

    def __init__(self, **tables):
        self._duck = engine()
        for name, table in tables.items():
            self.add(name, table)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._duck.close()

    def add(self, name, table):
        self._duck.register(name, table)

    def run(self, query, params=()):
        self._duck.execute(query, list(params)).fetchall()

    def rows(self, query, params=()):
        return self._duck.execute(query, list(params)).fetchall()

    def row(self, query, params=()):
        return self.rows(query, params)[0]

    def dicts(self, query, params=()):
        found = self._duck.execute(query, list(params))
        names = [d[0] for d in found.description]
        return [dict(zip(names, r)) for r in found.fetchall()]

    def arrays(self, query, params=()):
        """{column: numpy array}. For whole numbers without blanks."""
        return self._duck.execute(query, list(params)).fetchnumpy()

    def table(self, query, params=()):
        """The result as an Arrow table."""
        return self._duck.sql(query, params=list(params)).to_arrow_table()


@dataclass
class Field:
    key: str
    name: str
    dtype: str
    sql: str
    kind: str  # upload, tag or info
    needs: tuple = ()  # the stored columns the SQL reads


class Fields:
    def __init__(self, con, dataset):
        self.dataset = db.check_dataset(dataset)
        self.tags = db.tag_columns(con, dataset)
        self.steps = [dict(r) for r in con.execute(
            "SELECT id, name FROM steps WHERE dataset = ? ORDER BY state = 'deleted', position, id", (dataset,))]
        tags, sources = tuple(t["key"] for t in self.tags), tuple(source_key(t["key"]) for t in self.tags)
        self.map = {
            "period": Field("period", "Period", "text", "l.period", "info"),
            "status": Field("status", "Tag status", "text", status_sql(self.tags), "info", tags),
            "tagged_by": Field("tagged_by", "Tagged by", "text", tagged_by_sql(sources, self.steps), "info", sources),
            "row_no": Field("row_no", "Row in file", "integer", "l.row_no", "info"),
        }
        for t in self.tags:
            self.map[t["key"]] = Field(t["key"], t["name"], "text", "l." + t["key"], "tag", (t["key"],))
        for c in db.upload_columns(con):
            sql = date_sql("l." + c["key"]) if c["dtype"] == "date" else "l." + c["key"]
            self.map[c["key"]] = Field(c["key"], c["name"], c["dtype"], sql, "upload", (c["key"],))

    def __getitem__(self, key) -> Field:
        # Every column name that reaches SQL passes through here.
        if key not in self.map:
            raise UserError(f"The column “{key}” no longer exists. Choose another one.")
        return self.map[key]

    def needs(self, *keys, filters=()):
        """The stored columns that must be loaded to show these fields and apply these filters."""
        return {column for key in [*keys, *(f["col"] for f in filters)] for column in self[key].needs}

    def where(self, filters, search=None):
        """Turn filters into (sql, params). All filters must hold."""
        parts, params = [], []
        for f in filters or []:
            part, values = self._condition(self[f["col"]], f["op"], f.get("value"))
            parts.append(part)
            params += values
        everywhere = [f for f in self.map.values() if f.kind != "info" and f.dtype == "text"]
        for word in (search or "").split():
            part, values = has_word(everywhere, word)
            parts.append(part)
            params += values
        return " AND ".join(parts) or "1", params

    def searched(self, search):
        """The columns a search looks in."""
        return {f.key for f in self.map.values() if f.kind != "info" and f.dtype == "text"} if (search or "").split() else set()

    def _condition(self, field, op, value):
        return condition(field, op, value)


def has_word(fields, word):
    """True when any of these text columns has the word in it: (sql, params)."""
    return "(" + " OR ".join(f"contains(lower({f.sql}), ?)" for f in fields) + ")", [word.lower()] * len(fields)


def condition(field, op, value):
    sql = field.sql
    if op not in OPS:
        raise UserError(f"Unknown filter “{op}”.")
    if op == "blank":
        return f"{sql} IS NULL", []
    if op == "not_blank":
        return f"{sql} IS NOT NULL", []
    value = to_text(value)
    if value is None:
        raise UserError(f"Enter a value for the {field.name} filter, or remove it.")
    if field.dtype in ("number", "integer") and op in ("equals", "not_equals", "greater", "at_least", "less", "at_most", "one_of"):
        def cast(v):
            try:
                return to_number(v)
            except ValueError:
                raise UserError(f"{field.name} is a number column, so “{v}” cannot be used to filter it.") from None
        left, mark = sql, "?"
    else:
        def cast(v):
            return v
        left, mark = f"lower({text_sql(field)})", "lower(?)"
    if op == "equals":
        return f"{left} = {mark}", [cast(value)]
    if op == "not_equals":
        return f"({sql} IS NULL OR {left} <> {mark})", [cast(value)]
    if op == "greater":
        return f"{left} > {mark}", [cast(value)]
    if op == "at_least":
        return f"{left} >= {mark}", [cast(value)]
    if op == "less":
        return f"{left} < {mark}", [cast(value)]
    if op == "at_most":
        return f"{left} <= {mark}", [cast(value)]
    if op == "one_of":
        items = [cast(v.strip()) for v in value.split(",") if v.strip()]
        return f"{left} IN ({', '.join([mark] * len(items))})", items
    if op == "starts_with":
        return f"starts_with({left}, {mark})", [value]
    if op == "ends_with":
        return f"ends_with({left}, {mark})", [value]
    if op == "matches":
        return f"{norm_sql(text_sql(field))} LIKE ? ESCAPE '\\'", [patterns.like(value)]
    if op == "not_contains":
        return f"({sql} IS NULL OR NOT contains({left}, {mark}))", [value]
    return f"contains({left}, {mark})", [value]


def norm_sql(sql):
    """values.norm in SQL: how rules compare text."""
    return f"trim(regexp_replace(replace(lower({sql}), 'ß', 'ss'), '[\\s\\p{{Z}}]+', ' ', 'g'))"


def norm_code_sql(normed):
    """values.norm_code in SQL, for text that went through norm_sql."""
    return f"CASE WHEN regexp_full_match({normed}, '[0-9]+') THEN coalesce(nullif(ltrim({normed}, '0'), ''), '0') ELSE {normed} END"


def text_sql(field):
    """A column as the text that rules compare, the way values.to_text writes it."""
    if field.dtype == "number":
        return f"CASE WHEN {field.sql} = trunc({field.sql}) AND abs({field.sql}) < 1e15 THEN CAST(CAST({field.sql} AS BIGINT) AS VARCHAR) ELSE CAST({field.sql} AS VARCHAR) END"
    return field.sql if field.dtype in ("text", "date") else f"CAST({field.sql} AS VARCHAR)"


def date_sql(sql):
    """Dates come out of SQL the way they are stored in Python: ISO text, with a time only when there is one."""
    return f"CASE WHEN {sql} = date_trunc('day', {sql}) THEN strftime({sql}, '%Y-%m-%d') ELSE strftime({sql}, '%Y-%m-%d %H:%M:%S') END"


def status_sql(tags):
    required = [t["key"] for t in tags if t["required"]]
    done = " AND ".join(f"l.{k} IS NOT NULL" for k in required)
    some = " OR ".join(f"l.{t['key']} IS NOT NULL" for t in tags)
    return f"CASE WHEN {done} THEN 'Tagged' WHEN {some} THEN 'Part tagged' ELSE 'Untagged' END"


def used_sql(sources, source):
    """True when any of the line's tags came from this source."""
    return "(" + " OR ".join(f"l.{s} IS NOT DISTINCT FROM '{source}'" for s in sources) + ")"


def tagged_by_sql(sources, steps):
    parts = [
        f"CASE WHEN {used_sql(sources, 'step:' + str(s['id']))} THEN '{s['name'].replace(chr(39), chr(39) * 2)}' END" for s in steps]
    return (
        f"CASE WHEN {used_sql(sources, 'manual')} THEN 'Manual' WHEN {used_sql(sources, 'suggestion')} THEN 'Suggestion' "
        f"WHEN {used_sql(sources, 'file')} THEN 'Uploaded file' ELSE nullif(concat_ws(' + ', {', '.join(parts) or 'NULL'}), '') END")
