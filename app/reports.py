"""Saved report definitions, and running them over a range of periods."""
import json
import sqlite3
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel

from . import db
from .db import UserError
from .defaults import DATASETS
from .generated import Sheet
from .query import Fields, Sql, lines_of

BLANK = "(blank)"
MAX_ACROSS = 200


class Filter(BaseModel):
    col: str
    op: str
    value: str | None = None


class Measure(BaseModel):
    col: str = ""
    agg: Literal["sum", "count"] = "sum"


class Definition(BaseModel):
    dataset: Literal["flown", "bs"]
    type: Literal["summary", "detail"]
    rows: list[str] = []          # summary: one line per combination of these
    column: str | None = None     # summary: spread this column's values across the top
    values: list[Measure] = []    # summary: what to add up
    columns: list[str] = []       # detail: columns to list
    filters: list[Filter] = []
    totals: bool = True
    decimals: Literal[0, 2] = 2


def list_reports(con):
    return [{"id": r["id"], "name": r["name"], "definition": json.loads(r["definition"])}
            for r in con.execute("SELECT * FROM reports ORDER BY name")]


def save_report(con, name, definition, report_id=None):
    name = name.strip()
    if not name:
        raise UserError("Give the report a name.")
    _check(Fields(con, definition.dataset), definition)
    try:
        if report_id is None:
            return con.execute("INSERT INTO reports(name, definition) VALUES(?,?)", (name, definition.model_dump_json())).lastrowid
        if not con.execute("UPDATE reports SET name = ?, definition = ? WHERE id = ?",
                           (name, definition.model_dump_json(), report_id)).rowcount:
            raise UserError("This report no longer exists.")
        return report_id
    except sqlite3.IntegrityError:
        raise UserError(f"There is already a report called {name}.") from None


def get_report(con, report_id):
    row = con.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
    if row is None:
        raise UserError("This report no longer exists.")
    return row["name"], Definition.model_validate_json(row["definition"])


def _check(fields, d):
    if d.type == "detail":
        if not d.columns:
            raise UserError("Choose at least one column to list.")
        for c in d.columns:
            fields[c]
    else:
        if not d.rows:
            raise UserError("Choose at least one column to group by.")
        if not d.values:
            raise UserError("Choose at least one value to show.")
        for c in [*d.rows, *([d.column] if d.column else [])]:
            fields[c]
        for m in d.values:
            if m.agg == "sum" and fields[m.col].dtype not in ("number", "integer"):
                raise UserError(f"{fields[m.col].name} is not a number column, so it cannot be added up.")
    fields.where([f.model_dump() for f in d.filters])


def run(con, d, period_from, period_to, limit=None):
    """Returns {headers, types, rows, total, row_count}. `limit` cuts the rows, never the totals."""
    db.check_period(period_from)
    db.check_period(period_to)
    if period_from > period_to:
        raise UserError("The first period is after the last one.")
    fields = Fields(con, d.dataset)
    _check(fields, d)
    where, params = fields.where([f.model_dump() for f in d.filters])
    shown = d.columns if d.type == "detail" else [*d.rows, *([d.column] if d.column else []), *(m.col for m in d.values if m.agg == "sum")]
    needs = fields.needs("row_no", *shown, filters=[f.model_dump() for f in d.filters])
    lines = lines_of(con, d.dataset, db.active_batches(con, d.dataset, period_from, period_to), needs)
    with Sql(l=lines) as sql:
        return (_detail if d.type == "detail" else _summary)(sql, fields, d, where, params, limit)


def _sum(field):
    return f"fsum({field.sql})" if field.dtype == "number" else f"SUM({field.sql})"


def _detail(sql, fields, d, where, params, limit):
    cols = [fields[c] for c in d.columns]
    numeric = [f.dtype == "number" for f in cols]
    sums = ", ".join(_sum(f) if n else "NULL" for f, n in zip(cols, numeric))
    count, *total = sql.row(f"SELECT COUNT(*), {sums} FROM l WHERE {where}", params)
    rows = sql.rows(
        f"SELECT {', '.join(f.sql for f in cols)} FROM l WHERE {where} ORDER BY l.period, l.row_no"
        + (f" LIMIT {int(limit)}" if limit else ""), params)
    if not numeric[0]:
        total[0] = "Total"
    return {
        "headers": [f.name for f in cols], "types": [f.dtype for f in cols], "rows": [list(r) for r in rows],
        "total": total if d.totals and any(numeric) and count else None, "row_count": count}


def _summary(sql, fields, d, where, params, limit):
    groups = [fields[c] for c in d.rows]
    across = fields[d.column] if d.column else None
    keys = groups + ([across] if across else [])
    measures = [(_sum(fields[m.col]), fields[m.col].name, "number") if m.agg == "sum"
                else ("COUNT(*)", "Lines", "count") for m in d.values]
    data = sql.rows(
        f"SELECT {', '.join([f.sql for f in keys] + [m[0] for m in measures])} FROM l WHERE {where} "
        f"GROUP BY {', '.join(str(i + 1) for i in range(len(keys)))}", params)

    n, width = len(groups), len(measures)
    spread = sorted({r[n] for r in data}, key=_order) if across else [None]
    if len(spread) > MAX_ACROSS:
        raise UserError(f"{across.name} has {len(spread)} different values, too many to spread across the top. Group by it instead.")
    offset = {v: i * width for i, v in enumerate(spread)}
    with_row_total = across is not None and len(spread) > 1
    cells = len(spread) * width + (width if with_row_total else 0)
    table = defaultdict(lambda: [None] * cells)
    for r in data:
        line = table[tuple(r[:n])]
        for i in range(width):
            value = r[len(keys) + i] or 0
            line[(offset[r[n]] if across else 0) + i] = value
            if with_row_total:
                line[len(spread) * width + i] = (line[len(spread) * width + i] or 0) + value

    names = [m[1] for m in measures]
    if across:
        labels = [BLANK if v is None else str(v) for v in spread] + (["Total"] if with_row_total else [])
        value_headers = [label if width == 1 else f"{label} · {name}" for label in labels for name in names]
    else:
        value_headers = names
    rows = [[BLANK if k is None else k for k in key] + line
            for key, line in sorted(table.items(), key=lambda item: [_order(k) for k in item[0]])]
    total = None
    if d.totals and rows:
        total = ["Total"] + [None] * (n - 1) + [sum(line[n + i] or 0 for line in rows) for i in range(cells)]
    return {
        "headers": [f.name for f in groups] + value_headers,
        "types": [f.dtype for f in groups] + [m[2] for m in measures] * (cells // width),
        "rows": rows[:limit] if limit else rows, "total": total, "row_count": len(rows)}


def _order(value):
    """Blanks last, numbers before text."""
    return (value is None, isinstance(value, str), str(value).casefold() if isinstance(value, str) else value or 0)


def sheet(name, d, period_from, period_to, result):
    """A finished report, ready for Excel and the history."""
    periods = period_from if period_from == period_to else f"{period_from} to {period_to}"
    intro = [name, f"{DATASETS[d.dataset]}, {periods}. Made {db.now().replace('T', ' ')}."]
    return Sheet("Report", result["headers"], result["types"], result["rows"], result["total"], d.decimals, intro)
