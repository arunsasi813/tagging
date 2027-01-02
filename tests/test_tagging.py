import pytest

from app import store
from app.query import OPS

from .conftest import gl

NOV = {"period": "2026-11", "dataset": "flown"}


def test_mapping_beats_starts_and_the_closest_rule_wins(app):
    app.rule("flown", "Mapping", {"c_nominal": "4001"}, {"t_tag": "General"})
    app.rule("flown", "Mapping", {"c_nominal": "4001", "c_sub_nominal": "010"}, {"t_tag": "Specific"})
    app.rule("flown", "Starts", {"c_description": "fuel%"}, {"t_tag": "Short"})
    app.rule("flown", "Starts", {"c_description": "Fuel Sur%"}, {"t_tag": "Long"})
    app.load("flown", gl([
        {"Nominal": "4001", "Sub Nominal": "010", "Description": "FUEL X"}, {"Nominal": 4001.0, "Sub Nominal": "099"},
        {"Nominal": "4003", "Description": "FUEL SURCHARGE"}, {"Nominal": "4003", "Description": "FUEL"},
        {"Nominal": "40011", "Description": "NO FUEL"}]))
    assert app.tags() == ["Specific", "General", "Long", "Short", None]


def test_starts_fills_what_mapping_left_blank(app):
    app.rule("bs", "Mapping", {"c_nominal": "1301"}, {"t_account": "Agents"})
    app.rule("bs", "Starts", {"c_description": "BSP%"}, {"t_account": "Ignored", "t_primary_tag": "BSP"})
    app.load("bs", gl([{"Nominal": "1301", "Description": "BSP UK"}]))
    assert app.tags("bs", "t_account", "t_primary_tag", "tagged_by", "status") == [("Agents", "BSP", "Mapping + Starts", "Part tagged")]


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
    app.ok("save_step", **step, columns=[*equals("c_sub_nominal"), {"col": "c_journal_name", "op": "pattern"}])
    app.rule("flown", "Mapping", {"c_journal_name": "RA%"}, {"t_tag": "B"})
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


def holds(op, have, want, number):
    """What each comparison means, written out once more to hold the SQL against."""
    if op in ("blank", "not_blank"):
        return (have is None) == (op == "blank")
    if have is None:
        return op in ("not_equals", "not_contains")
    text = (str(int(have)) if number else have).lower()
    words = {"starts_with": text.startswith, "ends_with": text.endswith, "contains": text.__contains__}
    if op in words:
        return words[op](want.lower())
    if op == "not_contains":
        return want.lower() not in text
    if op == "matches":
        return text == want.lower()
    cast = float if number else str.lower
    a = have if number else text
    if op == "one_of":
        return a in [cast(w.strip()) for w in want.split(",")]
    b = cast(want)
    return {"equals": a == b, "not_equals": a != b, "greater": a > b, "at_least": a >= b, "less": a < b, "at_most": a <= b}[op]


def test_comparisons_mean_the_same_on_a_page_and_in_a_step(app):
    values, amounts = [None, "Fuel A", "fuel b", "10", "9"], [None, 5.0, -5.0, 10.0, 9.0]
    app.load("flown", gl([{"Nominal": "4001", "Category": v, "Entered Value SUM": a} for v, a in zip(values, amounts)]))
    rows = app.lines()["rows"]
    step = app.ok("save_step", dataset="flown", name="Checks", kind="conditions")
    for col, tries in (("c_category", ["FUEL A", "fuel", "9", "10, fuel b"]), ("c_entered_value_sum", ["5", "9", "10, 9"])):
        for op in sorted(OPS):
            for value in tries:
                number = col == "c_entered_value_sum"
                if number and "," in value and op != "one_of":
                    continue
                f = [{"col": col, "op": op, "value": value}]
                expected = [r["row_no"] for r in rows if holds(op, r[col], value, number)]
                assert [r["row_no"] for r in app.lines(filters=f)["rows"]] == expected, f
                case = {"all": True, "conditions": f}
                assert app.ok("count_case", step_id=step, match=case, period="2026-11") == {"lines": len(expected), "of": 5}, f


# ---------------------------------------------------------------- steps with conditions

def where(*conditions, every=True):
    return {"all": every, "conditions": [dict(zip(("col", "op", "value"), (*c, None))) for c in conditions]}


def case(app, step, match, **tags):
    return app.ok("save_case", step_id=step, match=match, tags=tags)


@pytest.fixture
def conditions(app):
    return app.ok("save_step", dataset="bs", name="Big ones", kind="conditions")


def test_cases_look_at_any_column_and_give_any_tags(app, conditions):
    case(app, conditions, where(("c_currency", "equals", "USD"), ("c_accounted_value_sum", "at_least", "1000")), t_primary_tag="Big", t_account="Dollars")
    case(app, conditions, where(("c_description", "matches", "FEE%"), ("c_gl_date", "less", "2026-11-10"), every=False), t_secondary_tag="Fee or early")
    app.load("bs", gl([
        {"Nominal": "1", "Currency": "USD", "Accounted Value SUM": 1000, "Description": "X"}, {"Nominal": "1", "Currency": "USD", "Accounted Value SUM": 999.99, "Description": "FEE A"},
        {"Nominal": "1", "Currency": "GBP", "Accounted Value SUM": 5000, "Description": "A FEE", "Gl Date": "09-NOV-2026"},
        {"Nominal": "1", "Currency": "USD", "Accounted Value SUM": 2000, "Description": "FEES"}]))
    assert app.tags("bs", "t_account", "t_primary_tag", "t_secondary_tag", "tagged_by") == [
        ("Dollars", "Big", None, "Big ones"), (None, None, "Fee or early", "Big ones"), (None, None, "Fee or early", "Big ones"),
        ("Dollars", "Big", "Fee or early", "Big ones")]  # two cases fit the last line, each fills what is still blank


def test_the_first_case_that_fits_wins_and_cases_can_be_moved(app, conditions):
    first = case(app, conditions, where(("c_description", "contains", "fee")), t_primary_tag="Fee")
    second = case(app, conditions, where(("c_description", "contains", "crew")), t_primary_tag="Crew", t_secondary_tag="Staff")
    app.load("bs", gl([{"Nominal": "1", "Description": "CREW FEE"}]))
    assert app.tags("bs", "t_primary_tag", "t_secondary_tag") == [("Fee", "Staff")]
    app.ok("order_cases", step_id=conditions, ids=[second, first])
    assert [(r["id"], r["line_no"]) for r in app.ok("get_rules", step_id=conditions)] == [(second, 1), (first, 2)]
    shown, = app.ok("test_run", dataset="bs", period="2026-11")["lines"]
    assert (shown["old"], shown["new"], shown["rule"]) == ("Fee", "Crew", "Big ones, case 1")
    app.ok("rerun", dataset="bs", period="2026-11")
    assert app.tags("bs", "t_primary_tag", "t_secondary_tag") == [("Crew", "Staff")]
    app.ok("delete_rules", ids=[second])
    assert [r["line_no"] for r in app.ok("get_rules", step_id=conditions)] == [1]
    assert "changed" in app.fails("order_cases", step_id=conditions, ids=[second, first])


def test_a_case_sees_the_tags_given_before_it(app, conditions):
    app.rule("bs", "Starts", {"c_description": "FEE%"}, {"t_primary_tag": "Fee"})
    case(app, conditions, where(("t_primary_tag", "equals", "fee")), t_secondary_tag="From the step before")
    case(app, conditions, where(("t_secondary_tag", "not_blank")), t_account="From the case before")
    app.load("bs", gl([{"Nominal": "1", "Description": "FEE"}, {"Nominal": "1", "Description": "OTHER"}]))
    assert app.tags("bs", "t_primary_tag", "t_secondary_tag", "t_account") == [("Fee", "From the step before", "From the case before"), (None, None, None)]
    # moved in front of Starts it finds no tag yet
    others = [s["id"] for s in app.ok("meta")["steps"]["bs"] if s["id"] != conditions]
    app.ok("order_steps", dataset="bs", ids=[conditions, *others])
    app.ok("rerun", dataset="bs", period="2026-11")
    assert app.tags("bs", "t_primary_tag", "t_secondary_tag", "t_account")[0] == ("Fee", None, None)


def test_a_case_has_to_make_sense(app, conditions):
    good = where(("c_currency", "equals", "USD"))
    assert "at least one condition" in app.fails("save_case", step_id=conditions, match=where(), tags={"t_account": "A"})
    assert "at least one tag" in app.fails("save_case", step_id=conditions, match=good, tags={"t_account": " "})
    assert "number column" in app.fails("save_case", step_id=conditions, match=where(("c_accounted_value_sum", "greater", "lots")), tags={"t_account": "A"})
    assert "Enter a value" in app.fails("save_case", step_id=conditions, match=where(("c_currency", "equals", " ")), tags={"t_account": "A"})
    assert "cannot be used" in app.fails("save_case", step_id=conditions, match=where(("status", "equals", "Tagged")), tags={"t_account": "A"})
    assert "no Excel file" in app.fails("save_rules_workbook", step_id=conditions, template=True)
    case(app, conditions, where(("c_invoice_number", "equals", "A1")), t_account="A")
    assert "Big ones" in app.fails("edit_column", key="c_invoice_number", name="Invoice Number", dtype="number")
    assert "used by the auto tagging step Big ones" in app.fails("delete_column", key="c_invoice_number")


def test_a_rerun_writes_only_the_small_tag_file(app, tmp_path):
    app.load("flown", gl([{"Nominal": "4001", "Description": "FEE"}] * 3))
    before = {p: p.stat().st_mtime_ns for p in (tmp_path / "data").glob("periods/*/*.parquet")}
    for n in range(3):
        app.by_hand([2, 3], t_tag=f"T{n}")
    assert {p: p.stat().st_mtime_ns for p in (tmp_path / "data").glob("periods/*/*.parquet")} == before
    assert len(list((tmp_path / "data").glob("periods/*/tags/*.parquet"))) == 1  # the one that counts
    store.forget()  # as after starting the app again
    assert app.tags() == ["T2", "T2", None]


# ---------------------------------------------------------------- uploading, and then running the steps

def test_an_upload_runs_no_steps(app):
    app.rule("flown", "Starts", {"c_description": "FEE%"}, {"t_tag": "Fee"})
    saved = app.load("flown", gl([{"Nominal": "4001", "Description": "FEE"}]), run=False)
    assert (saved["lines"], saved["to_tag"], app.tags()) == (1, 1, [None])
    done = app.ok("auto_tag", dataset="flown", period="2026-11")
    assert (done["filled"], done["to_tag"], done["steps"], app.tags()) == (1, 0, [{"name": "Starts", "lines": 1}], ["Fee"])
    assert app.ok("auto_tag", dataset="flown", period="2026-11")["filled"] == 0  # a second time there is nothing left to do
    assert "Starts: 1 line got a tag" in app.ok("periods")["activity"][1]["text"]


def test_running_the_steps_fills_blanks_and_changes_nothing_that_is_there(app):
    app.rule("bs", "Mapping", {"c_nominal": "2101"}, {"t_account": "Old", "t_primary_tag": "Old"})
    app.load("bs", gl([{"Nominal": "2101", "Description": "A"}, {"Nominal": "2101", "Description": "B"}, {"Nominal": "1301", "Description": "C"}]), run=False)
    app.by_hand([2], "bs", t_primary_tag="Mine")
    app.ok("auto_tag", dataset="bs", period="2026-11")
    assert app.tags("bs", "t_account", "t_primary_tag") == [("Old", "Mine"), ("Old", "Old"), (None, None)]
    # The master changes: what the steps gave before stays too, only blanks are filled. Changing those is for Test run and Rerun.
    rule, = app.ok("get_rules", step_id=app.step("bs", "Mapping"))
    app.ok("save_rule", step_id=app.step("bs", "Mapping"), rule_id=rule["id"], match={"c_nominal": "2101"}, tags={"t_account": "New", "t_secondary_tag": "New"})
    app.rule("bs", "Mapping", {"c_nominal": "1301"}, {"t_account": "New"})
    assert app.ok("auto_tag", dataset="bs", period="2026-11")["filled"] == 3
    assert app.tags("bs", "t_account", "t_primary_tag", "t_secondary_tag") == [("Old", "Mine", "New"), ("Old", "Old", "New"), ("New", None, None)]
    assert app.ok("test_run", dataset="bs", period="2026-11")["counts"] == {"new": 0, "changed": 2, "removed": 1, "kept": 0}


def test_only_the_chosen_steps_run(app, conditions):
    app.rule("bs", "Mapping", {"c_nominal": "1"}, {"t_account": "Map"})
    app.rule("bs", "Starts", {"c_description": "FEE%"}, {"t_primary_tag": "Fee"})
    case(app, conditions, where(("c_description", "contains", "fee")), t_primary_tag="Case", t_secondary_tag="Case")
    app.load("bs", gl([{"Nominal": "1", "Description": "FEE"}]), run=False)
    run = lambda *steps: [s["lines"] for s in app.ok("auto_tag", dataset="bs", period="2026-11", steps=list(steps))["steps"]]
    assert run(app.step("bs", "Mapping")) == [1] and app.tags("bs", "t_account", "t_primary_tag") == [("Map", None)]
    assert run(conditions, app.step("bs", "Starts")) == [1, 1]  # in the order of the steps, not of the list
    assert app.tags("bs", "t_primary_tag", "t_secondary_tag", "tagged_by") == [("Fee", "Case", "Mapping + Starts + Big ones")]
    assert "at least one step" in app.fails("auto_tag", dataset="bs", period="2026-11", steps=[])
    assert "steps have changed" in app.fails("auto_tag", dataset="bs", period="2026-11", steps=[app.step("flown", "Starts")])


def test_a_step_that_runs_later_sees_the_tags_that_are_there(app, conditions):
    case(app, conditions, where(("t_primary_tag", "equals", "mine")), t_secondary_tag="Seen")
    app.load("bs", gl([{"Nominal": "1", "Description": "X"}]), run=False)
    app.by_hand([2], "bs", t_primary_tag="Mine")
    app.ok("auto_tag", dataset="bs", period="2026-11")
    assert app.tags("bs", "t_primary_tag", "t_secondary_tag") == [("Mine", "Seen")]
