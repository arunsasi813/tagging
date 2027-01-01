"""Adding months that are already tagged, and keeping the nominal list."""
import openpyxl

from .conftest import gl, sheet



def past(app, dataset, content, periods=None, **more):
    checked = app.ok("check_past", token=app.send(content), dataset=dataset)
    assert checked["blockers"] == []
    return app.ok("commit_past", token=checked["token"], dataset=dataset, periods=periods or [m["period"] for m in checked["in_months"]],
                  add_nominals=[n["nominal"] for n in checked["nominals"]["new"]], **more)


def year(app, tag_header="TAG"):
    lines = [
        {"Nominal": "4001", "Gl Date": "2026-08-10", "Description": "PAX 1", tag_header: "Passenger"},
        {"Nominal": "4001", "Gl Date": "2026-09-30", "Description": "PAX 2", tag_header: "Passenger"},
        {"Nominal": "4002", "Gl Date": "2026-09-01", "Description": "FUEL 3"},
        {"Accounted Value SUM": 300.0, "Gl Date": None, "Description": None}]  # a total row
    return gl(lines, extra=[tag_header])


def test_one_file_with_many_months_becomes_many_months(app):
    app.rule("flown", "Starts", {"c_description": "FUEL%"}, {"t_tag": "Fuel"})
    checked = app.ok("check_past", token=app.send(year(app)), dataset="flown")
    assert [(m["period"], m["lines"], m["tagged"], m["existing"]) for m in checked["in_months"]] == [("2026-08", 1, 1, None), ("2026-09", 2, 1, None)]
    assert past(app, "flown", year(app)) == {"months": 2, "lines": 3}
    assert app.tags("flown", "t_tag", "tagged_by", period="2026-08") == [("Passenger", "Uploaded file")]
    # the tags are taken as they are: no step fills in the blank one
    assert app.tags("flown", "t_tag", period="2026-09") == ["Passenger", None]


def test_past_data_teaches_the_suggestions(app):
    past(app, "flown", year(app))
    app.load("flown", gl([{"Nominal": "4001", "Description": "PAX 99"}]))
    suggestion = app.lines(suggest=True)["rows"][0]["suggestion"]
    assert (suggestion["tags"], suggestion["percent"], suggestion["example"]["period"]) == ({"t_tag": "Passenger"}, 100, "2026-09")


def test_a_flown_file_may_call_its_tag_primary_tag(app):
    past(app, "flown", year(app, "Primary Tag"))
    assert app.tags("flown", "t_tag", period="2026-08") == ["Passenger"]


def test_only_the_chosen_months_come_in_and_an_existing_one_is_replaced(app):
    app.load("flown", gl([{"Nominal": "4001", "Gl Date": "2026-09-15"}] * 5), period="2026-09")
    checked = app.ok("check_past", token=app.send(year(app)), dataset="flown")
    assert checked["in_months"][1]["existing"] == {"lines": 5, "filename": "gl.xlsx"}
    past(app, "flown", year(app), ["2026-09"])
    assert [(p["period"], p["files"]["flown"]["lines"]) for p in app.ok("periods")["periods"]] == [("2026-09", 2)]
    assert sorted(u["state"] for u in app.ok("history")["uploads"]) == ["active", "replaced"]


def test_the_shared_original_can_be_saved_from_every_month(app):
    past(app, "flown", year(app))
    for upload in app.ok("history")["uploads"]:
        assert app.saved("save_upload", batch_id=upload["id"], tagged=False).max_row == 5
        assert app.saved("save_upload", batch_id=upload["id"], tagged=True).max_row == upload["line_count"] + 1


def test_files_that_are_not_past_data_are_explained(app):
    untagged = app.ok("check_past", token=app.send(gl([{"Nominal": "4001"}])), dataset="bs")
    assert "no tags: none of its columns is called Account, Primary Tag" in untagged["blockers"][0]
    undated = app.ok("check_past", token=app.send(gl([{"Nominal": "4001", "TAG": "A", "Gl Date": None}], extra=["TAG"])), dataset="flown")
    assert "1 line cannot be put in a month, because the GL date is blank (row 2)" in undated["blockers"][0]
    assert "cannot be imported yet" in app.fails("commit_past", token=undated["token"], dataset="flown", periods=["2026-11"])


def nominal_file(app, *rows, replace=False, header=("Nominal", "Applicable")):
    return dict(token=app.send(sheet([header, *rows])), replace=replace)


def test_nominals_are_typed_loaded_and_saved(app):
    assert app.ok("add_nominals", dataset="flown", nominals=["40010", " 40020 ", ""]) == 2
    assert app.ok("upload_nominals", **nominal_file(app, ["21010", "BS"], [40010, "flown"])) == {"added": 1, "unchanged": 1, "removed": 0}
    saved = list(openpyxl.load_workbook(app.ok("save_nominals_workbook", template=False)).worksheets[0].values)
    assert saved == [("Nominal", "Applicable"), ("40010", "Flown"), ("40020", "Flown"), ("21010", "BS")]
    assert list(openpyxl.load_workbook(app.ok("save_nominals_workbook", template=True)).worksheets[0].values) == [("Nominal", "Applicable")]
    assert app.ok("upload_nominals", **nominal_file(app, ["21010", "BS"], replace=True)) == {"added": 0, "unchanged": 1, "removed": 2}


def test_a_nominal_file_with_problems_changes_nothing(app):
    app.ok("add_nominals", dataset="flown", nominals=["40010"])
    error = app.fails("upload_nominals", **nominal_file(app, ["040010", "BS"], ["21010", "both"], ["1", "BS"], ["01", "Flown"], [None, "BS"]))
    for part in ("Row 2: 040010 is already on the Flown list", "Row 3: Applicable has to be BS or Flown", "Row 5: 01 is also in the file for BS", "Row 6: Nominal is empty"):
        assert part in error
    assert app.ok("get_nominals")["lists"]["bs"] == []


def test_nominals_match_without_their_leading_zeros(app):
    app.ok("add_nominals", dataset="bs", nominals=["1010"])
    assert app.check("bs", gl([{"Nominal": "01010"}]))["nominals"]["new"] == []
    assert "BS list" in app.check("flown", gl([{"Nominal": "01010"}]))["blockers"][0]
    assert "BS list" in app.fails("add_nominals", dataset="flown", nominals=["01010"])


def test_nominals_of_the_mapping_can_be_put_on_the_bs_list(app):
    for nominal in ("21010", "21020"):
        app.rule("bs", "Mapping", {"c_nominal": nominal}, {"t_account": "A"})
    app.ok("add_nominals", dataset="bs", nominals=["21010"])
    assert app.ok("get_nominals")["only_in_mapping"] == ["21020"]


def test_masters_stay_from_month_to_month(app):
    app.rule("bs", "Mapping", {"c_nominal": "21010"}, {"t_account": "A"})
    for period in ("2026-09", "2026-10", "2026-11"):
        app.load("bs", gl([{"Nominal": "21010", "Gl Date": f"{period}-15"}]), period=period)
        assert app.tags("bs", "t_account", period=period) == ["A"]
    app.ok("remove_file", period="2026-11", dataset="bs")
    assert len(app.ok("get_rules", step_id=app.step("bs", "Mapping"))) == 1
    assert len(app.ok("get_nominals")["lists"]["bs"]) == 1


