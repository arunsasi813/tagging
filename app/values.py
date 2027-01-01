"""Turning Excel cells into stored values, and stored values into comparable text.

Stored form: text and dates are str (dates ISO, with a time only when there is one),
numbers are int/float, and a blank is always None.
"""
import re
from datetime import date, datetime, time, timedelta
from functools import lru_cache

_NUMBER = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_DATE_FORMATS = [
    f"{d}{t}"
    for d in ("%Y-%m-%d", "%d-%b-%Y", "%d-%b-%y", "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%Y/%m/%d")
    for t in ("", " %H:%M:%S", " %H:%M")
]


def _iso(v: datetime) -> str:
    return v.strftime("%Y-%m-%d") if v.time() == time(0) else v.strftime("%Y-%m-%d %H:%M:%S")


def to_text(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() and abs(v) < 1e15 else repr(v)
    if isinstance(v, datetime):
        return _iso(v)
    if isinstance(v, (date, time, timedelta)):
        return str(v)
    return str(v).strip() or None


def to_number(v):
    if v is None or isinstance(v, (int, float)) and not isinstance(v, bool):
        return v
    s = to_text(v)
    if s is None:
        return None
    raw = s.replace(",", "").replace(" ", "").replace("\u00a0", "")
    negative = False
    if raw.startswith("(") and raw.endswith(")"):
        negative, raw = True, raw[1:-1]
    elif raw.endswith("-"):
        negative, raw = True, raw[:-1]
    if not _NUMBER.match(raw):
        raise ValueError(s)
    n = float(raw)
    return -n if negative else n


def to_integer(v):
    n = to_number(v)
    if n is None or isinstance(n, int):
        return n
    if not n.is_integer():
        raise ValueError(to_text(v))
    return int(n)


@lru_cache(maxsize=50_000)
def _parse_date(s: str) -> str:
    for fmt in _DATE_FORMATS:
        try:
            return _iso(datetime.strptime(s, fmt))
        except ValueError:
            pass
    raise ValueError(s)


def to_date(v):
    if isinstance(v, datetime):
        return _iso(v)
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if 20_000 <= v <= 80_000:  # an Excel serial date in an unformatted cell (1954-2119)
            return _iso(datetime(1899, 12, 30) + timedelta(seconds=round(v * 86_400)))
        raise ValueError(to_text(v))
    s = to_text(v)
    return None if s is None else _parse_date(s)


CONVERT = {"text": to_text, "number": to_number, "integer": to_integer, "date": to_date}


def convert(cells, dtype):
    """A whole column of cells at once: (stored values, places of cells that do not fit). Most cells need no thought."""
    one, known = CONVERT[dtype], {}

    def remembered(v):  # dates repeat a lot, and take long to write out
        try:
            return known[v]
        except KeyError:
            known[v] = found = one(v)
            return found
    try:
        if dtype == "text":
            return [v if v is None else v.strip() or None if type(v) is str else to_text(v) for v in cells], []
        if dtype == "number":
            return [v if v is None or type(v) is float else one(v) for v in cells], []
        return [v if v is None else remembered(v) for v in cells], []
    except (ValueError, TypeError):
        values, wrong = [], []
        for at, v in enumerate(cells):
            try:
                values.append(one(v))
            except ValueError:
                values.append(None)
                wrong.append(at)
        return values, wrong


def norm(v) -> str:
    """How rules, nominals and headers compare text: case and extra spaces never matter."""
    s = to_text(v)
    return " ".join(s.split()).casefold() if s else ""


def norm_code(v) -> str:
    """How codes compare: Excel often turns 00000 into 0, so leading zeros do not matter."""
    s = norm(v)
    return s.lstrip("0") or "0" if s.isascii() and s.isdigit() else s


def norm_header(v) -> str:
    return re.sub(r"[^a-z0-9]", "", norm(v))
