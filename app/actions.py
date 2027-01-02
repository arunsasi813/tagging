"""Everything the pages can ask Python to do: one small function per action.

The pages call these by name through the bridge (see bridge.py). An action returns plain data,
a SaveAs when the result is a file for the person to keep, or a Window when a window has to act.
"""
import base64
import json
import re
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pyarrow as pa
import pyarrow.compute as pc
from pydantic import BaseModel, validate_call

from . import __version__, compare, db, defaults, folder, generated, reports, rules, settings, similar, store, tagging, uploads
from .db import UserError
from .generated import Sheet
from .query import Fields, Sql, lines_of
from .search import Found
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
        for r in con.execute("SELECT DISTINCT tags FROM rules JOIN steps ON steps.id = step_id WHERE dataset = ? AND state <> 'deleted' AND active = 1", (dataset,)):
            for key, value in json.loads(r["tags"]).items():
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
        result, fresh = {}, []
        for dataset in defaults.DATASETS:
            fields = Fields(con, dataset)
            required = [t["key"] for t in fields.tags if t["required"]]
            for batch in db.active_batches(con, dataset):
                known = json.loads(batch["summary"] or "{}")
                if known.pop("required", None) != required:
                    known = _summary(con, batch, fields)
                    fresh.append((json.dumps(known | {"required": required}), batch["id"], batch["revision"]))
                result.setdefault(batch["period"], {})[dataset] = known | {"filename": batch["filename"], "uploaded_at": batch["uploaded_at"]}
        activity = [dict(r) for r in con.execute("SELECT at, text FROM activity ORDER BY id DESC LIMIT 12")]
    if fresh:  # the counts of a month only change with its tags, so they are kept with it
        with db.transaction() as con:
            con.executemany("UPDATE batches SET summary = ? WHERE id = ? AND revision = ?", fresh)
    return {"periods": [{"period": p, "files": result[p]} for p in sorted(result, reverse=True)], "activity": activity}


def _summary(con, batch, fields):
    with Sql(l=lines_of(con, batch["dataset"], [batch], fields.needs("tagged_by", "status", defaults.VALUE))) as sql:
        counts = _tag_counts(sql, fields)
        return {k: counts[k] for k in ("lines", "to_tag", "auto", "person")} | {"value": sql.row(f"SELECT fsum(l.{defaults.VALUE}) FROM l")[0] or 0}


def _tag_counts(sql, fields):
    """How many lines are tagged, and by what. `by` is one entry per line, in the order things are tried."""
    status, by, done = {"Tagged": 0, "Part tagged": 0, "Untagged": 0}, {}, {True: 0, False: 0}
    for state, name, n in sql.rows(f"SELECT {fields['status'].sql}, {fields['tagged_by'].sql}, COUNT(*) FROM l GROUP BY ALL"):
        status[state] += n
        if name is not None:
            by[name] = by.get(name, 0) + n
        if state == "Tagged":
            done[name in ("Manual", "Suggestion")] += n
    order = {name: i for i, name in enumerate(["Manual", "Suggestion", "Uploaded file"], start=1000)}
    return {
        "lines": sum(status.values()), "status": status, "to_tag": status["Untagged"] + status["Part tagged"],
        "auto": done[False], "person": done[True],
        "by": [{"name": k, "lines": by[k]} for k in sorted(by, key=lambda k: (order.get(k, 0), k))]}


@action
def check_past(token: str, dataset: str):
    with db.connect() as con:
        return uploads.check_past(con, token, dataset)


@action
def commit_past(token: str, dataset: str, periods: list[str], add_nominals: list[str] = [], one_off_nominals: list[str] = []):
    with db.transaction() as con:
        result = uploads.commit_past(con, token, dataset, periods, add_nominals, one_off_nominals)
    uploads.done_with(token)
    return result


def _counts_of(con, batch):
    fields = Fields(con, batch["dataset"])
    with Sql(l=lines_of(con, batch["dataset"], [batch], fields.needs("tagged_by", "status"))) as sql:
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
    uploads.done_with(token)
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
            # Which lines are on the page first, then everything about just those.
            sql.run(f"CREATE TEMP TABLE page AS SELECT row_number() OVER () AS place, row_no FROM (SELECT l.row_no FROM l WHERE {where} "
                    f"ORDER BY {order} IS NULL, {order} {'DESC' if descending else 'ASC'}, l.row_no LIMIT ? OFFSET ?)",
                    [*params, size, (max(page, 1) - 1) * size])
            rows = sql.dicts(
                f"SELECT {', '.join(f'{f.sql} AS {k}' for k, f in fields.map.items())}, "
                f"{', '.join('l.' + db.source_key(t['key']) for t in fields.tags)} FROM l JOIN page USING (row_no) ORDER BY place")
            counts = _tag_counts(sql, fields)
        if suggest:
            _add_suggestions(con, dataset, rows)
        return {"batch": batch["id"], "total": total, "value": value or 0, "rows": rows, "counts": counts}


def _add_suggestions(con, dataset, rows):
    open_rows = [r for r in rows if r["status"] != "Tagged"]
    if not open_rows:
        return
    tags = [t["key"] for t in db.tag_columns(con, dataset)]
    asked = pa.table({"pos": pa.array(range(len(open_rows)), pa.int64()), "nominal": pa.array([r[defaults.NOMINAL] for r in open_rows], pa.string()),
                      "description": pa.array([r["c_description"] for r in open_rows], pa.string()),
                      **{t: pa.array([r[t] for r in open_rows], pa.string()) for t in tags}})
    found = similar.suggest(con, dataset, asked, db.options(con)["suggest_percent"]).to_pylist()
    for r in open_rows:
        r["suggestion"] = None
    for s, ready in zip(found, similar.with_examples(con, dataset, found)):
        open_rows[s["pos"]]["suggestion"] = ready


@action
def suggestions_for(dataset: str, rows: dict[str, list[int]]):
    """What past tagging suggests for these lines: {month: {row number: suggestion}}. Asked for after the lines are on screen."""
    with db.connect() as con:
        found = Found(con, dataset, "", "open", None, False, rows).lines("", False, 1)["rows"] if any(rows.values()) else []
        _add_suggestions(con, dataset, found)
    result = {p: {} for p in rows}
    for r in found:
        if r["suggestion"]:
            result[r["period"]][r["row_no"]] = r["suggestion"]
    return result


@action
def prepare_suggestions(dataset: str):
    """Read what was tagged before while the person is still looking around, so the Tag lines page opens quickly."""
    with db.connect() as con:
        similar.prepare(con, db.check_dataset(dataset))


def _check_percent(percent):
    if not 50 <= percent <= 100:
        raise UserError("Choose a grouping percentage from 50 to 100.")


def _show_groups(con, dataset, totals, found, members):
    suggestions = similar.suggest_for_groups(con, dataset, members, db.options(con)["suggest_percent"])
    return totals | {"groups": [{k: v for k, v in g.items() if k != "rows"} | {"rows": g["rows"], "suggestion": suggestions.get(n)}
                                for n, g in enumerate(found, start=1)]}


@action
def groups(dataset: str, period: str, percent: int, ignore_numbers: bool, filters: list[reports.Filter] = [], search: str = "",
           shown: int = SHOWN_GROUPS):
    """Untagged lines grouped by how alike their descriptions are, each group with a suggestion."""
    _check_percent(percent)
    with db.connect() as con:
        batch, fields, filters = db.active_batch(con, dataset, period), Fields(con, dataset), [f.model_dump() for f in filters]
        where, params = fields.where(filters, search)
        needs = fields.needs(filters=filters) | fields.searched(search)
        result = _show_groups(con, dataset, *similar.groups(con, dataset, [batch], percent, ignore_numbers, where, params, needs, shown))
        for g in result["groups"]:
            g["ids"] = g.pop("rows")[period]
        return result | {"batch": batch["id"], "counts": _counts_of(con, batch)}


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
        return {"lines": tagging.set_tags(con, batch, rows, tags, "suggestion", only_blank=True)}


def _all_suggestions(con, selection, percent):
    """Every open line of the selection that has a suggestion: (the upload, a table with its row number in `pos` and the tags)."""
    batch, fields, picked = selection.open(con), Fields(con, selection.dataset), selection.picked()
    where, params = fields.where(picked["filters"], selection.search)
    needs = fields.needs("row_no", "status", defaults.NOMINAL, "c_description", filters=picked["filters"]) | fields.searched(selection.search)
    with Sql(l=lines_of(con, selection.dataset, [batch], needs)) as sql:
        asked = sql.table(f"SELECT l.row_no AS pos, l.{defaults.NOMINAL} AS nominal, l.c_description AS description, {', '.join('l.' + t['key'] for t in fields.tags)} "
                          f"FROM l WHERE {where} AND {fields['status'].sql} <> 'Tagged'", params)
    found = similar.suggest(con, selection.dataset, asked, min(percent, db.options(con)["suggest_percent"]))
    return batch, found.filter(pc.field("percent") >= percent)


@action
def count_suggestions(selection: Selection, percent: int):
    """How many lines have a suggestion of at least this percentage."""
    with db.connect() as con:
        return {"lines": _all_suggestions(con, selection, percent)[1].num_rows}


@action
def accept_all_suggestions(selection: Selection, percent: int):
    """Accept every suggestion of at least this percentage. `expected` is the number of lines the person agreed to."""
    with db.transaction() as con:
        batch, found = _all_suggestions(con, selection, percent)
        if found.num_rows != selection.expected:
            raise UserError(f"The list has changed: {found.num_rows} lines now have a suggestion instead of {selection.expected}. Check it and try again.")
        given = {t["key"]: store.texts(found, t["key"]) for t in db.tag_columns(con, batch["dataset"])}
        changed = tagging.set_tags(con, batch, found.column("pos").to_numpy(), given, "suggestion", only_blank=True)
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
def find_lines(dataset: str, text: str = "", scope: Literal["open", "tagged", "all"] = "all", period: str | None = None, all_columns: bool = False,
               sort: str = "", descending: bool = False, page: int = 1, only: dict[str, list[int]] | None = None):
    """Any line of any month by the words in it, or just these lines."""
    with db.connect() as con:
        search = Found(con, dataset, text, scope, period, all_columns, only)
        return search.lines(sort, descending, page) | _about(search)


@action
def find_groups(dataset: str, percent: int, ignore_numbers: bool, text: str = "", scope: Literal["open", "tagged", "all"] = "all",
                period: str | None = None, all_columns: bool = False, shown: int = SHOWN_GROUPS):
    """The same lines, grouped by how alike their descriptions are."""
    _check_percent(percent)
    with db.connect() as con:
        search = Found(con, dataset, text, scope, period, all_columns)
        return _show_groups(con, dataset, *search.groups(percent, ignore_numbers, shown)) | _about(search)


def _about(search):
    return {"words": len(search.words), "matched": search.matched, "batches": {b["period"]: b["id"] for b in search.batches}}


class Picked(BaseModel):
    """Lines selected in the search window, which can be of several months."""
    dataset: str
    rows: dict[str, list[int]]   # month -> row numbers
    batches: dict[str, int]      # month -> the upload the person was looking at


@action
def tag_found(picked: Picked, values: dict[str, str | None], suggested: bool = False):
    """Tag lines from the search window. With `suggested` only what is still blank is filled in."""
    with db.transaction() as con:
        lines = 0
        for period, ids in picked.rows.items():
            batch = db.active_batch(con, picked.dataset, period)
            if batch["id"] != picked.batches.get(period):
                raise UserError(f"A new file has been uploaded for {period}. Search again.")
            if suggested:
                rows = tagging.chosen_rows(con, batch, len(ids), ids)
                lines += tagging.set_tags(con, batch, rows, {k: v for k, v in values.items() if v}, "suggestion", only_blank=True)
            else:
                lines += tagging.tag_by_hand(con, batch, values, expected=len(ids), ids=ids)
    return {"lines": lines}


@action
def lines_changed(dataset: str, window: Literal["main", "search"]):
    """Lines were tagged in one window: the other one shows them as they are now."""
    return Window("lines_changed", {"dataset": dataset, "window": window})


# ---------------------------------------------------------------- test run and rerun

KIND_NAMES = {"new": "Newly tagged", "changed": "Tag changes", "removed": "Tag removed", "kept": "Rule differs, tag kept"}


@action
def test_run(period: str, dataset: str, overwrite: bool = False):
    with db.connect() as con:
        result = tagging.test_run(con, db.active_batch(con, dataset, period), overwrite)
    changes = result.pop("changes")
    first = changes.slice(0, SHOWN_LINES)
    shown = {"kind": "kind", "column": "tag", "old": "old", "new": "new", "rule": "rule", "row_no": "row_no",
             "nominal": defaults.NOMINAL, "description": "c_description", "value": defaults.VALUE}
    return result | {"difference_count": changes.num_rows, "lines": [dict(zip(shown, row)) for row in zip(*(store.values(first, c) for c in shown.values()))]}


@action
def save_test_run(period: str, dataset: str, overwrite: bool = False):
    with db.connect() as con:
        changes = tagging.test_run(con, db.active_batch(con, dataset, period), overwrite)["changes"]
        columns = db.upload_columns(con)
    kinds = [KIND_NAMES[k] for k in store.values(changes, "kind")]
    sheet = Sheet(
        "Differences", ["Difference", "Tag column", "Saved tag", "Rules give", "Rule", "Row in file", *(c["name"] for c in columns)],
        ["text"] * 5 + ["integer"] + [c["dtype"] for c in columns],
        list(zip(kinds, *(store.values(changes, k) for k in ("tag", "old", "new", "rule", "row_no", *(c["key"] for c in columns))))))
    return _generated("test_run", f"{defaults.DATASETS[dataset]} {period} test run", dataset, period, period, sheet)


@action
def auto_tag(dataset: str, period: str, steps: list[int] | None = None):
    """Run the auto tagging steps on a month, all of them or the chosen ones. Only what is still blank is filled in."""
    with db.transaction() as con:
        result = tagging.auto_tag(con, db.active_batch(con, dataset, period), steps)
        names = ", ".join(s["name"] for s in result["steps"])
        db.log(con, f"Auto tagging of {defaults.DATASETS[dataset]} for {period} with {names}: {db.plural(result['filled'], 'line')} got a tag")
    with db.connect() as con:
        return result | _counts_of(con, db.active_batch(con, dataset, period))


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
def save_step(dataset: str, name: str, columns: list[StepColumn] = [], scope: list[reports.Filter] = [], on: bool = True, step_id: int | None = None,
              kind: str = "rules"):
    with db.transaction() as con:
        return rules.save_step(con, dataset, name, [c.model_dump() for c in columns], [f.model_dump() for f in scope], on, step_id, kind)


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


class Case(BaseModel):
    """What a line has to have for one case of a step with conditions."""
    all: bool = True                   # every condition has to hold, or any of them
    conditions: list[reports.Filter]


@action
def save_case(step_id: int, match: Case, tags: dict[str, str | None], rule_id: int | None = None):
    with db.transaction() as con:
        return rules.save_rule(con, step_id, match.model_dump(), tags, rule_id)


@action
def count_case(step_id: int, match: Case, period: str):
    """How many lines of a month a case fits, to check it before saving. None when that depends on other steps."""
    with db.connect() as con:
        batch = db.active_batch(con, rules.get_step(con, step_id)["dataset"], period)
        return {"lines": rules.count_case(con, step_id, match.model_dump(), batch), "of": batch["line_count"]}


@action
def order_cases(step_id: int, ids: list[int]):
    with db.transaction() as con:
        rules.order_rules(con, step_id, ids)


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
