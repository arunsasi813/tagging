"""Nominal lists, file columns and which tags every line needs."""
from collections import Counter

from . import db
from .db import UserError, column_key
from .defaults import CORE_COLUMNS, DATASETS, DTYPES
from .values import CONVERT, norm_header, to_text


def nominal_lists(con):
    lists = {d: [] for d in DATASETS}
    for r in con.execute("SELECT * FROM nominals ORDER BY nominal"):
        lists[r["dataset"]].append({"nominal": r["nominal"], "added_at": r["added_at"]})
    return lists


def add_nominals(con, dataset, nominals):
    db.check_dataset(dataset)
    wanted = {n.casefold(): n for n in map(to_text, nominals) if n}
    if not wanted:
        raise UserError("Enter at least one nominal.")
    current = {r["nominal"].casefold(): r["dataset"] for r in con.execute("SELECT * FROM nominals")}
    clash = [n for k, n in wanted.items() if current.get(k, dataset) != dataset]
    if clash:
        other = DATASETS["bs" if dataset == "flown" else "flown"]
        raise UserError(f"Already on the {other} list: {', '.join(sorted(clash))}. Remove it there first; a nominal can only be on one list.")
    new = [n for k, n in wanted.items() if k not in current]
    con.executemany("INSERT INTO nominals VALUES(?,?,?)", [(n, dataset, db.now()) for n in new])
    if new:
        db.log(con, f"Added {db.plural(len(new), 'nominal')} to the {DATASETS[dataset]} list: {', '.join(sorted(new)[:10])}{'…' if len(new) > 10 else ''}")
    return len(new)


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
    taken = {r["name"] for r in con.execute("SELECT name FROM pragma_table_info('lines')")}
    key = base = column_key(name)
    n = 2
    while key in taken:
        key, n = f"{base}_{n}", n + 1
    con.execute(f"ALTER TABLE lines ADD COLUMN {key}")
    con.execute(
        "INSERT INTO columns SELECT ?, ?, ?, ?, ifnull(max(position), 0) + 1 FROM columns", (key, name, dtype, int(required)))
    _rewrite_saved_files(con)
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
    if (name, dtype) != (column["name"], column["dtype"]):
        _rewrite_saved_files(con)
    con.execute(
        "UPDATE columns SET name = ?, dtype = ?, required = ? WHERE key = ?",
        (name, dtype, int(required or key in CORE_COLUMNS), key))


def _convert_saved(con, column, dtype):
    """Bring lines that are already saved into the new type, or refuse if any value does not fit."""
    key, bad, converted = column["key"], Counter(), {}
    for (value,) in con.execute(f"SELECT DISTINCT {key} FROM lines WHERE {key} IS NOT NULL").fetchall():
        try:
            converted[value] = CONVERT[dtype](value)
        except ValueError:
            bad[to_text(value)] += 1
    if bad:
        raise UserError(
            f"{column['name']} cannot be changed to {DTYPES[dtype].lower()}: saved lines hold "
            + ", ".join(f"“{v}”" for v in list(bad)[:5]) + (" and more" if len(bad) > 5 else "") + ".")
    con.create_function("converted", 1, converted.get)
    con.execute(f"UPDATE lines SET {key} = converted({key}) WHERE {key} IS NOT NULL")


def _rewrite_saved_files(con):
    """The tagged workbooks in the folder carry the column names and types, so they need writing again."""
    con.execute("UPDATE batches SET revision = revision + 1, changed_at = ? WHERE active = 1", (db.now(),))


def delete_column(con, key):
    column = _column(con, key)
    if key in CORE_COLUMNS:
        raise UserError(f"{column['name']} is needed by the app and cannot be removed.")
    if con.execute(f"SELECT 1 FROM lines WHERE {key} IS NOT NULL LIMIT 1").fetchone():
        raise UserError(f"{column['name']} has saved data, so it cannot be removed.")
    if con.execute("SELECT 1 FROM rule_layout WHERE col = ?", (key,)).fetchone():
        raise UserError(f"{column['name']} is used by a rule table. Take it out of the rule table first.")
    con.execute("DELETE FROM columns WHERE key = ?", (key,))
    _rewrite_saved_files(con)


def set_tag_required(con, key, required):
    tag = next((t for t in db.tag_columns(con) if t["key"] == key), None)
    if tag is None:
        raise UserError("This tag column no longer exists.")
    con.execute("UPDATE tag_columns SET required = ? WHERE key = ?", (int(required), key))
    if not any(t["required"] for t in db.tag_columns(con, tag["dataset"])):
        raise UserError(f"At least one {DATASETS[tag['dataset']]} tag column has to be required.")
