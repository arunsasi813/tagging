"""Reading and writing Excel files."""
from dataclasses import dataclass, field
from datetime import datetime

import xlsxwriter
from python_calamine import CalamineWorkbook

from .db import UserError
from .values import norm, norm_header, to_text

PREFERRED_SHEET = "ReportOutput"
HEADER_SEARCH_ROWS = 10
SHEET_ROWS = 1_048_576  # Excel's own limit


@dataclass
class Table:
    sheet: str
    header_row: int                                 # as numbered in Excel
    index: dict                                     # column key -> position in the row
    extra: list = field(default_factory=list)       # headers we do not know
    duplicates: list = field(default_factory=list)  # known headers that appear twice
    rows: list = field(default_factory=list)        # (Excel row number, cells); fully blank rows left out
    header: list = field(default_factory=list)      # the header cells as they are in the sheet


def _match_header(cells, names):
    index, extra, duplicates = {}, [], []
    for pos, cell in enumerate(cells):
        key = names.get(norm_header(cell))
        if key is None:
            if to_text(cell):
                extra.append(to_text(cell))
        elif key in index:
            duplicates.append(to_text(cell))
        else:
            index[key] = pos
    return index, extra, duplicates


def read_table(path, names, min_matches):
    """Find the header row and read everything under it.

    `names` maps a normalised header to a column key. The ReportOutput sheet is used when its
    first 10 rows hold a header; otherwise the sheet and row with the most known headers win.
    """
    try:
        book = CalamineWorkbook.from_path(str(path))
        sheets = sorted(book.sheet_names, key=lambda s: norm(s) != norm(PREFERRED_SHEET))
    except Exception as e:
        raise UserError("This file could not be opened as an Excel workbook. Save it as .xlsx and try again.") from e
    best = None
    for name in sheets:
        top = book.get_sheet_by_name(name, load_merged_cells=False).to_python(skip_empty_area=False, nrows=HEADER_SEARCH_ROWS)
        for i, cells in enumerate(top):
            index, extra, duplicates = _match_header(cells, names)
            if len(index) >= min_matches and (best is None or len(index) > len(best.index)):
                best = Table(name, i + 1, index, extra, duplicates)
        if best and norm(name) == norm(PREFERRED_SHEET):
            break
    if best is None:
        raise UserError(
            f"No header row found. Looked for the column names in the first {HEADER_SEARCH_ROWS} rows of every sheet: "
            + ", ".join(book.sheet_names) + ".")
    data = book.get_sheet_by_name(best.sheet, load_merged_cells=False).to_python(skip_empty_area=False)
    best.header = data[best.header_row - 1]
    best.rows = [
        (i + 1, cells) for i, cells in enumerate(data)
        if i >= best.header_row and any(c is not None and to_text(c) is not None for c in cells)]
    return best


class Writer:
    """A workbook written row by row. Text always goes in as text, so a value like "=A1" stays inert."""

    def __init__(self, path, decimals=None):
        """Amounts get this many decimals. Without a number they show two, or more when they have more."""
        self.book = xlsxwriter.Workbook(str(path), {"constant_memory": True})
        number = "#,##0.00####" if decimals is None else "#,##0" + ("." + "0" * decimals if decimals else "")
        f = self.book.add_format
        self.header = f({"bold": True, "bg_color": "#E3E9EF", "border": 1, "border_color": "#B8C2CC", "text_wrap": True, "valign": "top"})
        self.added_header = f({"bold": True, "bg_color": "#FFE9A8", "border": 1, "border_color": "#B8C2CC", "text_wrap": True, "valign": "top"})
        self.title = f({"bold": True, "font_size": 14})
        self.formats = {
            "text": f({"num_format": "@"}), "number": f({"num_format": number}), "integer": f({"num_format": "0"}),
            "count": f({"num_format": "#,##0"}), "general": f({}), "date": f({"num_format": "dd-mmm-yyyy"}), "datetime": f({"num_format": "dd-mmm-yyyy hh:mm:ss"}),
        }
        self.totals = {
            k: f({"bold": True, "top": 1, "num_format": v})
            for k, v in {"text": "@", "number": number, "integer": "0", "count": "#,##0", "general": "General", "date": "@"}.items()}

    def _cell(self, sheet, r, c, value, dtype, formats):
        if value is None:
            if formats is self.totals:
                sheet.write_blank(r, c, None, formats["text"])
        elif isinstance(value, (int, float)):
            sheet.write_number(r, c, value, formats[dtype])
        elif dtype == "date" and value[:4].isdigit():  # not a "Total" or "(blank)" label
            when = datetime.fromisoformat(value)
            sheet.write_datetime(r, c, when, formats["date" if len(value) == 10 else "datetime"])
        else:
            sheet.write_string(r, c, value[:32_767], formats["text"])

    def table(self, name, headers, types, rows, intro=(), total=None, added_from=None):
        """Write one table. Headers from `added_from` on are shaded: they are not in the uploaded file."""
        def start(sheet_name):
            sheet = self.book.add_worksheet(sheet_name)
            for c, (h, t) in enumerate(zip(headers, types)):
                wide = 34 if "description" in h.lower() or h.lower().endswith("name") else 15
                sheet.set_column(c, c, max(wide, min(len(h) + 2, 30)), self.formats[t])
            for r, line in enumerate(intro):
                sheet.write_string(r, 0, line, self.title if r == 0 else None)
            top = len(intro) + 1 if intro else 0
            for c, h in enumerate(headers):
                sheet.write_string(top, c, h, self.added_header if added_from is not None and c >= added_from else self.header)
            sheet.freeze_panes(top + 1, 0)
            return sheet, top + 1

        sheet, r = start(name)
        first, part = r, 1
        for row in rows:
            if r >= SHEET_ROWS - 1:
                part += 1
                sheet, r = start(f"{name[:26]} {part}")
            for c, value in enumerate(row):
                self._cell(sheet, r, c, value, types[c], self.formats)
            r += 1
        if r > first and headers:
            sheet.autofilter(first - 1, 0, r - 1, len(headers) - 1)
        if total:
            for c, value in enumerate(total):
                self._cell(sheet, r, c, value, types[c], self.totals)

    def notes(self, name, lines):
        sheet = self.book.add_worksheet(name)
        sheet.set_column(0, 0, 110)
        for r, line in enumerate(lines):
            sheet.write_string(r, 0, line, self.title if r == 0 else None)

    def close(self):
        self.book.close()
