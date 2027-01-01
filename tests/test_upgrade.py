"""A data folder made by version 1 (lines in the database, Excel copies) must open with nothing lost."""
import json
import sqlite3

from app import db, defaults, store

from .conftest import App, gl, sheet

V1 = """
CREATE TABLE columns(key TEXT PRIMARY KEY, name TEXT, dtype TEXT, required INTEGER, position INTEGER);
CREATE TABLE tag_columns(key TEXT PRIMARY KEY, dataset TEXT, name TEXT, required INTEGER, position INTEGER);
CREATE TABLE nominals(nominal TEXT PRIMARY KEY, dataset TEXT, added_at TEXT);
CREATE TABLE rule_layout(dataset TEXT, kind TEXT, col TEXT, op TEXT, position INTEGER);
CREATE TABLE rules(id INTEGER PRIMARY KEY, dataset TEXT, kind TEXT, line_no INTEGER, match TEXT, tags TEXT, active INTEGER, updated_at TEXT);
CREATE TABLE batches(id INTEGER PRIMARY KEY, dataset TEXT, period TEXT, filename TEXT, original_path TEXT, uploaded_at TEXT,
    line_count INTEGER, active INTEGER, changed_at TEXT, revision INTEGER, saved_revision INTEGER);
CREATE TABLE reports(id INTEGER PRIMARY KEY, name TEXT, definition TEXT);
CREATE TABLE activity(id INTEGER PRIMARY KEY, at TEXT, text TEXT);
"""


def version_1(folder):
    folder.mkdir()
    con = sqlite3.connect(folder / "tagging.db")
    con.executescript(V1)
    columns = [(db.column_key(n), n, t, int(r), i) for i, (n, t, r) in enumerate(defaults.UPLOAD_COLUMNS)]
    con.executemany("INSERT INTO columns VALUES(?,?,?,?,?)", columns)
    con.executemany("INSERT INTO tag_columns VALUES(?,?,?,1,?)", [(k, d, n, i) for i, (k, d, n) in enumerate(defaults.TAG_COLUMNS)])
    tags = [k for t, _, _ in defaults.TAG_COLUMNS for k in (t, db.source_key(t))]
    con.execute("CREATE TABLE lines(id INTEGER PRIMARY KEY, batch_id INTEGER, row_no INTEGER, mapping_rule_id INTEGER, starts_rule_id INTEGER, "
                + ", ".join([c[0] for c in columns] + tags) + ")")
    for d in defaults.DATASETS:
        for kind, cols in (("mapping", [("c_nominal", "equals")]), ("starts_with", [("c_description", "starts_with")])):
            con.executemany("INSERT INTO rule_layout VALUES(?,?,?,?,?)", [(d, kind, c, op, i) for i, (c, op) in enumerate(cols)])
    con.execute("INSERT INTO rules VALUES(7,'flown','mapping',1,?,?,1,'x')", (json.dumps({"c_nominal": "4001"}), json.dumps({"t_tag": "Pax"})))
    con.execute("INSERT INTO rules VALUES(8,'flown','starts_with',1,?,?,1,'x')", (json.dumps({"c_description": "FUEL"}), json.dumps({"t_tag": "Fuel"})))
    con.execute("INSERT INTO nominals VALUES('4001','flown','x')")
    con.executemany("INSERT INTO batches VALUES(?,?,?,?,?,?,?,?,?,?,?)", [
        (1, "flown", "2026-11", "old.xlsx", "periods/2026-11/originals/old.xlsx", "2026-12-01T10:00:00", 1, 0, "x", 1, 1),
        (2, "flown", "2026-11", "new.xlsx", "periods/2026-11/originals/new.xlsx", "2026-12-02T10:00:00", 3, 1, "x", 4, 4)])
    con.executemany(
        "INSERT INTO lines(batch_id, row_no, c_nominal, c_description, c_accounted_value_sum, c_gl_date, c_input_date, t_tag, s_tag) VALUES(?,?,?,?,?,?,?,?,?)", [
            (1, 2, "4001", "REPLACED", 1.0, "2026-11-01", None, "Pax", "mapping"),
            (2, 2, "4001", "SALE", 10.5, "2026-11-01", "2026-11-01 09:30:00", "Pax", "mapping"),
            (2, 3, "4002", "FUEL 9", -2, "2026-11-30", None, "Fuel", "starts_with"),
            (2, 5, "4003", None, None, None, None, "Mine", "manual")])
    con.execute("PRAGMA user_version = 1")
    con.commit()
    con.close()
    files = folder / "periods" / "2026-11"
    (files / "originals").mkdir(parents=True)
    (files / "originals" / "new.xlsx").write_bytes(b"as uploaded")
    (files / "Flown_2026-11_tagged.xlsx").write_bytes(b"excel copy")
    (folder / "staging").mkdir()


def test_upgrade_keeps_everything(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    monkeypatch.setenv("TAGGING_DATA_DIR", str(folder))
    version_1(folder)
    before = (folder / "tagging.db").read_bytes()
    db.init()
    db.init()  # opening again changes nothing
    app = App(tmp_path)

    keys = ("row_no", "c_nominal", "c_description", "c_accounted_value_sum", "c_gl_date", "c_input_date", "t_tag", "tagged_by")
    assert [tuple(r[k] for k in keys) for r in app.lines()["rows"]] == [
        (2, "4001", "SALE", 10.5, "2026-11-01", "2026-11-01 09:30:00", "Pax", "Mapping"),
        (3, "4002", "FUEL 9", -2, "2026-11-30", None, "Fuel", "Starts"),
        (5, "4003", None, None, None, None, "Mine", "Manual")]
    assert app.ok("test_run", period="2026-11", dataset="flown")["difference_count"] == 0  # the rules came along
    assert [(u["filename"], u["state"]) for u in app.ok("history")["uploads"]] == [("new.xlsx", "active"), ("old.xlsx", "replaced")]
    saved = app.ok("save_upload", batch_id=2, tagged=False)
    assert open(saved, "rb").read() == b"as uploaded"
    assert app.saved("save_upload", batch_id=1, tagged=True)["J2"].value == "REPLACED"

    assert (folder / "tagging_before_parquet.db").read_bytes() == before
    assert (folder / "periods" / "2026-11" / "old Excel copies" / "Flown_2026-11_tagged.xlsx").exists()


def test_an_interrupted_upgrade_starts_again(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    monkeypatch.setenv("TAGGING_DATA_DIR", str(folder))
    version_1(folder)
    (folder / "tagging.db.new").write_bytes(b"half finished")
    db.init()
    assert App(tmp_path).lines()["total"] == 3


def before_version_5(con):
    con.execute("ALTER TABLE steps DROP COLUMN kind")
    con.execute("ALTER TABLE batches DROP COLUMN tags_path")
    con.execute("ALTER TABLE batches DROP COLUMN summary")


def version_2(tmp_path, monkeypatch):
    """A folder as the second version left it: two guessed steps per file, and the year kept as text."""
    monkeypatch.setenv("TAGGING_DATA_DIR", str(tmp_path / "data"))
    db.init()
    guessed = [("Mapping", ["c_nominal", "c_sub_nominal", "c_analysis_key"]), ("Starts with", ["c_nominal", "c_description"])]
    with db.transaction() as con:
        con.execute("DELETE FROM steps")
        con.execute("ALTER TABLE steps DROP COLUMN role")
        before_version_5(con)
        con.execute("UPDATE columns SET dtype = 'text' WHERE key = 'c_financial_year'")
        for dataset in ("flown", "bs"):
            for position, (name, cols) in enumerate(guessed):
                columns = [{"col": c, "op": "starts_with" if c == "c_description" else "equals"} for c in cols]
                con.execute("INSERT INTO steps(dataset, position, name, columns) VALUES(?,?,?,?)", (dataset, position, name, json.dumps(columns)))
        con.execute("PRAGMA user_version = 2")


def steps(app):
    return {d: [(s["name"], s["role"], [c["col"] for c in s["columns"]]) for s in found] for d, found in app.ok("meta")["steps"].items()}


def rule(con, step_id, match, tags):
    con.execute("INSERT INTO rules(step_id, line_no, match, tags, updated_at) VALUES(?,1,?,?,'x')", (step_id, json.dumps(match), json.dumps(tags)))


def test_unused_guesses_make_way_for_the_real_rule_files(tmp_path, monkeypatch):
    version_2(tmp_path, monkeypatch)
    db.init()
    assert steps(App(tmp_path)) == {
        "flown": [("Starts", "starts", ["c_description"])],
        "bs": [("Mapping", "mapping", ["c_nominal", "c_sub_nominal"]), ("Starts", "starts", ["c_description"])]}


def test_rules_already_made_keep_working(tmp_path, monkeypatch):
    version_2(tmp_path, monkeypatch)
    with db.transaction() as con:
        rule(con, 1, {"c_nominal": "4001"}, {"t_tag": "Pax"})
        rule(con, 3, {"c_nominal": "2101", "c_analysis_key": "FWD"}, {"t_account": "A"})
    db.init()
    app = App(tmp_path)
    assert steps(app) == {
        "flown": [("Mapping", None, ["c_nominal", "c_sub_nominal", "c_analysis_key"]), ("Starts", "starts", ["c_description"])],
        "bs": [("Mapping", "mapping", ["c_nominal", "c_sub_nominal", "c_analysis_key"]), ("Starts", "starts", ["c_description"])]}
    app.load("flown", gl([{"Nominal": "4001", "Financial Year": 2026}]))
    assert app.tags("flown", "t_tag", "c_financial_year") == [("Pax", 2026)]
    content = sheet([["Nominal", "Sub", "Account"], ["2101", "000", "B"]])  # the real file has no Analysis Key
    result = app.ok("upload_rules", step_id=3, token=app.send(content), replace=False)
    assert result["loaded"][0]["added"] == 1


def version_3(app, *texts, op="starts_with"):
    """Rules as the third version kept them: the step said "starts with" or "contains", not the text."""
    with db.transaction() as con:
        con.execute("DELETE FROM rules")
        con.execute("UPDATE steps SET name = 'Starts with', columns = ? WHERE role = 'starts'",
                    (json.dumps([{"col": "c_description", "op": op, "label": "Text"}]),))
        for text in texts:
            rule(con, app_step(con), {"c_description": text}, {"t_primary_tag": text})
        before_version_5(con)
        con.execute("PRAGMA user_version = 3")
    db.init()
    return [r["match"]["c_description"] for r in app.ok("get_rules", step_id=app.step("bs", "Starts"))]


def app_step(con):
    return con.execute("SELECT id FROM steps WHERE dataset = 'bs' AND role = 'starts'").fetchone()[0]


def test_texts_without_signs_keep_finding_the_same_lines(app):
    assert version_3(app, "FUEL", "TAX GB") == ["FUEL%", "TAX GB%"]
    assert version_3(app, "FUEL", op="contains") == ["%FUEL%"]
    assert app.ok("meta")["steps"]["bs"][1]["columns"] == [{"col": "c_description", "op": "pattern", "label": "Text", "name": "Description"}]


def test_texts_from_a_file_that_uses_the_signs_stay_as_they_are(app):
    assert version_3(app, "FUEL", "TAX%", "%GB") == ["FUEL", "TAX%", "%GB"]


def test_a_folder_of_version_4_opens_with_its_tags_as_they_were(app, tmp_path):
    app.load("flown", gl([{"Nominal": "4001", "Description": "FEE"}, {"Nominal": "4001", "Description": "FUEL"}]))
    app.by_hand([2], t_tag="Fee")
    with db.transaction() as con:  # version 4 had the changed tags in the same file as the lines
        batch = db.active_batch(con, "flown", "2026-11")
        store.write(store.path_of(batch), store.load(batch))
        before_version_5(con)
        con.execute("PRAGMA user_version = 4")
    store.forget()
    db.init()
    assert app.tags("flown", "t_tag", "tagged_by") == [("Fee", "Manual"), (None, None)]
    assert all(s["kind"] == "rules" for s in app.ok("meta")["steps"]["flown"])
    app.by_hand([3], t_tag="Fuel")
    assert app.tags() == ["Fee", "Fuel"]
