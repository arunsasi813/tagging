"""Where messages go. Started from its source code the app has a start-up window to print in; the .exe has a log file."""
import ctypes
import sys

from .folder import NAME, settings_dir

LARGEST = 1_000_000


def _path():
    return settings_dir() / "log.txt"


def begin():
    """The .exe has nowhere to print, so send it all to the log file."""
    if not getattr(sys, "frozen", False) and sys.stdout is not None:
        return
    _path().parent.mkdir(parents=True, exist_ok=True)
    if _path().exists() and _path().stat().st_size > LARGEST:
        _path().unlink()
    sys.stdout = sys.stderr = open(_path(), "a", encoding="utf-8", buffering=1)


def where():
    return f"The details are in {_path()}." if getattr(sys, "frozen", False) else "The start-up window behind it shows the details."


def stop(message):
    """End the app with a message that is seen even when there is no start-up window."""
    print(f"\n  {message}\n", flush=True)
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, message, NAME, 0x10)
    sys.exit(1)
