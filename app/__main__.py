"""Start the app in its own window: python -m app"""
import mimetypes
import os
import sys

import webview
import webview.errors

from . import __version__, db, folder, log, uploads
from .bridge import Bridge
from .desk import TITLE, Desk


def take_splash_away():
    try:
        import pyi_splash  # only exists inside the .exe
    except ImportError:
        return
    pyi_splash.close()


def main():
    log.begin()
    print(f"\n  {db.now()}  {TITLE} {__version__} is starting.\n  Leave this window open while you use the app.\n", flush=True)
    db.before_change = folder.check_still_ours

    # Some Windows PCs have .js registered as plain text, and pages refuse scripts served that way.
    mimetypes.add_type("text/javascript", ".js")
    if os.environ.get("TAGGING_DEBUG_PORT"):  # lets windows/check.py look into the windows
        webview.settings["REMOTE_DEBUGGING_PORT"] = int(os.environ["TAGGING_DEBUG_PORT"])
    desk = Desk()
    desk.open_main(Bridge(desk))  # the page's first call (actions.start) opens the data folder
    desk.main.events.shown += take_splash_away
    try:
        webview.start(gui="qt" if sys.platform == "linux" else None)
    except webview.errors.WebViewException as e:
        log.stop(f"The window could not be opened: {e}")

    # The windows are closed. Let a save that is under way finish first.
    with db.write_lock:
        folder.close()
    uploads.clear_staging()
    sys.stdout.flush()
    os._exit(0)  # a call that was still waiting for the closed window must not keep the app alive


if __name__ == "__main__":
    main()
