"""Make-believe files for trying the app out: python scripts/make_sample.py [lines] [YYYY-MM]

Writes a Flown file, a BS file and two filled-in rule tables to the sample folder.
"""
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

import xlsxwriter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.defaults import UPLOAD_COLUMNS  # noqa: E402

HEADERS = [name for name, _, _ in UPLOAD_COLUMNS]
# nominal, sub nominal, analysis key, description
FLOWN = [
    ("4001", "010", "PAX", "PAX REVENUE LHR-JFK"), ("4001", "010", "PAX", "PAX REVENUE LGW-DXB"),
    ("4001", "020", "BAG", "EXCESS BAGGAGE COUNTER"), ("4002", "010", "CGO", "CARGO UPLIFT AWB"),
    ("4002", "030", "MAIL", "MAIL UPLIFT ROYAL MAIL"), ("4003", "010", "YQ", "FUEL SURCHARGE YQ"),
    ("4003", "010", "YR", "CARRIER SURCHARGE YR"), ("4010", "000", "ADJ", "MANUAL ADJ TO FLOWN"),
    # no rule fits these: they are left for grouping, suggestions and tagging by hand
    ("4010", "000", "ADJ", "INTERLINE BILLING ADJ BA"), ("4010", "000", "ADJ", "INTERLINE BILLING ADJ AF"),
    ("4010", "000", "ADJ", "INTERLINE BILL ADJUST KL"), ("4020", "000", "FEE", "NO SHOW FEE LONDON"), ("4020", "000", "FEE", "NO SHOW FEES PARIS"),
]
BS = [
    ("2101", "000", "FWD", "UNFLOWN TICKETS SALES"), ("2101", "000", "RFD", "REFUND LIABILITY"),
    ("2105", "010", "TAX", "TAXES PAYABLE GB"), ("2105", "020", "TAX", "TAXES PAYABLE US"),
    ("1301", "000", "BSP", "BSP RECEIVABLE UK"), ("1301", "000", "ARC", "ARC RECEIVABLE US"),
    ("1302", "000", "CC", "CARD RECEIVABLE AMEX"), ("2200", "000", "SUS", "SUSPENSE ITEM"),
    ("1302", "000", "CC", "CARD RECEIVABLE VISA"), ("2200", "000", "SUS", "UNIDENTIFIED RECEIPT HSBC"),
    ("2200", "000", "SUS", "UNIDENTIFIED RECEIPTS BARCLAYS"),
]


def lines(kinds, count, month, seed):
    rnd = random.Random(f"{seed} {month}")
    year, mon = map(int, month.split("-"))
    first = datetime(year, mon, 1)
    for i in range(count):
        nominal, sub, key, text = rnd.choice(kinds)
        value = round(rnd.uniform(-5000, 25000), 2)
        currency, rate = rnd.choice([("GBP", 1), ("USD", 0.79), ("EUR", 0.85)])
        day = first + timedelta(days=rnd.randrange(28))
        supplier = rnd.randrange(100, 160)
        yield dict(zip(HEADERS, [
            "Revenue Accounting", "PAX", f"CC{rnd.randrange(10, 40)}", int(nominal), sub, key, f"REC{rnd.randrange(1, 9)}",
            value, round(value / rate, 2), f"{text} {rnd.randrange(1000, 9999)}", currency, rate, "Corporate", day, day,
            f"{day:%b-%y}".upper(), year, day - timedelta(days=rnd.randrange(10)), "Revenue", f"RA BATCH {i // 500}", 700000 + i,
            "RA Journals", None, f"RA {day:%d%m} Journal", day, "RAINTERFACE", f"S{supplier}", f"Supplier {supplier}", "HEAD OFFICE",
            f"INV{rnd.randrange(10000, 99999)}", day, "Actual", 90000 + supplier]))


def write(path, sheet, header_row, rows):
    book = xlsxwriter.Workbook(str(path), {"constant_memory": True})
    page, date = book.add_worksheet(sheet), book.add_format({"num_format": "dd-mmm-yyyy"})
    if header_row > 1:
        page.write(0, 0, "GL detail extract")
    for c, h in enumerate(HEADERS):
        page.write(header_row - 1, c, h)
    r, total = header_row, 0
    for row in rows:
        total += row["Accounted Value SUM"]
        for c, h in enumerate(HEADERS):
            v = row[h]
            page.write_datetime(r, c, v, date) if isinstance(v, datetime) else page.write(r, c, v)
        r += 1
    page.write(r, HEADERS.index("Accounted Value SUM"), round(total, 2))  # the kind of total row a report adds
    book.close()


def write_rules(path, headers, rows):
    book = xlsxwriter.Workbook(str(path))
    page = book.add_worksheet("Rules")
    for r, row in enumerate([headers, *rows]):
        for c, v in enumerate(row):
            page.write_string(r, c, v)
    book.close()


if __name__ == "__main__":
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
    month = sys.argv[2] if len(sys.argv) > 2 else f"{datetime.now():%Y-%m}"
    out = Path(__file__).resolve().parent.parent / "sample"
    out.mkdir(exist_ok=True)
    write(out / f"Flown {month}.xlsx", "ReportOutput", 1, lines(FLOWN, count, month, 1))
    write(out / f"BS {month}.xlsx", "GL extract", 4, lines(BS, count, month, 2))
    write_rules(out / "Flown Mapping rules.xlsx", ["Nominal", "Sub Nominal", "Analysis Key", "TAG"], [
        ["4001", "010", "PAX", "Passenger"], ["4001", "020", "BAG", "Ancillary"], ["4002", "", "", "Cargo"]])
    write_rules(out / "Flown Starts with rules.xlsx", ["Nominal", "Description starts with", "TAG"], [
        ["4003", "FUEL SURCHARGE", "Surcharges"], ["", "CARRIER", "Surcharges"]])
    tags = ["Account", "Primary Tag", "Secondary Tag", "Forward Sales", "MD report"]
    write_rules(out / "BS Mapping rules.xlsx", ["Nominal", "Sub Nominal", "Analysis Key", *tags], [
        ["2101", "", "FWD", "Forward sales liability", "Unflown", "Tickets", "Yes", "Forward sales"],
        ["2101", "", "RFD", "Forward sales liability", "Refunds", "Tickets", "Yes", "Forward sales"],
        ["2105", "", "", "Taxes payable", "Taxes", "", "No", "Other creditors"],
        ["1301", "", "", "Agents receivable", "", "", "No", "Debtors"]])
    write_rules(out / "BS Starts with rules.xlsx", ["Nominal", "Description starts with", *tags], [
        ["2105", "TAXES PAYABLE GB", "", "", "UK", "", ""], ["2105", "TAXES PAYABLE US", "", "", "US", "", ""],
        ["1301", "BSP", "", "BSP", "UK", "", ""], ["1301", "ARC", "", "ARC", "US", "", ""]])
    print(f"Wrote sample files to {out}")
