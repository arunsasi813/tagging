"""Nominal lists, file columns and which tags every line needs."""
import json
from collections import Counter

from . import db, rules, store
from .db import UserError, column_key
from .defaults import CORE_COLUMNS, DATASETS, DTYPES, OPTIONS
from .values import CONVERT, norm_code, norm_header, to_text
from .workbook import Writer, read_table


def nominal_lists(con):
    lists = {d: [] for d in DATASETS}
    for r in con.execute("SELECT * FROM nominals ORDER BY nominal"):
        lists[r["dataset"]].append({"nominal": r["nominal"], "added_at": r["added_at"]})
    return lists


def add_nominals(con, dataset, nominals):
    db.check_dataset(dataset)
    wanted = {norm_code(n): n for n in map(to_text, nominals) if n}
    if not wanted:
        raise UserError("Enter at least one nominal.")
    current = {norm_code(r["nominal"]): r["dataset"] for r in con.execute("SELECT * FROM nominals")}
    clash = [n for k, n in wanted.items() if current.get(k, dataset) != dataset]
    if clash:
        other = DATASETS["bs" if dataset == "flown" else "flown"]
        raise UserError(f"Already on the {other} list: {', '.join(sorted(clash))}. Remove it there first; a nominal can only be on one list.")
    new = [n for k, n in wanted.items() if k not in current]
    con.executemany("INSERT INTO nominals VALUES(?,?,?)", [(n, dataset, db.now()) for n in new])
    if new:
        db.log(con, f"Added {db.plural(len(new), 'nominal')} to the {DATASETS[dataset]} list: {', '.join(sorted(new)[:10])}{'…' if len(new) > 10 else ''}")
    return len(new)


def write_nominals(con, path, with_nominals):
    """The nominal list as an Excel file, which can be changed and loaded again."""
    rows = [[n["nominal"], DATASETS[d]] for d, found in nominal_lists(con).items() for n in found] if with_nominals else []
    book = Writer(path)
    book.table("Nominals", ["Nominal", "Applicable"], ["text", "text"], rows)
    book.notes("How to fill in", ["Nominals", "One nominal per row. Keep the header row as it is.",
                                  "Applicable: BS or Flown. A nominal can be on one list only."])
    book.close()


def import_nominals(con, path, replace):
    """Load a nominal list. Nothing is changed if any row has a problem."""
    table = read_table(path, {"nominal": "nominal", "nominals": "nominal", "applicable": "applicable", "file": "applicable"}, min_matches=2)
    wanted, problems = {}, []
    current = {} if replace else {norm_code(r["nominal"]): r["dataset"] for r in con.execute("SELECT * FROM nominals")}
    for row_no, cells in table.rows:
        nominal, where = (to_text(cells[table.index[k]]) for k in ("nominal", "applicable"))
        if nominal is None:
            if where:
                problems.append(f"Row {row_no}: Nominal is empty.")
            continue
        dataset = next((d for d, name in DATASETS.items() if (where or "").casefold() in (d, name.casefold())), None)
        key = norm_code(nominal)
        if dataset is None:
            problems.append(f"Row {row_no}: Applicable has to be BS or Flown, not “{where or 'blank'}”.")
        elif key in wanted and wanted[key][1] != dataset:
            problems.append(f"Row {row_no}: {nominal} is also in the file for {DATASETS[wanted[key][1]]}.")
        elif current.get(key, dataset) != dataset:
            problems.append(f"Row {row_no}: {nominal} is already on the {DATASETS[current[key]]} list.")
        else:
            wanted.setdefault(key, (nominal, dataset))
    if problems:
        raise UserError(f"Nothing was loaded. Fix {db.plural(len(problems), 'row')} in the Excel file first.", problems[:50])
    if not wanted:
        raise UserError("The sheet has no nominals under the header.")
    before = {norm_code(r["nominal"]) for r in con.execute("SELECT nominal FROM nominals")}
    if replace:
        con.execute("DELETE FROM nominals")
    new = [(n, d, db.now()) for key, (n, d) in wanted.items() if replace or key not in before]
    con.executemany("INSERT INTO nominals VALUES(?,?,?)", new)
    result = {"added": len(wanted.keys() - before), "unchanged": len(wanted.keys() & before), "removed": len(before - wanted.keys()) if replace else 0}
    db.log(con, f"Loaded nominals from Excel: {result['added']} added, {result['removed']} removed")
    return result


def remove_nominals(con, nominals):
    con.executemany("DELETE FROM nominals WHERE nominal = ?", [(n,) for n in nominals])
    db.log(con, f"Removed from the nominal lists: {', '.join(nominals[:10])}{'…' if len(nominals) > 10 else ''}")


def _check_column(con, name, dtype, key=None):
    name = to_text(name)
    if not name or not norm_header(name):
        raise UserError("Enter the column name exactly as it is in the file.")
    if dtype not in DTYPES:
        raise UserError("Choose a data type.")
    others = [c for c in db.upload_columns(con) if c["key"] != key] + db.tag_columns(con)
    if any(norm_header(c["name"]) == norm_header(name) for c in others):
        raise UserError(f"There is already a column called {name}.")
    return name


def add_column(con, name, dtype, required=False):
    name = _check_column(con, name, dtype)
    # Files keep a removed column's data under its key, so a key is never given out twice.
    taken = {r["key"] for r in con.execute("SELECT key FROM columns")} | _keys_in_files(con)
    key = base = column_key(name)
    n = 2
    while key in taken:
        key, n = f"{base}_{n}", n + 1
    con.execute(
        "INSERT INTO columns SELECT ?, ?, ?, ?, ifnull(max(position), 0) + 1 FROM columns", (key, name, dtype, int(required)))
    return key


def _column(con, key):
    column = next((c for c in db.upload_columns(con) if c["key"] == key), None)
    if column is None:
        raise UserError("This column no longer exists. Reload the page.")
    return column


def update_column(con, key, name, dtype, required):
    column = _column(con, key)
    name = _check_column(con, name, dtype, key)
    if CORE_COLUMNS.get(key) not in (None, dtype):
        raise UserError(f"{column['name']} has to stay a {DTYPES[CORE_COLUMNS[key]].lower()} column: the app totals or dates lines by it.")
    if dtype != column["dtype"]:
        _convert_saved(con, column, dtype)
    con.execute(
        "UPDATE columns SET name = ?, dtype = ?, required = ? WHERE key = ?",
        (name, dtype, int(required or key in CORE_COLUMNS), key))
    rules.check_conditions(con)


def _batches(con):
    return con.execute("SELECT * FROM batches").fetchall()


def _keys_in_files(con):
    return {k for b in _batches(con) for k in store.names(b)}


def _convert_saved(con, column, dtype):
    """Bring lines that are already saved into the new type, or refuse if any value does not fit."""
    key, bad, ready = column["key"], Counter(), []
    for batch in _batches(con):
        table = store.load(batch)
        if key not in table.column_names:
            continue
        converted = []
        for value in store.values(table, key):
            try:
                converted.append(CONVERT[dtype](value))
            except ValueError:
                bad[to_text(value)] += 1
        ready.append((batch, table, converted))
    if bad:
        raise UserError(
            f"{column['name']} cannot be changed to {DTYPES[dtype].lower()}: saved lines hold "
            + ", ".join(f"“{v}”" for v in list(bad)[:5]) + (" and more" if len(bad) > 5 else "") + ".")
    for batch, table, converted in ready:
        store.save(con, batch, store.with_column(table, key, store.column(converted, dtype)))


def delete_column(con, key):
    column = _column(con, key)
    if key in CORE_COLUMNS:
        raise UserError(f"{column['name']} is needed by the app and cannot be removed.")
    if any(len(a) > a.null_count for b in _batches(con) for a in store.columns(b, {key}).values()):
        raise UserError(f"{column['name']} has saved data, so it cannot be removed.")
    steps = [r["name"] for r in con.execute(
        "SELECT name, columns || scope || ifnull((SELECT group_concat(match) FROM rules WHERE step_id = steps.id AND active = 1), '') AS uses "
        "FROM steps WHERE state <> 'deleted'") if f'"{key}"' in r["uses"]]
    if steps:
        raise UserError(f"{column['name']} is used by the auto tagging step {steps[0]}. Take it out there first.")
    con.execute("DELETE FROM columns WHERE key = ?", (key,))


def set_tag_required(con, key, required):
    tag = next((t for t in db.tag_columns(con) if t["key"] == key), None)
    if tag is None:
        raise UserError("This tag column no longer exists.")
    con.execute("UPDATE tag_columns SET required = ? WHERE key = ?", (int(required), key))
    if not any(t["required"] for t in db.tag_columns(con, tag["dataset"])):
        raise UserError(f"At least one {DATASETS[tag['dataset']]} tag column has to be required.")


def save_options(con, **changes):
    for name, value in changes.items():
        if name not in OPTIONS:
            raise UserError(f"Unknown setting “{name}”.")
        if name.endswith("_percent") and not 0 <= value <= 100:
            raise UserError("A percentage has to be between 0 and 100.")
        con.execute("INSERT INTO options VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET value = excluded.value", (name, json.dumps(value)))
