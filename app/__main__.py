"""Start the app in its own window: python -m app"""
import mimetypes
import os
import sqlite3
import sys
from pathlib import Path

import webview
import webview.errors

from . import db, saver, uploads
from .bridge import Bridge

TITLE = "Month-end tagging"
PAGE = Path(__file__).parent / "static" / "index.html"


def hold_data_folder():
    """Make sure one copy of the app uses the data folder at a time. The lock goes when the app ends, even in a crash."""
    db.data_dir().mkdir(parents=True, exist_ok=True)
    lock = sqlite3.connect(db.data_dir() / "in_use.lock", timeout=0, isolation_level=None)
    try:
        lock.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        sys.exit(f"\n  {TITLE} is already open with this data folder: {db.data_dir()}\n  Close the other window first.\n")
    return lock


def ask_where(name):
    downloads = Path.home() / "Downloads"
    chosen = webview.windows[0].create_file_dialog(
        webview.FileDialog.SAVE, directory=str(downloads if downloads.exists() else Path.home()),
        save_filename=name, file_types=("Excel workbook (*.xlsx)",))
    return chosen if isinstance(chosen, str) or not chosen else chosen[0]


def main():
    lock = hold_data_folder()
    db.init()
    uploads.clear_staging()
    keeper = saver.FolderSaver()
    keeper.start()
    print(f"\n  {TITLE} is starting.\n  Data folder: {db.data_dir()}\n  Leave this window open while you use the app.\n", flush=True)

    # Some Windows PCs have .js registered as plain text, and pages refuse scripts served that way.
    mimetypes.add_type("text/javascript", ".js")
    webview.create_window(TITLE, str(PAGE), js_api=Bridge(ask_where), width=1360, height=880, min_size=(800, 560),
                          text_select=True, zoomable=True, background_color="#F2F5F7")
    try:
        webview.start(gui="qt" if sys.platform == "linux" else None)
    except webview.errors.WebViewException as e:
        sys.exit(f"\n  The window could not be opened: {e}\n  The lines above show the reason.\n")

    # The window is closed. Let a save that is under way finish, then bring the Excel copies up to date.
    keeper.stopping.set()
    print("  Saving the tagged copies in the data folder…", flush=True)
    with db.transaction():
        pass
    saver.save_all_due(quiet_seconds=0)
    lock.close()
    sys.stdout.flush()
    os._exit(0)  # a call that was still waiting for the closed window must not keep the app alive


if __name__ == "__main__":
    main()
