"""Fields that lines can be shown, filtered and reported by, and running SQL over the Parquet files."""
import threading
from dataclasses import dataclass

import duckdb
import pyarrow as pa

from . import db, store
from .db import UserError, source_key
from .values import to_number, to_text

OPS = {
    "equals", "not_equals", "one_of", "starts_with", "contains", "greater", "less", "blank", "not_blank",
}


def lines_of(con, dataset, batches, keys=None):
    """One table with the lines of these batches and a period column, holding just `keys` when given."""
    types = {c["key"]: store.ARROW[c["dtype"]] for c in db.upload_columns(con)}
    for t in db.tag_columns(con, dataset):
        types[t["key"]] = types[source_key(t["key"])] = pa.string()
    types = {"row_no": pa.int64()} | {k: v for k, v in types.items() if keys is None or k in keys}
    parts = []
    for batch in batches:
        # One month is likely to be asked for again, so it is kept loaded; many months are read as needed.
        table = store.load(batch) if len(batches) == 1 else store.read(store.path_of(batch), list(types))
        n = table.num_rows
        arrays = [table.column(k) if k in table.column_names else pa.nulls(n, t) for k, t in types.items()]
        parts.append(pa.table([*arrays, pa.repeat(batch["period"], n)], names=[*types, "period"]))
    if not parts:
        return pa.table({k: pa.nulls(0, t) for k, t in (types | {"period": pa.string()}).items()})
    return pa.concat_tables(parts, promote_options="permissive")


_engine, _engine_lock = [], threading.Lock()


class Sql:
    """Runs queries over one or more tables: with Sql(l=table) as sql: sql.rows("SELECT ... FROM l")."""

    def __init__(self, **tables):
        # Starting the engine is slow, so it is started once. A cursor sees only the tables given to it.
        with _engine_lock:
            if not _engine:
                _engine.append(duckdb.connect())
            self._duck = _engine[0].cursor()
        for name, table in tables.items():
            self._duck.register(name, table)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._duck.close()

    def rows(self, query, params=()):
        return self._duck.execute(query, list(params)).fetchall()

    def row(self, query, params=()):
        return self.rows(query, params)[0]

    def dicts(self, query, params=()):
        found = self._duck.execute(query, list(params))
        names = [d[0] for d in found.description]
        return [dict(zip(names, r)) for r in found.fetchall()]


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
        for word in (search or "").split():
            text = " || ' ' || ".join(
                f"ifnull({f.sql}, '')" for f in self.map.values() if f.kind != "info" and f.dtype == "text")
            parts.append(f"instr(lower({text}), lower(?)) > 0")
            params.append(word)
        return " AND ".join(parts) or "1", params

    def _condition(self, field, op, value):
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
        if field.dtype in ("number", "integer") and op in ("equals", "not_equals", "greater", "less", "one_of"):
            def cast(v):
                try:
                    return to_number(v)
                except ValueError:
                    raise UserError(f"{field.name} is a number column, so “{v}” cannot be used to filter it.") from None
            left, mark = sql, "?"
        else:
            def cast(v):
                return v
            left, mark = f"lower(CAST({sql} AS VARCHAR))", "lower(?)"
        if op == "equals":
            return f"{left} = {mark}", [cast(value)]
        if op == "not_equals":
            return f"({sql} IS NULL OR {left} <> {mark})", [cast(value)]
        if op == "greater":
            return f"{left} > {mark}", [cast(value)]
        if op == "less":
            return f"{left} < {mark}", [cast(value)]
        if op == "one_of":
            items = [cast(v.strip()) for v in value.split(",") if v.strip()]
            return f"{left} IN ({', '.join([mark] * len(items))})", items
        if op == "starts_with":
            return f"substr({left}, 1, length(?)) = {mark}", [value, value]
        return f"instr({left}, {mark}) > 0", [value]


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


def fits(filters, dtypes, get):
    """The same filters as Fields.where, for one line in Python. Steps use it while tags are still being worked out."""
    return all(_fits(f["op"], dtypes.get(f["col"], "text"), get(f["col"]), to_text(f.get("value"))) for f in filters)


def _fits(op, dtype, have, want):
    if op == "blank":
        return have is None
    if op == "not_blank":
        return have is not None
    if have is None:
        return op == "not_equals"
    if dtype in ("number", "integer") and op not in ("starts_with", "contains"):
        a, cast = have, to_number
    else:
        a, cast = str(to_text(have)).lower(), str.lower
    if op == "one_of":
        return a in [cast(v.strip()) for v in want.split(",") if v.strip()]
    b = cast(want)
    return {
        "equals": lambda: a == b, "not_equals": lambda: a != b, "greater": lambda: a > b, "less": lambda: a < b,
        "starts_with": lambda: a.startswith(b), "contains": lambda: b in a,
    }[op]()
