"""Bringing data folders made by earlier versions up to date.

Version 1 kept the lines in the database and had Excel copies. They move to Parquet files.

The new database is built next to the old one and takes its place in a single move at the very end,
so an upgrade that is interrupted simply starts again. The old database stays as a backup.
"""
import json
import os
import shutil

from . import db, defaults, settings, store
from .db import UserError, source_key

BACKUP = "tagging_before_parquet.db"


def upgrade_from_1():
    folder = db.data_dir()
    print("  Moving your saved months to Parquet files. This happens once…", flush=True)
    fresh = folder / "tagging.db.new"
    fresh.unlink(missing_ok=True)
    with db.connect() as old, db.connect(fresh) as new:
        new.execute("BEGIN")
        db.create(new, fill=False)
        for table in ("columns", "tag_columns", "nominals", "reports", "activity"):
            rows = [tuple(r) for r in old.execute(f"SELECT * FROM {table}")]
            if rows:
                new.executemany(f"INSERT INTO {table} VALUES({','.join('?' * len(rows[0]))})", rows)
        steps = _steps(old, new)
        for batch in old.execute("SELECT * FROM batches ORDER BY id").fetchall():
            _batch(old, new, batch, steps)
        _use_signs(new)
        _use_rule_files(new)
        db.log(new, "Moved the saved months to Parquet files")
        new.execute("COMMIT")
    shutil.copyfile(folder / "tagging.db", folder / BACKUP)
    os.replace(fresh, folder / "tagging.db")
    _put_away_excel_copies(folder)


def _steps(old, new):
    """Turn the Mapping and Starts with tables into steps 1 and 2. Returns {(dataset, kind): step id}."""
    steps = {}
    for dataset in defaults.DATASETS:
        for position, (kind, name) in enumerate((("mapping", "Mapping"), ("starts_with", "Starts with"))):
            columns = [{"col": r["col"], "op": r["op"]} for r in old.execute(
                "SELECT * FROM rule_layout WHERE dataset = ? AND kind = ? ORDER BY position", (dataset, kind))]
            steps[dataset, kind] = new.execute(
                "INSERT INTO steps(dataset, position, name, columns) VALUES(?,?,?,?)",
                (dataset, position, name, json.dumps(columns))).lastrowid
    new.executemany(
        "INSERT INTO rules VALUES(?,?,?,?,?,?,?)",
        [(r["id"], steps[r["dataset"], r["kind"]], r["line_no"], r["match"], r["tags"], r["active"], r["updated_at"])
         for r in old.execute("SELECT * FROM rules")])
    return steps


def _batch(old, new, batch, steps):
    dataset, period = batch["dataset"], batch["period"]
    columns, tags = db.upload_columns(old), [t["key"] for t in db.tag_columns(old, dataset)]
    rows = old.execute("SELECT * FROM lines WHERE batch_id = ? ORDER BY row_no", (batch["id"],)).fetchall()
    lines = {k: [r[k] for r in rows] for k in [c["key"] for c in columns] + tags}
    source = {kind: f"step:{steps[dataset, kind]}" for kind in ("mapping", "starts_with")}
    for t in tags:
        lines[source_key(t)] = [source.get(r[source_key(t)], r[source_key(t)]) for r in rows]
    path = store.new_path(defaults.DATASETS[dataset], period)
    store.write(db.data_dir() / path, store.build([r["row_no"] for r in rows], lines, columns, tags))
    new.execute(
        "INSERT INTO batches(id, dataset, period, filename, path, original_path, uploaded_at, line_count, state, changed_at, revision) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (batch["id"], dataset, period, batch["filename"], path, batch["original_path"], batch["uploaded_at"],
         batch["line_count"], "active" if batch["active"] else "replaced", batch["changed_at"], 1))


def _put_away_excel_copies(folder):
    """Version 1 kept tagged Excel copies up to date. Nothing updates them now, so set them apart."""
    for copy in folder.glob("periods/*/*_tagged.xlsx"):
        try:
            (copy.parent / "old Excel copies").mkdir(exist_ok=True)
            copy.replace(copy.parent / "old Excel copies" / copy.name)
        except OSError:
            print(f"  Could not move {copy}. It is no longer updated and can be deleted.", flush=True)


def upgrade_from_2():
    """Version 3 loads the Mapping and Starts files in the layout they really have."""
    with db.transaction() as con:
        con.execute("ALTER TABLE steps ADD COLUMN role TEXT")
        _add_columns_of_5(con)
        _use_signs(con)
        _use_rule_files(con)
        con.execute(f"PRAGMA user_version = {db.VERSION}")


def upgrade_from_3():
    """Version 4 reads % and * in rule texts, in place of a "starts with" or "contains" choice per column."""
    with db.transaction() as con:
        _add_columns_of_5(con)
        _use_signs(con)
        con.execute(f"PRAGMA user_version = {db.VERSION}")


def upgrade_from_4():
    """Version 5 keeps changed tags in a file of their own, and has steps with conditions."""
    with db.transaction() as con:
        _add_columns_of_5(con)
        con.execute(f"PRAGMA user_version = {db.VERSION}")


def _add_columns_of_5(con):
    con.execute("ALTER TABLE steps ADD COLUMN kind TEXT NOT NULL DEFAULT 'rules'")
    con.execute("ALTER TABLE batches ADD COLUMN tags_path TEXT")
    con.execute("ALTER TABLE batches ADD COLUMN summary TEXT")


def _use_signs(con):
    """Write % into texts that were read as "starts with" or "contains", so they keep finding the same lines.

    If some text already has a %, the rules came from a file that uses the signs. Then all of them are
    left alone: a text without % in such a file is meant exactly as it is.
    """
    signs = {"starts_with": "{}%", "contains": "%{}%"}
    steps = {s["id"]: json.loads(s["columns"]) for s in con.execute("SELECT * FROM steps")}
    found = [(r["id"], r["step_id"], json.loads(r["match"])) for r in con.execute("SELECT * FROM rules WHERE active = 1")]
    ops = {step: {c["col"]: c["op"] for c in columns} for step, columns in steps.items()}
    if not any("%" in text for _, step, match in found for col, text in match.items() if ops[step].get(col) in signs):
        for rule, step, match in found:
            changed = {col: signs[ops[step][col]].format(text) if ops[step].get(col) in signs else text for col, text in match.items()}
            if changed != match:
                con.execute("UPDATE rules SET match = ? WHERE id = ?", (json.dumps(changed), rule))
    for step, columns in steps.items():
        for c in columns:
            c["op"] = "pattern" if c["op"] in signs else c["op"]
        con.execute("UPDATE steps SET columns = ? WHERE id = ?", (json.dumps(columns), step))
    con.execute("UPDATE steps SET name = 'Starts' WHERE name = 'Starts with' "
                "AND dataset NOT IN (SELECT dataset FROM steps WHERE name = 'Starts' AND state <> 'deleted')")


def _use_rule_files(con):
    """Give the steps every folder started with their roles. Columns go only if no rule uses them."""
    flown_mapping, flown_starts, bs_mapping, bs_starts = 1, 2, 3, 4  # always made in this order
    for dataset, role, step_id in (("bs", "mapping", bs_mapping), ("flown", "starts", flown_starts), ("bs", "starts", bs_starts)):
        name, _, wanted = next(s for s in defaults.STEPS[dataset] if s[1] == role)
        old = con.execute("SELECT * FROM steps WHERE id = ? AND state <> 'deleted'", (step_id,)).fetchone()
        if old is None:
            con.execute(
                "INSERT INTO steps(dataset, position, name, role, columns) SELECT ?, ifnull(max(position), -1) + 1, ?, ?, ? FROM steps WHERE dataset = ?",
                (dataset, name, role, json.dumps(wanted), dataset))
            continue
        used = _columns_in_use(con, step_id)
        kept = [c for c in json.loads(old["columns"]) if c["col"] in used and c["col"] not in {w["col"] for w in wanted}]
        con.execute("UPDATE steps SET role = ?, columns = ? WHERE id = ?", (role, json.dumps(wanted + kept), step_id))
    if not _columns_in_use(con, flown_mapping):
        con.execute("UPDATE steps SET state = 'deleted' WHERE id = ?", (flown_mapping,))  # Mapping is for BS only
    year = con.execute("SELECT * FROM columns WHERE key = 'c_financial_year'").fetchone()
    if year and year["dtype"] == "text":
        try:
            settings.update_column(con, year["key"], year["name"], "integer", bool(year["required"]))
        except UserError:
            pass  # some saved year is not a whole number: leave the column as it is


def _columns_in_use(con, step_id):
    return {c for r in con.execute("SELECT match FROM rules WHERE step_id = ? AND active = 1", (step_id,)) for c in json.loads(r["match"])}
