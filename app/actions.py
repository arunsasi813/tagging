"""Everything the pages can ask Python to do: one small function per action.

The pages call these by name through the bridge (see bridge.py). An action returns plain data,
a SaveAs when the result is a file for the person to keep, or a Window when a window has to act.
"""
import base64
import re
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, validate_call

from . import __version__, compare, db, defaults, folder, generated, reports, rules, search, settings, similar, store, tagging, uploads
from .db import UserError
from .generated import Sheet
from .query import Fields, Sql, lines_of
from .values import norm_code

SHOWN_LINES = 500   # most rows a report or test run puts on screen; Excel always gets them all
SHOWN_GROUPS = 100
ACTIONS = {}


@dataclass
class SaveAs:
    name: str                       # suggested file name
    write: Callable[[Path], None]   # makes the file
    keep: Callable[[], object] | None = None  # adds it to the history once it is saved


@dataclass
class Window:
    """Something for the app's windows to do (a method of Desk, see desk.py)."""
    do: str
    args: dict


def action(function):
    ACTIONS[function.__name__] = validate_call(function)
    return function


def _generated(kind, name, dataset, period_from, period_to, sheet, file_name=None):
    """A sheet that goes to Excel and into the history."""
    def keep():
        with db.transaction() as con:
            generated.keep(con, kind, name, dataset, period_from, period_to, sheet)
    return SaveAs(_safe(file_name or f"{name}.xlsx"), sheet.write_excel, keep)


def _safe(name):
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", name).strip(". ") or "file"


# ---------------------------------------------------------------- shared

@action
def start():
    """The first thing the window asks. Opens this PC's data folder, or says why it cannot."""
    problem = None
    if not folder.state()["ready"] and folder.expected():
        try:
            folder.open_folder(folder.expected())
        except UserError as e:
            problem = e.message
    print(f"  {db.now()}  Window ready. Data folder: {folder.state()['path'] or 'not chosen yet'}. {problem or ''}", flush=True)
    return folder.state() | {"problem": problem, "ui": folder.remembered().get("ui", {})}


@action
def choose_folder():
    return Window("choose_folder", {})


@action
def meta():
    with db.connect() as con:
        return {
            "datasets": defaults.DATASETS, "dtypes": defaults.DTYPES, "core_columns": list(defaults.CORE_COLUMNS),
            "columns": db.upload_columns(con), "tag_columns": db.tag_columns(con),
            "steps": {d: rules.list_steps(con, d) for d in defaults.DATASETS}, "options": db.options(con),
            "periods": [dict(r) for r in con.execute("SELECT dataset, period FROM batches WHERE state = 'active' ORDER BY period DESC")],
            "folder": folder.state(), "version": __version__, "ui": folder.remembered().get("ui", {}),
        }


@action
def save_ui(state: dict):
    """Remember, for this PC, what was last on screen: the file, the period, the columns shown."""
    folder.remember(ui=state)


@action
def tags_in_use(dataset: str):
    """Tags already used in rules or on lines, offered while typing."""
    with db.connect() as con:
        tags = [t["key"] for t in db.tag_columns(con, db.check_dataset(dataset))]
        found = {t: set() for t in tags}
        for step in rules.list_steps(con, dataset):
            for r in rules.list_rules(con, step["id"]):
                for key, value in r["tags"].items():
                    found[key].add(value)
        with Sql(l=lines_of(con, dataset, db.active_batches(con, dataset), tags)) as sql:
            for t in tags:
                found[t] |= {r[0] for r in sql.rows(f"SELECT DISTINCT {t} FROM l WHERE {t} IS NOT NULL")}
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
            fields = Fields(con, dataset)
            for batch in db.active_batches(con, dataset):
                with Sql(l=lines_of(con, dataset, [batch], fields.needs("tagged_by", "status", defaults.VALUE))) as sql:
                    value = sql.row(f"SELECT fsum(l.{defaults.VALUE}) FROM l")[0]
                    result.setdefault(batch["period"], {})[dataset] = _tag_counts(sql, fields) | {
                        "value": value or 0, "filename": batch["filename"], "uploaded_at": batch["uploaded_at"]}
        activity = [dict(r) for r in con.execute("SELECT at, text FROM activity ORDER BY id DESC LIMIT 12")]
        return {"periods": [{"period": p, "files": result[p]} for p in sorted(result, reverse=True)], "activity": activity}


def _tag_counts(sql, fields):
    """How many lines are tagged, and by what. `by` is one entry per line, in the order things are tried."""
    status = {"Tagged": 0, "Part tagged": 0, "Untagged": 0} | dict(sql.rows(f"SELECT {fields['status'].sql}, COUNT(*) FROM l GROUP BY 1"))
    by = dict(sql.rows(f"SELECT {fields['tagged_by'].sql}, COUNT(*) FROM l GROUP BY 1"))
    by.pop(None, None)
    done_by = dict(sql.rows(
        f"SELECT {fields['tagged_by'].sql} IN ('Manual', 'Suggestion'), COUNT(*) FROM l WHERE {fields['status'].sql} = 'Tagged' GROUP BY 1"))
    order = {name: i for i, name in enumerate(["Manual", "Suggestion", "Uploaded file"], start=1000)}
    return {
        "lines": sum(status.values()), "status": status, "to_tag": status["Untagged"] + status["Part tagged"],
        "auto": done_by.get(False, 0), "person": done_by.get(True, 0),
        "by": [{"name": k, "lines": by[k]} for k in sorted(by, key=lambda k: (order.get(k, 0), k))]}


@action
def check_past(token: str, dataset: str):
    with db.connect() as con:
        return uploads.check_past(con, token, dataset)


@action
def commit_past(token: str, dataset: str, periods: list[str], add_nominals: list[str] = [], one_off_nominals: list[str] = []):
    with db.transaction() as con:
        result = uploads.commit_past(con, token, dataset, periods, add_nominals, one_off_nominals)
    uploads.staged_file(token)[0].unlink(missing_ok=True)
    return result


def _counts_of(con, batch):
    fields = Fields(con, batch["dataset"])
    with Sql(l=lines_of(con, batch["dataset"], [batch])) as sql:
        return _tag_counts(sql, fields)


@action
def save_tagged(period: str, dataset: str):
    """The upload columns followed by the tag columns, nothing else."""
    with db.connect() as con:
        sheet = _tagged_sheet(con, db.active_batch(con, dataset, period))
    name = f"{defaults.DATASETS[dataset]} {period} tagged"
    return _generated("tagged", name, dataset, period, period, sheet)


def _tagged_sheet(con, batch):
    fields = Fields(con, batch["dataset"])
    columns = [f for f in fields.map.values() if f.kind == "upload"]
    shown = columns + [f for f in fields.map.values() if f.kind == "tag"]
    with Sql(l=lines_of(con, batch["dataset"], [batch])) as sql:
        rows = sql.rows(f"SELECT {', '.join(f.sql for f in shown)} FROM l ORDER BY l.row_no")
    return Sheet("ReportOutput", [f.name for f in shown], [f.dtype for f in shown], rows, added_from=len(columns))


def _batch(con, batch_id):
    batch = con.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
    if batch is None:
        raise UserError("This upload is no longer in the history.")
    return batch


@action
def save_upload(batch_id: int, tagged: bool):
    """Any upload, current or replaced: as it was uploaded, or with its tags."""
    with db.connect() as con:
        batch = _batch(con, batch_id)
        if tagged:
            sheet = _tagged_sheet(con, batch)
            return SaveAs(_safe(f"{Path(batch['filename']).stem} tagged.xlsx"), sheet.write_excel)
    original = db.data_dir() / batch["original_path"]
    if original.suffix.lower() != ".parquet":  # uploaded before the app kept Parquet files
        if not original.exists():
            raise UserError(f"The original file is no longer in the folder: {original}")
        return SaveAs(batch["filename"], lambda path: shutil.copyfile(original, path))
    return SaveAs(_safe(f"{Path(batch['filename']).stem}.xlsx"), lambda path: uploads.write_original(path, batch))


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
        return result | _counts_of(con, db.active_batch(con, dataset, period))


# ---------------------------------------------------------------- lines and tagging by hand

@action
def lines(dataset: str, period: str, filters: list[reports.Filter] = [], search: str = "",
          sort: str = "row_no", descending: bool = False, page: int = 1, size: int = 100, suggest: bool = False):
    with db.connect() as con:
        batch = db.active_batch(con, dataset, period)
        fields = Fields(con, dataset)
        where, params = fields.where([f.model_dump() for f in filters], search)
        size, order = max(1, min(size, 500)), fields[sort].sql
        with Sql(l=lines_of(con, dataset, [batch])) as sql:
            total, value = sql.row(f"SELECT COUNT(*), fsum(l.{defaults.VALUE}) FROM l WHERE {where}", params)
            rows = sql.dicts(
                f"SELECT {', '.join(f'{f.sql} AS {k}' for k, f in fields.map.items())}, "
                f"{', '.join('l.' + db.source_key(t['key']) for t in fields.tags)} FROM l WHERE {where} "
                f"ORDER BY {order} IS NULL, {order} {'DESC' if descending else 'ASC'}, l.row_no LIMIT ? OFFSET ?",
                [*params, size, (max(page, 1) - 1) * size])
            counts = _tag_counts(sql, fields)
        if suggest:
            _add_suggestions(con, dataset, fields, rows)
        return {"batch": batch["id"], "total": total, "value": value or 0, "rows": rows, "counts": counts}


def _key(fields, row):
    return row[defaults.NOMINAL], row["c_description"], tuple(row[t["key"]] for t in fields.tags)


def _add_suggestions(con, dataset, fields, rows):
    open_rows = [r for r in rows if r["status"] != "Tagged"]
    found = similar.suggest(similar.past(con, dataset), [_key(fields, r) for r in open_rows], db.options(con)["suggest_percent"])
    for r in open_rows:
        r["suggestion"] = found.get(_key(fields, r))


@action
def groups(dataset: str, period: str, percent: int, ignore_numbers: bool, filters: list[reports.Filter] = [], search: str = "",
           shown: int = SHOWN_GROUPS):
    """Untagged lines grouped by how alike their descriptions are, each group with a suggestion."""
    if not 50 <= percent <= 100:
        raise UserError("Choose a grouping percentage from 50 to 100.")
    with db.connect() as con:
        batch = db.active_batch(con, dataset, period)
        found = similar.groups(con, batch, percent, ignore_numbers, [f.model_dump() for f in filters], search)
        top = found[:shown]
        suggestions = similar.suggest(
            similar.past(con, dataset), [k for g in top for k in g["keys"]], db.options(con)["suggest_percent"])
        counts = _counts_of(con, batch)
    return {
        "batch": batch["id"], "total": len(found), "lines": sum(len(g["ids"]) for g in found), "value": sum(g["value"] for g in found),
        "counts": counts,
        "groups": [{
            "ids": g["ids"], "value": g["value"], "alike": int(g["alike"]), "wordings": len(g["wordings"]),
            "description": g["wordings"].most_common(1)[0][0], "nominals": [n for n, _ in g["nominals"].most_common()],
            "suggestion": similar.suggest_for_group(suggestions, g["keys"])} for g in top]}


class Selection(BaseModel):
    dataset: str
    period: str
    batch: int                    # the upload the person was looking at
    expected: int
    ids: list[int] | None = None  # row numbers; leave out to use everything the filters match
    filters: list[reports.Filter] = []
    search: str = ""

    def open(self, con):
        batch = db.active_batch(con, self.dataset, self.period)
        if batch["id"] != self.batch:
            raise UserError("A new file has been uploaded for this month. Open the page again.")
        return batch

    def picked(self):
        return {"expected": self.expected, "ids": self.ids, "filters": [f.model_dump() for f in self.filters], "search": self.search}


@action
def tag_lines(selection: Selection, values: dict[str, str | None]):
    with db.transaction() as con:
        return {"lines": tagging.tag_by_hand(con, selection.open(con), values, **selection.picked())}


@action
def reset_lines(selection: Selection):
    with db.transaction() as con:
        return {"lines": tagging.reset_to_rules(con, selection.open(con), **selection.picked())}


@action
def accept_suggestion(selection: Selection, tags: dict[str, str]):
    """Give the selected lines the suggested tags, only where they have none yet."""
    with db.transaction() as con:
        batch = selection.open(con)
        rows = tagging.chosen_rows(con, batch, **selection.picked())
        return {"lines": tagging.set_tags(con, batch, dict.fromkeys(rows, tags), "suggestion", only_blank=True)}


def _all_suggestions(con, selection, percent):
    batch = selection.open(con)
    fields = Fields(con, selection.dataset)
    where, params = fields.where(selection.picked()["filters"], selection.search)
    tags = ", ".join("l." + t["key"] for t in fields.tags)
    with Sql(l=lines_of(con, selection.dataset, [batch])) as sql:
        keys = {row_no: (nominal, description, tuple(have)) for row_no, nominal, description, *have in sql.rows(
            f"SELECT l.row_no, l.{defaults.NOMINAL}, l.c_description, {tags} FROM l WHERE {where} AND {fields['status'].sql} <> 'Tagged'", params)}
    found = similar.suggest(similar.past(con, selection.dataset), list(keys.values()), percent)
    return batch, {row_no: found[key]["tags"] for row_no, key in keys.items() if key in found}


@action
def count_suggestions(selection: Selection, percent: int):
    """How many lines have a suggestion of at least this percentage."""
    with db.connect() as con:
        return {"lines": len(_all_suggestions(con, selection, percent)[1])}


@action
def accept_all_suggestions(selection: Selection, percent: int):
    """Accept every suggestion of at least this percentage. `expected` is the number of lines the person agreed to."""
    with db.transaction() as con:
        batch, found = _all_suggestions(con, selection, percent)
        if len(found) != selection.expected:
            raise UserError(f"The list has changed: {len(found)} lines now have a suggestion instead of {selection.expected}. Check it and try again.")
        changed = tagging.set_tags(con, batch, found, "suggestion", only_blank=True)
        db.log(con, f"Accepted {db.plural(changed, 'suggestion')} of {percent}% or more for {defaults.DATASETS[batch['dataset']]} {batch['period']}")
        return {"lines": changed}


# ---------------------------------------------------------------- the search window

@action
def open_search(dataset: str, text: str = ""):
    return Window("open_search", {"dataset": db.check_dataset(dataset), "text": text})


@action
def pin_search(on: bool):
    return Window("pin_search", {"on": on})


@action
def use_tags(dataset: str, tags: dict[str, str]):
    return Window("use_tags", {"dataset": dataset, "tags": tags})


@action
def search_tagged(dataset: str, text: str = "", all_columns: bool = False, page: int = 1):
    with db.connect() as con:
        return search.tagged_lines(con, dataset, text, all_columns, page)


# ---------------------------------------------------------------- test run and rerun

KIND_NAMES = {"new": "Newly tagged", "changed": "Tag changes", "removed": "Tag removed", "kept": "Rule differs, tag kept"}


@action
def test_run(period: str, dataset: str, overwrite: bool = False):
    with db.connect() as con:
        result = tagging.test_run(con, db.active_batch(con, dataset, period), overwrite)
    changes, names, table = result.pop("changes"), result.pop("names"), result.pop("table")
    show = {k: store.values(table, k) for k in ("row_no", defaults.NOMINAL, "c_description", defaults.VALUE)}
    result["difference_count"] = len(changes)
    result["lines"] = [
        {"kind": c.kind, "column": names[c.tag], "old": c.old, "new": c.new, "rule": c.rule, "row_no": show["row_no"][c.at],
         "nominal": show[defaults.NOMINAL][c.at], "description": show["c_description"][c.at], "value": show[defaults.VALUE][c.at]}
        for c in changes[:SHOWN_LINES]]
    return result


@action
def save_test_run(period: str, dataset: str, overwrite: bool = False):
    with db.connect() as con:
        result = tagging.test_run(con, db.active_batch(con, dataset, period), overwrite)
        columns = db.upload_columns(con)
    values = [store.values(result["table"], c["key"]) for c in columns]
    row_nos = store.values(result["table"], "row_no")
    sheet = Sheet(
        "Differences", ["Difference", "Tag column", "Saved tag", "Rules give", "Rule", "Row in file", *(c["name"] for c in columns)],
        ["text"] * 5 + ["integer"] + [c["dtype"] for c in columns],
        [[KIND_NAMES[c.kind], result["names"][c.tag], c.old, c.new, c.rule, row_nos[c.at], *(v[c.at] for v in values)]
         for c in result["changes"]])
    return _generated("test_run", f"{defaults.DATASETS[dataset]} {period} test run", dataset, period, period, sheet)


@action
def rerun(period: str, dataset: str, overwrite: bool = False):
    with db.transaction() as con:
        batch = db.active_batch(con, dataset, period)
        counts = tagging.rerun(con, batch, overwrite)
        db.log(con, f"Rerun of {defaults.DATASETS[dataset]} for {period}: {counts['new']:,} lines newly tagged, "
                    f"{counts['changed']:,} changed, {counts['removed']:,} lost a tag"
                    + (", tags made by hand were overwritten" if overwrite else ""))
    with db.connect() as con:
        return counts | _counts_of(con, db.active_batch(con, dataset, period))


# ---------------------------------------------------------------- comparing the system with the actual tags

@action
def prepare_compare(dataset: str, period: str):
    with db.connect() as con:
        compare.prepare(con, dataset, period)


@action
def compare_months(dataset: str, periods: list[str]):
    with db.connect() as con:
        result = compare.compare(con, dataset, periods)
    return result | {"pairs": result["pairs"][:SHOWN_LINES], "pair_count": len(result["pairs"])}


@action
def save_compare(dataset: str, periods: list[str]):
    with db.connect() as con:
        sheet = compare.sheet(con, dataset, periods)
    first, last = min(periods), max(periods)
    name = f"{defaults.DATASETS[dataset]} {first if first == last else f'{first} to {last}'} system against actual"
    return _generated("compare", name, dataset, first, last, sheet)


# ---------------------------------------------------------------- auto tagging steps and their rules

class StepColumn(BaseModel):
    col: str
    op: str


@action
def save_step(dataset: str, name: str, columns: list[StepColumn], scope: list[reports.Filter] = [], on: bool = True, step_id: int | None = None):
    with db.transaction() as con:
        return rules.save_step(con, dataset, name, [c.model_dump() for c in columns], [f.model_dump() for f in scope], on, step_id)


@action
def order_steps(dataset: str, ids: list[int]):
    with db.transaction() as con:
        rules.order_steps(con, dataset, ids)


@action
def delete_step(step_id: int):
    with db.transaction() as con:
        rules.delete_step(con, step_id)


@action
def get_rules(step_id: int):
    with db.connect() as con:
        return rules.list_rules(con, rules.get_step(con, step_id)["id"])


@action
def save_rule(step_id: int, match: dict[str, str | None], tags: dict[str, str | None], rule_id: int | None = None):
    with db.transaction() as con:
        return rules.save_rule(con, step_id, match, tags, rule_id)


@action
def delete_rules(ids: list[int]):
    with db.transaction() as con:
        rules.delete_rules(con, ids)


@action
def save_rules_workbook(step_id: int, template: bool):
    with db.connect() as con:
        step = rules.get_step(con, step_id)

    def write(path):
        with db.connect() as con:
            rules.write_workbook(con, path, step_id, not template)
    name = {"mapping": "Mapping", "starts": "Starts"}.get(step["role"]) or f"{defaults.DATASETS[step['dataset']]} {step['name']}"
    return SaveAs(_safe(f"{name} {'template' if template else 'rules'}.xlsx"), write)


@action
def upload_rules(step_id: int, token: str, replace: bool):
    path, name = uploads.staged_file(token)
    try:
        with db.transaction() as con:
            result = rules.import_workbook(con, path, step_id, replace)
            for r in result["loaded"]:
                db.log(con, f"Loaded {defaults.DATASETS[r['dataset']]} {r['step']} rules from {name}: "
                            f"{r['added']} added, {r['updated']} updated, {r['removed']} removed")
        return result
    finally:
        path.unlink(missing_ok=True)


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
        return reports.run(con, definition, period_from, period_to, SHOWN_LINES)


def _report_sheet(report_id, period_from, period_to):
    with db.connect() as con:
        name, definition = reports.get_report(con, report_id)
        result = reports.run(con, definition, period_from, period_to)
    return name, definition.dataset, reports.sheet(name, definition, period_from, period_to, result)


@action
def save_report_workbook(report_id: int, period_from: str, period_to: str):
    name, dataset, sheet = _report_sheet(report_id, period_from, period_to)
    span = period_from if period_from == period_to else f"{period_from} to {period_to}"
    return _generated("report", name, dataset, period_from, period_to, sheet, f"{name} {span}.xlsx")


@action
def keep_report(report_id: int, period_from: str, period_to: str):
    """Add the report to the history as it is now, without making an Excel file."""
    name, dataset, sheet = _report_sheet(report_id, period_from, period_to)
    with db.transaction() as con:
        return generated.keep(con, "report", name, dataset, period_from, period_to, sheet)


# ---------------------------------------------------------------- history

@action
def history():
    with db.connect() as con:
        return {
            "generated": generated.history(con),
            "uploads": [dict(r) for r in con.execute(
                "SELECT id, dataset, period, filename, uploaded_at, line_count, state FROM batches ORDER BY uploaded_at DESC, id DESC")]}


@action
def view_kept(kept_id: int):
    with db.connect() as con:
        row, sheet = generated.open_kept(con, kept_id)
    return {
        "name": row["name"], "dataset": row["dataset"], "headers": sheet.headers, "types": sheet.types, "decimals": sheet.decimals,
        "rows": [list(r) for r in sheet.rows[:SHOWN_LINES]], "row_count": len(sheet.rows), "total": sheet.total,
        "also": [{"title": a.title, "headers": a.headers, "types": a.types, "rows": a.rows} for a in sheet.also]}


@action
def save_kept(kept_id: int):
    with db.connect() as con:
        row, sheet = generated.open_kept(con, kept_id)
    span = row["period_from"] if row["period_from"] == row["period_to"] else f"{row['period_from']} to {row['period_to']}"
    name = row["name"] if row["period_from"] in row["name"] else f"{row['name']} {span}"
    return SaveAs(_safe(f"{name}.xlsx"), sheet.write_excel)


# ---------------------------------------------------------------- settings

@action
def get_nominals():
    with db.connect() as con:
        lists = settings.nominal_lists(con)
        listed = {norm_code(n["nominal"]) for found in lists.values() for n in found}
        mapped = rules.mapped_nominals(con)
        return {"lists": lists, "only_in_mapping": sorted(mapped[key] for key in mapped.keys() - listed)}


@action
def save_nominals_workbook(template: bool):
    def write(path):
        with db.connect() as con:
            settings.write_nominals(con, path, not template)
    return SaveAs("Nominals template.xlsx" if template else "Nominals.xlsx", write)


@action
def upload_nominals(token: str, replace: bool):
    path, _ = uploads.staged_file(token)
    try:
        with db.transaction() as con:
            return settings.import_nominals(con, path, replace)
    finally:
        path.unlink(missing_ok=True)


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


@action
def save_options(changes: dict[str, bool | int]):
    with db.transaction() as con:
        settings.save_options(con, **changes)
