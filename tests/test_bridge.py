import inspect
import re
import shutil
from pathlib import Path

from app import uploads
from app.actions import ACTIONS
from app.bridge import Bridge

from .conftest import gl

PAGES = Path(__file__).parent.parent / "app" / "static"
NOV = {"period": "2026-11", "dataset": "flown"}


def test_pages_and_python_agree_on_the_actions():
    js = "".join(p.read_text("utf-8") for p in PAGES.rglob("*.js"))
    called = set(re.findall(r'\bapi\("(\w+)"', js)) | set(re.findall(r'saveButton\((?:\[.*?\]|"[^"]*"), "(\w+)"', js))
    assert called == set(ACTIONS)


def test_bridge_parameters_are_safe_names_in_javascript():
    assert not {"arguments", "eval", "this"} & set(inspect.signature(Bridge.call).parameters)


def test_a_file_arrives_whole_whatever_its_pieces(app):
    content = gl([{"Nominal": "4001"}] * 50)
    token = app.send(content, piece=777)
    assert uploads.staged_file(token)[0].read_bytes() == content
    assert "not an .xlsx file" in app.fails("receive", name="report.pdf", data="")


def test_cancelling_the_save_window_saves_nothing(app, tmp_path):
    app.load("flown", gl([{"Nominal": "4001"}]))
    app.save_as = lambda name: None
    assert app.ok("save_tagged", **NOV) is None
    assert not list(tmp_path.glob("*.xlsx")) and app.ok("history")["generated"] == []


def test_saving_adds_the_file_ending_and_explains_a_locked_file(app, tmp_path, monkeypatch):
    app.load("flown", gl([{"Nominal": "4001"}]))
    app.save_as = lambda name: tmp_path / "Nov. close"
    assert app.ok("save_tagged", **NOV) == str(tmp_path / "Nov. close.xlsx")

    def locked(*_):
        raise PermissionError
    monkeypatch.setattr(shutil, "copyfile", locked)
    assert "Nov. close.xlsx could not be saved. If it is open in Excel" in app.fails("save_tagged", **NOV)


def test_an_unexpected_failure_is_reported_not_lost(app, capsys):
    assert "Something went wrong" in app.call("lines", dataset="flown")["error"]
    assert "Traceback" in capsys.readouterr().err
