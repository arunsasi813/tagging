"""The Mapping and Starts files in the layout they really have, and the GL extract they are used on."""
from datetime import datetime
from pathlib import Path

import openpyxl
import pytest

from app.values import norm_code

from .conftest import HEADERS, gl, sheet

MAPPING = ["Nominal", "Sub", "Conc", "Account", "Primary Tag", "Secondary Tag", "Forward Sales", "MD report"]
STARTS = ["Applicable", "Text", "Primary Tag", "Secondary Tag"]
BS_TAGS = ("t_account", "t_primary_tag", "t_secondary_tag", "t_forward_sales", "t_md_report")


def load(app, name, header, *rows, replace=True):
    step = app.step("bs", "Mapping" if name == "mapping" else "Starts")
    return app.ok("upload_rules", step_id=step, token=app.send(sheet([header, *rows], name="Sheet1")), replace=replace)


def refuse(app, name, header, *rows):
    step = app.step("bs", "Mapping" if name == "mapping" else "Starts")
    return app.fails("upload_rules", step_id=step, token=app.send(sheet([header, *rows])), replace=True)


def counts(result):
    return {r["dataset"]: (r["added"], r["updated"], r["unchanged"], r["removed"]) for r in result["loaded"]}


def bs(nominal, sub, description="X"):
    return {"Nominal": nominal, "Sub Nominal": sub, "Description": description}


def test_mapping_goes_by_nominal_and_sub_then_starts_fills_the_rest(app):
    load(app, "mapping", MAPPING,
         ["21010", "00000", "2101000000", "Forward sales", None, None, "Yes", "Creditors"],
         ["21010", "00100", "2101000100", "Forward sales", "Refunds", "Tickets", "Yes", "Creditors"])
    load(app, "starts", STARTS, ["BS", "UNFLOWN%", "Unflown", "Sales"], ["BS", "REFUND%", "Not used: Mapping has one", "x"], ["Flown", "UNFLOWN%", "Flown only", None])
    app.load("bs", gl([bs("21010", "00000", "Unflown tickets"), bs("21010", "00100", "REFUND 7"), bs("21010", "00999", "UNFLOWN"), bs("99999", "00000")]))
    assert app.tags("bs", *BS_TAGS, "status") == [
        ("Forward sales", "Unflown", "Sales", "Yes", "Creditors", "Tagged"),
        ("Forward sales", "Refunds", "Tickets", "Yes", "Creditors", "Tagged"),
        (None, "Unflown", "Sales", None, None, "Part tagged"),
        (None, None, None, None, None, "Untagged")]


def test_one_starts_file_serves_both_and_flown_gets_only_the_primary_tag(app):
    result = load(app, "starts", STARTS, ["Flown", "FUEL SUR%", "Surcharge", "ignored"], ["flown ", "FUEL%", "Fuel", None], ["BS", "FUEL%", "Accrual", "Fuel"])
    assert counts(result) == {"bs": (1, 0, 0, 0), "flown": (2, 0, 0, 0)}
    app.load("flown", gl([{"Nominal": "40010", "Description": d} for d in ("Fuel Surcharge YQ", "FUEL OTHER", "NO FUEL")]))
    app.load("bs", gl([bs("21010", "00000", "FUEL SURCHARGE")]))
    assert app.tags("flown", "t_tag", "status") == [("Surcharge", "Tagged"), ("Fuel", "Tagged"), (None, "Untagged")]
    assert app.tags("bs", "t_primary_tag", "t_secondary_tag") == [("Accrual", "Fuel")]


def test_codes_match_when_excel_dropped_their_leading_zeros(app):
    assert [norm_code(v) for v in ("00000", 0.0, "0100", 100, "A001", "")] == ["0", "0", "100", "100", "a001", ""]
    load(app, "mapping", MAPPING, [1010, 0, None, "Cash", None, None, "No", "Cash"], [1010, 10, None, "Bank", None, None, "No", "Cash"])
    app.load("bs", gl([bs("01010", "00000"), bs("01010", "00010"), bs("01010", "00001")]))
    assert app.tags("bs", "t_account", "c_nominal", "c_sub_nominal") == [
        ("Cash", "01010", "00000"), ("Bank", "01010", "00010"), (None, "01010", "00001")]  # the data keeps its zeros


def test_a_blank_sub_means_any_sub_and_an_exact_one_wins(app):
    load(app, "mapping", MAPPING, ["21010", None, None, "Any", None, None, None, None], ["21010", "00100", None, "Exact", None, None, None, None])
    app.load("bs", gl([bs("21010", "00100"), bs("21010", "00200")]))
    assert app.tags("bs", "t_account") == ["Exact", "Any"]


def test_rows_without_tags_and_repeats_are_left_out_and_reported(app):
    result = load(app, "mapping", [*MAPPING, "Remarks"],
                  ["1", "0", "10", "A", None, None, None, None, "note"], ["2", "0", "20"], ["1", "00", "100", "A"], [None, None, "-"])
    assert counts(result) == {"bs": (1, 0, 0, 0)}
    assert (result["blank"], result["repeated"], result["ignored"], result["missing"]) == ([3], 1, ["Remarks"], [])


def test_rows_that_cannot_be_right_stop_the_file(app):
    error = refuse(app, "mapping", MAPPING, ["1", "0", "10", "A"], ["01", "0", "10", "B"], [None, "0", "0", "C"])
    assert "Row 3: is for the same lines as row 2, but gives other tags" in error and "Row 4: Nominal is empty" in error
    error = refuse(app, "starts", STARTS, ["Flwn", "A", "T"], [None, "B", "T"], ["BS", None, "T"])
    assert "Row 2: Applicable has to be BS or Flown, not “Flwn”" in error and "Row 3" in error and "Row 4: Text is empty" in error
    assert "missing these columns: Sub" in refuse(app, "mapping", ["Nominal", "Account"], ["1", "A"])
    assert app.ok("get_rules", step_id=app.step("bs", "Mapping")) == []


def test_loading_a_file_again_can_add_or_replace(app):
    first = [["21010", "00000", None, "A"], ["21020", "00000", None, "B"]]
    load(app, "mapping", MAPPING, *first)
    assert counts(load(app, "mapping", MAPPING, ["21010", "0", None, "A2"], ["3", "0", None, "C"], replace=False)) == {"bs": (1, 1, 0, 0)}
    assert counts(load(app, "mapping", MAPPING, *first)) == {"bs": (0, 1, 1, 1)}


def test_both_files_come_back_out_in_the_same_layout(app):
    load(app, "mapping", MAPPING, ["21010", "00000", "x", "A", "P", None, "Yes", "MD"])
    load(app, "starts", STARTS, ["BS", "REF%", "Refund", "Ticket"], ["Flown", "%PAX*", "Passenger", None])
    for name, header, rows in (
            ("Mapping", [h for h in MAPPING if h != "Conc"], [("21010", "00000", "A", "P", None, "Yes", "MD")]),
            ("Starts", STARTS, [("BS", "REF%", "Refund", "Ticket"), ("Flown", "%PAX*", "Passenger", None)])):
        step = app.step("bs", name)
        empty = app.ok("save_rules_workbook", step_id=step, template=True)
        assert Path(empty).name == f"{name.split()[0]} template.xlsx"
        assert list(openpyxl.load_workbook(empty).worksheets[0].values) == [tuple(header)]
        saved = app.ok("save_rules_workbook", step_id=step, template=False)
        assert list(openpyxl.load_workbook(saved).worksheets[0].values) == [tuple(header), *rows]
        again = app.ok("upload_rules", step_id=step, token=app.send(Path(saved).read_bytes()), replace=True)
        assert all(r["added"] == r["updated"] == r["removed"] == 0 and r["unchanged"] == 1 for r in again["loaded"])
    # a rule made in the app can hold more than the Starts file usually has
    app.rule("bs", "Starts", {"c_description": "TAX"}, {"t_account": "Taxes"})
    saved = app.ok("save_rules_workbook", step_id=app.step("flown", "Starts"), template=False)
    assert list(openpyxl.load_workbook(saved).worksheets[0].values)[0] == ("Applicable", "Text", "Account", "Primary Tag", "Secondary Tag")


DESCRIPTIONS = ["Refund", "REFUND UK", "REFUND  GB UK", "UK REFUND", "AGENT REFUND UK 9", "REFUNDS", "REF1ND", "TAX 5%", None]


@pytest.mark.parametrize("text, found", [
    ("REFUND", ["Refund"]),
    ("refund%", ["Refund", "REFUND UK", "REFUND  GB UK", "REFUNDS"]),
    ("%REFUND", ["Refund", "UK REFUND"]),
    ("%refund%", ["Refund", "REFUND UK", "REFUND  GB UK", "UK REFUND", "AGENT REFUND UK 9", "REFUNDS"]),
    ("REFUND%UK", ["REFUND UK", "REFUND  GB UK"]),
    ("%REFUND%UK%", ["REFUND UK", "REFUND  GB UK", "AGENT REFUND UK 9"]),
    ("REFUND*", ["REFUNDS"]),
    ("REF*ND", ["Refund", "REF1ND"]),
    ("******", ["Refund", "REF1ND", "TAX 5%"]),
    ("REFUND *K", ["REFUND UK"]),
    ("%5%", ["TAX 5%"]),
    ("R.FUND", []),
    ("TAX 5%", ["TAX 5%"]),
])
def test_percent_is_any_text_and_star_is_one_character(app, text, found):
    load(app, "starts", STARTS, ["BS", text, "T", None])
    app.load("bs", gl([bs("1", "0", d) for d in DESCRIPTIONS]))
    assert [d for d, tag in zip(DESCRIPTIONS, app.tags("bs", "t_primary_tag")) if tag] == found


def test_the_closest_text_wins(app):
    load(app, "starts", STARTS, ["BS", "%", "Rest", None], ["BS", "FUEL%", "Fuel", None], ["BS", "%FUEL LEVY%", "Levy", None], ["BS", "FUEL LEVY", "Exact", None], ["BS", "FUEL LEVY%", "Starts", None])
    app.load("bs", gl([bs("1", "0", d) for d in ("FUEL", "NOV FUEL LEVY 2", "FUEL LEVY", "FUEL LEVY 2", "OTHER")]))
    # the last one fits two rules with the same letters: the higher row in the file wins
    assert app.tags("bs", "t_primary_tag") == ["Fuel", "Levy", "Exact", "Levy", "Rest"]


def test_texts_that_mean_the_same_are_one_rule(app):
    assert load(app, "starts", STARTS, ["BS", "FUEL%", "A", None], ["BS", " fuel%% ", "A", None])["repeated"] == 1
    assert "Row 3: is for the same lines as row 2" in refuse(app, "starts", STARTS, ["BS", "FUEL%", "A"], ["BS", "fuel%", "B"])


def test_the_steps_the_files_load_into_stay(app):
    step = app.step("bs", "Mapping")
    assert "switch it off instead" in app.fails("delete_step", step_id=step)
    assert "Nominal has to stay" in app.fails("save_step", dataset="bs", name="Mapping", step_id=step, columns=[{"col": "c_sub_nominal", "op": "equals"}])


def test_new_nominals_that_are_in_the_mapping_are_pointed_out(app):
    load(app, "mapping", MAPPING, ["21010", "00000", None, "A"])
    checked = app.check("flown", gl([{"Nominal": "021010"}, {"Nominal": "40010"}]))
    assert [(n["nominal"], n["mapped"]) for n in checked["nominals"]["new"]] == [("021010", True), ("40010", False)]


def test_the_gl_extract_as_it_really_is(app):
    """Title on row 1, header on row 2, codes as text, a year as a number, and an input date with a time."""
    line = dict.fromkeys(HEADERS) | {
        "Nominal": "21010", "Sub Nominal": "00000", "Cost Centre": "00000", "Analysis Key": "00000", "Accounted Value SUM": -5, "Entered Value SUM": -5.25,
        "Currency Conv Rate SUM": 1.234567, "Description": "UNFLOWN", "Gl Date": "2026-10-31", "Financial Period": "OCT-26", "Financial Year": 2026,
        "Document Number SUM": 123456789, "Input Date": "2026-10-31 14:05:09", "Code Combination Id": 1000123}
    content = sheet([["GL INQUIRY DL FOR NOMINAL REVIEW"], HEADERS, [line[h] for h in HEADERS]])
    checked = app.check("bs", content)
    assert (checked["sheet"], checked["header_row"], checked["line_count"], checked["blockers"], checked["missing"]) == ("ReportOutput", 2, 1, [], [])
    app.load("bs", content, period="2026-10")
    page = app.saved("save_tagged", period="2026-10", dataset="bs")
    saved = dict(zip([c.value for c in page[1]], page[2]))
    assert {h: saved[h].value for h in ("Nominal", "Sub Nominal", "Financial Period", "Financial Year", "Document Number SUM", "Currency Conv Rate SUM")} == {
        "Nominal": "21010", "Sub Nominal": "00000", "Financial Period": "OCT-26", "Financial Year": 2026, "Document Number SUM": "123456789", "Currency Conv Rate SUM": 1.234567}
    assert saved["Input Date"].value == datetime(2026, 10, 31, 14, 5, 9) and "hh:mm" in saved["Input Date"].number_format
    assert saved["Currency Conv Rate SUM"].number_format == "#,##0.00####"  # a rate shows all its decimals


@pytest.mark.parametrize("given, expected", [("BS", ["bs"]), ("Flown", ["flown"]), ("Both", ["bs", "flown"]), ("BS / Flown", ["bs", "flown"])])
def test_applicable(app, given, expected):
    result = load(app, "starts", STARTS, [given, "A", "T", None])
    assert sorted(r["dataset"] for r in result["loaded"] if r["added"]) == expected
