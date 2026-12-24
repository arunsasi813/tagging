"""Start the app in its own window: python -m app"""
import mimetypes
import os
import sqlite3
import sys

import webview
import webview.errors

from . import db, uploads
from .bridge import Bridge
from .desk import TITLE, Desk


def hold_data_folder():
    """Make sure one copy of the app uses the data folder at a time. The lock goes when the app ends, even in a crash."""
    db.data_dir().mkdir(parents=True, exist_ok=True)
    lock = sqlite3.connect(db.data_dir() / "in_use.lock", timeout=0, isolation_level=None)
    try:
        lock.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        sys.exit(f"\n  {TITLE} is already open with this data folder: {db.data_dir()}\n  Close the other window first.\n")
    return lock


def main():
    lock = hold_data_folder()
    try:
        db.init()
    except db.UserError as e:
        sys.exit(f"\n  {e.message}\n")
    uploads.clear_staging()
    print(f"\n  {TITLE} is starting.\n  Data folder: {db.data_dir()}\n  Leave this window open while you use the app.\n", flush=True)

    # Some Windows PCs have .js registered as plain text, and pages refuse scripts served that way.
    mimetypes.add_type("text/javascript", ".js")
    desk = Desk()
    desk.open_main(Bridge(desk))
    try:
        webview.start(gui="qt" if sys.platform == "linux" else None)
    except webview.errors.WebViewException as e:
        sys.exit(f"\n  The window could not be opened: {e}\n  The lines above show the reason.\n")

    # The windows are closed. Let a save that is under way finish first.
    with db.transaction():
        pass
    lock.close()
    sys.stdout.flush()
    os._exit(0)  # a call that was still waiting for the closed window must not keep the app alive


if __name__ == "__main__":
    main()
