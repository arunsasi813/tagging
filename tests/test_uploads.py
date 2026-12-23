import io

import openpyxl

from .conftest import HEADERS, gl, sheet


def test_finds_the_header_on_another_sheet_below_a_title(app):
    rows = [["GL extract"], [], HEADERS, [None] * 3 + [4001.0] + [None] * 3 + [10.0]]
    checked = app.check("flown", sheet(rows, name="Sheet1"))
    assert (checked["sheet"], checked["header_row"], checked["line_count"], checked["value"]) == ("Sheet1", 3, 1, 10)


def test_header_below_row_ten_is_not_accepted(app):
    content = sheet([["x"]] * 10 + [HEADERS])
    error = app.fails("POST", "/api/uploads", data={"dataset": "flown"}, files={"file": ("a.xlsx", content)})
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
    commit = f"/api/uploads/{checked['token']}/commit"
    body = {"dataset": "flown", "period": "2026-11", "add_nominals": ["4001"]}
    assert "4002" in app.fails("POST", commit, json=body)
    assert app.ok("GET", "/api/nominals")["flown"] == []  # a refused import adds nothing
    app.ok("POST", commit, json=body | {"one_off_nominals": ["4002"]})
    assert [n["nominal"] for n in app.ok("GET", "/api/nominals")["flown"]] == ["4001"]
    again = app.check("flown", gl([{"Nominal": "4001"}, {"Nominal": "4002"}]))
    assert [n["nominal"] for n in again["nominals"]["new"]] == ["4002"]


def test_a_nominal_cannot_be_in_both_files(app):
    app.load("flown", gl([{"Nominal": "4001"}]))
    checked = app.check("bs", gl([{"Nominal": "4001"}, {"Nominal": "2101"}]))
    assert "4001" in checked["blockers"][0]
    body = {"dataset": "bs", "period": "2026-11", "add_nominals": ["4001", "2101"]}
    assert "Flown list" in app.fails("POST", f"/api/uploads/{checked['token']}/commit", json=body)
    assert "Flown list" in app.fails("POST", "/api/nominals/bs", json={"nominals": ["4001"]})


def test_total_row_can_be_left_out(app):
    content = gl([{"Nominal": "4001"}, {"Nominal": "4001"}, {"Accounted Value SUM": 200.0, "Gl Date": None, "Description": None}])
    assert app.check("flown", content)["blank_nominal"] == {"lines": 1, "value": 200, "rows": [4]}
    assert app.load("flown", content)["left_out"] == 1
    assert app.lines()["value"] == 200


def test_replacing_needs_confirmation_and_keeps_hand_made_tags(app):
    app.load("flown", gl([{"Nominal": "4001", "Description": d} for d in ("A", "B", "B")]))
    rows = app.lines()["rows"]
    app.ok("POST", "/api/lines/tag", json={
        "dataset": "flown", "period": "2026-11", "expected": 2, "ids": [rows[0]["id"], rows[2]["id"]], "values": {"t_tag": "Mine"}})
    content = gl([{"Nominal": "4001", "Description": d} for d in ("NEW", "B", "B")])
    checked = app.check("flown", content)
    commit = f"/api/uploads/{checked['token']}/commit"
    body = {"dataset": "flown", "period": "2026-11"}
    assert "already uploaded" in app.fails("POST", commit, json=body)
    result = app.ok("POST", commit, json=body | {"replace": True})
    assert (result["carried"], result["not_carried"]) == (1, 1)
    assert app.tags() == [None, None, "Mine"]


def test_tagged_file_is_the_upload_plus_the_tag_columns(app, tmp_path):
    app.rule("bs", "mapping", {"c_nominal": "2101"}, {"t_account": "Liability", "t_md_report": "=1+1"})
    app.load("bs", gl([{"Nominal": "2101", "Invoice Number": "0012"}]))
    content = app.c.get("/api/periods/2026-11/bs/tagged").content
    page = openpyxl.load_workbook(io.BytesIO(content))["ReportOutput"]
    header, line = list(page.iter_rows(values_only=True))
    assert list(header) == HEADERS + ["Account", "Primary Tag", "Secondary Tag", "Forward Sales", "MD report"]
    saved = dict(zip(header, line))
    assert (saved["Nominal"], saved["Invoice Number"], saved["Account"], saved["Primary Tag"], saved["MD report"]) == ("2101", "0012", "Liability", None, "=1+1")
    assert page["AL2"].data_type == "s"  # a tag that looks like a formula stays text
    assert (saved["Gl Date"].year, saved["Gl Date"].month, saved["Gl Date"].day) == (2026, 11, 15)
    folder = tmp_path / "data" / "periods" / "2026-11"
    assert (folder / "BS_2026-11_tagged.xlsx").exists() and len(list((folder / "originals").iterdir())) == 1


def test_removing_a_file_keeps_the_original(app, tmp_path):
    app.load("flown", gl([{"Nominal": "4001"}]))
    app.c.get("/api/periods/2026-11/flown/tagged")
    app.ok("DELETE", "/api/periods/2026-11/flown")
    assert app.ok("GET", "/api/periods")["periods"] == []
    assert len(list((tmp_path / "data/periods/2026-11/originals").iterdir())) == 2


def test_other_websites_are_refused(client):
    assert client.post("/api/nominals/flown", json={"nominals": ["1"]}, headers={"origin": "http://evil.example"}).status_code == 403
    assert client.get("/api/meta", headers={"host": "evil.example"}).status_code == 403
