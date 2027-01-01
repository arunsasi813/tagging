"""The data folder: choosing it, opening it, and making sure one person uses it at a time.

The folder can be on a shared drive. Each PC remembers which folder it uses, and what was last on screen,
in its own settings file.
"""
import getpass
import json
import os
import platform
import sqlite3
import sys
import threading
import uuid
from pathlib import Path

from . import db
from .db import UserError

NAME = "Month-end tagging"
_lock = threading.RLock()
_session = uuid.uuid4().hex
_open = {"path": None, "hold": None}


# ---------------------------------------------------------------- what this PC remembers

def settings_dir() -> Path:
    base = os.environ.get("TAGGING_SETTINGS_DIR") or os.environ.get("APPDATA")
    return Path(base) / NAME if base else Path.home() / ".config" / NAME


def remembered() -> dict:
    try:
        return json.loads((settings_dir() / "settings.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def remember(**changes):
    with _lock:
        settings_dir().mkdir(parents=True, exist_ok=True)
        fresh = settings_dir() / "settings.json.new"
        fresh.write_text(json.dumps(remembered() | changes, indent=1), "utf-8")
        os.replace(fresh, settings_dir() / "settings.json")


def expected() -> Path | None:
    """The folder to open at the start, or None when it still has to be chosen."""
    if os.environ.get("TAGGING_DATA_DIR"):
        return Path(os.environ["TAGGING_DATA_DIR"]).absolute()
    if remembered().get("folder"):
        return Path(remembered()["folder"])
    # Run from its source code, the app has a natural place for its data. The .exe does not.
    return None if getattr(sys, "frozen", False) else db.ROOT / "data"


# ---------------------------------------------------------------- opening

def state() -> dict:
    return {"ready": _open["path"] is not None, "path": str(_open["path"] or expected() or ""),
            "fixed": bool(os.environ.get("TAGGING_DATA_DIR"))}


def open_folder(path):
    """Open a data folder, making it if it is new. Raises UserError with the reason when that is not possible."""
    path = Path(path)
    with _lock:
        if _open["path"] == path:
            return
        _check_access(path)
        hold = _hold(path)
        before, db.chosen = db.chosen, path
        try:
            db.init()
        except BaseException:
            db.chosen = before
            hold.close()
            raise
        close()
        _open.update(path=path, hold=hold)
        _sign(path)


def choose(picked):
    """Use the folder a person picked. Other things already in it stay apart from the app's files."""
    picked = Path(picked)
    _check_access(picked)
    other_files = any(not f.name.startswith((".", "~", "in_use", "Thumbs.db", "desktop.ini")) for f in picked.iterdir())
    if other_files and not (picked / "tagging.db").exists():
        picked = picked / f"{NAME} data"
    open_folder(picked)
    remember(folder=str(picked))


def close():
    """Let go of the folder, so someone else can open it."""
    with _lock:
        if _open["hold"]:
            try:
                if _ours(_open["path"]):
                    (_open["path"] / "in_use_by.json").unlink(missing_ok=True)
            except OSError:
                pass  # the network is gone; the next person's note replaces this one
            _open["hold"].close()
        _open.update(path=None, hold=None)


def _check_access(path):
    try:
        path.mkdir(parents=True, exist_ok=True)
        test = path / f"~access_{_session}"
        test.write_text("")
        test.unlink()
    except PermissionError:
        raise UserError(f"You are not allowed to save in {path}. Ask for write access to it, or choose another folder.") from None
    except OSError:
        raise UserError(f"The folder cannot be reached: {path}. Check the network or VPN and try again.") from None


def _hold(path):
    """Take the folder's lock. The system lets go of it by itself when the app or the PC stops."""
    hold = sqlite3.connect(path / "in_use.lock", timeout=1, isolation_level=None, check_same_thread=False)
    try:
        hold.execute("BEGIN EXCLUSIVE")
        return hold
    except sqlite3.OperationalError:
        hold.close()
        who = _signed(path)
        by = f" by {who['user']} on {who['computer']}, since {who['since'].replace('T', ' ')[:16]}" if who else ""
        raise UserError(f"The folder is already open{by}. One person can use it at a time: {path}") from None


def _sign(path):
    """Say who has the folder open, for the next person who tries."""
    try:
        user = getpass.getuser()
    except Exception:  # some accounts have no name to give
        user = "someone"
    note = {"user": user, "computer": platform.node() or "another computer", "since": db.now(), "session": _session}
    (path / "in_use_by.json").write_text(json.dumps(note), "utf-8")


def _signed(path):
    try:
        return json.loads((path / "in_use_by.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _ours(path):
    who = _signed(path)
    return bool(who) and who.get("session") == _session


def check_still_ours():
    """Before every change. When the network drops, the lock goes too, and someone else may have opened the folder."""
    path = _open["path"]
    if path is None or _ours(path):
        return
    who = _signed(path)
    if who:
        raise UserError(f"{who['user']} on {who['computer']} opened this folder while your connection was lost. "
                        "Nothing was saved. Close the app and open it again when they are done.")
    if reachable():
        _sign(path)  # the note was deleted by hand: the lock is still ours


def reachable():
    try:
        return _open["path"] is None or (_open["path"] / "tagging.db").exists()
    except OSError:
        return False
