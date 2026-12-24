import openpyxl

from .conftest import gl

SUM = {"col": "c_accounted_value_sum", "agg": "sum"}
NOV = {"period": "2026-11", "dataset": "flown"}
MONTH = {"period_from": "2026-11", "period_to": "2026-11"}


def rows(path):
    return list(openpyxl.load_workbook(path).worksheets[0].iter_rows(values_only=True))


def report(app, **definition):
    base = {"dataset": "flown", "type": "summary", "rows": ["c_gl_date", "t_tag"], "values": [SUM]}
    return app.ok("save_report", name="By day", definition=base | definition)


def test_a_generated_report_is_kept_as_it_was(app, tmp_path):
    app.load("flown", gl([{"Nominal": "4001"}, {"Nominal": "4001", "Gl Date": None}]))
    saved = app.ok("save_report_workbook", report_id=report(app), **MONTH)
    first = rows(saved)
    app.by_hand([2], t_tag="Later")  # the live report changes, the kept one does not
    kept, = app.ok("history")["generated"]
    assert (kept["kind"], kept["name"], kept["row_count"]) == ("report", "By day", 2)
    view = app.ok("view_kept", kept_id=kept["id"])
    assert view["rows"] == [["2026-11-15", "(blank)", 100], ["(blank)", "(blank)", 100]] and view["total"] == ["Total", None, 200]
    again = rows(app.ok("save_kept", kept_id=kept["id"]))
    assert [r[1:] for r in again] == [r[1:] for r in first] and again[-1] == ("Total", None, 200)
    assert len(list((tmp_path / "data" / "generated").glob("report_*.parquet"))) == 1


def test_the_same_result_is_kept_once_and_a_new_one_is_added(app):
    app.load("flown", gl([{"Nominal": "4001"}]))
    made = report(app)
    app.ok("save_report_workbook", report_id=made, **MONTH)
    app.ok("keep_report", report_id=made, **MONTH)
    assert len(app.ok("history")["generated"]) == 1
    app.by_hand([2], t_tag="X")
    app.ok("keep_report", report_id=made, **MONTH)
    assert len(app.ok("history")["generated"]) == 2


def test_tagged_files_and_test_runs_are_kept_too(app):
    app.load("flown", gl([{"Nominal": "4001", "Invoice Number": "0012"}]))
    app.rule("flown", "Mapping", {"c_nominal": "4001"}, {"t_tag": "A"})
    tagged, run = rows(app.ok("save_tagged", **NOV)), rows(app.ok("save_test_run", **NOV))
    kept = {k["kind"]: k["id"] for k in app.ok("history")["generated"]}
    assert rows(app.ok("save_kept", kept_id=kept["tagged"])) == tagged
    assert rows(app.ok("save_kept", kept_id=kept["test_run"])) == run


def test_an_empty_report_can_be_kept(app):
    app.load("flown", gl([{"Nominal": "4001"}]))
    made = report(app, filters=[{"col": "c_nominal", "op": "equals", "value": "nope"}])
    app.ok("keep_report", report_id=made, **MONTH)
    assert app.ok("history")["generated"][0]["row_count"] == 0
