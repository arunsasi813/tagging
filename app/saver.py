"""Keeps a tagged Excel copy of every uploaded file in the data folder, up to date with the database."""
import os
import threading
from datetime import datetime, timedelta

from . import db
from .defaults import DATASETS
from .workbook import PREFERRED_SHEET, Writer

QUIET_SECONDS = 15  # wait for a pause in the tagging before writing the file again

_lock = threading.Lock()
problems = {}  # batch id -> why its file could not be written


def tagged_path(dataset, period):
    return db.data_dir() / "periods" / period / f"{DATASETS[dataset]}_{period}_tagged.xlsx"


def write_tagged(batch_id):
    """Make sure the tagged workbook matches the database, and return where it is.

    The file has the upload columns followed by the tag columns, nothing else.
    """
    with _lock:
        with db.connect() as con:
            batch = con.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
            path = tagged_path(batch["dataset"], batch["period"])
            if batch["revision"] == batch["saved_revision"] and path.exists():
                return path
            columns, tags = db.upload_columns(con), db.tag_columns(con, batch["dataset"])
            keys = [c["key"] for c in columns] + [t["key"] for t in tags]
            # Read everything first, so writing the workbook never holds up someone who is tagging.
            rows = con.execute(f"SELECT {', '.join(keys)} FROM lines WHERE batch_id = ? ORDER BY row_no", (batch_id,)).fetchall()
        path.parent.mkdir(parents=True, exist_ok=True)
        fresh = path.with_name(f"~{path.stem}_{batch['revision']}.tmp")
        book = Writer(fresh)
        book.table(
            PREFERRED_SHEET, [c["name"] for c in columns] + [t["name"] for t in tags],
            [c["dtype"] for c in columns] + ["text"] * len(tags), rows, added_from=len(columns))
        book.close()
        try:
            os.replace(fresh, path)
        except PermissionError:
            problems[batch_id] = f"{path.name} is open in Excel, so the saved copy is out of date. Close it and it will update by itself."
            return fresh
        problems.pop(batch_id, None)
        for leftover in path.parent.glob(f"~{path.stem}_*.tmp"):
            leftover.unlink(missing_ok=True)
        with db.transaction() as con:
            con.execute("UPDATE batches SET saved_revision = ? WHERE id = ?", (batch["revision"], batch_id))
        return path


def save_all_due(quiet_seconds):
    """Write every tagged workbook that is out of date and has been left alone for a while."""
    before = (datetime.now() - timedelta(seconds=quiet_seconds)).isoformat(timespec="seconds")
    with db.connect() as con:
        due = [r[0] for r in con.execute(
            "SELECT id FROM batches WHERE active = 1 AND revision <> saved_revision AND changed_at <= ?", (before,))]
    for batch_id in due:
        try:
            write_tagged(batch_id)
        except Exception as e:  # keep going: the database still holds everything
            problems[batch_id] = f"The saved copy could not be written: {e}"


class FolderSaver(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.stopping = threading.Event()

    def run(self):
        while not self.stopping.wait(5):
            save_all_due(QUIET_SECONDS)
