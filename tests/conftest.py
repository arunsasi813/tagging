import io

import pytest
import xlsxwriter
from fastapi.testclient import TestClient

from app import saver
from app.defaults import UPLOAD_COLUMNS

HEADERS = [name for name, _, _ in UPLOAD_COLUMNS]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TAGGING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(saver, "QUIET_SECONDS", 10_000)  # tests ask for the saved file themselves
    from app.main import app
    with TestClient(app, base_url="http://localhost") as c:
        yield c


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
    def __init__(self, client):
        self.c = client

    def ok(self, method, url, **kw):
        r = self.c.request(method, url, **kw)
        assert r.status_code == 200, r.text
        return r.json()

    def fails(self, method, url, **kw):
        r = self.c.request(method, url, **kw)
        assert r.status_code == 400, r.text
        return r.json()["error"] + " " + " ".join(r.json()["details"])

    def check(self, dataset, content):
        return self.ok("POST", "/api/uploads", data={"dataset": dataset}, files={"file": ("gl.xlsx", content)})

    def load(self, dataset, content, period="2026-11", **options):
        checked = self.check(dataset, content)
        new = [n["nominal"] for n in checked["nominals"]["new"]]
        body = {"dataset": dataset, "period": period, "add_nominals": new, "skip_blank_nominal": True} | options
        return self.ok("POST", f"/api/uploads/{checked['token']}/commit", json=body)

    def rule(self, dataset, kind, match, tags):
        return self.ok("POST", f"/api/rules/{dataset}/{kind}", json={"match": match, "tags": tags})["id"]

    def lines(self, dataset="flown", period="2026-11", **query):
        return self.ok("POST", "/api/lines", json={"dataset": dataset, "period": period, **query})

    def tags(self, dataset="flown", *keys, period="2026-11"):
        keys = keys or ("t_tag",)
        return [tuple(r[k] for k in keys) if len(keys) > 1 else r[keys[0]] for r in self.lines(dataset, period)["rows"]]


@pytest.fixture
def app(client):
    return App(client)
