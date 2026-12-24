"""Checking an uploaded file and importing it into a period."""
import re
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass

from . import db, settings, tagging
from .db import UserError, source_key
from .defaults import DATASETS, GL_DATE, NOMINAL, VALUE
from .saver import tagged_path
from .values import CONVERT, norm_header, to_text
from .workbook import read_table

EXAMPLES = 5


def staging():
    return db.data_dir() / "staging"


def clear_staging():
    """Drop files that were checked but never imported the last time the app was open."""
    for f in staging().iterdir():
        f.unlink(missing_ok=True)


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
    result = {"listed": 0, "new": [], "other_list": []}
    for key in sorted(found):
        where = lists.get(key)
        if where == dataset:
            result["listed"] += 1
        else:
            result["new" if where is None else "other_list"].append(found[key])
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
    """Import a checked file, tag it with the rules, and make it the period's live data."""
    db.check_period(period)
    path, filename = staged_file(token)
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

    old = con.execute("SELECT * FROM batches WHERE dataset = ? AND period = ? AND active = 1", (dataset, period)).fetchone()
    if old and not replace:
        raise UserError(f"{DATASETS[dataset]} for {period} is already uploaded. Confirm that you want to replace it.")
    rows = [(n, line) for n, line in parsed.rows if not (skip_blank_nominal and to_text(line.get(NOMINAL)) is None)]
    if not rows:
        raise UserError("There are no lines to import.")

    folder = tagged_path(dataset, period).parent / "originals"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = re.sub(r"[^0-9]", "", db.now())
    original = folder / f"{DATASETS[dataset]}_{stamp}_{filename}"
    shutil.copyfile(path, original)

    if old:
        con.execute("UPDATE batches SET active = 0 WHERE id = ?", (old["id"],))
    batch_id = con.execute(
        "INSERT INTO batches(dataset, period, filename, original_path, uploaded_at, line_count, changed_at) VALUES(?,?,?,?,?,?,?)",
        (dataset, period, filename, str(original.relative_to(db.data_dir())), db.now(), len(rows), db.now())).lastrowid
    tag_keys = [t["key"] for t in db.tag_columns(con, dataset)]
    carried, lost = _carry_over(con, old, parsed.columns, tag_keys, rows) if old else (0, 0)
    names = ["batch_id", "row_no", *parsed.columns, *(n for t in tag_keys for n in (t, source_key(t)))]

    def record(row_no, line):
        yield batch_id
        yield row_no
        for c in parsed.columns:
            yield line.get(c)
        for t in tag_keys:
            yield line.get(t)
            yield line.get(source_key(t)) or ("file" if line.get(t) is not None else None)

    con.executemany(
        f"INSERT INTO lines({', '.join(names)}) VALUES({', '.join('?' * len(names))})",
        (tuple(record(row_no, line)) for row_no, line in rows))
    batch = db.active_batch(con, dataset, period)
    tagging.rerun(con, batch)
    db.log(con, f"{'Replaced' if old else 'Uploaded'} {DATASETS[dataset]} for {period}: {filename}, {len(rows):,} lines")
    return {"carried": carried, "not_carried": lost, "left_out": len(parsed.rows) - len(rows)}


def _carry_over(con, old, columns, tag_keys, rows):
    """Copy hand-made tags from the replaced upload onto lines that are exactly the same."""
    waiting, total = defaultdict(list), 0
    names = [*columns, *tag_keys, *map(source_key, tag_keys)]
    for line in con.execute(f"SELECT {', '.join(names)} FROM lines WHERE batch_id = ? ORDER BY row_no", (old["id"],)):
        by_hand = {t: line[t] for t in tag_keys if line[source_key(t)] == "manual"}
        total += bool(by_hand)
        waiting[tuple(line[c] for c in columns)].append(by_hand)
    if not total:
        return 0, 0
    carried = 0
    for _, line in rows:
        same = waiting.get(tuple(line.get(c) for c in columns))
        by_hand = same.pop(0) if same else None
        if by_hand:
            carried += 1
            for t, value in by_hand.items():
                line[t], line[source_key(t)] = value, "manual"
    return carried, total - carried


def remove(con, dataset, period):
    """Take a wrongly uploaded file out of its period. Its original stays in the folder."""
    batch = db.active_batch(con, dataset, period)
    con.execute("UPDATE batches SET active = 0 WHERE id = ?", (batch["id"],))
    db.log(con, f"Removed {DATASETS[dataset]} for {period}: {batch['filename']}")
    path = tagged_path(dataset, period)
    if path.exists():
        kept = path.parent / "originals" / f"{path.stem}_removed_{re.sub(r'[^0-9]', '', db.now())}.xlsx"
        try:
            path.replace(kept)
        except PermissionError:
            raise UserError(f"{path.name} is open in Excel. Close it and try again.") from None
