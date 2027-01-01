"""Checking an uploaded file and importing it into a period."""
import json
import re
import shutil
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pyarrow as pa

from . import db, rules, settings, store, tagging
from .db import UserError, source_key
from .defaults import DATASETS, GL_DATE, NOMINAL, VALUE
from .values import CONVERT, norm_code, norm_header, to_date, to_text
from .workbook import Writer, read_table

EXAMPLES = 5


_staging = []


def staging():
    """Where chosen files wait until they are imported: on this PC, not on the shared drive."""
    if not _staging:
        _staging.append(Path(tempfile.mkdtemp(prefix="tagging-")))
    return _staging[0]


def clear_staging():
    while _staging:
        shutil.rmtree(_staging.pop(), ignore_errors=True)


def staged_file(token):
    """The checked file waiting to be imported, as (path, name it was uploaded with)."""
    found = list(staging().glob(f"{token}__*")) if re.fullmatch(r"[0-9a-f]{32}", token) else []
    if not found:
        raise UserError("This upload has expired. Choose the file again.")
    return found[0], found[0].name.split("__", 1)[1]


@dataclass
class Parsed:
    table: object
    columns: list   # keys of the upload columns, in order
    tags: list      # keys of tag columns that the file already has
    rows: list      # (row number, {key: value})
    bad: list       # cells that do not fit their column's data type


def parse(con, path, dataset):
    columns, tags = db.upload_columns(con), db.tag_columns(con, db.check_dataset(dataset))
    names = {norm_header(c["name"]): c["key"] for c in columns} | {norm_header(t["name"]): t["key"] for t in tags}
    table = read_table(path, names, min_matches=5)
    types = {c["key"]: c["dtype"] for c in columns} | {t["key"]: "text" for t in tags}
    readers = [(key, pos, CONVERT[types[key]]) for key, pos in table.index.items()]
    bad, rows = defaultdict(list), []
    for row_no, cells in table.rows:
        line = {}
        for key, pos, convert in readers:
            try:
                line[key] = convert(cells[pos])
            except ValueError:
                line[key] = None
                bad[key].append({"row": row_no, "value": to_text(cells[pos])})
        rows.append((row_no, line))
    names_by_key = {c["key"]: c["name"] for c in columns}
    return Parsed(
        table, [c["key"] for c in columns], [t["key"] for t in tags if t["key"] in table.index], rows,
        [{"column": names_by_key[k], "dtype": types[k], "count": len(v), "examples": v[:EXAMPLES]} for k, v in bad.items()])


def _sort_nominals(con, dataset, rows):
    lists = {r["nominal"].casefold(): r["dataset"] for r in con.execute("SELECT * FROM nominals")}
    found, blank = {}, []
    for row_no, line in rows:
        nominal = to_text(line.get(NOMINAL))
        if nominal is None:
            blank.append((row_no, line))
            continue
        entry = found.setdefault(nominal.casefold(), {"nominal": nominal, "lines": 0, "value": 0.0, "description": line.get("c_description")})
        entry["lines"] += 1
        entry["value"] += line.get(VALUE) or 0
    mapped = rules.mapped_nominals(con)
    result = {"listed": 0, "new": [], "other_list": []}
    for key in sorted(found):
        where = lists.get(key)
        if where == dataset:
            result["listed"] += 1
        else:
            result["new" if where is None else "other_list"].append(found[key] | {"mapped": norm_code(key) in mapped})
    return result, blank


def check(con, token, dataset):
    """What the person sees before importing: totals, new nominals and anything that blocks the file."""
    return _examine(con, token, dataset)[0]


def _examine(con, token, dataset):
    path, filename = staged_file(token)
    parsed = parse(con, path, dataset)
    other = DATASETS["bs" if dataset == "flown" else "flown"]
    columns = db.upload_columns(con)
    missing = [c for c in columns if c["key"] not in parsed.table.index]
    nominals, blank = _sort_nominals(con, dataset, parsed.rows)
    months = Counter(line[GL_DATE][:7] for _, line in parsed.rows if line.get(GL_DATE))
    blockers = []
    if not parsed.rows:
        blockers.append("There are no lines under the header row.")
    required = [c["name"] for c in missing if c["required"]]
    if required:
        blockers.append("These columns must be in the file but are missing: " + ", ".join(required) + ".")
    for b in parsed.bad:
        cells = ", ".join(f"row {e['row']}: “{e['value']}”" for e in b["examples"])
        kind = {"date": "dates", "number": "numbers", "integer": "whole numbers"}[b["dtype"]]
        blockers.append(f"{b['column']} should hold {kind}, but {db.plural(b['count'], 'value')} {'does' if b['count'] == 1 else 'do'} not fit ({cells}). "
                        "Fix the file, or change the column's data type in Settings.")
    if nominals["other_list"]:
        blockers.append(f"The file has {db.plural(len(nominals['other_list']), 'nominal')} from the {other} list, which cannot come in with {DATASETS[dataset]}: "
                        + ", ".join(n["nominal"] for n in nominals["other_list"][:20]) + ".")
    return {
        "token": token, "filename": filename, "dataset": dataset,
        "sheet": parsed.table.sheet, "header_row": parsed.table.header_row,
        "line_count": len(parsed.rows), "value": sum(line.get(VALUE) or 0 for _, line in parsed.rows),
        "months": [{"period": p, "lines": n} for p, n in months.most_common(6)],
        "missing": [c["name"] for c in missing if not c["required"]],
        "extra": parsed.table.extra, "duplicates": parsed.table.duplicates,
        "tags_in_file": [t["name"] for t in db.tag_columns(con, dataset) if t["key"] in parsed.tags],
        "nominals": nominals,
        "blank_nominal": {
            "lines": len(blank), "value": sum(line.get(VALUE) or 0 for _, line in blank),
            "rows": [row_no for row_no, _ in blank[:EXAMPLES]]},
        "blockers": blockers,
    }, parsed


def commit(con, token, dataset, period, add_nominals, one_off_nominals, skip_blank_nominal, replace):
    """Import a checked file, run the auto tagging steps, and make it the period's live data."""
    db.check_period(period)
    _, filename = staged_file(token)
    checked, parsed = _examine(con, token, dataset)
    if checked["blockers"]:
        raise UserError("This file cannot be imported yet.", checked["blockers"])
    decided = {n.casefold() for n in [*add_nominals, *one_off_nominals]}
    undecided = [n["nominal"] for n in checked["nominals"]["new"] if n["nominal"].casefold() not in decided]
    if undecided:
        raise UserError("Decide what to do with these new nominals first: " + ", ".join(undecided[:20]) + ".")
    in_file = {n["nominal"].casefold() for n in checked["nominals"]["new"]}
    add_nominals = [n for n in add_nominals if n.casefold() in in_file]
    if add_nominals:
        settings.add_nominals(con, dataset, add_nominals)

    old = con.execute("SELECT * FROM batches WHERE dataset = ? AND period = ? AND state = 'active'", (dataset, period)).fetchone()
    if old and not replace:
        raise UserError(f"{DATASETS[dataset]} for {period} is already uploaded. Confirm that you want to replace it.")
    rows = [(n, line) for n, line in parsed.rows if not (skip_blank_nominal and to_text(line.get(NOMINAL)) is None)]
    if not rows:
        raise UserError("There are no lines to import.")

    columns, tag_keys = db.upload_columns(con), [t["key"] for t in db.tag_columns(con, dataset)]
    lines = {c["key"]: [line.get(c["key"]) for _, line in rows] for c in columns}
    for t in tag_keys:
        lines[t] = [line.get(t) for _, line in rows]
        lines[source_key(t)] = [None if v is None else "file" for v in lines[t]]
    carried, lost = _carry_over(old, columns, tag_keys, lines) if old else (0, 0)
    table, _ = tagging.run_steps(con, dataset, store.build([n for n, _ in rows], lines, columns, tag_keys))

    # The files go in first, under names nothing points to yet. The database then switches over in one go.
    path = store.new_path(DATASETS[dataset], period)
    original = store.new_path(DATASETS[dataset], period, "originals/")
    store.write(db.data_dir() / original, _as_uploaded(parsed.table, filename))
    store.write(db.data_dir() / path, table)
    if old:
        con.execute("UPDATE batches SET state = 'replaced' WHERE id = ?", (old["id"],))
    con.execute(
        "INSERT INTO batches(dataset, period, filename, path, original_path, uploaded_at, line_count, changed_at) VALUES(?,?,?,?,?,?,?,?)",
        (dataset, period, filename, path, original, db.now(), len(rows), db.now()))
    db.log(con, f"{'Replaced' if old else 'Uploaded'} {DATASETS[dataset]} for {period}: {filename}, {len(rows):,} lines")
    return {"carried": carried, "not_carried": lost, "left_out": len(parsed.rows) - len(rows)}


def _carry_over(old, columns, tag_keys, lines):
    """Copy tags set by a person from the replaced upload onto lines that are exactly the same."""
    before = store.load(old)
    keys = [c["key"] for c in columns]
    tags = [(store.values(before, t), store.values(before, source_key(t))) for t in tag_keys]
    waiting, total = defaultdict(list), 0
    for at, line in enumerate(zip(*(store.values(before, k) for k in keys))):
        by_person = {t: (v[at], s[at]) for t, (v, s) in zip(tag_keys, tags) if s[at] in ("manual", "suggestion")}
        total += bool(by_person)
        waiting[line].append(by_person)
    if not total:
        return 0, 0
    carried = 0
    for at, line in enumerate(zip(*(lines[k] for k in keys))):
        same = waiting.get(line)
        by_person = same.pop(0) if same else None
        if by_person:
            carried += 1
            for t, (value, source) in by_person.items():
                lines[t][at], lines[source_key(t)][at] = value, source
    return carried, total - carried


def _as_uploaded(table, filename):
    """Every column and row of the sheet, also those the app does not use, as a Parquet table."""
    width = max(len(table.header), max((len(cells) for _, cells in table.rows), default=0))
    names, arrays = ["Excel row"], [pa.array([n for n, _ in table.rows], pa.int64())]
    for at in range(width):
        name = base = to_text(table.header[at] if at < len(table.header) else None) or f"Column {at + 1}"
        n = 2
        while name in names:
            name, n = f"{base} ({n})", n + 1
        cells = [c[at] if at < len(c) else None for _, c in table.rows]
        cells = [None if c == "" else c for c in cells]
        found = [c for c in cells if c is not None]
        if not found and name.startswith("Column "):
            continue
        names.append(name)
        if found and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in found):
            arrays.append(store.column([None if c is None else float(c) for c in cells], "number"))
        elif found and all(isinstance(c, date) for c in found):
            arrays.append(store.column([to_date(c) for c in cells], "date"))
        else:
            arrays.append(store.column([to_text(c) for c in cells], "text"))
    about = {"file": filename, "sheet": table.sheet, "header row": table.header_row}
    return pa.table(arrays, names=names).replace_schema_metadata({"upload": json.dumps(about)})


def write_original(path, batch):
    """Turn a stored original back into an Excel file."""
    table = store.read(store.path_of({"path": batch["original_path"]}))
    about = json.loads((table.schema.metadata or {}).get(b"upload", b"{}"))
    names = table.column_names[1:]
    kinds = [{pa.string(): "text", pa.float64(): "general"}.get(table.schema.field(n).type, "date") for n in names]
    book = Writer(path)
    book.table(about.get("sheet") or "ReportOutput", names, kinds, zip(*(store.values(table, n) for n in names)))
    book.close()


def remove(con, dataset, period):
    """Take a wrongly uploaded file out of its period. Its files stay in the folder."""
    batch = db.active_batch(con, dataset, period)
    con.execute("UPDATE batches SET state = 'removed' WHERE id = ?", (batch["id"],))
    db.log(con, f"Removed {DATASETS[dataset]} for {period}: {batch['filename']}")
