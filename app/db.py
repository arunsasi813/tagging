"""The data folder and its SQLite database."""
import json
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import defaults

ROOT = Path(__file__).resolve().parent.parent
_write_lock = threading.Lock()


class UserError(Exception):
    """Something the person using the app can put right. The message is shown to them as is."""

    def __init__(self, message, details=None):
        super().__init__(message)
        self.message = message
        self.details = details or []


SCHEMA = """
CREATE TABLE columns(
    key TEXT PRIMARY KEY, name TEXT NOT NULL, dtype TEXT NOT NULL,
    required INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL);
CREATE TABLE tag_columns(
    key TEXT PRIMARY KEY, dataset TEXT NOT NULL, name TEXT NOT NULL,
    required INTEGER NOT NULL DEFAULT 1, position INTEGER NOT NULL);
-- One row per nominal, so the same nominal can never be on both lists.
CREATE TABLE nominals(
    nominal TEXT PRIMARY KEY COLLATE NOCASE,
    dataset TEXT NOT NULL CHECK(dataset IN ('flown','bs')), added_at TEXT NOT NULL);
CREATE TABLE rule_layout(
    dataset TEXT NOT NULL, kind TEXT NOT NULL, col TEXT NOT NULL, op TEXT NOT NULL,
    position INTEGER NOT NULL, PRIMARY KEY(dataset, kind, col));
-- Rules are switched off, never deleted: tagged lines keep pointing at the rule that tagged them.
CREATE TABLE rules(
    id INTEGER PRIMARY KEY, dataset TEXT NOT NULL, kind TEXT NOT NULL, line_no INTEGER NOT NULL,
    match TEXT NOT NULL, tags TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL);
CREATE INDEX rules_by_table ON rules(dataset, kind, active);
-- One row per upload. A replaced upload keeps its lines with active=0.
CREATE TABLE batches(
    id INTEGER PRIMARY KEY, dataset TEXT NOT NULL, period TEXT NOT NULL, filename TEXT NOT NULL,
    original_path TEXT NOT NULL, uploaded_at TEXT NOT NULL, line_count INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1, changed_at TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1, saved_revision INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX one_active_batch ON batches(dataset, period) WHERE active = 1;
CREATE TABLE reports(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, definition TEXT NOT NULL);
CREATE TABLE activity(id INTEGER PRIMARY KEY, at TEXT NOT NULL, text TEXT NOT NULL);
"""


def data_dir() -> Path:
    return Path(os.environ.get("TAGGING_DATA_DIR") or ROOT / "data").resolve()


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def plural(n, word):
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def column_key(name: str) -> str:
    return "c_" + (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "column")


def source_key(tag_key: str) -> str:
    """The column that records how a tag was set: mapping, starts_with, manual or file."""
    return "s_" + tag_key[2:]


def _open() -> sqlite3.Connection:
    con = sqlite3.connect(data_dir() / "tagging.db", timeout=60, isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


@contextmanager
def connect():
    con = _open()
    try:
        yield con
    finally:
        con.close()


@contextmanager
def transaction():
    with _write_lock, connect() as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")


def log(con, text):
    con.execute("INSERT INTO activity(at, text) VALUES(?, ?)", (now(), text))


def touch(con, batch_id):
    """Mark a batch as changed, so its tagged workbook in the folder is written again."""
    con.execute("UPDATE batches SET revision = revision + 1, changed_at = ? WHERE id = ?", (now(), batch_id))


def init():
    data_dir().mkdir(parents=True, exist_ok=True)
    (data_dir() / "staging").mkdir(exist_ok=True)
    with transaction() as con:
        if con.execute("PRAGMA user_version").fetchone()[0] == 0:
            _create(con)
            con.execute("PRAGMA user_version = 1")


def _create(con):
    for statement in SCHEMA.split(";"):
        if statement.strip():
            con.execute(statement)
    columns = [(column_key(n), n, t, int(r), i) for i, (n, t, r) in enumerate(defaults.UPLOAD_COLUMNS)]
    con.executemany("INSERT INTO columns VALUES(?,?,?,?,?)", columns)
    con.executemany(
        "INSERT INTO tag_columns(key, dataset, name, position) VALUES(?,?,?,?)",
        [(k, d, n, i) for i, (k, d, n) in enumerate(defaults.TAG_COLUMNS)])
    # No declared types on the value columns: values are converted before they are stored,
    # and the type chosen in Settings can change later.
    value_columns = [c[0] for c in columns]
    for key, _, _ in defaults.TAG_COLUMNS:
        value_columns += [key, source_key(key)]
    con.execute(
        "CREATE TABLE lines(id INTEGER PRIMARY KEY, batch_id INTEGER NOT NULL REFERENCES batches(id), "
        "row_no INTEGER NOT NULL, mapping_rule_id INTEGER, starts_rule_id INTEGER, "
        + ", ".join(value_columns) + ")")
    con.execute("CREATE INDEX lines_by_batch ON lines(batch_id, row_no)")
    for dataset in defaults.DATASETS:
        for kind, cols in defaults.RULE_LAYOUT.items():
            con.executemany(
                "INSERT INTO rule_layout VALUES(?,?,?,?,?)",
                [(dataset, kind, col, op, i) for i, (col, op) in enumerate(cols)])
    con.executemany(
        "INSERT INTO reports(name, definition) VALUES(?, ?)",
        [(name, json.dumps(d)) for name, d in defaults.REPORTS])


def upload_columns(con):
    return [dict(r) for r in con.execute("SELECT * FROM columns ORDER BY position")]


def tag_columns(con, dataset=None):
    sql = "SELECT * FROM tag_columns" + (" WHERE dataset = ?" if dataset else "") + " ORDER BY position"
    return [dict(r) for r in con.execute(sql, (dataset,) if dataset else ())]


def check_dataset(dataset):
    if dataset not in defaults.DATASETS:
        raise UserError("Choose Flown or BS.")
    return dataset


def check_period(period):
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", period or ""):
        raise UserError("Choose a month and year.")
    return period


def active_batch(con, dataset, period):
    row = con.execute(
        "SELECT * FROM batches WHERE dataset = ? AND period = ? AND active = 1", (dataset, period)).fetchone()
    if row is None:
        raise UserError(f"No {defaults.DATASETS[check_dataset(dataset)]} file has been uploaded for {check_period(period)}.")
    return row
