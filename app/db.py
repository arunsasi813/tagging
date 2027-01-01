"""The data folder and its small database.

The lines themselves are in Parquet files (see store.py). The database holds what describes them:
settings, steps and rules, nominals, report set-ups, and an index of every file in the folder.
"""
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
chosen = None            # the data folder that is open, see folder.py
VERSION = 5
write_lock = threading.RLock()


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
-- Auto tagging runs a file's steps in position order. A deleted step stays, so old tags keep its name.
-- A step with a role (mapping or starts) is the one that rule file is loaded into.
-- A step of kind rules compares the same columns for every rule; in one of kind conditions each rule has its own.
CREATE TABLE steps(
    id INTEGER PRIMARY KEY, dataset TEXT NOT NULL, position INTEGER NOT NULL, name TEXT NOT NULL,
    columns TEXT NOT NULL, scope TEXT NOT NULL DEFAULT '[]',
    state TEXT NOT NULL DEFAULT 'on' CHECK(state IN ('on','off','deleted')), role TEXT,
    kind TEXT NOT NULL DEFAULT 'rules');
CREATE TABLE rules(
    id INTEGER PRIMARY KEY, step_id INTEGER NOT NULL REFERENCES steps(id), line_no INTEGER NOT NULL,
    match TEXT NOT NULL, tags TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL);
CREATE INDEX rules_by_step ON rules(step_id, active);
-- One row per upload. A replaced or removed upload keeps its files. Its tags are in tags_path once any has changed
-- (see store.py), and summary has the counts for the Overview page.
CREATE TABLE batches(
    id INTEGER PRIMARY KEY, dataset TEXT NOT NULL, period TEXT NOT NULL, filename TEXT NOT NULL,
    path TEXT NOT NULL, original_path TEXT NOT NULL, uploaded_at TEXT NOT NULL, line_count INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'active' CHECK(state IN ('active','replaced','removed')),
    changed_at TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, tags_path TEXT, summary TEXT);
CREATE UNIQUE INDEX one_active_batch ON batches(dataset, period) WHERE state = 'active';
CREATE TABLE reports(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, definition TEXT NOT NULL);
-- One row per report, tagged file or test run that was generated and kept.
CREATE TABLE generated(
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, dataset TEXT NOT NULL,
    period_from TEXT NOT NULL, period_to TEXT NOT NULL, created_at TEXT NOT NULL, row_count INTEGER NOT NULL,
    path TEXT NOT NULL, digest TEXT NOT NULL, layout TEXT NOT NULL);
CREATE TABLE options(name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE activity(id INTEGER PRIMARY KEY, at TEXT NOT NULL, text TEXT NOT NULL);
"""


def data_dir() -> Path:
    return Path(chosen or os.environ.get("TAGGING_DATA_DIR") or ROOT / "data")


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def stamp() -> str:
    """The time as it appears in file names. Never the same twice."""
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]


def plural(n, word):
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def column_key(name: str) -> str:
    return "c_" + (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "column")


def source_key(tag_key: str) -> str:
    """The column that records how a tag was set: manual, suggestion, file, or step:<id>."""
    return "s_" + tag_key[2:]


@contextmanager
def connect(path=None):
    con = sqlite3.connect(path or data_dir() / "tagging.db", timeout=60, isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    try:
        yield con
    finally:
        con.close()


def before_change():
    """Runs before every change. The app puts folder.check_still_ours here."""


@contextmanager
def transaction():
    with write_lock, connect() as con:
        before_change()
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")
        from . import store
        store.tidy(con)


def log(con, text):
    con.execute("INSERT INTO activity(at, text) VALUES(?, ?)", (now(), text))


def init():
    from . import store
    from .upgrade import upgrade_from_1, upgrade_from_2, upgrade_from_3, upgrade_from_4
    data_dir().mkdir(parents=True, exist_ok=True)
    with connect() as con:
        version = con.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        with transaction() as con:
            create(con)
    elif version == 1:
        upgrade_from_1()
    elif version == 2:
        upgrade_from_2()
    elif version == 3:
        upgrade_from_3()
    elif version == 4:
        upgrade_from_4()
    elif version > VERSION:
        raise UserError("This data folder was made by a newer version of the app. Update the app to open it.")
    store.forget()
    with connect() as con:
        store.tidy(con, everything=True)


def create(con, fill=True):
    """Set up an empty database. With fill=False the tables are left empty, ready for an upgrade."""
    con.execute(f"PRAGMA user_version = {VERSION}")
    for statement in re.sub(r"--.*", "", SCHEMA).split(";"):
        if statement.strip():
            con.execute(statement)
    if not fill:
        return
    con.executemany(
        "INSERT INTO columns VALUES(?,?,?,?,?)",
        [(column_key(n), n, t, int(r), i) for i, (n, t, r) in enumerate(defaults.UPLOAD_COLUMNS)])
    con.executemany(
        "INSERT INTO tag_columns(key, dataset, name, position) VALUES(?,?,?,?)",
        [(k, d, n, i) for i, (k, d, n) in enumerate(defaults.TAG_COLUMNS)])
    con.executemany(
        "INSERT INTO steps(dataset, position, name, role, columns) VALUES(?,?,?,?,?)",
        [(d, i, name, role, json.dumps(cols)) for d in defaults.DATASETS for i, (name, role, cols) in enumerate(defaults.STEPS[d])])
    con.executemany(
        "INSERT INTO reports(name, definition) VALUES(?, ?)",
        [(name, json.dumps(d)) for name, d in defaults.REPORTS])


def upload_columns(con):
    return [dict(r) for r in con.execute("SELECT * FROM columns ORDER BY position")]


def tag_columns(con, dataset=None):
    sql = "SELECT * FROM tag_columns" + (" WHERE dataset = ?" if dataset else "") + " ORDER BY position"
    return [dict(r) for r in con.execute(sql, (dataset,) if dataset else ())]


def options(con):
    return defaults.OPTIONS | {r["name"]: json.loads(r["value"]) for r in con.execute("SELECT * FROM options")}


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
        "SELECT * FROM batches WHERE dataset = ? AND period = ? AND state = 'active'", (dataset, period)).fetchone()
    if row is None:
        raise UserError(f"No {defaults.DATASETS[check_dataset(dataset)]} file has been uploaded for {check_period(period)}.")
    return row


def active_batches(con, dataset, period_from="0", period_to="9"):
    return con.execute(
        "SELECT * FROM batches WHERE dataset = ? AND period BETWEEN ? AND ? AND state = 'active' ORDER BY period",
        (check_dataset(dataset), period_from, period_to)).fetchall()
