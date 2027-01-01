import io
from datetime import datetime

import openpyxl
import pyarrow.parquet as pq

from .conftest import HEADERS, gl, sheet


def test_finds_the_header_on_another_sheet_below_a_title(app):
    rows = [["GL extract"], [], HEADERS, [None] * 3 + [4001.0] + [None] * 3 + [10.0]]
    checked = app.check("flown", sheet(rows, name="Sheet1"))
    assert (checked["sheet"], checked["header_row"], checked["line_count"], checked["value"]) == ("Sheet1", 3, 1, 10)


def test_header_below_row_ten_is_not_accepted(app):
    content = sheet([["x"]] * 10 + [HEADERS])
    error = app.fails("check_upload", token=app.send(content), dataset="flown")
    assert "No header row found" in error


def test_missing_required_column_blocks_and_optional_does_not(app):
    without = [h for h in HEADERS if h not in ("Gl Date", "Supplier Site")]
    checked = app.check("flown", gl([{"Nominal": "4001"}], headers=without))
    assert checked["missing"] == ["Supplier Site"]
    assert "Gl Date" in checked["blockers"][0]


def test_values_that_do_not_fit_the_data_type_block_the_file(app):
    checked = app.check("flown", gl([{"Nominal": "4001", "Gl Date": "N/A"}, {"Nominal": "4001"}]))
    assert "Gl Date should hold dates, but 1 value does not fit (row 2: “N/A”)" in checked["blockers"][0]


def test_new_nominals_need_a_decision(app):
    checked = app.check("flown", gl([{"Nominal": 4001.0}, {"Nominal": "4002"}]))
    assert [n["nominal"] for n in checked["nominals"]["new"]] == ["4001", "4002"]
    body = {"token": checked["token"], "dataset": "flown", "period": "2026-11", "add_nominals": ["4001"]}
    assert "4002" in app.fails("commit_upload", **body)
    assert app.ok("get_nominals")["lists"]["flown"] == []  # a refused import adds nothing
    app.ok("commit_upload", **body, one_off_nominals=["4002"])
    assert [n["nominal"] for n in app.ok("get_nominals")["lists"]["flown"]] == ["4001"]
    again = app.check("flown", gl([{"Nominal": "4001"}, {"Nominal": "4002"}]))
    assert [n["nominal"] for n in again["nominals"]["new"]] == ["4002"]


def test_a_nominal_cannot_be_in_both_files(app):
    app.load("flown", gl([{"Nominal": "4001"}]))
    checked = app.check("bs", gl([{"Nominal": "4001"}, {"Nominal": "2101"}]))
    assert "4001" in checked["blockers"][0]
    assert "Flown list" in app.fails("commit_upload", token=checked["token"], dataset="bs", period="2026-11", add_nominals=["4001", "2101"])
    assert "Flown list" in app.fails("add_nominals", dataset="bs", nominals=["4001"])


def test_total_row_can_be_left_out(app):
    content = gl([{"Nominal": "4001"}, {"Nominal": "4001"}, {"Accounted Value SUM": 200.0, "Gl Date": None, "Description": None}])
    assert app.check("flown", content)["blank_nominal"] == {"lines": 1, "value": 200, "rows": [4]}
    assert app.load("flown", content)["left_out"] == 1
    assert app.lines()["value"] == 200


def test_replacing_needs_confirmation_and_keeps_hand_made_tags(app):
    app.load("flown", gl([{"Nominal": "4001", "Description": d} for d in ("A", "B", "B")]))
    app.by_hand([2, 4], t_tag="Mine")
    content = gl([{"Nominal": "4001", "Description": d} for d in ("NEW", "B", "B")])
    checked = app.check("flown", content)
    body = {"token": checked["token"], "dataset": "flown", "period": "2026-11"}
    assert "already uploaded" in app.fails("commit_upload", **body)
    result = app.ok("commit_upload", **body, replace=True)
    assert (result["carried"], result["not_carried"]) == (1, 1)
    assert app.tags() == [None, None, "Mine"]


def test_tagged_file_is_the_upload_plus_the_tag_columns(app):
    app.rule("bs", "Mapping", {"c_nominal": "2101"}, {"t_account": "Liability", "t_md_report": "=1+1"})
    app.load("bs", gl([{"Nominal": "2101", "Invoice Number": "0012"}]))
    page = app.saved("save_tagged", period="2026-11", dataset="bs")
    assert page.title == "ReportOutput"
    header, line = list(page.iter_rows(values_only=True))
    assert list(header) == HEADERS + ["Account", "Primary Tag", "Secondary Tag", "Forward Sales", "MD report"]
    saved = dict(zip(header, line))
    assert (saved["Nominal"], saved["Invoice Number"], saved["Account"], saved["Primary Tag"], saved["MD report"]) == ("2101", "0012", "Liability", None, "=1+1")
    assert page["AL2"].data_type == "s"  # a tag that looks like a formula stays text
    assert (saved["Gl Date"].year, saved["Gl Date"].month, saved["Gl Date"].day) == (2026, 11, 15)


def test_everything_in_the_folder_is_parquet(app, tmp_path):
    app.load("flown", gl([{"Nominal": "4001", "Invoice Number": "0012"}]))
    folder = tmp_path / "data" / "periods" / "2026-11"
    assert {p.suffix for p in folder.rglob("*") if p.is_file()} == {".parquet"}
    lines = pq.read_table(next(folder.glob("*.parquet")))
    assert lines.column("c_gl_date").to_pylist() == [datetime(2026, 11, 15)]
    assert lines.column("c_invoice_number").to_pylist() == ["0012"]


def test_the_original_comes_back_with_everything_that_was_in_the_sheet(app):
    content = gl([{"Nominal": "4001", "Project": "P1"}, {"Accounted Value SUM": 5.5, "Description": None, "Gl Date": None}], extra=["Project"])
    app.load("flown", content)
    upload, = app.ok("history")["uploads"]
    before = list(openpyxl.load_workbook(io.BytesIO(content)).active.iter_rows(values_only=True))
    after = list(app.saved("save_upload", batch_id=upload["id"], tagged=False).iter_rows(values_only=True))
    assert after == before and before[0][-1] == "Project" and len(before) == 3


def test_replaced_and_removed_uploads_stay_available(app):
    app.load("flown", gl([{"Nominal": "4001", "Description": "FIRST"}]))
    app.load("flown", gl([{"Nominal": "4001", "Description": "SECOND"}]), replace=True)
    app.ok("remove_file", period="2026-11", dataset="flown")
    assert app.ok("periods")["periods"] == []
    uploads = app.ok("history")["uploads"]
    assert [u["state"] for u in uploads] == ["removed", "replaced"]
    page = app.saved("save_upload", batch_id=uploads[1]["id"], tagged=True)
    assert page["J2"].value == "FIRST"


def test_tagging_a_month_that_was_just_replaced_is_refused(app):
    app.load("flown", gl([{"Nominal": "4001"}]))
    selection = app.select([2])
    app.load("flown", gl([{"Nominal": "4001"}]), replace=True)
    assert "new file has been uploaded" in app.fails("tag_lines", selection=selection, values={"t_tag": "X"})
