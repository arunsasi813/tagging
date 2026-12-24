"""The bridge between the HTML pages and Python.

The window gives the pages one object, `window.pywebview.api`, with one method: call(action, args).
The answer is always {"result": ...} or {"error": ..., "details": [...]}.
"""
import os
import shutil
import tempfile
import traceback
from pathlib import Path

from .actions import ACTIONS, SaveAs
from .db import UserError


class Bridge:
    # Only names without a leading underscore can be reached from the pages.
    def __init__(self, ask_where):
        self._ask_where = ask_where  # suggested file name -> chosen path, or None when cancelled

    def call(self, action, args=None):
        # pywebview copies these parameter names into the page's JavaScript, so a name that is special
        # there breaks the call. "arguments" did: every call arrived empty.
        try:
            result = ACTIONS[action](**(args or {}))
            return {"result": self._save(result) if isinstance(result, SaveAs) else result}
        except UserError as e:
            return {"error": e.message, "details": e.details}
        except Exception:
            traceback.print_exc()
            return {"error": "Something went wrong in the app. The start-up window behind it shows the details.", "details": []}

    def _save(self, file):
        """Ask where to keep a file and put it there. Returns the path, or None when cancelled."""
        chosen = self._ask_where(file.name)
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
        return str(target)
