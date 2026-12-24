"""Moving a data folder from version 1 (lines in the database, Excel copies) to Parquet files.

The new database is built next to the old one and takes its place in a single move at the very end,
so an upgrade that is interrupted simply starts again. The old database stays as a backup.
"""
import json
import os
import shutil

from . import db, defaults, store
from .db import source_key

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
        "INSERT INTO batches VALUES(?,?,?,?,?,?,?,?,?,?,?)",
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
