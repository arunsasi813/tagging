from .conftest import gl

SUM = {"col": "c_accounted_value_sum", "agg": "sum"}


def run(app, period_from="2026-10", period_to="2026-11", **definition):
    return app.ok("run_report", definition={"dataset": "flown", "type": "summary"} | definition, period_from=period_from, period_to=period_to)


def two_months(app):
    app.rule("flown", "Mapping", {"c_nominal": "4001"}, {"t_tag": "Pax"})
    app.load("flown", gl([{"Nominal": "4001", "Accounted Value SUM": 10.0}]), period="2026-10")
    app.load("flown", gl([{"Nominal": "4001", "Accounted Value SUM": 5.5}, {"Nominal": "4002", "Accounted Value SUM": -2.0}]))


def test_summary_spread_by_period(app):
    two_months(app)
    result = run(app, rows=["t_tag"], column="period", values=[SUM])
    assert result["headers"] == ["TAG", "2026-10", "2026-11", "Total"]
    assert result["rows"] == [["Pax", 10, 5.5, 15.5], ["(blank)", None, -2, -2]]
    assert result["total"] == ["Total", 10, 3.5, 13.5]
    assert run(app, period_from="2026-11", rows=["t_tag"], values=[SUM])["total"] == ["Total", 3.5]


def test_replaced_uploads_do_not_count_twice(app):
    two_months(app)
    app.load("flown", gl([{"Nominal": "4001", "Accounted Value SUM": 1.0}]), replace=True)
    assert run(app, rows=["period"], values=[SUM, {"agg": "count"}])["rows"] == [["2026-10", 10, 1], ["2026-11", 1, 1]]


def test_detail_with_filters_and_download(app):
    two_months(app)
    definition = {"dataset": "flown", "type": "detail", "columns": ["c_gl_date", "c_nominal", "c_accounted_value_sum"],
                  "filters": [{"col": "c_accounted_value_sum", "op": "greater", "value": "5"}]}
    result = run(app, **definition)
    assert result["rows"] == [["2026-11-15", "4001", 10], ["2026-11-15", "4001", 5.5]] and result["total"] == ["Total", None, 15.5]
    report = app.ok("save_report", name="Big lines", definition=definition)
    rows = list(app.saved("save_report_workbook", report_id=report, period_from="2026-10", period_to="2026-11").iter_rows(values_only=True))
    assert rows[0][0] == "Big lines" and rows[3] == ("Gl Date", "Nominal", "Accounted Value SUM") and rows[-1] == ("Total", None, 15.5)
    assert "already a report" in app.fails("save_report", name="big lines", definition=definition)


def test_ready_made_reports_all_run(app):
    two_months(app)
    app.load("bs", gl([{"Nominal": "2101"}]))
    saved = app.ok("get_reports")
    assert len(saved) == 7
    for r in saved:
        run(app, **r["definition"])
        assert app.saved("save_report_workbook", report_id=r["id"], period_from="2026-10", period_to="2026-11")["A1"].value == r["name"]


def test_changing_a_data_type_converts_saved_lines_or_refuses(app):
    app.load("flown", gl([{"Nominal": "4001", "Invoice Number": "0012", "Category": "N/A"}]))
    app.ok("edit_column", key="c_invoice_number", name="Invoice Number", dtype="integer")
    assert app.lines()["rows"][0]["c_invoice_number"] == 12
    assert "“N/A”" in app.fails("edit_column", key="c_category", name="Category", dtype="number")
    assert "has to stay" in app.fails("edit_column", key="c_gl_date", name="Gl Date", dtype="text")


def test_adding_a_column(app):
    key = app.ok("add_column", name="Project Code", dtype="text")
    app.load("flown", gl([{"Nominal": "4001", "Project Code": "P1"}], extra=["Project Code"]))
    assert app.lines()["rows"][0][key] == "P1"
    assert "has saved data" in app.fails("delete_column", key=key)
    assert "already a column" in app.fails("add_column", name="project_code", dtype="text")
    assert "needed by the app" in app.fails("delete_column", key="c_nominal")


def test_optional_tag_columns_count_as_tagged_when_blank(app):
    app.rule("bs", "Mapping", {"c_nominal": "2101"}, {"t_account": "A"})
    app.load("bs", gl([{"Nominal": "2101"}]))
    assert app.ok("periods")["periods"][0]["files"]["bs"]["to_tag"] == 1
    for key in ("t_primary_tag", "t_secondary_tag", "t_forward_sales", "t_md_report"):
        app.ok("set_tag_required", key=key, required=False)
    assert app.ok("periods")["periods"][0]["files"]["bs"]["to_tag"] == 0
    assert "At least one" in app.fails("set_tag_required", key="t_account", required=False)
