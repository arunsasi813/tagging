import pytest

from app import similar

from .conftest import gl

NOV = {"period": "2026-11", "dataset": "flown"}


def descriptions(*texts, nominal="4001", **more):
    return [{"Nominal": nominal, "Description": t} | more for t in texts]


def grouped(app, percent, ignore_numbers=True, **more):
    return [(g["description"], len(g["ids"])) for g in app.ok("groups", **NOV, percent=percent, ignore_numbers=ignore_numbers, **more)["groups"]]


def test_what_is_compared():
    assert similar.clean("  Suspense   ITEM 5393 ") == "suspense item"
    assert similar.clean("Suspense ITEM 5393", ignore_numbers=False) == "suspense item 5393"
    assert similar.clean("REF 12/11/2026 INV0045") == "ref inv"
    assert similar.clean("12345") == "12345"  # nothing but numbers: compare those
    assert similar.clean(None) == ""


def test_the_percentage_decides_how_alike_a_group_is(app):
    app.load("flown", gl(descriptions("CARD FEE AMEX 1", "CARD FEE AMEX 2", "CARD FEE VISA 3", "HOTEL CREW LHR")))
    assert grouped(app, 100) == [("CARD FEE AMEX 1", 2), ("CARD FEE VISA 3", 1), ("HOTEL CREW LHR", 1)]
    assert grouped(app, 70) == [("CARD FEE AMEX 1", 3), ("HOTEL CREW LHR", 1)]
    assert len(grouped(app, 100, ignore_numbers=False)) == 4
    assert "from 50 to 100" in app.fails("groups", **NOV, percent=20, ignore_numbers=True)


def test_groups_follow_the_filters_and_hold_every_line_once(app):
    app.load("flown", gl(descriptions(*(f"ITEM {w} {i}" for w in ("ALPHA", "ALPHB", "ZEBRA CROSSING") for i in range(5)))))
    app.by_hand([2, 3], t_tag="Done")
    to_tag = [{"col": "status", "op": "not_equals", "value": "Tagged"}]
    found = app.ok("groups", **NOV, percent=85, ignore_numbers=True, filters=to_tag)
    assert sorted(i for g in found["groups"] for i in g["ids"]) == list(range(4, 17))
    assert [len(g["ids"]) for g in found["groups"]] == [8, 5] and found["lines"] == 13


@pytest.mark.parametrize("percent", [60, 85, 100])
def test_group_members_really_are_that_alike(percent):
    texts = {f"{a} {b}": 1 for a in ("card fee", "card fees", "hotel", "hostel crew", "crew") for b in ("amex", "visa", "lhr", "lgw jfk")}
    owner = similar.group_texts(texts, percent)
    assert set(owner) == set(texts)
    for text, (leader, score) in owner.items():
        assert score >= percent and owner[leader][0] == leader
        assert round(similar.fuzz.ratio(text, leader), 2) == round(score, 2)


def past_month(app):
    app.load("flown", gl(descriptions("SUSPENSE ITEM 1", "SUSPENSE ITEM 2", "SUSPENSE ITEM 3", "SUSPENSE ITEM 4", "FUEL CHARGE 9")), period="2026-10")
    for ids, tag in (([2, 3, 4], "Suspense"), ([5], "Other"), ([6], "Fuel")):
        app.ok("tag_lines", selection=app.select(ids, period="2026-10"), values={"t_tag": tag})


def test_suggestions_come_with_a_percentage_and_an_example(app):
    past_month(app)
    app.load("flown", gl(descriptions("SUSPENSE ITEM 77", "FUEL CHARGES", "SOMETHING ELSE ENTIRELY")))
    first, second, third = (r["suggestion"] for r in app.lines(suggest=True)["rows"])
    assert (first["tags"], first["percent"], first["alike"], first["agree"], first["of"]) == ({"t_tag": "Suspense"}, 75, 100, 3, 4)
    assert first["example"] == {"period": "2026-10", "row_no": 2, "nominal": "4001", "description": "SUSPENSE ITEM 1", "value": 100.0}
    assert second["tags"] == {"t_tag": "Fuel"} and 90 <= second["percent"] < 100
    assert third is None


def test_another_nominal_counts_for_less_and_the_minimum_is_a_setting(app):
    past_month(app)
    app.load("flown", gl(descriptions("FUEL CHARGE 1", nominal="4777")))
    assert app.lines(suggest=True)["rows"][0]["suggestion"]["percent"] == 85
    app.ok("save_options", changes={"suggest_percent": 95})
    assert app.lines(suggest=True)["rows"][0]["suggestion"] is None


def test_suggestions_learn_from_this_month_straight_away(app):
    app.load("flown", gl(descriptions("NEW THING 1", "NEW THING 2")))
    assert app.lines(suggest=True)["rows"][1]["suggestion"] is None
    app.by_hand([2], t_tag="Thing")
    assert app.lines(suggest=True)["rows"][1]["suggestion"]["tags"] == {"t_tag": "Thing"}


def test_accepting_suggestions_one_by_one_and_all_at_once(app):
    past_month(app)
    app.load("flown", gl(descriptions("SUSPENSE ITEM 5", "FUEL CHARGE 6", "FUEL CHARGE 7", "UNKNOWN")))
    assert app.ok("count_suggestions", selection=app.select(), percent=90) == {"lines": 2}
    app.ok("accept_suggestion", selection=app.select([2]), tags={"t_tag": "Suspense"})
    everything = app.select() | {"expected": 2}
    assert "instead of 9" in app.fails("accept_all_suggestions", selection=everything | {"expected": 9}, percent=90)
    assert app.ok("accept_all_suggestions", selection=everything, percent=90) == {"lines": 2}
    assert app.tags("flown", "t_tag", "tagged_by") == [
        ("Suspense", "Suggestion"), ("Fuel", "Suggestion"), ("Fuel", "Suggestion"), (None, None)]
    app.rule("flown", "Mapping", {"c_nominal": "4001"}, {"t_tag": "Rule"})
    app.ok("rerun", **NOV)
    assert app.tags() == ["Suspense", "Fuel", "Fuel", "Rule"]  # accepted tags are a person's choice


def test_a_suggestion_fits_the_tags_a_line_already_has(app):
    app.load("bs", gl(descriptions("ITEM 1", "ITEM 2", nominal="2101")), period="2026-10")
    tags = ("t_account", "t_primary_tag", "t_secondary_tag", "t_forward_sales", "t_md_report")
    for row, value in ((2, "A"), (3, "B")):
        app.ok("tag_lines", selection=app.select([row], "bs", "2026-10"), values=dict.fromkeys(tags, value))
    app.load("bs", gl(descriptions("ITEM 3", nominal="2101")))
    app.by_hand([2], "bs", t_account="B")
    suggestion = app.lines("bs", suggest=True)["rows"][0]["suggestion"]
    assert suggestion["tags"] == dict.fromkeys(tags, "B") and suggestion["percent"] == 100


def test_a_group_with_mixed_suggestions_is_marked_down(app):
    past_month(app)
    app.load("flown", gl(descriptions("FUEL CHARGE 1", "FUEL CHARGE 2", "FUEL CHARGE 3") + descriptions("FUEL CHARGE", nominal="9999")))
    group, = app.ok("groups", **NOV, percent=100, ignore_numbers=True)["groups"]
    assert group["suggestion"]["tags"] == {"t_tag": "Fuel"} and group["suggestion"]["percent"] == 96  # three at 100, one at 85


def test_searching_tagged_lines(app):
    past_month(app)
    app.load("flown", gl(descriptions("SUSPENSE ITEM 5", "FUEL CHARGE LHR")))
    app.by_hand([3], t_tag="Fuel")
    found = app.ok("search_tagged", dataset="flown", text="charge FUEL")
    assert [(r["period"], r["description"] if "description" in r else r["c_description"]) for r in found["rows"]] == [
        ("2026-11", "FUEL CHARGE LHR"), ("2026-10", "FUEL CHARGE 9")]
    assert found["tags_used"] == [{"lines": 2, "tags": {"t_tag": "Fuel"}}] and found["matched"] == 2
    close = app.ok("search_tagged", dataset="flown", text="fuel charge JFK")  # no line has all three words
    assert (close["matched"], close["words"], close["total"]) == (2, 3, 2)
    assert app.ok("search_tagged", dataset="flown", text="nothing-like-it")["rows"] == []
    assert app.ok("search_tagged", dataset="flown", text="4001")["total"] == 0
    assert app.ok("search_tagged", dataset="flown", text="4001", all_columns=True)["total"] == 6
    assert app.ok("search_tagged", dataset="flown")["total"] == 6  # nothing typed yet: the newest tagged lines


def test_the_search_window_gets_and_gives_back(app):
    app.ok("open_search", dataset="flown", text="FUEL")
    app.ok("use_tags", dataset="flown", tags={"t_tag": "Fuel"})
    assert app.windows == [("open_search", {"dataset": "flown", "text": "FUEL"}), ("use_tags", {"dataset": "flown", "tags": {"t_tag": "Fuel"}})]
