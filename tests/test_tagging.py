from .conftest import gl, sheet

URL = "/api/{}/2026-11/flown"


def by_hand(app, ids, dataset="flown", **values):
    return app.ok("POST", "/api/lines/tag", json={
        "dataset": dataset, "period": "2026-11", "expected": len(ids), "ids": ids, "values": values})


def test_mapping_beats_starts_with_and_the_closest_rule_wins(app):
    app.rule("flown", "mapping", {"c_nominal": "4001"}, {"t_tag": "General"})
    app.rule("flown", "mapping", {"c_nominal": "4001", "c_sub_nominal": "010"}, {"t_tag": "Specific"})
    app.rule("flown", "starts_with", {"c_description": "fuel"}, {"t_tag": "Short"})
    app.rule("flown", "starts_with", {"c_description": "Fuel Sur"}, {"t_tag": "Long"})
    app.load("flown", gl([
        {"Nominal": "4001", "Sub Nominal": "010", "Description": "FUEL X"}, {"Nominal": 4001.0, "Sub Nominal": "099"},
        {"Nominal": "4003", "Description": "FUEL SURCHARGE"}, {"Nominal": "4003", "Description": "FUEL"},
        {"Nominal": "40011", "Description": "NO FUEL"}]))
    assert app.tags() == ["Specific", "General", "Long", "Short", None]


def test_starts_with_fills_what_mapping_left_blank(app):
    app.rule("bs", "mapping", {"c_nominal": "1301"}, {"t_account": "Agents"})
    app.rule("bs", "starts_with", {"c_nominal": "1301", "c_description": "BSP"}, {"t_account": "Ignored", "t_primary_tag": "BSP"})
    app.load("bs", gl([{"Nominal": "1301", "Description": "BSP UK"}]))
    assert app.tags("bs", "t_account", "t_primary_tag", "tagged_by", "status") == [("Agents", "BSP", "Mapping + Starts with", "Part tagged")]


def test_test_run_changes_nothing_and_rerun_does_what_it_showed(app):
    old = app.rule("flown", "mapping", {"c_nominal": "4001"}, {"t_tag": "Old"})
    gone = app.rule("flown", "mapping", {"c_nominal": "4002"}, {"t_tag": "Gone"})
    app.load("flown", gl([{"Nominal": n} for n in ("4001", "4002", "4003", "4004")]))
    by_hand(app, [app.lines()["rows"][3]["id"]], t_tag="Mine")
    assert app.ok("GET", URL.format("test-run"))["difference_count"] == 0

    app.ok("PUT", f"/api/rules/flown/mapping/{old}", json={"match": {"c_nominal": "4001"}, "tags": {"t_tag": "New"}})
    app.ok("POST", "/api/rules/delete", json={"ids": [gone]})
    app.rule("flown", "mapping", {"c_nominal": "4003"}, {"t_tag": "Added"})
    app.rule("flown", "mapping", {"c_nominal": "4004"}, {"t_tag": "Rule"})
    expected = {"new": 1, "changed": 1, "removed": 1, "kept": 1}
    shown = app.ok("GET", URL.format("test-run"))
    assert shown["counts"] == expected
    assert app.tags() == ["Old", "Gone", None, "Mine"]
    assert app.c.get(URL.format("test-run") + "/download").status_code == 200

    done = app.ok("POST", URL.format("rerun"), json={})
    assert {k: done[k] for k in expected} == expected
    assert app.tags() == ["New", None, "Added", "Mine"]
    app.ok("POST", URL.format("rerun"), json={"overwrite": True})
    assert app.tags() == ["New", None, "Added", "Rule"]
    assert app.ok("GET", URL.format("test-run"))["difference_count"] == 0


def test_tags_already_in_the_file_are_kept_and_compared(app):
    app.rule("flown", "mapping", {"c_nominal": "4001"}, {"t_tag": "Rule"})
    app.load("flown", gl([{"Nominal": "4001", "TAG": "Theirs"}, {"Nominal": "4001"}], extra=["TAG"]))
    assert app.tags("flown", "t_tag", "tagged_by") == [("Theirs", "Uploaded file"), ("Rule", "Mapping")]
    group, = app.ok("GET", URL.format("test-run"))["groups"]
    assert (group["kind"], group["old"], group["new"], group["rule"]) == ("kept", "Theirs", "Rule", "Mapping line 1")


def test_reset_gives_only_the_selected_lines_back_to_the_rules(app):
    app.load("flown", gl([{"Nominal": "4001"}] * 3))
    rows = app.lines()["rows"]
    by_hand(app, [rows[0]["id"], rows[1]["id"]], t_tag="Mine")
    app.rule("flown", "mapping", {"c_nominal": "4001"}, {"t_tag": "Rule"})
    app.ok("POST", "/api/lines/reset", json={"dataset": "flown", "period": "2026-11", "expected": 1, "ids": [rows[0]["id"]]})
    assert app.tags() == ["Rule", "Mine", None]


def test_tagging_everything_a_filter_matches(app):
    app.load("flown", gl([{"Nominal": "4001", "Description": d} for d in ("Fuel A", "Fuel B", "Other")]))
    body = {"dataset": "flown", "period": "2026-11", "expected": 3, "values": {"t_tag": "F"},
            "filters": [{"col": "c_description", "op": "starts_with", "value": "fuel"}]}
    assert "2 lines now match instead of 3" in app.fails("POST", "/api/lines/tag", json=body)
    app.ok("POST", "/api/lines/tag", json=body | {"expected": 2})
    assert app.tags() == ["F", "F", None]
    assert app.lines(search="other 4001")["total"] == 1


def test_rule_tables_go_through_excel_and_back(app):
    base = "/api/rules/bs/starts_with"
    app.rule("bs", "starts_with", {"c_nominal": "0100", "c_description": "Bsp"}, {"t_account": "A"})
    exported = app.c.get(base + "/rules.xlsx").content

    def upload(content, replace):
        return {"data": {"replace": str(replace).lower()}, "files": {"file": ("r.xlsx", content)}}
    assert app.ok("POST", base + "/upload", **upload(exported, True)) == {"added": 0, "updated": 0, "unchanged": 1, "removed": 0}

    header = ["Nominal", "Description starts with", "Account", "Primary Tag", "Secondary Tag", "Forward Sales", "MD report"]
    result = app.ok("POST", base + "/upload", **upload(sheet([header, ["0100", "BSP", "B"], ["", "ARC", "C"]], name="Any"), False))
    assert result == {"added": 1, "updated": 1, "unchanged": 0, "removed": 0}
    error = app.fails("POST", base + "/upload", **upload(sheet([header, ["1", "X", "A"], ["1", "x", "B"], ["2", "Y"]]), True))
    assert "Row 3: matches the same as row 2" in error and "Row 4: Fill in at least one tag" in error
    assert [r["tags"]["t_account"] for r in app.ok("GET", base)] == ["B", "C"]


def test_same_rule_twice_is_refused(app):
    app.rule("flown", "mapping", {"c_nominal": "4001"}, {"t_tag": "A"})
    error = app.fails("POST", "/api/rules/flown/mapping", json={"match": {"c_nominal": " 4001 "}, "tags": {"t_tag": "B"}})
    assert "Line 1 already matches" in error


def test_rule_columns_can_be_changed_unless_in_use(app):
    app.rule("flown", "mapping", {"c_sub_nominal": "010"}, {"t_tag": "A"})
    assert "Sub Nominal is filled in on 1 line" in app.fails(
        "PUT", "/api/layout/flown/mapping", json=[{"col": "c_nominal", "op": "equals"}])
    app.ok("PUT", "/api/layout/flown/mapping", json=[{"col": "c_sub_nominal", "op": "equals"}, {"col": "c_journal_name", "op": "starts_with"}])
    app.rule("flown", "mapping", {"c_journal_name": "RA"}, {"t_tag": "B"})
    app.load("flown", gl([{"Nominal": "4001", "Journal Name": "RA 0111"}]))
    assert app.tags() == ["B"]
