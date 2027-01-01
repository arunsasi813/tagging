"""Checking an uploaded file and importing it into a period."""
import json
import re
import shutil
import tempfile
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pyarrow as pa

from . import db, rules, settings, store, tagging
from .db import UserError, source_key
from .defaults import DATASETS, GL_DATE, NOMINAL, STARTS_FLOWN_TAG, VALUE
from .values import convert, norm_code, norm_header, to_text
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
    row_nos: list   # the row in the sheet of each line
    lines: dict     # column key -> its values, one per line; also the tag columns the file has
    tags: list      # keys of tag columns that the file already has
    bad: list       # cells that do not fit their column's data type


def parse(con, path, dataset):
    columns, tags = db.upload_columns(con), db.tag_columns(con, db.check_dataset(dataset))
    names = {norm_header(c["name"]): c["key"] for c in columns} | {norm_header(t["name"]): t["key"] for t in tags}
    if dataset == "flown":
        names.setdefault(norm_header("Primary Tag"), STARTS_FLOWN_TAG[1])  # what Flown's TAG is called in the Starts file
    table = read_table(path, names, min_matches=5)
    types = {c["key"]: c["dtype"] for c in columns} | {t["key"]: "text" for t in tags}
    row_nos = [row_no for row_no, _ in table.rows]
    lines, bad = {c["key"]: [None] * len(row_nos) for c in columns}, []
    for key, pos in table.index.items():
        cells = [cells[pos] for _, cells in table.rows]
        lines[key], wrong = convert(cells, types[key])
        if wrong:
            name = next(c["name"] for c in columns if c["key"] == key)
            bad.append({"column": name, "dtype": types[key], "count": len(wrong),
                        "examples": [{"row": row_nos[at], "value": to_text(cells[at])} for at in wrong[:EXAMPLES]]})
    return Parsed(table, row_nos, lines, [t["key"] for t in tags if t["key"] in table.index], bad)


_read = OrderedDict()  # (file, columns) -> Parsed, for the import that follows the check


def _parsed(con, token, dataset):
    """A chosen file as it was read for the check, so that importing it does not read it again."""
    path, _ = staged_file(token)
    key = str(path), dataset, json.dumps([db.upload_columns(con), db.tag_columns(con)])
    if key not in _read:
        while len(_read) > 1:  # the two files of a month, no more: they are large
            _read.popitem(last=False)
        _read[key] = parse(con, path, dataset)
    return _read[key]


def done_with(token):
    """The file is imported, or not wanted after all."""
    path, _ = staged_file(token)
    for key in [k for k in _read if k[0] == str(path)]:
        del _read[key]
    path.unlink(missing_ok=True)


def _sort_nominals(con, dataset, lines):
    lists = {norm_code(r["nominal"]): r["dataset"] for r in con.execute("SELECT * FROM nominals")}
    found, blank = {}, []
    for at, (nominal, value, description) in enumerate(zip(lines[NOMINAL], lines[VALUE], lines["c_description"])):
        nominal = to_text(nominal)
        if nominal is None:
            blank.append(at)
            continue
        entry = found.setdefault(nominal.casefold(), {"nominal": nominal, "lines": 0, "value": 0.0, "description": description})
        entry["lines"] += 1
        entry["value"] += value or 0
    mapped = rules.mapped_nominals(con)
    result = {"listed": 0, "new": [], "other_list": []}
    for key in sorted(found):
        where = lists.get(norm_code(key))
        if where == dataset:
            result["listed"] += 1
        else:
            result["new" if where is None else "other_list"].append(found[key] | {"mapped": norm_code(key) in mapped})
    return result, blank


def check(con, token, dataset):
    """What the person sees before importing: totals, new nominals and anything that blocks the file."""
    return _examine(con, token, dataset)[0]


def _examine(con, token, dataset):
    _, filename = staged_file(token)
    parsed = _parsed(con, token, dataset)
    lines, values = parsed.lines, parsed.lines[VALUE]
    other = DATASETS["bs" if dataset == "flown" else "flown"]
    columns = db.upload_columns(con)
    missing = [c for c in columns if c["key"] not in parsed.table.index]
    nominals, blank = _sort_nominals(con, dataset, lines)
    months = Counter(d[:7] for d in lines[GL_DATE] if d)
    blockers = []
    if not parsed.row_nos:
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
        "line_count": len(parsed.row_nos), "value": sum(v or 0 for v in values),
        "months": [{"period": p, "lines": n} for p, n in months.most_common(6)],
        "missing": [c["name"] for c in missing if not c["required"]],
        "extra": parsed.table.extra, "duplicates": parsed.table.duplicates,
        "tags_in_file": [t["name"] for t in db.tag_columns(con, dataset) if t["key"] in parsed.tags],
        "nominals": nominals,
        "blank_nominal": {
            "lines": len(blank), "value": sum(values[at] or 0 for at in blank),
            "rows": [parsed.row_nos[at] for at in blank[:EXAMPLES]]},
        "blockers": blockers,
    }, parsed


def check_past(con, token, dataset):
    """A file of months that are already tagged: the same checks, and what it holds for each month."""
    return _examine_past(con, token, dataset)[0]


def _examine_past(con, token, dataset):
    checked, parsed = _examine(con, token, dataset)
    lines = parsed.lines
    if not parsed.tags:
        names = ", ".join(t["name"] for t in db.tag_columns(con, dataset))
        checked["blockers"].append(f"The file has no tags: none of its columns is called {names}.")
    undated = [parsed.row_nos[at] for at, d in enumerate(lines[GL_DATE]) if d is None and to_text(lines[NOMINAL][at]) is not None]
    if undated and GL_DATE in parsed.table.index:
        checked["blockers"].append(f"{db.plural(len(undated), 'line')} cannot be put in a month, because the GL date is blank (row "
                                   + ", ".join(map(str, undated[:EXAMPLES])) + ").")
    months = {}
    tagged = [any(row) for row in zip(*(lines[t] for t in parsed.tags))] if parsed.tags else [False] * len(parsed.row_nos)
    for d, value, has_tag, nominal in zip(lines[GL_DATE], lines[VALUE], tagged, lines[NOMINAL]):
        if d and to_text(nominal) is not None:
            m = months.setdefault(d[:7], {"period": d[:7], "lines": 0, "value": 0.0, "tagged": 0})
            m["lines"] += 1
            m["value"] += value or 0
            m["tagged"] += has_tag
    here = {b["period"]: b for b in db.active_batches(con, dataset)}
    checked["in_months"] = [
        months[p] | {"existing": {"lines": here[p]["line_count"], "filename": here[p]["filename"]} if p in here else None} for p in sorted(months)]
    return checked, parsed


def _settle_nominals(con, dataset, checked, add_nominals, one_off_nominals):
    """Every new nominal needs a decision. The ones to add go on the list."""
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


def commit(con, token, dataset, period, add_nominals, one_off_nominals, skip_blank_nominal, replace):
    """Import a checked file, run the auto tagging steps, and make it the period's live data."""
    db.check_period(period)
    _, filename = staged_file(token)
    checked, parsed = _examine(con, token, dataset)
    _settle_nominals(con, dataset, checked, add_nominals, one_off_nominals)
    old = _active(con, dataset, period)
    if old and not replace:
        raise UserError(f"{DATASETS[dataset]} for {period} is already uploaded. Confirm that you want to replace it.")
    chosen = [at for at, n in enumerate(parsed.lines[NOMINAL]) if not (skip_blank_nominal and to_text(n) is None)]
    if not chosen:
        raise UserError("There are no lines to import.")
    lines, row_nos = _pick(con, dataset, parsed, chosen)
    columns, tag_keys = db.upload_columns(con), [t["key"] for t in db.tag_columns(con, dataset)]
    carried, lost = _carry_over(old, columns, tag_keys, lines) if old else (0, 0)
    table = tagging.run_steps(con, dataset, store.build(row_nos, lines, columns, tag_keys)).table
    original = store.new_path(DATASETS[dataset], period, "originals/")
    store.write(db.data_dir() / original, _as_uploaded(parsed.table, filename))
    _go_live(con, dataset, period, filename, original, table, old)
    db.log(con, f"{'Replaced' if old else 'Uploaded'} {DATASETS[dataset]} for {period}: {filename}, {len(chosen):,} lines")
    return {"carried": carried, "not_carried": lost, "left_out": len(parsed.row_nos) - len(chosen)}


def commit_past(con, token, dataset, periods, add_nominals, one_off_nominals):
    """Import months that are already tagged. Their tags are taken as they are, and no step runs on them."""
    _, filename = staged_file(token)
    checked, parsed = _examine_past(con, token, dataset)
    _settle_nominals(con, dataset, checked, add_nominals, one_off_nominals)
    at_month = defaultdict(list)
    for at, (d, nominal) in enumerate(zip(parsed.lines[GL_DATE], parsed.lines[NOMINAL])):
        if d and to_text(nominal) is not None:
            at_month[d[:7]].append(at)
    periods = sorted(set(periods) & set(at_month))
    if not periods:
        raise UserError("Choose at least one month to add.")
    columns, tag_keys = db.upload_columns(con), [t["key"] for t in db.tag_columns(con, dataset)]
    original = f"originals/{DATASETS[dataset]}_{db.stamp()}.parquet"  # one file, shared by all its months
    store.write(db.data_dir() / original, _as_uploaded(parsed.table, filename))
    for period in periods:
        lines, row_nos = _pick(con, dataset, parsed, at_month[period])
        _go_live(con, dataset, period, filename, original, store.build(row_nos, lines, columns, tag_keys), _active(con, dataset, period))
    total = sum(len(at_month[p]) for p in periods)
    span = periods[0] if len(periods) == 1 else f"{periods[0]} to {periods[-1]}"
    db.log(con, f"Added past {DATASETS[dataset]} data for {span}: {filename}, {total:,} lines")
    return {"months": len(periods), "lines": total}


def _active(con, dataset, period):
    return con.execute("SELECT * FROM batches WHERE dataset = ? AND period = ? AND state = 'active'", (dataset, period)).fetchone()


def _pick(con, dataset, parsed, chosen):
    """The chosen lines of a file, with the tags it has marked as coming from the file."""
    everything = len(chosen) == len(parsed.row_nos)
    lines = {key: list(values) if everything else [values[at] for at in chosen] for key, values in parsed.lines.items()}
    for t in db.tag_columns(con, dataset):
        values = lines.setdefault(t["key"], [None] * len(chosen))
        lines[source_key(t["key"])] = [None if v is None else "file" for v in values]
    return lines, [parsed.row_nos[at] for at in chosen]


def _go_live(con, dataset, period, filename, original, table, old):
    """Make a table a month's live data. The file goes in first, under a name nothing points to yet."""
    path = store.new_path(DATASETS[dataset], period)
    store.write(db.data_dir() / path, table)
    if old:
        con.execute("UPDATE batches SET state = 'replaced' WHERE id = ?", (old["id"],))
    con.execute(
        "INSERT INTO batches(dataset, period, filename, path, original_path, uploaded_at, line_count, changed_at) VALUES(?,?,?,?,?,?,?,?)",
        (dataset, period, filename, path, original, db.now(), table.num_rows, db.now()))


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
        cells = [(c[at] if at < len(c) else None) for _, c in table.rows]
        cells = [None if c == "" else c for c in cells]
        kinds = set(map(type, cells)) - {type(None)}
        if not kinds and name.startswith("Column "):
            continue
        names.append(name)
        if kinds and kinds <= {int, float}:
            arrays.append(store.column([None if c is None else float(c) for c in cells], "number"))
        else:
            dtype = "date" if kinds and all(issubclass(k, date) for k in kinds) else "text"
            arrays.append(store.column(convert(cells, dtype)[0], dtype))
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
