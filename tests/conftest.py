import base64
import io
import json

import openpyxl
import pytest
import xlsxwriter

from app import db, folder
from app.bridge import Bridge
from app.defaults import UPLOAD_COLUMNS

HEADERS = [name for name, _, _ in UPLOAD_COLUMNS]


def sheet(rows, name="ReportOutput"):
    """An .xlsx holding exactly these rows."""
    buffer = io.BytesIO()
    book = xlsxwriter.Workbook(buffer)
    page = book.add_worksheet(name)
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if v is not None:
                page.write_string(r, c, v) if isinstance(v, str) else page.write(r, c, v)
    book.close()
    return buffer.getvalue()


def gl(lines, headers=HEADERS, extra=(), **kw):
    """A GL extract. Each line is a dict of the columns that matter to the test."""
    base = {"Accounted Value SUM": 100.0, "Gl Date": "15-NOV-2026", "Description": "X"}
    all_headers = [*headers, *extra]
    return sheet([all_headers] + [[(base | line).get(h) for h in all_headers] for line in lines], **kw)


class App:
    """Uses the app the way the pages do: through the bridge, with plain JSON both ways."""

    def __init__(self, folder):
        self.folder = folder
        self.save_as = lambda name: folder / name  # stands in for the Save as window
        self.picks = None                          # what the person picks in the folder window
        self.windows = []                          # what the other windows were asked to do
        self.bridge = Bridge(self)

    def ask_where(self, name):
        return self.save_as(name)

    def open_search(self, **request):
        self.windows.append(("open_search", request))

    def choose_folder(self):
        if self.picks is None:
            return None
        folder.choose(self.picks)
        return folder.state()

    def lines_changed(self, **change):
        self.windows.append(("lines_changed", change))

    def use_tags(self, **found):
        self.windows.append(("use_tags", found))

    def call(self, action, **arguments):
        return json.loads(json.dumps(self.bridge.call(action, json.loads(json.dumps(arguments)))))

    def ok(self, action, **arguments):
        answer = self.call(action, **arguments)
        assert "error" not in answer, answer
        return answer["result"]

    def fails(self, action, **arguments):
        answer = self.call(action, **arguments)
        assert "error" in answer, answer
        assert "Something went wrong" not in answer["error"]
        return " ".join([answer["error"], *answer["details"]])

    def send(self, content, name="gl.xlsx", piece=5000):
        token = None
        for at in range(0, len(content), piece):
            token = self.ok("receive", name=name, data=base64.b64encode(content[at:at + piece]).decode(), token=token)
        return token

    def check(self, dataset, content):
        return self.ok("check_upload", token=self.send(content), dataset=dataset)

    def load(self, dataset, content, period="2026-11", run=True, **options):
        """Upload a file and run the auto tagging steps on it, unless `run` is off."""
        checked = self.check(dataset, content)
        new = [n["nominal"] for n in checked["nominals"]["new"]]
        saved = self.ok("commit_upload", token=checked["token"], **{
            "dataset": dataset, "period": period, "add_nominals": new, "skip_blank_nominal": True} | options)
        return saved | self.ok("auto_tag", dataset=dataset, period=period) if run else saved

    def step(self, dataset, name):
        steps = {s["name"]: s["id"] for s in self.ok("meta")["steps"][dataset]}
        if name not in steps and (dataset, name) == ("flown", "Mapping"):
            # Only BS has a Mapping file. Tests that want the same for Flown get a step of their own, placed first.
            columns = [{"col": c, "op": "equals"} for c in ("c_nominal", "c_sub_nominal", "c_analysis_key")]
            steps[name] = self.ok("save_step", dataset=dataset, name=name, columns=columns)
            self.ok("order_steps", dataset=dataset, ids=[steps[name], *(i for n, i in steps.items() if n != name)])
        return steps[name]

    def rule(self, dataset, step, match, tags):
        return self.ok("save_rule", step_id=self.step(dataset, step), match=match, tags=tags)

    def select(self, ids=None, dataset="flown", period="2026-11", **more):
        """What the page sends along with an action on selected lines."""
        now = self.lines(dataset, period, filters=more.get("filters", []))
        return {"dataset": dataset, "period": period, "batch": now["batch"], "ids": ids,
                "expected": now["total"] if ids is None else len(ids)} | more

    def by_hand(self, ids, dataset="flown", **values):
        return self.ok("tag_lines", selection=self.select(ids, dataset), values=values)

    def lines(self, dataset="flown", period="2026-11", **query):
        return self.ok("lines", dataset=dataset, period=period, **query)

    def tags(self, dataset="flown", *keys, period="2026-11"):
        keys = keys or ("t_tag",)
        return [tuple(r[k] for k in keys) if len(keys) > 1 else r[keys[0]] for r in self.lines(dataset, period)["rows"]]

    def saved(self, action, **arguments):
        """Save a file and open it: returns its first sheet."""
        return openpyxl.load_workbook(self.ok(action, **arguments)).worksheets[0]


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("TAGGING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAGGING_SETTINGS_DIR", str(tmp_path / "this pc"))
    monkeypatch.setattr(db, "before_change", folder.check_still_ours)
    app = App(tmp_path)
    assert app.ok("start")["ready"]
    yield app
    folder.close()
    db.chosen = None
