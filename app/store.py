"""The lines of every uploaded file, kept as one Parquet file per upload.

A file has the row number in the uploaded sheet, the upload columns (c_...), the tag columns (t_...)
and how each tag was set (s_...). In Python a value is always in its stored form (see values.py),
so dates are ISO text; in the Parquet file they are real dates.
"""
import os
import threading
import time
from collections import OrderedDict

import pyarrow as pa
import pyarrow.parquet as pq

from . import db
from .db import UserError, source_key
from .values import to_text

ARROW = {"text": pa.string(), "number": pa.float64(), "integer": pa.int64(), "date": pa.timestamp("ms")}
KEEP_LOADED = 4

_loaded = OrderedDict()  # (path, revision) -> table, most recent last
_lock = threading.Lock()


def column(values, dtype):
    if dtype == "date":
        return pa.array(values, pa.string()).cast(ARROW["date"])
    return pa.array(values, ARROW[dtype])


def values(table, key):
    """A column as a list of stored values. Blank when the file was made before the column existed."""
    if key not in table.column_names:
        return [None] * table.num_rows
    found = table.column(key).to_pylist()
    return [to_text(v) for v in found] if pa.types.is_temporal(table.schema.field(key).type) else found


def with_column(table, key, array):
    at = table.schema.get_field_index(key)
    return table.append_column(key, array) if at < 0 else table.set_column(at, key, array)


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


def path_of(batch):
    return db.data_dir() / batch["path"]


def load(batch):
    key = (str(path_of(batch)), batch["revision"])
    with _lock:
        if key in _loaded:
            _loaded.move_to_end(key)
            return _loaded[key]
    table = read(path_of(batch))
    _remember(key, table)
    return table


def read(path, columns=None):
    try:
        if columns is not None:
            present = set(pq.read_schema(path).names)
            columns = [c for c in columns if c in present]
        return pq.read_table(path, columns=columns)
    except FileNotFoundError:
        raise UserError(f"A file is missing from the data folder: {path}") from None


def _remember(key, table):
    with _lock:
        for old in [k for k in _loaded if k[0] == key[0]]:
            del _loaded[old]
        _loaded[key] = table
        while len(_loaded) > KEEP_LOADED:
            _loaded.popitem(last=False)


def save(con, batch, table):
    """Replace a batch's lines. Call this last in a transaction."""
    write(path_of(batch), table)
    con.execute("UPDATE batches SET revision = revision + 1, changed_at = ? WHERE id = ?", (db.now(), batch["id"]))
    _remember((str(path_of(batch)), batch["revision"] + 1), table)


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


def new_path(dataset_name, period, kind=""):
    return f"periods/{period}/{kind}{dataset_name}_{db.stamp()}.parquet"
