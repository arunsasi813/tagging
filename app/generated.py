"""Every report, tagged file and test run that was generated, kept as a Parquet file."""
import hashlib
import json

from . import db, store
from .db import UserError
from .values import to_text
from .workbook import Writer


class Sheet:
    """A finished table: what goes on screen, into Excel, and into the history. `also` holds small summaries of it."""

    def __init__(self, title, headers, types, rows, total=None, decimals=None, intro=(), added_from=None, also=()):
        self.title, self.headers, self.types, self.total = title, list(headers), list(types), total
        self.rows, self.decimals, self.intro, self.added_from, self.also = list(rows), decimals, list(intro), added_from, list(also)

    def write_excel(self, path):
        book = Writer(path, self.decimals)
        for sheet in [*self.also, self]:
            book.table(sheet.title, sheet.headers, sheet.types, sheet.rows, intro=sheet.intro, total=sheet.total, added_from=sheet.added_from)
        book.close()


def keep(con, kind, name, dataset, period_from, period_to, sheet):
    """Add a sheet to the history. Generating exactly the same thing again only updates its time."""
    columns = [list(c) for c in zip(*sheet.rows)] or [[] for _ in sheet.headers]
    types = list(sheet.types)
    for i, values in enumerate(columns):
        # A label such as "(blank)" can sit in a date or number column of a report.
        if types[i] != "text" and any(isinstance(v, str) for v in values) and not _all_dates(types[i], values):
            types[i], columns[i] = "text", [to_text(v) for v in values]
    layout = {"title": sheet.title, "headers": sheet.headers, "types": types, "total": sheet.total,
              "decimals": sheet.decimals, "intro": sheet.intro, "added_from": sheet.added_from,
              "also": [{"title": a.title, "headers": a.headers, "types": a.types, "rows": [list(r) for r in a.rows]} for a in sheet.also]}
    digest = hashlib.sha256(json.dumps([kind, name, dataset, period_from, period_to, sheet.headers, sheet.total, sheet.decimals, layout["also"]]).encode())
    for values in columns:
        digest.update(repr(values).encode())
    digest = digest.hexdigest()
    same = con.execute("SELECT id FROM generated WHERE digest = ?", (digest,)).fetchone()
    if same:
        con.execute("UPDATE generated SET created_at = ?, layout = ? WHERE id = ?", (db.now(), json.dumps(layout), same["id"]))
        return same["id"]
    names = []
    for header in sheet.headers:
        name_, n = header, 2
        while name_ in names:
            name_, n = f"{header} ({n})", n + 1
        names.append(name_)
    path = f"generated/{kind}_{db.stamp()}.parquet"
    arrow = {"count": "integer"}
    store.write(db.data_dir() / path, store.pa.table([store.column(v, arrow.get(t, t)) for v, t in zip(columns, types)], names=names))
    return con.execute(
        "INSERT INTO generated(kind, name, dataset, period_from, period_to, created_at, row_count, path, digest, layout) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (kind, name, dataset, period_from, period_to, db.now(), len(sheet.rows), path, digest, json.dumps(layout))).lastrowid


def _all_dates(dtype, values):
    return dtype == "date" and all(v is None or v[:4].isdigit() for v in values)


def history(con):
    return [dict(r) for r in con.execute(
        "SELECT id, kind, name, dataset, period_from, period_to, created_at, row_count FROM generated ORDER BY created_at DESC, id DESC")]


def open_kept(con, kept_id):
    row = con.execute("SELECT * FROM generated WHERE id = ?", (kept_id,)).fetchone()
    if row is None:
        raise UserError("This file is no longer in the history.")
    table = store.read(store.path_of(row))
    layout = json.loads(row["layout"])
    layout["also"] = [Sheet(**a) for a in layout.get("also", [])]
    return row, Sheet(rows=zip(*(store.values(table, n) for n in table.column_names)), **layout)
