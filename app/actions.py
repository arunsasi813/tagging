"""Everything the pages can ask Python to do: one small function per action.

The pages call these by name through the bridge (see bridge.py). An action returns plain data,
or a SaveAs when the result is a file for the person to keep.
"""
import base64
import json
import re
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, validate_call

from . import db, defaults, reports, rules, saver, settings, tagging, uploads
from .db import UserError
from .query import FROM, Fields
from .workbook import Writer

TEST_RUN_LINES = 500
REPORT_LINES = 500
ACTIONS = {}


@dataclass
class SaveAs:
    name: str                       # suggested file name
    write: Callable[[Path], None]   # makes the file


def action(function):
    ACTIONS[function.__name__] = validate_call(function)
    return function


def _safe(name):
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", name).strip(". ") or "file"


# ---------------------------------------------------------------- shared

def _ui_file():
    return db.data_dir() / "ui.json"


@action
def meta():
    try:
        ui = json.loads(_ui_file().read_text("utf-8"))
    except (OSError, ValueError):
        ui = {}
    with db.connect() as con:
        return {
            "datasets": defaults.DATASETS, "dtypes": defaults.DTYPES, "core_columns": list(defaults.CORE_COLUMNS),
            "columns": db.upload_columns(con), "tag_columns": db.tag_columns(con),
            "layout": {d: {k: rules.layout(con, d, k) for k in defaults.KINDS} for d in defaults.DATASETS},
            "periods": [dict(r) for r in con.execute("SELECT dataset, period FROM batches WHERE active = 1 ORDER BY period DESC")],
            "data_dir": str(db.data_dir()), "ui": ui,
        }


@action
def save_ui(state: dict):
    """Remember what was last on screen: the file, the period, the columns shown."""
    _ui_file().write_text(json.dumps(state), "utf-8")


@action
def suggestions(dataset: str):
    """Tags already in use, offered while typing."""
    with db.connect() as con:
        found = {t["key"]: set() for t in db.tag_columns(con, db.check_dataset(dataset))}
        for kind in defaults.KINDS:
            for r in rules.list_rules(con, dataset, kind):
                for key, value in r["tags"].items():
                    found[key].add(value)
        for key in found:
            found[key] |= {r[0] for r in con.execute(
                f"SELECT DISTINCT l.{key} {FROM} WHERE b.active = 1 AND b.dataset = ? AND l.{key} IS NOT NULL", (dataset,))}
        return {k: sorted(v, key=str.casefold) for k, v in found.items()}


@action
def receive(name: str, data: str, token: str | None = None):
    """Take in one piece of a chosen file (base64). The first piece gets a token; the rest pass it back."""
    if token:
        path = uploads.staged_file(token)[0]
    else:
        name, token = _safe(name), uuid.uuid4().hex
        if Path(name).suffix.lower() not in (".xlsx", ".xlsm"):
            raise UserError(f"{name} is not an .xlsx file.")
        path = uploads.staging() / f"{token}__{name[-120:]}"
    with open(path, "ab") as out:
        out.write(base64.b64decode(data))
    return token


# ---------------------------------------------------------------- periods and uploads

@action
def periods():
    with db.connect() as con:
        result = {}
        for dataset in defaults.DATASETS:
            status = Fields(con, dataset)["status"].sql
            for r in con.execute(
                    f"SELECT b.*, SUM({status} <> 'Tagged') AS to_tag, SUM(l.{defaults.VALUE}) AS value {FROM} "
                    "WHERE b.active = 1 AND b.dataset = ? GROUP BY b.id", (dataset,)):
                result.setdefault(r["period"], {})[dataset] = {
                    "lines": r["line_count"], "to_tag": r["to_tag"], "value": r["value"], "filename": r["filename"],
                    "uploaded_at": r["uploaded_at"], "problem": saver.problems.get(r["id"])}
        activity = [dict(r) for r in con.execute("SELECT at, text FROM activity ORDER BY id DESC LIMIT 12")]
        return {"periods": [{"period": p, "files": result[p]} for p in sorted(result, reverse=True)], "activity": activity}


@action
def save_tagged(period: str, dataset: str):
    with db.connect() as con:
        batch = db.active_batch(con, dataset, period)
    return SaveAs(saver.tagged_path(dataset, period).name, lambda path: shutil.copyfile(saver.write_tagged(batch["id"]), path))


@action
def save_original(period: str, dataset: str):
    with db.connect() as con:
        batch = db.active_batch(con, dataset, period)
    original = db.data_dir() / batch["original_path"]
    if not original.exists():
        raise UserError(f"The original file is no longer in the folder: {original}")
    return SaveAs(batch["filename"], lambda path: shutil.copyfile(original, path))


@action
def remove_file(period: str, dataset: str):
    with db.transaction() as con:
        uploads.remove(con, dataset, period)


@action
def check_upload(token: str, dataset: str):
    with db.connect() as con:
        return uploads.check(con, token, dataset)


@action
def commit_upload(token: str, dataset: str, period: str, add_nominals: list[str] = [], one_off_nominals: list[str] = [],
                  skip_blank_nominal: bool = False, replace: bool = False):
    with db.transaction() as con:
        result = uploads.commit(con, token, dataset, period, add_nominals, one_off_nominals, skip_blank_nominal, replace)
    uploads.staged_file(token)[0].unlink(missing_ok=True)
    with db.connect() as con:
        return result | _tag_counts(con, db.active_batch(con, dataset, period))


def _tag_counts(con, batch):
    fields = Fields(con, batch["dataset"])
    counts = {"Tagged": 0, "Part tagged": 0, "Untagged": 0}
    counts |= dict(con.execute(
        f"SELECT {fields['status'].sql}, COUNT(*) {FROM} WHERE l.batch_id = ? GROUP BY 1", (batch["id"],)).fetchall())
    by = dict(con.execute(
        f"SELECT {fields['tagged_by'].sql}, COUNT(*) {FROM} WHERE l.batch_id = ? GROUP BY 1", (batch["id"],)).fetchall())
    by.pop(None, None)
    return {"lines": batch["line_count"], "status": counts, "tagged_by": by}


# ---------------------------------------------------------------- lines and tagging by hand

@action
def lines(dataset: str, period: str, filters: list[reports.Filter] = [], search: str = "",
          sort: str = "row_no", descending: bool = False, page: int = 1, size: int = 100):
    with db.connect() as con:
        batch = db.active_batch(con, dataset, period)
        fields = Fields(con, dataset)
        where, params = fields.where([f.model_dump() for f in filters], search)
        where, params = f"l.batch_id = ? AND {where}", [batch["id"], *params]
        total, value = con.execute(f"SELECT COUNT(*), SUM(l.{defaults.VALUE}) {FROM} WHERE {where}", params).fetchone()
        size = max(1, min(size, 500))
        order = fields[sort].sql
        rows = con.execute(
            f"SELECT l.id, {', '.join(f'{f.sql} AS {k}' for k, f in fields.map.items())}, "
            f"{', '.join('l.' + db.source_key(t['key']) for t in fields.tags)} {FROM} WHERE {where} "
            f"ORDER BY {order} IS NULL, {order} {'DESC' if descending else 'ASC'}, l.row_no LIMIT ? OFFSET ?",
            [*params, size, (max(page, 1) - 1) * size]).fetchall()
        return {"total": total, "value": value or 0, "rows": [dict(r) for r in rows], "counts": _tag_counts(con, batch)}


class Selection(BaseModel):
    dataset: str
    period: str
    expected: int
    ids: list[int] | None = None  # leave out to use everything the filters match
    filters: list[reports.Filter] = []
    search: str = ""

    def picked(self):
        return {"expected": self.expected, "ids": self.ids, "filters": [f.model_dump() for f in self.filters], "search": self.search}


@action
def tag_lines(selection: Selection, values: dict[str, str | None]):
    with db.transaction() as con:
        batch = db.active_batch(con, selection.dataset, selection.period)
        return {"lines": tagging.tag_by_hand(con, batch, values, **selection.picked())}


@action
def reset_lines(selection: Selection):
    with db.transaction() as con:
        batch = db.active_batch(con, selection.dataset, selection.period)
        return {"lines": tagging.reset_to_rules(con, batch, **selection.picked())}


# ---------------------------------------------------------------- test run and rerun

@action
def test_run(period: str, dataset: str, overwrite: bool = False):
    with db.connect() as con:
        result = tagging.test_run(con, db.active_batch(con, dataset, period), overwrite)
    found = result.pop("differences")
    result["difference_count"] = len(found)
    result["lines"] = [
        {"kind": kind, "column": column, "old": old, "new": new, "rule": rule, "row_no": line["row_no"],
         "nominal": line[defaults.NOMINAL], "description": line["c_description"], "value": line[defaults.VALUE]}
        for kind, column, old, new, rule, line in found[:TEST_RUN_LINES]]
    return result


KIND_NAMES = {"new": "Newly tagged", "changed": "Tag changes", "removed": "Tag removed", "kept": "Rule differs, tag kept"}


@action
def save_test_run(period: str, dataset: str, overwrite: bool = False):
    with db.connect() as con:
        found = tagging.test_run(con, db.active_batch(con, dataset, period), overwrite)["differences"]
        columns = db.upload_columns(con)

    def write(path):
        book = Writer(path)
        book.table(
            "Differences", ["Difference", "Tag column", "Saved tag", "Rules give", "Rule", "Row in file", *(c["name"] for c in columns)],
            ["text"] * 5 + ["integer"] + [c["dtype"] for c in columns],
            ([KIND_NAMES[kind], column, old, new, rule, line["row_no"], *(line[c["key"]] for c in columns)]
             for kind, column, old, new, rule, line in found))
        book.close()
    return SaveAs(f"{defaults.DATASETS[dataset]}_{period}_test_run.xlsx", write)


@action
def rerun(period: str, dataset: str, overwrite: bool = False):
    with db.transaction() as con:
        batch = db.active_batch(con, dataset, period)
        counts = tagging.rerun(con, batch, overwrite)
        db.log(con, f"Rerun of {defaults.DATASETS[dataset]} for {period}: {counts['new']:,} lines newly tagged, "
                    f"{counts['changed']:,} changed, {counts['removed']:,} lost a tag"
                    + (", tags made by hand were overwritten" if overwrite else ""))
        return counts | _tag_counts(con, batch)


# ---------------------------------------------------------------- rules

@action
def get_rules(dataset: str, kind: str):
    with db.connect() as con:
        return rules.list_rules(con, dataset, kind)


@action
def save_rule(dataset: str, kind: str, match: dict[str, str | None], tags: dict[str, str | None], rule_id: int | None = None):
    with db.transaction() as con:
        return rules.save_rule(con, dataset, kind, match, tags, rule_id)


@action
def delete_rules(ids: list[int]):
    with db.transaction() as con:
        rules.delete_rules(con, ids)


@action
def save_rules_workbook(dataset: str, kind: str, template: bool):
    name = f"{defaults.DATASETS[db.check_dataset(dataset)]} {defaults.KINDS[rules.check_kind(kind)]} {'template' if template else 'rules'}.xlsx"

    def write(path):
        with db.connect() as con:
            rules.write_workbook(con, path, dataset, kind, not template)
    return SaveAs(name, write)


@action
def upload_rules(dataset: str, kind: str, token: str, replace: bool):
    path, name = uploads.staged_file(token)
    try:
        with db.transaction() as con:
            result = rules.import_workbook(con, path, dataset, kind, replace)
            db.log(con, f"Loaded {defaults.DATASETS[dataset]} {defaults.KINDS[kind]} rules from {name}: "
                        f"{result['added']} added, {result['updated']} updated, {result['removed']} removed")
        return result
    finally:
        path.unlink(missing_ok=True)


class LayoutColumn(BaseModel):
    col: str
    op: str


@action
def set_layout(dataset: str, kind: str, columns: list[LayoutColumn]):
    with db.transaction() as con:
        rules.set_layout(con, dataset, kind, [c.model_dump() for c in columns])


# ---------------------------------------------------------------- reports

@action
def get_reports():
    with db.connect() as con:
        return reports.list_reports(con)


@action
def save_report(name: str, definition: reports.Definition, report_id: int | None = None):
    with db.transaction() as con:
        return reports.save_report(con, name, definition, report_id)


@action
def delete_report(report_id: int):
    with db.transaction() as con:
        con.execute("DELETE FROM reports WHERE id = ?", (report_id,))


@action
def run_report(definition: reports.Definition, period_from: str, period_to: str):
    with db.connect() as con:
        return reports.run(con, definition, period_from, period_to, REPORT_LINES)


@action
def save_report_workbook(report_id: int, period_from: str, period_to: str):
    with db.connect() as con:
        name, definition = reports.get_report(con, report_id)
        result = reports.run(con, definition, period_from, period_to)
    span = period_from if period_from == period_to else f"{period_from} to {period_to}"
    return SaveAs(_safe(f"{name} {span}.xlsx"), lambda path: reports.write_workbook(path, name, definition, period_from, period_to, result))


# ---------------------------------------------------------------- settings

@action
def get_nominals():
    with db.connect() as con:
        return settings.nominal_lists(con)


@action
def add_nominals(dataset: str, nominals: list[str]):
    with db.transaction() as con:
        return settings.add_nominals(con, dataset, nominals)


@action
def remove_nominals(nominals: list[str]):
    with db.transaction() as con:
        settings.remove_nominals(con, nominals)


@action
def add_column(name: str, dtype: str, required: bool = False):
    with db.transaction() as con:
        return settings.add_column(con, name, dtype, required)


@action
def edit_column(key: str, name: str, dtype: str, required: bool = False):
    with db.transaction() as con:
        settings.update_column(con, key, name, dtype, required)


@action
def delete_column(key: str):
    with db.transaction() as con:
        settings.delete_column(con, key)


@action
def set_tag_required(key: str, required: bool):
    with db.transaction() as con:
        settings.set_tag_required(con, key, required)
