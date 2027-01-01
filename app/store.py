"""The lines of every uploaded file, kept as one Parquet file per upload.

A file has the row number in the uploaded sheet, the upload columns (c_...), the tag columns (t_...)
and how each tag was set (s_...). In Python a value is always in its stored form (see values.py),
so dates are ISO text; in the Parquet file they are real dates.

An upload's file never changes. Tags change all the time, so they get a small file of their own in the
folder "tags" next to it, and the database says which one counts. Tagging a line on a slow shared drive
then writes a small file instead of the whole month.

Columns that were read stay in memory, so the shared drive is asked only once for each of them.
"""
import os
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from . import db
from .db import UserError, source_key
from .values import to_text

ARROW = {"text": pa.string(), "number": pa.float64(), "integer": pa.int64(), "date": pa.timestamp("ms")}
REPEATING = pa.dictionary(pa.int32(), pa.string())   # in memory a text that repeats is kept once
KEEP_BYTES = 1_000_000_000

_files = OrderedDict()  # path -> {"types": {column: type}, "columns": {column: array}}, most recently used last
_lock = threading.Lock()
_readers = ThreadPoolExecutor(6, thread_name_prefix="read")


# ---------------------------------------------------------------- columns in Python and in Arrow

def column(values, dtype):
    if dtype == "date":
        return pa.array(values, pa.string()).cast(ARROW["date"])
    return pa.array(values, ARROW[dtype])


def type_of(key, dtype):
    """How a column is kept in memory. Descriptions are nearly all different, everything else repeats."""
    return REPEATING if dtype == "text" and key != "c_description" else ARROW[dtype]


def as_kept(key, array):
    """The same column the way it is kept in memory."""
    if pa.types.is_string(array.type) and key != "c_description":
        array = array.dictionary_encode()
    return array if isinstance(array, pa.ChunkedArray) else pa.chunked_array([array])


def values(table, key):
    """A column as a list of stored values. Blank when the file was made before the column existed."""
    if key not in table.column_names:
        return [None] * table.num_rows
    found = table.column(key).to_pylist()
    return [to_text(v) for v in found] if pa.types.is_temporal(table.schema.field(key).type) else found


def texts(table, key):
    """A text column as an array that can be changed in place. Blank is None."""
    if key not in table.column_names:
        return np.full(table.num_rows, None, dtype=object)
    return table.column(key).cast(pa.string()).to_numpy(zero_copy_only=False).copy()


def with_column(table, key, array):
    at = table.schema.get_field_index(key)
    return table.append_column(key, array) if at < 0 else table.set_column(at, key, array)


def is_tag(key):
    return key[:2] in ("t_", "s_")


def build(row_numbers, lines, columns, tag_keys):
    """Make a table from {key: [stored values]}."""
    n = len(row_numbers)
    names, arrays = ["row_no"], [pa.array(row_numbers, pa.int64())]
    for c in columns:
        names.append(c["key"])
        arrays.append(column(lines.get(c["key"]) or [None] * n, c["dtype"]))
    for t in tag_keys:
        for key in (t, source_key(t)):
            names.append(key)
            arrays.append(pa.array(lines.get(key) or [None] * n, pa.string()))
    return pa.table(arrays, names=names)


# ---------------------------------------------------------------- files

def write(path, table):
    """Write a Parquet file so that it is always either the old one or the new one, never half of each."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_name(f"~{path.name}.tmp")
    pq.write_table(table, fresh, compression="zstd")
    for wait in (0.05, 0.1, 0.2, 0.4, 0.8, None):
        try:
            os.replace(fresh, path)
            return
        except PermissionError:  # Windows: a virus scanner or a sync tool is looking at the file
            if wait is None:
                raise UserError(f"{path.name} is being used by another program. Close it there and try again.") from None
            time.sleep(wait)


def new_path(dataset_name, period, kind=""):
    return f"periods/{period}/{kind}{dataset_name}_{db.stamp()}.parquet"


def path_of(batch):
    return db.data_dir() / batch["path"]


def _tags_path(batch):
    return db.data_dir() / batch["tags_path"] if batch["tags_path"] else None


def read(path, columns=None):
    """A whole Parquet file, or some of its columns, straight from the folder."""
    try:
        return pq.read_table(path, columns=columns)
    except FileNotFoundError:
        raise UserError(f"A file is missing from the data folder: {path}") from None


# ---------------------------------------------------------------- lines in memory

def _file(path):
    """What is known of a file so far. Files are never changed once the database points to them."""
    with _lock:
        if path in _files:
            _files.move_to_end(path)
            return _files[path]
    try:
        schema = pq.read_schema(path)
    except FileNotFoundError:
        raise UserError(f"A file is missing from the data folder: {path}") from None
    with _lock:
        return _files.setdefault(path, {"types": {f.name: f.type for f in schema}, "columns": {}})


def _columns(path, wanted):
    """{column: array} for the columns this file has that `wanted` says yes to."""
    file = _file(path)
    keys = [k for k in file["types"] if wanted(k)]
    missing = [k for k in keys if k not in file["columns"]]
    if missing:
        repeats = [k for k in missing if pa.types.is_string(file["types"][k]) and k != "c_description"]
        try:
            found = pq.read_table(path, columns=missing, read_dictionary=repeats)
        except FileNotFoundError:
            raise UserError(f"A file is missing from the data folder: {path}") from None
        for k in missing:
            file["columns"][k] = as_kept(k, found.column(k))
        _forget_oldest(path)
    return {k: file["columns"][k] for k in keys}


def _forget_oldest(but):
    with _lock:
        size = {p: sum(a.nbytes for a in list(f["columns"].values())) for p, f in _files.items()}
        total = sum(size.values())
        for path in list(_files):
            if total <= KEEP_BYTES:
                return
            if path != but:
                total -= size[path]
                del _files[path]


def columns(batch, keys=None):
    """{column: array} of an upload's lines, as they are now. All columns, or the ones in `keys` that exist."""
    own = _tags_path(batch)
    found = _columns(path_of(batch), lambda k: (keys is None or k in keys) and not (own and is_tag(k)))
    return found | _columns(own, lambda k: keys is None or k in keys) if own else found


def names(batch):
    """The columns an upload has, without reading them."""
    return set(_file(path_of(batch))["types"])


def columns_of(batches, keys):
    """The same for many uploads at once, read side by side."""
    return list(_readers.map(lambda b: columns(b, keys), batches)) if len(batches) > 1 else [columns(b, keys) for b in batches]


def load(batch):
    return pa.table(columns(batch))


def _remember(path, table):
    kept = {k: as_kept(k, table.column(k)) for k in table.column_names}
    with _lock:
        _files[path] = {"types": {k: a.type for k, a in kept.items()}, "columns": kept}
    _forget_oldest(path)


def forget():
    """Another data folder was opened."""
    with _lock:
        _files.clear()


# ---------------------------------------------------------------- saving changes

def save_tags(con, batch, table):
    """Keep the tags in `table` as this upload's tags. Call this last in a transaction."""
    path = db.data_dir() / batch["path"]
    fresh = path.parent / "tags" / f"{path.stem}_{db.stamp()}.parquet"
    tags = pa.table({k: as_kept(k, table.column(k)) for k in table.column_names if is_tag(k) or k == "row_no"})
    write(fresh, tags)
    con.execute("UPDATE batches SET tags_path = ?, revision = revision + 1, changed_at = ?, summary = NULL WHERE id = ?",
                (fresh.relative_to(db.data_dir()).as_posix(), db.now(), batch["id"]))
    _remember(fresh, tags)
    _leave(_tags_path(batch), fresh)


def save(con, batch, table):
    """Keep the whole table as this upload's lines. Needed when an upload column itself changes."""
    path = path_of(batch)
    fresh = path.with_name(f"{path.stem.split('~')[0]}~{db.stamp()}.parquet")
    write(fresh, table)
    con.execute("UPDATE batches SET path = ?, tags_path = NULL, revision = revision + 1, changed_at = ?, summary = NULL WHERE id = ?",
                (fresh.relative_to(db.data_dir()).as_posix(), db.now(), batch["id"]))
    _leave(path, _tags_path(batch), fresh)


_left = []  # files that were replaced, or made for a change that may not have gone through


def _leave(*paths):
    _left.extend(p for p in paths if p)


def tidy(con, everything=False):
    """Delete files nothing points to any more. Call this outside a transaction."""
    if everything:
        _leave(*db.data_dir().glob("periods/*/tags/*.parquet"))
    if not _left:
        return
    used = {db.data_dir() / p for r in con.execute("SELECT path, tags_path FROM batches") for p in r if p}
    while _left:
        path = _left.pop()
        if path not in used:
            with _lock:
                _files.pop(path, None)
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass  # in use right now; it goes the next time the folder is opened
