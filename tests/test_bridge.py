import inspect
import re
import shutil
import subprocess
import sys
from pathlib import Path

from app.actions import ACTIONS
from app.bridge import Bridge

from .conftest import gl

PAGES = Path(__file__).parent.parent / "app" / "static"
NOV = {"period": "2026-11", "dataset": "flown"}


def test_pages_and_python_agree_on_the_actions():
    js = "".join(p.read_text("utf-8") for p in PAGES.rglob("*.js"))
    called = set(re.findall(r'\bapi\("(\w+)"', js)) | set(re.findall(r'saveButton\("[^"]+", "(\w+)"', js))
    assert called == set(ACTIONS)


def test_bridge_parameters_are_safe_names_in_javascript():
    assert not {"arguments", "eval", "this"} & set(inspect.signature(Bridge.call).parameters)


def test_a_file_arrives_whole_whatever_its_pieces(app, tmp_path):
    content = gl([{"Nominal": "4001"}] * 50)
    app.ok("check_upload", token=app.send(content, piece=777), dataset="flown")
    app.load("flown", content)
    assert Path(app.ok("save_original", **NOV)).read_bytes() == content
    assert "not an .xlsx file" in app.fails("receive", name="report.pdf", data="")


def test_cancelling_the_save_window_saves_nothing(app, tmp_path):
    app.load("flown", gl([{"Nominal": "4001"}]))
    app.save_as = lambda name: None
    assert app.ok("save_tagged", **NOV) is None
    assert not list(tmp_path.glob("*.xlsx"))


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


def test_remembers_what_was_on_screen(app):
    assert app.ok("meta")["ui"] == {}
    app.ok("save_ui", state={"file": "bs", "columns_bs": ["c_nominal"]})
    assert app.ok("meta")["ui"] == {"file": "bs", "columns_bs": ["c_nominal"]}


def test_only_one_copy_can_use_a_data_folder(app):
    code = "from app.__main__ import hold_data_folder as hold; lock = hold(); import subprocess, sys; sys.exit(subprocess.call(sys.argv[1:]))"
    second = [sys.executable, "-c", "from app.__main__ import hold_data_folder as hold; hold()"]
    root = Path(__file__).parent.parent
    both = subprocess.run([sys.executable, "-c", code, *second], cwd=root, capture_output=True, text=True)
    assert both.returncode == 1 and "already open" in both.stderr
    assert subprocess.run(second, cwd=root).returncode == 0  # free again once the first has ended
