"""Make-believe files for trying the app out: python scripts/make_sample.py [lines] [YYYY-MM]

Writes to the sample folder, in the same layouts as the real files: a BS and a Flown GL extract, the
Mapping, Starts and Nominals masters, and the three months before, already tagged, as past data.
"""
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

import xlsxwriter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.defaults import UPLOAD_COLUMNS  # noqa: E402

HEADERS = [name for name, _, _ in UPLOAD_COLUMNS]
DATES = {"Currency Conv Date", "Gl Date", "Transaction Date", "Invoice Date"}
# nominal, sub nominal, analysis key, description (a number is added to each line)
FLOWN = [
    ("40010", "00000", "00PAX", "PAX REVENUE LHR-JFK"), ("40010", "00000", "00PAX", "PAX REVENUE LGW-DXB"),
    ("40010", "00100", "00BAG", "EXCESS BAGGAGE COUNTER"), ("40020", "00000", "00CGO", "CARGO UPLIFT AWB"),
    ("40030", "00000", "000YQ", "FUEL SURCHARGE YQ"), ("40030", "00000", "000YR", "CARRIER SURCHARGE YR"),
    # no rule fits these: they are left for grouping, suggestions and tagging by hand
    ("40100", "00000", "00000", "MANUAL ADJ TO FLOWN"), ("40100", "00000", "00000", "INTERLINE BILLING ADJ BA"),
    ("40100", "00000", "00000", "INTERLINE BILLING ADJ AF"), ("40100", "00000", "00000", "INTERLINE BILL ADJUST KL"),
    ("40200", "00000", "00000", "NO SHOW FEE LONDON"), ("40200", "00000", "00000", "NO SHOW FEES PARIS"),
]
BS = [
    ("21010", "00000", "00FWD", "UNFLOWN TICKETS SALES"), ("21010", "00100", "00RFD", "REFUND LIABILITY"),
    ("21050", "00000", "00TAX", "TAXES PAYABLE GB"), ("21050", "00000", "00TAX", "TAXES PAYABLE US"),
    ("13010", "00000", "00BSP", "BSP RECEIVABLE UK"), ("13010", "00000", "00ARC", "ARC RECEIVABLE US"),
    ("13020", "00000", "000CC", "CARD RECEIVABLE AMEX"), ("13020", "00000", "000CC", "CARD RECEIVABLE VISA"),
    ("22000", "00000", "00000", "SUSPENSE ITEM"), ("22000", "00000", "00000", "UNIDENTIFIED RECEIPT HSBC"),
    ("22000", "00000", "00000", "UNIDENTIFIED RECEIPTS BARCLAYS"),
]
# Every BS nominal has an Account, Forward Sales and MD report; the two tags only sometimes.
# Some Subs are numbers, the way Excel often leaves them: 0 stands for 00000.
MAPPING = [
    ("21010", "00000", "Forward sales", "", "", "Yes", "Creditors"), ("21010", 100, "Forward sales", "Refunds", "Tickets", "Yes", "Creditors"),
    ("21050", 0, "Taxes payable", "Taxes", "", "No", "Other creditors"), ("13010", 0, "Agents receivable", "", "", "No", "Debtors"),
    ("13020", 0, "Cards receivable", "", "", "No", "Debtors"), ("22000", 0, "Suspense", "", "", "No", "Other creditors"),
]
# % stands for any text and * for any single character.
STARTS = [
    ("BS", "UNFLOWN%", "Unflown", "Tickets"), ("BS", "TAXES % GB *%", "", "UK"), ("BS", "TAXES % US ****", "", "US"),
    ("BS", "BSP%", "BSP", "UK"), ("BS", "ARC%", "ARC", "US"),
    ("Flown", "PAX REVENUE%", "Passenger", ""), ("Flown", "%BAGGAGE%", "Ancillary", ""), ("Flown", "CARGO%", "Cargo", ""),
    ("Flown", "%SURCHARGE Y* %", "Surcharges", ""),
]
# What people really gave each line in the past months, by the start of its description. Mostly what the rules
# say, with a few differences for Compare to find.
PAST_FLOWN = {
    "PAX": "Passenger", "EXCESS": "Ancillary", "CARGO": "Cargo", "FUEL": "Surcharges", "CARRIER": "Carrier charges",
    "MANUAL": "Adjustments", "INTERLINE": "Interline", "NO SHOW": "Fees"}
PAST_BS = {  # Account, Primary Tag, Secondary Tag, Forward Sales, MD report
    "UNFLOWN": ("Forward sales", "Unflown", "Tickets", "Yes", "Creditors"), "REFUND": ("Forward sales", "Refunds", "Tickets", "Yes", "Creditors"),
    "TAXES PAYABLE GB": ("Taxes payable", "Taxes", "UK", "No", "Other creditors"), "TAXES PAYABLE US": ("Taxes payable", "Taxes", "US", "No", "Other creditors"),
    "BSP": ("Agents receivable", "BSP", "UK", "No", "Debtors"), "ARC": ("Agents receivable", "ARC", "US", "No", "Other debtors"),
    "CARD RECEIVABLE AMEX": ("Cards receivable", "Cards", "Amex", "No", "Debtors"), "CARD RECEIVABLE VISA": ("Cards receivable", "Cards", "Visa", "No", "Debtors"),
    "SUSPENSE": ("Suspense", "Suspense", "Open", "No", "Other creditors"), "UNIDENTIFIED": ("Suspense", "Unidentified", "Bank", "No", "Other creditors")}
BS_TAGS = ["Account", "Primary Tag", "Secondary Tag", "Forward Sales", "MD report"]


def tagged(rows, given, names):
    """The same lines with the tags people gave them."""
    for row in rows:
        tags = next(t for start, t in given.items() if row["Description"].startswith(start))
        yield row | dict(zip(names, [tags] if isinstance(tags, str) else tags))


def months_before(month, n):
    year, mon = map(int, month.split("-"))
    return [f"{(year * 12 + mon - 1 - back) // 12}-{(year * 12 + mon - 1 - back) % 12 + 1:02}" for back in range(n, 0, -1)]


def lines(kinds, count, month, seed):
    rnd = random.Random(f"{seed} {month}")
    year, mon = map(int, month.split("-"))
    first = datetime(year, mon, 1)
    for i in range(count):
        nominal, sub, key, text = rnd.choice(kinds)
        value = round(rnd.uniform(-5000, 25000), 2)
        currency, rate = rnd.choice([("GBP", 1), ("USD", 0.791234), ("EUR", 0.8512)])
        day = first + timedelta(days=rnd.randrange(28))
        supplier = rnd.randrange(100, 160) if rnd.random() < 0.2 else None  # blank on most lines
        yield dict(zip(HEADERS, [
            "Revenue Accounting", "00001", f"{rnd.randrange(100, 400):05}", nominal, sub, key, f"REC{rnd.randrange(1, 9)}",
            value, round(value / rate, 2), f"{text} {rnd.randrange(1000, 9999)}", currency, None if currency == "GBP" else rate,
            None if currency == "GBP" else "Corporate", None if currency == "GBP" else day, day, f"{day:%b-%y}".upper(), year,
            day - timedelta(days=rnd.randrange(10)), "Revenue", f"RA BATCH {i // 500}", 700000 + i, None, None, f"RA {day:%d%m} Journal",
            day + timedelta(hours=rnd.randrange(7, 19), minutes=rnd.randrange(60), seconds=rnd.randrange(60)), "RAINTERFACE",
            supplier and f"S{supplier}", supplier and f"Supplier {supplier}", supplier and "HEAD OFFICE", supplier and f"INV{rnd.randrange(10000, 99999)}",
            day, "Actual", 90000 + rnd.randrange(60)]))


def write_gl(path, rows, tags=()):
    book = xlsxwriter.Workbook(str(path), {"constant_memory": True})
    page = book.add_worksheet("ReportOutput")
    date, moment = book.add_format({"num_format": "dd-mmm-yyyy"}), book.add_format({"num_format": "dd-mmm-yyyy hh:mm:ss"})
    page.write(0, 0, "GL INQUIRY DL FOR NOMINAL REVIEW")
    headers = [*HEADERS, *tags]
    for c, h in enumerate(headers):
        page.write(1, c, h)
    for r, row in enumerate(rows, 2):
        for c, h in enumerate(headers):
            v = row[h]
            if isinstance(v, datetime):
                page.write_datetime(r, c, v, date if h in DATES else moment)
            elif isinstance(v, str):
                page.write_string(r, c, v)
            elif v is not None:
                page.write_number(r, c, v)
    book.close()


def write_rules(path, headers, rows):
    book = xlsxwriter.Workbook(str(path))
    page = book.add_worksheet("Sheet1")
    for r, row in enumerate([headers, *rows]):
        for c, v in enumerate(row):
            page.write_string(r, c, v) if isinstance(v, str) else page.write(r, c, v)
    book.close()


if __name__ == "__main__":
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
    month = sys.argv[2] if len(sys.argv) > 2 else f"{datetime.now():%Y-%m}"
    out = Path(__file__).resolve().parent.parent / "sample"
    out.mkdir(exist_ok=True)
    write_gl(out / f"Flown {month}.xlsx", lines(FLOWN, count, month, 1))
    write_gl(out / f"BS {month}.xlsx", lines(BS, count, month, 2))
    write_rules(out / "Mapping.xlsx", ["Nominal", "Sub", "Conc", "Account", "Primary Tag", "Secondary Tag", "Forward Sales", "MD report"],
                [(nominal, sub, f"{nominal}{int(sub):05}", *tags) for nominal, sub, *tags in MAPPING])
    write_rules(out / "Starts.xlsx", ["Applicable", "Text", "Primary Tag", "Secondary Tag"], STARTS)
    write_rules(out / "Nominals.xlsx", ["Nominal", "Applicable"],
                sorted({(k[0], "Flown") for k in FLOWN} | {(k[0], "BS") for k in BS}))
    before = months_before(month, 3)
    for name, kinds, given, tags, seed in (("Flown", FLOWN, PAST_FLOWN, ["TAG"], 1), ("BS", BS, PAST_BS, BS_TAGS, 2)):
        past = (row for m in before for row in tagged(lines(kinds, count // 2, m, seed), given, tags))
        write_gl(out / f"Past {name} tagged {before[0]} to {before[-1]}.xlsx", past, tags)
    print(f"Wrote sample files to {out}")
