"""The system against the actual tags: only looking, never changing."""
import hashlib

import openpyxl
import pytest

from .conftest import gl
from .test_past import past


@pytest.fixture
def flown(app):
    """Two months of actual tags, and rules that get some of them right."""
    for text, tag in (("PAX%", "Passenger"), ("FUEL%", "Fuel"), ("BAG%", "Ancillary")):
        app.rule("flown", "Starts", {"c_description": text}, {"t_tag": tag})
    rows = [("2026-09", "PAX 1", "passenger ", 100.0), ("2026-09", "FUEL 2", "Surcharge", 50.0), ("2026-09", "OTHER 3", "Misc", 7.0),
            ("2026-10", "PAX 4", "Passenger", 10.0), ("2026-10", "BAG 5", None, 1000.0), ("2026-10", "FUEL 6", "Fuel", 20.0)]
    past(app, "flown", gl([{"Nominal": "4001", "Gl Date": f"{p}-10", "Description": d, "TAG": t, "Accounted Value SUM": v} for p, d, t, v in rows], extra=["TAG"]))
    return app


def both(app, *periods):
    return app.ok("compare_months", dataset="flown", periods=list(periods or ("2026-09", "2026-10")))


def fingerprint(folder):
    return {p.relative_to(folder): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.rglob("*.parquet"))}


def test_accuracy_over_several_months(flown):
    r = both(flown)
    # PAX in other capitals counts as the same; the line without an actual tag is not held against anyone
    assert r["lines"] == {"all": 6, "compared": 5, "right": 3, "different": 1, "blank": 1}
    assert r["rates"] == {"accuracy": 75, "coverage": 80} and r["value_different"] == 50
    assert [(m["period"], m["compared"], m["right"], m["different"], m["blank"], m["rates"]["accuracy"]) for m in r["months"]] == [
        ("2026-09", 3, 1, 1, 1, 50), ("2026-10", 2, 2, 0, 0, 100)]
    assert both(flown, "2026-10")["rates"] == {"accuracy": 100, "coverage": 100}


def test_variance_by_tag_adds_up(flown):
    r = both(flown)
    tags = {t["tag"]: (t["actual_lines"], t["system_lines"], t["actual_value"], t["system_value"]) for t in r["tags"]}
    assert tags["Surcharge"] == (1, 0, 50, 0) and tags["Fuel"] == (1, 2, 20, 70) and tags["Misc"] == (1, 0, 7, 0) and tags["(blank)"] == (0, 1, 0, 7)
    assert sum(t["actual_value"] for t in r["tags"]) == sum(t["system_value"] for t in r["tags"]) == 187
    assert [(p["actual"], p["system"], p["rule"], p["lines"], p["example"]) for p in r["pairs"]] == [
        ("Surcharge", "Fuel", "Starts, line 2", 1, "FUEL 2"), ("Misc", None, None, 1, "OTHER 3")]
    assert [(d["period"], d["row_no"], d["actual"], d["system"]) for d in r["first"]] == [("2026-09", 3, "Surcharge", "Fuel"), ("2026-09", 4, "Misc", None)]


def test_nothing_is_changed(flown, tmp_path):
    data = tmp_path / "data"
    lines = [flown.lines(period=p)["rows"] for p in ("2026-09", "2026-10")]
    before, database = fingerprint(data), (data / "tagging.db").read_bytes()
    flown.ok("prepare_compare", dataset="flown", period="2026-09")
    both(flown)
    assert fingerprint(data) == before and (data / "tagging.db").read_bytes() == database
    flown.ok("save_compare", dataset="flown", periods=["2026-09", "2026-10"])  # adds itself to the history, and nothing else
    after = fingerprint(data)
    assert {k: after[k] for k in before} == before and len(after) == len(before) + 1
    assert [flown.lines(period=p)["rows"] for p in ("2026-09", "2026-10")] == lines


def test_hand_made_tags_do_not_help_the_system(flown):
    """The system starts blind: a step that looks at an earlier tag must not see the actual one."""
    step = flown.ok("save_step", dataset="flown", name="Uses the tag", columns=[{"col": "c_nominal", "op": "equals"}],
                    scope=[{"col": "t_tag", "op": "equals", "value": "Misc"}])
    flown.ok("save_rule", step_id=step, match={"c_nominal": "4001"}, tags={"t_tag": "Misc"})
    assert both(flown)["lines"]["blank"] == 1


def test_a_changed_rule_or_tag_shows_at_once(flown):
    assert both(flown)["lines"]["right"] == 3
    flown.rule("flown", "Starts", {"c_description": "OTHER%"}, {"t_tag": "Misc"})
    assert both(flown)["lines"]["right"] == 4
    flown.ok("tag_lines", selection=flown.select([3], period="2026-09"), values={"t_tag": "Fuel"})
    assert both(flown)["lines"] == {"all": 6, "compared": 5, "right": 5, "different": 0, "blank": 0}


def test_each_bs_tag_is_measured_and_a_line_is_right_only_when_all_are(app):
    app.rule("bs", "Mapping", {"c_nominal": "21010"}, {"t_account": "Sales", "t_md_report": "Creditors"})
    past(app, "bs", gl([{"Nominal": "21010", "Account": "Sales", "MD report": "Creditors"}, {"Nominal": "21010", "Account": "Sales", "MD report": "Debtors"},
                        {"Nominal": "21010", "Account": "Sales", "Primary Tag": "X"}], extra=["Account", "Primary Tag", "MD report"]))
    r = app.ok("compare_months", dataset="bs", periods=["2026-11"])
    assert r["lines"] == {"all": 3, "compared": 3, "right": 1, "different": 1, "blank": 1}
    assert [(c["name"], c["actual"], c["given"], c["same"], c["different"]) for c in r["columns"]] == [
        ("Account", 3, 3, 3, 0), ("Primary Tag", 1, 0, 0, 0), ("MD report", 2, 2, 1, 1)]


def test_the_excel_file_has_every_part_and_comes_back_from_history(flown):
    book = openpyxl.load_workbook(flown.ok("save_compare", dataset="flown", periods=["2026-09", "2026-10"]))
    assert book.sheetnames == ["By month", "By tag column", "Variance by tag", "Differences"]
    assert list(book["By month"].values)[1] == ("2026-09", 3, 3, 1, 1, 1, 50, 50, 66.6)
    assert list(book["Differences"].values)[1] == (
        "2026-09", 3, "4001", None, "FUEL 2", 50, "TAG", "Surcharge", "Fuel", "Different", "Starts, line 2", "Uploaded file")
    kept, = flown.ok("history")["generated"]
    again = openpyxl.load_workbook(flown.ok("save_kept", kept_id=kept["id"]))
    assert [list(s.values) for s in again] == [list(s.values) for s in book]
    assert [a["title"] for a in flown.ok("view_kept", kept_id=kept["id"])["also"]] == book.sheetnames[:3]


def test_months_without_actual_tags(app):
    app.load("flown", gl([{"Nominal": "4001"}]))
    r = app.ok("compare_months", dataset="flown", periods=["2026-11"])
    assert r["lines"]["compared"] == 0 and r["rates"] == {"accuracy": None, "coverage": None}
    assert "Choose at least one month" in app.fails("compare_months", dataset="flown", periods=[])
