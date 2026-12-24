from pathlib import Path

from app.query import OPS, fits

from .conftest import gl, sheet

NOV = {"period": "2026-11", "dataset": "flown"}


def test_mapping_beats_starts_with_and_the_closest_rule_wins(app):
    app.rule("flown", "Mapping", {"c_nominal": "4001"}, {"t_tag": "General"})
    app.rule("flown", "Mapping", {"c_nominal": "4001", "c_sub_nominal": "010"}, {"t_tag": "Specific"})
    app.rule("flown", "Starts with", {"c_description": "fuel"}, {"t_tag": "Short"})
    app.rule("flown", "Starts with", {"c_description": "Fuel Sur"}, {"t_tag": "Long"})
    app.load("flown", gl([
        {"Nominal": "4001", "Sub Nominal": "010", "Description": "FUEL X"}, {"Nominal": 4001.0, "Sub Nominal": "099"},
        {"Nominal": "4003", "Description": "FUEL SURCHARGE"}, {"Nominal": "4003", "Description": "FUEL"},
        {"Nominal": "40011", "Description": "NO FUEL"}]))
    assert app.tags() == ["Specific", "General", "Long", "Short", None]


def test_starts_with_fills_what_mapping_left_blank(app):
    app.rule("bs", "Mapping", {"c_nominal": "1301"}, {"t_account": "Agents"})
    app.rule("bs", "Starts with", {"c_nominal": "1301", "c_description": "BSP"}, {"t_account": "Ignored", "t_primary_tag": "BSP"})
    app.load("bs", gl([{"Nominal": "1301", "Description": "BSP UK"}]))
    assert app.tags("bs", "t_account", "t_primary_tag", "tagged_by", "status") == [("Agents", "BSP", "Mapping + Starts with", "Part tagged")]


def test_test_run_changes_nothing_and_rerun_does_what_it_showed(app):
    old = app.rule("flown", "Mapping", {"c_nominal": "4001"}, {"t_tag": "Old"})
    gone = app.rule("flown", "Mapping", {"c_nominal": "4002"}, {"t_tag": "Gone"})
    app.load("flown", gl([{"Nominal": n} for n in ("4001", "4002", "4003", "4004")]))
    app.by_hand([5], t_tag="Mine")
    assert app.ok("test_run", **NOV)["difference_count"] == 0

    app.ok("save_rule", step_id=app.step("flown", "Mapping"), rule_id=old, match={"c_nominal": "4001"}, tags={"t_tag": "New"})
    app.ok("delete_rules", ids=[gone])
    app.rule("flown", "Mapping", {"c_nominal": "4003"}, {"t_tag": "Added"})
    app.rule("flown", "Mapping", {"c_nominal": "4004"}, {"t_tag": "Rule"})
    expected = {"new": 1, "changed": 1, "removed": 1, "kept": 1}
    shown = app.ok("test_run", **NOV)
    assert shown["counts"] == expected
    assert app.tags() == ["Old", "Gone", None, "Mine"]
    assert app.saved("save_test_run", **NOV).max_row == 5

    done = app.ok("rerun", **NOV)
    assert {k: done[k] for k in expected} == expected
    assert app.tags() == ["New", None, "Added", "Mine"]
    app.ok("rerun", **NOV, overwrite=True)
    assert app.tags() == ["New", None, "Added", "Rule"]
    assert app.ok("test_run", **NOV)["difference_count"] == 0


def test_tags_already_in_the_file_are_kept_and_compared(app):
    app.rule("flown", "Mapping", {"c_nominal": "4001"}, {"t_tag": "Rule"})
    app.load("flown", gl([{"Nominal": "4001", "TAG": "Theirs"}, {"Nominal": "4001"}], extra=["TAG"]))
    assert app.tags("flown", "t_tag", "tagged_by") == [("Theirs", "Uploaded file"), ("Rule", "Mapping")]
    group, = app.ok("test_run", **NOV)["groups"]
    assert (group["kind"], group["old"], group["new"], group["rule"]) == ("kept", "Theirs", "Rule", "Mapping, line 1")


def test_reset_gives_only_the_selected_lines_back_to_the_rules(app):
    app.load("flown", gl([{"Nominal": "4001"}] * 3))
    app.by_hand([2, 3], t_tag="Mine")
    app.rule("flown", "Mapping", {"c_nominal": "4001"}, {"t_tag": "Rule"})
    app.ok("reset_lines", selection=app.select([2]))
    assert app.tags() == ["Rule", "Mine", None]


def test_tagging_everything_a_filter_matches(app):
    app.load("flown", gl([{"Nominal": "4001", "Description": d} for d in ("Fuel A", "Fuel B", "Other")]))
    selection = app.select(filters=[{"col": "c_description", "op": "starts_with", "value": "fuel"}])
    assert "2 lines now match instead of 3" in app.fails("tag_lines", values={"t_tag": "F"}, selection=selection | {"expected": 3})
    app.ok("tag_lines", values={"t_tag": "F"}, selection=selection | {"expected": 2})
    assert app.tags() == ["F", "F", None]
    assert app.lines(search="other 4001")["total"] == 1


def test_rule_tables_go_through_excel_and_back(app):
    table = {"step_id": app.step("bs", "Starts with")}
    app.rule("bs", "Starts with", {"c_nominal": "0100", "c_description": "Bsp"}, {"t_account": "A"})
    exported = Path(app.ok("save_rules_workbook", **table, template=False)).read_bytes()

    def upload(content, replace):
        return table | {"token": app.send(content, "r.xlsx"), "replace": replace}
    assert app.ok("upload_rules", **upload(exported, True)) == {"added": 0, "updated": 0, "unchanged": 1, "removed": 0}

    header = ["Nominal", "Description starts with", "Account", "Primary Tag", "Secondary Tag", "Forward Sales", "MD report"]
    result = app.ok("upload_rules", **upload(sheet([header, ["0100", "BSP", "B"], ["", "ARC", "C"]], name="Any"), False))
    assert result == {"added": 1, "updated": 1, "unchanged": 0, "removed": 0}
    error = app.fails("upload_rules", **upload(sheet([header, ["1", "X", "A"], ["1", "x", "B"], ["2", "Y"]]), True))
    assert "Row 3: matches the same as row 2" in error and "Row 4: Fill in at least one tag" in error
    assert [r["tags"]["t_account"] for r in app.ok("get_rules", **table)] == ["B", "C"]


def test_same_rule_twice_is_refused(app):
    app.rule("flown", "Mapping", {"c_nominal": "4001"}, {"t_tag": "A"})
    error = app.fails("save_rule", step_id=app.step("flown", "Mapping"), match={"c_nominal": " 4001 "}, tags={"t_tag": "B"})
    assert "Line 1 already matches" in error


def equals(*cols):
    return [{"col": c, "op": "equals"} for c in cols]


def test_step_columns_can_be_changed_unless_in_use(app):
    app.rule("flown", "Mapping", {"c_sub_nominal": "010"}, {"t_tag": "A"})
    step = {"dataset": "flown", "name": "Mapping", "step_id": app.step("flown", "Mapping")}
    assert "Sub Nominal is filled in on 1 line" in app.fails("save_step", **step, columns=equals("c_nominal"))
    app.ok("save_step", **step, columns=[*equals("c_sub_nominal"), {"col": "c_journal_name", "op": "starts_with"}])
    app.rule("flown", "Mapping", {"c_journal_name": "RA"}, {"t_tag": "B"})
    app.load("flown", gl([{"Nominal": "4001", "Journal Name": "RA 0111"}]))
    assert app.tags() == ["B"]


def test_steps_run_in_their_order_and_can_be_moved_and_switched_off(app):
    first = app.ok("save_step", dataset="flown", name="Refunds first", columns=equals("c_category"))
    app.ok("save_rule", step_id=first, match={"c_category": "Refund"}, tags={"t_tag": "Refund"})
    app.rule("flown", "Mapping", {"c_nominal": "4001"}, {"t_tag": "Sales"})
    app.load("flown", gl([{"Nominal": "4001", "Category": "Refund"}, {"Nominal": "4001"}]))
    assert app.tags() == ["Sales", "Sales"]  # a new step goes last

    ids = [s["id"] for s in app.ok("meta")["steps"]["flown"]]
    app.ok("order_steps", dataset="flown", ids=[first] + [i for i in ids if i != first])
    app.ok("rerun", **NOV)
    assert app.tags("flown", "t_tag", "tagged_by") == [("Refund", "Refunds first"), ("Sales", "Mapping")]

    app.ok("save_step", dataset="flown", name="Refunds first", columns=equals("c_category"), on=False, step_id=first)
    app.ok("rerun", **NOV)
    assert app.tags() == ["Sales", "Sales"]


def test_a_step_can_be_limited_to_certain_lines_and_see_earlier_tags(app):
    app.rule("bs", "Mapping", {"c_nominal": "2101"}, {"t_account": "Liability"})
    step = app.ok("save_step", dataset="bs", name="Big liabilities", columns=equals("c_currency"), scope=[
        {"col": "t_account", "op": "equals", "value": "liability"}, {"col": "c_accounted_value_sum", "op": "greater", "value": "1,000"}])
    app.ok("save_rule", step_id=step, match={"c_currency": "GBP"}, tags={"t_primary_tag": "Big"})
    app.load("bs", gl([
        {"Nominal": "2101", "Currency": "GBP", "Accounted Value SUM": 5000.0}, {"Nominal": "2101", "Currency": "GBP"},
        {"Nominal": "1301", "Currency": "GBP", "Accounted Value SUM": 5000.0}]))
    assert app.tags("bs", "t_account", "t_primary_tag") == [("Liability", "Big"), ("Liability", None), (None, None)]


def test_a_deleted_step_keeps_its_name_on_lines_it_tagged(app):
    app.rule("flown", "Mapping", {"c_nominal": "4001"}, {"t_tag": "A"})
    app.load("flown", gl([{"Nominal": "4001"}]))
    app.ok("delete_step", step_id=app.step("flown", "Mapping"))
    assert app.tags("flown", "t_tag", "tagged_by") == [("A", "Mapping")]
    assert app.ok("test_run", **NOV)["counts"]["removed"] == 1


def test_filters_mean_the_same_in_a_step_and_on_a_page(app):
    """Steps test filters in Python and pages in SQL. Both must pick the same lines."""
    values = [None, "Fuel A", "fuel b", "10", "9"]
    amounts = [None, 5.0, -5.0, 10.0, 9.0]
    app.load("flown", gl([{"Nominal": "4001", "Category": v, "Entered Value SUM": a} for v, a in zip(values, amounts)]))
    dtypes = {"c_category": "text", "c_entered_value_sum": "number"}
    rows = app.lines()["rows"]
    for col, tries in (("c_category", ["FUEL A", "fuel", "9", "10, fuel b"]), ("c_entered_value_sum", ["5", "9", "10, 9"])):
        for op in sorted(OPS):
            for value in tries:
                if col == "c_entered_value_sum" and "," in value and op != "one_of":
                    continue
                f = [{"col": col, "op": op, "value": value}]
                expected = [r["row_no"] for r in rows if fits(f, dtypes, r.get)]
                assert [r["row_no"] for r in app.lines(filters=f)["rows"]] == expected, f
