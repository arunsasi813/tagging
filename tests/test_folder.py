"""The data folder on a shared drive: choosing it, one person at a time, and a connection that drops."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app import db, folder

from .conftest import App, gl

ROOT = Path(__file__).parent.parent
SOMEONE = """
import sys; from app import folder; from app.db import UserError
try: folder.open_folder(sys.argv[1])
except UserError as e: print(e.message); sys.exit(3)
print("open", flush=True); sys.stdin.readline(); folder.close()
"""


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """A PC where the .exe is started for the first time."""
    monkeypatch.delenv("TAGGING_DATA_DIR", raising=False)
    monkeypatch.setenv("TAGGING_SETTINGS_DIR", str(tmp_path / "this pc"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(db, "before_change", folder.check_still_ours)
    (tmp_path / "share").mkdir()
    yield App(tmp_path)
    folder.close()
    db.chosen = None


def someone_else(path):
    return subprocess.Popen([sys.executable, "-c", SOMEONE, str(path)], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)


def restart():
    folder.close()
    db.chosen = None


def test_the_first_start_asks_and_later_starts_remember(pc, tmp_path):
    assert pc.ok("start") == {"ready": False, "path": "", "fixed": False, "problem": None, "ui": {}}
    assert pc.ok("choose_folder") is None  # cancelled
    pc.picks = tmp_path / "share"
    assert pc.ok("choose_folder")["path"] == str(tmp_path / "share")
    pc.load("flown", gl([{"Nominal": "4001"}]))
    pc.ok("save_ui", state={"file": "bs"})
    restart()
    again = pc.ok("start")
    assert (again["ready"], again["path"], again["ui"]) == (True, str(tmp_path / "share"), {"file": "bs"})
    assert pc.lines()["total"] == 1


def test_a_folder_with_other_files_gets_a_folder_of_its_own_inside(pc, tmp_path):
    share = tmp_path / "share"
    (share / "Budget.xlsx").write_text("someone's work")
    pc.picks = share
    inside = str(share / "Month-end tagging data")
    assert pc.ok("choose_folder")["path"] == inside
    assert sorted(p.name for p in share.iterdir()) == ["Budget.xlsx", "Month-end tagging data"]
    restart()
    (tmp_path / "this pc" / folder.NAME / "settings.json").unlink()  # another PC, where the same folder is picked
    assert pc.ok("choose_folder")["path"] == inside


def test_the_second_person_is_told_who_has_it_open(pc, tmp_path):
    share = tmp_path / "share"
    other = someone_else(share)
    assert other.stdout.readline() == "open\n"
    who = json.loads((share / "in_use_by.json").read_text())
    pc.picks = share
    error = pc.fails("choose_folder")
    assert f"already open by {who['user']} on {who['computer']}, since" in error
    assert pc.ok("start")["path"] == ""  # a folder that did not open is not remembered
    other.communicate("\n")
    assert pc.ok("choose_folder")["ready"]
    late = someone_else(share)
    assert "already open by" in late.communicate()[0] and late.returncode == 3


def test_a_crash_does_not_keep_the_folder_locked(pc, tmp_path):
    other = someone_else(tmp_path / "share")
    other.stdout.readline()
    other.kill()
    other.wait()
    assert (tmp_path / "share" / "in_use_by.json").exists()
    pc.picks = tmp_path / "share"
    assert pc.ok("choose_folder")["ready"]


def test_when_the_connection_drops(pc, tmp_path, monkeypatch):
    share = tmp_path / "share"
    pc.picks = share
    pc.ok("choose_folder")
    pc.load("flown", gl([{"Nominal": "4001"}]))
    selection = pc.select([2])
    with monkeypatch.context() as network:
        network.setattr(db, "chosen", tmp_path / "not there" / "now")
        network.setitem(folder._open, "path", tmp_path / "not there" / "now")
        answer = pc.call("tag_lines", selection=selection, values={"t_tag": "X"})
        assert "cannot be reached" in answer["error"]
    pc.ok("tag_lines", selection=selection, values={"t_tag": "X"})

    # while it was away, someone else opened the folder
    (share / "in_use_by.json").write_text(json.dumps({"user": "Ana", "computer": "PC-7", "since": "2027-01-01T10:00:00", "session": "other"}))
    error = pc.fails("tag_lines", selection=selection, values={"t_tag": "Y"})
    assert "Ana on PC-7 opened this folder" in error and pc.tags() == ["X"]


def test_a_folder_that_is_gone_or_read_only_is_explained_at_the_start(pc, tmp_path, monkeypatch):
    pc.picks = tmp_path / "share"
    pc.ok("choose_folder")
    restart()
    shutil.rmtree(tmp_path / "share")
    (tmp_path / "share").write_text("in the way")  # the path can no longer be used as a folder
    start = pc.ok("start")
    assert not start["ready"] and "cannot be reached" in start["problem"] and start["path"] == str(tmp_path / "share")

    def refused(*_, **__):
        raise PermissionError
    monkeypatch.setattr(Path, "write_text", refused)
    (tmp_path / "share").unlink()
    assert "not allowed to save" in pc.ok("start")["problem"]


def test_moving_to_another_folder_leaves_the_first_one_alone(pc, tmp_path):
    pc.picks = tmp_path / "share"
    pc.ok("choose_folder")
    pc.load("flown", gl([{"Nominal": "4001"}]))
    pc.picks = tmp_path / "second"
    pc.ok("choose_folder")
    assert pc.ok("periods")["periods"] == []
    free = someone_else(tmp_path / "share")
    assert free.stdout.readline() == "open\n"  # the first folder is no longer in use
    free.communicate("\n")
