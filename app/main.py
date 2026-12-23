"""The web server: one small function per thing the pages can ask for."""
import os
import re
import tempfile
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.background import BackgroundTask

from . import db, defaults, reports, rules, saver, settings, tagging, uploads
from .db import UserError
from .query import FROM, Fields
from .workbook import Writer

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TEST_RUN_LINES = 500
REPORT_LINES = 500


@asynccontextmanager
async def lifespan(_):
    db.init()
    uploads.clear_old_staging()
    keeper = saver.FolderSaver()
    keeper.start()
    yield
    keeper.stopping.set()


app = FastAPI(title="Month-end tagging", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def same_site_only(request: Request, call_next):
    """There is no sign-in, so stop other websites open in the same browser from using the app."""
    host, origin = request.headers.get("host", ""), request.headers.get("origin")
    if urlparse(f"//{host}").hostname not in ("localhost", "127.0.0.1") or origin and urlparse(origin).netloc != host:
        return JSONResponse({"error": "Requests from other websites are not allowed."}, 403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(UserError)
def user_error(_, e: UserError):
    return JSONResponse({"error": e.message, "details": e.details}, 400)


def _temp_xlsx():
    handle, path = tempfile.mkstemp(suffix=".xlsx")
    os.close(handle)  # Windows cannot rewrite or delete a file that is still open
    return Path(path)


def download(name, write):
    """Send an Excel file made on the spot by `write(path)`."""
    path = _temp_xlsx()
    try:
        write(path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return FileResponse(path, media_type=XLSX, filename=_safe(name), background=BackgroundTask(path.unlink, missing_ok=True))


def _safe(name):
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", name).strip(". ") or "file"


# ---------------------------------------------------------------- shared

@app.get("/api/meta")
def meta():
    with db.connect() as con:
        return {
            "datasets": defaults.DATASETS, "dtypes": defaults.DTYPES, "core_columns": list(defaults.CORE_COLUMNS),
            "columns": db.upload_columns(con), "tag_columns": db.tag_columns(con),
            "layout": {d: {k: rules.layout(con, d, k) for k in defaults.KINDS} for d in defaults.DATASETS},
            "periods": [dict(r) for r in con.execute("SELECT dataset, period FROM batches WHERE active = 1 ORDER BY period DESC")],
            "data_dir": str(db.data_dir()),
        }


@app.get("/api/suggestions/{dataset}")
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


# ---------------------------------------------------------------- periods and uploads

@app.get("/api/periods")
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
                    "uploaded_at": r["uploaded_at"], "saved": r["revision"] == r["saved_revision"],
                    "problem": saver.problems.get(r["id"])}
        activity = [dict(r) for r in con.execute("SELECT at, text FROM activity ORDER BY id DESC LIMIT 12")]
        return {"periods": [{"period": p, "files": result[p]} for p in sorted(result, reverse=True)], "activity": activity}


@app.get("/api/periods/{period}/{dataset}/tagged")
def tagged_file(period: str, dataset: str):
    with db.connect() as con:
        batch = db.active_batch(con, dataset, period)
    path = saver.write_tagged(batch["id"])
    return FileResponse(path, media_type=XLSX, filename=saver.tagged_path(dataset, period).name)


@app.get("/api/periods/{period}/{dataset}/original")
def original_file(period: str, dataset: str):
    with db.connect() as con:
        batch = db.active_batch(con, dataset, period)
    path = db.data_dir() / batch["original_path"]
    if not path.exists():
        raise UserError(f"The original file is no longer in the folder: {path}")
    return FileResponse(path, filename=batch["filename"])


@app.delete("/api/periods/{period}/{dataset}")
def remove_file(period: str, dataset: str):
    with db.transaction() as con:
        uploads.remove(con, dataset, period)
    return {}


@app.post("/api/uploads")
def upload(dataset: str = Form(), file: UploadFile = File()):
    db.check_dataset(dataset)
    name = _safe(file.filename or "file.xlsx")
    if Path(name).suffix.lower() not in (".xlsx", ".xlsm"):
        raise UserError(f"{name} is not an .xlsx file.")
    token = uuid.uuid4().hex
    path = uploads.staging() / f"{token}__{name[-120:]}"
    with open(path, "wb") as out:
        while chunk := file.file.read(1 << 20):
            out.write(chunk)
    try:
        with db.connect() as con:
            return uploads.check(con, token, dataset)
    except UserError:
        path.unlink(missing_ok=True)
        raise


class Commit(BaseModel):
    dataset: str
    period: str
    add_nominals: list[str] = []
    one_off_nominals: list[str] = []
    skip_blank_nominal: bool = False
    replace: bool = False


@app.post("/api/uploads/{token}/check")
def check_again(token: str, dataset: str):
    with db.connect() as con:
        return uploads.check(con, token, dataset)


@app.post("/api/uploads/{token}/commit")
def commit(token: str, body: Commit):
    with db.transaction() as con:
        result = uploads.commit(con, token, **body.model_dump())
    uploads.staged_file(token)[0].unlink(missing_ok=True)
    with db.connect() as con:
        return result | _tag_counts(con, db.active_batch(con, body.dataset, body.period))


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

class LineQuery(BaseModel):
    dataset: str
    period: str
    filters: list[reports.Filter] = []
    search: str = ""
    sort: str = "row_no"
    descending: bool = False
    page: int = 1
    size: int = 100


@app.post("/api/lines")
def lines(q: LineQuery):
    with db.connect() as con:
        batch = db.active_batch(con, q.dataset, q.period)
        fields = Fields(con, q.dataset)
        where, params = fields.where([f.model_dump() for f in q.filters], q.search)
        where, params = f"l.batch_id = ? AND {where}", [batch["id"], *params]
        total, value = con.execute(f"SELECT COUNT(*), SUM(l.{defaults.VALUE}) {FROM} WHERE {where}", params).fetchone()
        size = max(1, min(q.size, 500))
        order = fields[q.sort].sql
        rows = con.execute(
            f"SELECT l.id, {', '.join(f'{f.sql} AS {k}' for k, f in fields.map.items())}, "
            f"{', '.join('l.' + db.source_key(t['key']) for t in fields.tags)} {FROM} WHERE {where} "
            f"ORDER BY {order} IS NULL, {order} {'DESC' if q.descending else 'ASC'}, l.row_no LIMIT ? OFFSET ?",
            [*params, size, (max(q.page, 1) - 1) * size]).fetchall()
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


class HandTags(Selection):
    values: dict[str, str | None]


@app.post("/api/lines/tag")
def tag_lines(body: HandTags):
    with db.transaction() as con:
        batch = db.active_batch(con, body.dataset, body.period)
        return {"lines": tagging.tag_by_hand(con, batch, body.values, **body.picked())}


@app.post("/api/lines/reset")
def reset_lines(body: Selection):
    with db.transaction() as con:
        batch = db.active_batch(con, body.dataset, body.period)
        return {"lines": tagging.reset_to_rules(con, batch, **body.picked())}


# ---------------------------------------------------------------- test run and rerun

@app.get("/api/test-run/{period}/{dataset}")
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


@app.get("/api/test-run/{period}/{dataset}/download")
def test_run_file(period: str, dataset: str, overwrite: bool = False):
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
    return download(f"{defaults.DATASETS[dataset]}_{period}_test_run.xlsx", write)


class Rerun(BaseModel):
    overwrite: bool = False


@app.post("/api/rerun/{period}/{dataset}")
def rerun(period: str, dataset: str, body: Rerun):
    with db.transaction() as con:
        batch = db.active_batch(con, dataset, period)
        counts = tagging.rerun(con, batch, body.overwrite)
        db.log(con, f"Rerun of {defaults.DATASETS[dataset]} for {period}: {counts['new']:,} lines newly tagged, "
                    f"{counts['changed']:,} changed, {counts['removed']:,} lost a tag"
                    + (", tags made by hand were overwritten" if body.overwrite else ""))
        return counts | _tag_counts(con, batch)


# ---------------------------------------------------------------- rules

class Rule(BaseModel):
    match: dict[str, str | None]
    tags: dict[str, str | None]


@app.get("/api/rules/{dataset}/{kind}")
def get_rules(dataset: str, kind: str):
    with db.connect() as con:
        return rules.list_rules(con, dataset, kind)


@app.post("/api/rules/{dataset}/{kind}")
def add_rule(dataset: str, kind: str, body: Rule):
    with db.transaction() as con:
        return {"id": rules.save_rule(con, dataset, kind, body.match, body.tags)}


@app.put("/api/rules/{dataset}/{kind}/{rule_id}")
def edit_rule(dataset: str, kind: str, rule_id: int, body: Rule):
    with db.transaction() as con:
        return {"id": rules.save_rule(con, dataset, kind, body.match, body.tags, rule_id)}


class Ids(BaseModel):
    ids: list[int]


@app.post("/api/rules/delete")
def delete_rules(body: Ids):
    with db.transaction() as con:
        rules.delete_rules(con, body.ids)
    return {}


@app.get("/api/rules/{dataset}/{kind}/{which}.xlsx")
def rules_file(dataset: str, kind: str, which: str):
    with db.connect() as con:
        db.check_dataset(dataset)
        name = f"{defaults.DATASETS[dataset]} {defaults.KINDS[rules.check_kind(kind)]} {'template' if which == 'template' else 'rules'}.xlsx"
        return download(name, lambda path: rules.write_workbook(con, path, dataset, kind, which != "template"))


@app.post("/api/rules/{dataset}/{kind}/upload")
def upload_rules(dataset: str, kind: str, replace: bool = Form(), file: UploadFile = File()):
    path = _temp_xlsx()
    try:
        path.write_bytes(file.file.read())
        with db.transaction() as con:
            result = rules.import_workbook(con, path, dataset, kind, replace)
            db.log(con, f"Loaded {defaults.DATASETS[dataset]} {defaults.KINDS[kind]} rules from {_safe(file.filename or 'Excel')}: "
                        f"{result['added']} added, {result['updated']} updated, {result['removed']} removed")
        return result
    finally:
        path.unlink(missing_ok=True)


class LayoutColumn(BaseModel):
    col: str
    op: str


@app.put("/api/layout/{dataset}/{kind}")
def set_layout(dataset: str, kind: str, body: list[LayoutColumn]):
    with db.transaction() as con:
        rules.set_layout(con, dataset, kind, [c.model_dump() for c in body])
    return {}


# ---------------------------------------------------------------- reports

class SavedReport(BaseModel):
    name: str
    definition: reports.Definition


class RunReport(BaseModel):
    definition: reports.Definition
    period_from: str
    period_to: str


@app.get("/api/reports")
def get_reports():
    with db.connect() as con:
        return reports.list_reports(con)


@app.post("/api/reports")
def add_report(body: SavedReport):
    with db.transaction() as con:
        return {"id": reports.save_report(con, body.name, body.definition)}


@app.put("/api/reports/{report_id}")
def edit_report(report_id: int, body: SavedReport):
    with db.transaction() as con:
        return {"id": reports.save_report(con, body.name, body.definition, report_id)}


@app.delete("/api/reports/{report_id}")
def delete_report(report_id: int):
    with db.transaction() as con:
        con.execute("DELETE FROM reports WHERE id = ?", (report_id,))
    return {}


@app.post("/api/reports/run")
def run_report(body: RunReport):
    with db.connect() as con:
        return reports.run(con, body.definition, body.period_from, body.period_to, REPORT_LINES)


@app.get("/api/reports/{report_id}/download")
def report_file(report_id: int, period_from: str, period_to: str):
    with db.connect() as con:
        name, definition = reports.get_report(con, report_id)
        result = reports.run(con, definition, period_from, period_to)
    span = period_from if period_from == period_to else f"{period_from} to {period_to}"
    return download(f"{name} {span}.xlsx", lambda path: reports.write_workbook(path, name, definition, period_from, period_to, result))


# ---------------------------------------------------------------- settings

class Nominals(BaseModel):
    nominals: list[str]


class Column(BaseModel):
    name: str
    dtype: str
    required: bool = False


class Required(BaseModel):
    required: bool


@app.get("/api/nominals")
def get_nominals():
    with db.connect() as con:
        return settings.nominal_lists(con)


@app.post("/api/nominals/remove")
def remove_nominals(body: Nominals):
    with db.transaction() as con:
        settings.remove_nominals(con, body.nominals)
    return {}


@app.post("/api/nominals/{dataset}")
def add_nominals(dataset: str, body: Nominals):
    with db.transaction() as con:
        return {"added": settings.add_nominals(con, dataset, body.nominals)}


@app.post("/api/columns")
def add_column(body: Column):
    with db.transaction() as con:
        return {"key": settings.add_column(con, body.name, body.dtype, body.required)}


@app.put("/api/columns/{key}")
def edit_column(key: str, body: Column):
    with db.transaction() as con:
        settings.update_column(con, key, body.name, body.dtype, body.required)
    return {}


@app.delete("/api/columns/{key}")
def delete_column(key: str):
    with db.transaction() as con:
        settings.delete_column(con, key)
    return {}


@app.put("/api/tag-columns/{key}")
def edit_tag_column(key: str, body: Required):
    with db.transaction() as con:
        settings.set_tag_required(con, key, body.required)
    return {}


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
