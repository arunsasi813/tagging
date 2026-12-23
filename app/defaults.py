"""What a brand-new data folder starts with. Everything here can be changed later in Settings."""

DATASETS = {"flown": "Flown", "bs": "BS"}
KINDS = {"mapping": "Mapping", "starts_with": "Starts with"}
DTYPES = {"text": "Text", "number": "Number", "integer": "Whole number", "date": "Date"}

# The app itself reads these three, so they can be renamed but never removed.
NOMINAL = "c_nominal"
VALUE = "c_accounted_value_sum"
GL_DATE = "c_gl_date"
CORE_COLUMNS = {NOMINAL: None, VALUE: "number", GL_DATE: "date"}

# (header in the upload file, data type, must be in the file)
UPLOAD_COLUMNS = [
    ("Source", "text", False),
    ("Line Of Business", "text", False),
    ("Cost Centre", "text", False),
    ("Nominal", "text", True),
    ("Sub Nominal", "text", False),
    ("Analysis Key", "text", False),
    ("Reconciliation Code", "text", False),
    ("Accounted Value SUM", "number", True),
    ("Entered Value SUM", "number", False),
    ("Description", "text", True),
    ("Currency", "text", False),
    ("Currency Conv Rate SUM", "number", False),
    ("Currency Conv Type", "text", False),
    ("Currency Conv Date", "date", False),
    ("Gl Date", "date", True),
    ("Financial Period", "text", False),
    ("Financial Year", "text", False),
    ("Transaction Date", "date", False),
    ("Category", "text", False),
    ("Batch Source", "text", False),
    ("Document Number SUM", "text", False),
    ("Document Seq Name", "text", False),
    ("Feeder Ref No SUM", "text", False),
    ("Journal Name", "text", False),
    ("Input Date", "date", False),
    ("Input User", "text", False),
    ("Customer Supplier Code", "text", False),
    ("Customer Supplier Name", "text", False),
    ("Supplier Site", "text", False),
    ("Invoice Number", "text", False),
    ("Invoice Date", "date", False),
    ("Balance Class", "text", False),
    ("Code Combination Id", "text", False),
]

# (key, file, header added to the file)
TAG_COLUMNS = [
    ("t_tag", "flown", "TAG"),
    ("t_account", "bs", "Account"),
    ("t_primary_tag", "bs", "Primary Tag"),
    ("t_secondary_tag", "bs", "Secondary Tag"),
    ("t_forward_sales", "bs", "Forward Sales"),
    ("t_md_report", "bs", "MD report"),
]

# Which file columns each rule table looks at, and how.
RULE_LAYOUT = {
    "mapping": [("c_nominal", "equals"), ("c_sub_nominal", "equals"), ("c_analysis_key", "equals")],
    "starts_with": [("c_nominal", "equals"), ("c_description", "starts_with")],
}


def _summary(dataset, rows, column=None):
    return {
        "dataset": dataset, "type": "summary", "rows": rows, "column": column,
        "values": [{"col": VALUE, "agg": "sum"}] + ([] if column else [{"col": "", "agg": "count"}]),
        "columns": [], "filters": [], "totals": True, "decimals": 2,
    }


def _lines(dataset, columns, filters):
    return {
        "dataset": dataset, "type": "detail", "rows": [], "column": None, "values": [],
        "columns": columns, "filters": filters, "totals": True, "decimals": 2,
    }


_DETAIL = ["period", "c_nominal", "c_sub_nominal", "c_analysis_key", "c_description", VALUE, "c_currency", GL_DATE]
_TO_TAG = [{"col": "status", "op": "not_equals", "value": "Tagged"}]

REPORTS = [
    ("Flown by TAG", _summary("flown", ["t_tag"], "period")),
    ("Flown by nominal and TAG", _summary("flown", ["c_nominal", "t_tag"])),
    ("BS by account and primary tag", _summary("bs", ["t_account", "t_primary_tag"], "period")),
    ("BS forward sales", _summary("bs", ["t_forward_sales"], "period")),
    ("BS MD report", _summary("bs", ["t_md_report"], "period")),
    ("Flown lines still to tag", _lines("flown", _DETAIL, _TO_TAG)),
    ("BS lines still to tag", _lines("bs", _DETAIL, _TO_TAG)),
]
