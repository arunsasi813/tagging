"""The bridge between the HTML pages and Python.

The window gives the pages one object, `window.pywebview.api`, with one method: call(action, args).
The answer is always {"result": ...} or {"error": ..., "details": [...]}.
"""
import os
import shutil
import sqlite3
import tempfile
import traceback
from pathlib import Path

from . import folder, log
from .actions import ACTIONS, SaveAs, Window
from .db import UserError


class Bridge:
    # Only names without a leading underscore can be reached from the pages.
    def __init__(self, desk):
        self._desk = desk  # the app's windows, see desk.py

    def call(self, action, args=None):
        # pywebview copies these parameter names into the page's JavaScript, so a name that is special
        # there breaks the call. "arguments" did: every call arrived empty.
        try:
            result = ACTIONS[action](**(args or {}))
            if isinstance(result, SaveAs):
                result = self._save(result)
            elif isinstance(result, Window):
                result = getattr(self._desk, result.do)(**result.args)
            return {"result": result}
        except UserError as e:
            return {"error": e.message, "details": e.details}
        except Exception as e:
            traceback.print_exc()
            if isinstance(e, (OSError, sqlite3.Error)) and not folder.reachable():
                return {"error": "The data folder cannot be reached. Check the network or VPN, then do this again: "
                                 "it may not have been saved.", "details": []}
            return {"error": f"Something went wrong in the app. {log.where()}", "details": []}

    def _save(self, file):
        """Ask where to put a file, write it there, and add it to the history. Returns the path, or None when cancelled."""
        chosen = self._desk.ask_where(file.name)
        if not chosen:
            return None
        target = Path(chosen)
        if target.suffix.lower() not in (".xlsx", ".xlsm"):
            target = target.with_name(target.name + ".xlsx")
        handle, made = tempfile.mkstemp(suffix=".xlsx")
        os.close(handle)  # Windows cannot rewrite or delete a file that is still open
        try:
            file.write(Path(made))
            shutil.copyfile(made, target)
        except PermissionError:
            raise UserError(f"{target.name} could not be saved. If it is open in Excel, close it and try again; "
                            "otherwise choose another folder.") from None
        finally:
            Path(made).unlink(missing_ok=True)
        if file.keep:
            file.keep()
        return str(target)
