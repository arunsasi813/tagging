"""The app's windows: the main one, the search window beside it, and the Save as window."""
import json
import sys
from pathlib import Path
from urllib.parse import quote

import webview

from . import folder

TITLE = folder.NAME
PAGES = Path(__file__).parent / "static"


class Desk:
    """What the bridge can ask of the windows. Every method can be called from any thread."""

    def __init__(self):
        self.main = self.search = None
        self._pinned = True

    def open_main(self, bridge):
        self._bridge = bridge
        self.main = webview.create_window(
            TITLE, str(PAGES / "index.html"), js_api=bridge, min_size=(900, 600), **self._size(),
            text_select=True, zoomable=True, background_color="#F6F7F9")
        self.main.events.closed += self._main_closed

    def _size(self):
        """A comfortable size, or the whole screen when that does not fit (a small or zoomed-in one)."""
        width, height = 1440, 900
        if sys.platform != "win32":
            return {"width": width, "height": height}
        screen = webview.screens[0]
        fits = screen.width > width + 20 and screen.height > height + 50
        return {"width": min(width, screen.width - 40), "height": min(height, screen.height - 80), "maximized": not fits}

    def _main_closed(self):
        if self.search:
            self.search.destroy()

    def _ask(self, kind, **options):
        """Open one of Windows' own file windows. The search window steps back meanwhile, or it would cover the buttons."""
        if self.search and self._pinned:
            self.search.on_top = False
        try:
            chosen = self.main.create_file_dialog(kind, **options)
        finally:
            if self.search and self._pinned:
                self.search.on_top = True
        return chosen if isinstance(chosen, str) or not chosen else chosen[0]

    def ask_where(self, name):
        downloads = Path.home() / "Downloads"
        return self._ask(
            webview.FileDialog.SAVE, directory=str(downloads if downloads.exists() else Path.home()),
            save_filename=name, file_types=("Excel workbook (*.xlsx)",))

    def choose_folder(self):
        """Ask for a data folder and open it. Returns where the data is now, or None when cancelled."""
        chosen = self._ask(webview.FileDialog.FOLDER)
        if not chosen:
            return None
        folder.choose(chosen)
        if self.search:
            self.search.destroy()
        return folder.state()

    def open_search(self, **request):
        """Open the search window, or give a new search to the one that is already open."""
        if self.search:
            self.search.evaluate_js(f"window.searchFor({json.dumps(request)})")
            self.search.restore()
            return
        self._pinned = True
        self.search = webview.create_window(
            "Search lines", f"{PAGES / 'search.html'}#{quote(json.dumps(request), safe='')}", js_api=self._bridge,
            min_size=(560, 460), on_top=True, **self._beside_main(980, 760), text_select=True, zoomable=True, background_color="#F6F7F9")
        self.search.events.closed += self._search_closed

    def _beside_main(self, width, height):
        """Start at the right edge of the main window, clear of the tick boxes, and not past the edge of the screen."""
        try:
            x, y = int(self.main.x + max(0, self.main.width - width - 24)), int(self.main.y + 70)
        except (TypeError, ValueError):  # the position is not known on every system
            return {"width": width, "height": height}
        if sys.platform == "win32":
            bottom = max((s.y + s.height for s in webview.screens if s.x <= x < s.x + s.width), default=y + height)
            height = max(420, min(height, int(bottom) - y - 56))
        return {"x": x, "y": y, "width": width, "height": height}

    def _search_closed(self):
        self.search = None

    def pin_search(self, on):
        """Keep the search window above the main one, or let it go behind."""
        self._pinned = on
        if self.search:
            self.search.on_top = on

    def use_tags(self, dataset, tags):
        """Put tags found in the search window into the boxes on the Tag lines page."""
        return self.main.evaluate_js(f"window.useTags({json.dumps({'dataset': dataset, 'tags': tags})})")

    def lines_changed(self, dataset, window):
        """Lines were tagged in one window, so the other one reads them again."""
        other = self.main if window == "main" else self.search
        if other:
            other.evaluate_js(f"window.linesChanged?.({json.dumps(dataset)})")
