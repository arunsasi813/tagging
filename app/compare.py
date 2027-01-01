"""How close the system comes: runs the steps on lines as if nobody had tagged them yet, and holds the result
against the tags those lines really have. Only reads, never changes anything."""
import hashlib
import json
import math
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass, field

import pyarrow as pa

from . import db, rules, store, tagging
from .db import UserError, source_key
from .defaults import NOMINAL, VALUE
from .generated import Sheet
from .query import Fields
from .values import norm

FIRST = 500     # differences shown line by line; Excel gets them all
BLANK = "(blank)"
_months = OrderedDict()  # (file, revision, rules) -> Month


def system_tags(con, dataset, table):
    """What the steps give by themselves: ({tag: [values]}, {(line, tag): rule})."""
    tags = [t["key"] for t in db.tag_columns(con, dataset)]
    blank = pa.nulls(table.num_rows, pa.string())
    for t in tags:
        table = store.with_column(store.with_column(table, t, blank), source_key(t), blank)
    done, changes = tagging.run_steps(con, dataset, table)
    return {t: store.values(done, t) for t in tags}, {(c.at, c.tag): c.rule for c in changes}


@dataclass
class Month:
    period: str
    lines: Counter = field(default_factory=Counter)      # all, compared, right, different, blank
    value_different: float = 0.0
    columns: dict = field(default_factory=lambda: defaultdict(Counter))             # tag column -> actual, given, same
    tags: dict = field(default_factory=lambda: defaultdict(lambda: [0, 0.0, 0, 0.0]))  # (column, tag) -> actual lines, value, system lines, value
    pairs: dict = field(default_factory=lambda: defaultdict(lambda: [0, 0.0, None]))   # (column, actual, system, rule) -> lines, value, example
    first: dict = field(default_factory=lambda: {"different": [], "blank": []})


def _differences(actual, system):
    """What one tag says about the system: None when there is no actual tag to hold it against."""
    if actual is None:
        return None
    return "blank" if system is None else "same" if norm(actual) == norm(system) else "different"


def _each_difference(table, tags, actual, system, by_rule):
    show = {k: store.values(table, k) for k in ("row_no", NOMINAL, "c_sub_nominal", "c_description", VALUE)}
    for at in range(table.num_rows):
        for t in tags:
            kind = _differences(actual[t][at], system[t][at])
            if kind in ("different", "blank"):
                yield at, t, actual[t][at], system[t][at], by_rule.get((at, t)), {k: v[at] for k, v in show.items()}


def _month(con, batch, version):
    key = (str(store.path_of(batch)), batch["revision"], version)
    if key in _months:
        _months.move_to_end(key)
        return _months[key]
    table = store.load(batch)
    tags = [t["key"] for t in db.tag_columns(con, batch["dataset"])]
    actual = {t: store.values(table, t) for t in tags}
    system, by_rule = system_tags(con, batch["dataset"], table)
    amounts, m = store.values(table, VALUE), Month(batch["period"])
    for at, value in enumerate(amounts):
        m.lines["all"] += 1
        found = set()
        for t in tags:
            a, s = actual[t][at], system[t][at]
            kind = _differences(a, s)
            if kind is None:
                continue
            found.add(kind)
            m.columns[t]["actual"] += 1
            m.columns[t]["given"] += s is not None
            m.columns[t]["same"] += kind == "same"
            theirs = m.tags[t, a]
            theirs[0] += 1
            theirs[1] += value or 0
            ours = m.tags[t, a if kind == "same" else s]  # the same tag in other capitals is the same tag
            ours[2] += 1
            ours[3] += value or 0
        if found:
            m.lines["compared"] += 1
            result = "different" if "different" in found else "blank" if "blank" in found else "right"
            m.lines[result] += 1
            m.value_different += (value or 0) if result == "different" else 0
    for at, t, a, s, rule, line in _each_difference(table, tags, actual, system, by_rule):
        pair = m.pairs[t, a, s, rule]
        pair[0] += 1
        pair[1] += line[VALUE] or 0
        pair[2] = pair[2] or line["c_description"]
        shown = m.first["blank" if s is None else "different"]
        if len(shown) < FIRST:
            shown.append((t, a, s, rule, line))
    _months[key] = m
    while len(_months) > 48:
        _months.popitem(last=False)
    return m


def _version(con, dataset):
    """Changes whenever a step, a rule or a tag column changes, so an earlier comparison is not shown for other rules."""
    steps = rules.list_steps(con, dataset)
    everything = [steps, [rules.list_rules(con, s["id"]) for s in steps if s["on"]], db.tag_columns(con, dataset), db.upload_columns(con)]
    return hashlib.sha256(json.dumps(everything).encode()).hexdigest()


def _chosen(con, dataset, periods):
    batches = [b for b in db.active_batches(con, dataset) if b["period"] in set(periods)]
    if not batches:
        raise UserError("Choose at least one month.")
    return batches


def _rates(c):
    """Accuracy: how many of the tags the system gave are the actual ones. Coverage: how many of the actual tags it has an
    answer for. In percent with one decimal, rounded down, so that 100 always means all of them."""
    def percent(part, whole):
        return math.floor(part * 1000 / whole) / 10 if whole else None
    return {"accuracy": percent(c["same"], c["given"]), "coverage": percent(c["given"], c["actual"])}


def prepare(con, dataset, period):
    """Work out one month, so a comparison of many months can show how far it is."""
    for batch in _chosen(con, dataset, [period]):
        _month(con, batch, _version(con, dataset))


def compare(con, dataset, periods):
    names = {t["key"]: t["name"] for t in db.tag_columns(con, dataset)}
    version = _version(con, dataset)
    months = [_month(con, b, version) for b in _chosen(con, dataset, periods)]
    lines, columns, tags, pairs = Counter(), defaultdict(Counter), defaultdict(lambda: [0, 0.0, 0, 0.0]), defaultdict(lambda: [0, 0.0, None])
    for m in months:
        lines.update(m.lines)
        for t, c in m.columns.items():
            columns[t].update(c)
        for key, values in m.tags.items():
            tags[key] = [a + b for a, b in zip(tags[key], values)]
        for key, (n, value, example) in m.pairs.items():
            tags_pair = pairs[key]
            pairs[key] = [tags_pair[0] + n, tags_pair[1] + value, tags_pair[2] or example]

    def whole(c):
        return sum((Counter(x) for x in c), Counter())
    order = list(names)
    return {
        "lines": {k: lines[k] for k in ("all", "compared", "right", "different", "blank")},
        "rates": _rates(whole(columns.values())),
        "value_different": sum(m.value_different for m in months),
        "months": [{"period": m.period, **{k: m.lines[k] for k in ("all", "compared", "right", "different", "blank")},
                    "value_different": m.value_different, "rates": _rates(whole(m.columns.values()))} for m in months],
        "columns": [{"name": names[t], "actual": columns[t]["actual"], "given": columns[t]["given"], "same": columns[t]["same"],
                     "different": columns[t]["given"] - columns[t]["same"], "rates": _rates(columns[t])} for t in order if t in columns],
        "tags": [{"column": names[t], "tag": BLANK if tag is None else tag, "actual_lines": al, "actual_value": av, "system_lines": sl, "system_value": sv}
                 for (t, tag), (al, av, sl, sv) in sorted(tags.items(), key=lambda g: (order.index(g[0][0]), g[0][1] is None, -abs(g[1][1] - g[1][3]), str(g[0][1])))],
        "pairs": [{"column": names[t], "actual": a, "system": s, "rule": rule, "lines": n, "value": value, "example": example}
                  for (t, a, s, rule), (n, value, example) in sorted(pairs.items(), key=lambda g: (g[0][2] is None, -g[1][0]))],
        "difference_count": sum(p[0] for p in pairs.values()),
        "first": [{"period": m.period, "column": names[t], "actual": a, "system": s, "rule": rule, "row_no": line["row_no"],
                   "nominal": line[NOMINAL], "description": line["c_description"], "value": line[VALUE]}
                  for kind in ("different", "blank") for m in months for t, a, s, rule, line in m.first[kind]][:FIRST],
    }


def sheet(con, dataset, periods):
    """The whole comparison for Excel: every differing line, with the summaries on their own sheets."""
    found = compare(con, dataset, periods)
    names = {t["key"]: t["name"] for t in db.tag_columns(con, dataset)}
    label = Fields(con, dataset)
    set_by = {"manual": "By hand", "suggestion": "Suggestion", "file": "Uploaded file"} | {f"step:{s['id']}": s["name"] for s in label.steps}
    rows = []
    for batch in _chosen(con, dataset, periods):
        table = store.load(batch)
        actual = {t: store.values(table, t) for t in names}
        source = {t: store.values(table, source_key(t)) for t in names}
        system, by_rule = system_tags(con, dataset, table)
        for at, t, a, s, rule, line in _each_difference(table, names, actual, system, by_rule):
            rows.append([batch["period"], line["row_no"], line[NOMINAL], line["c_sub_nominal"], line["c_description"], line[VALUE],
                         names[t], a, s, "System left it blank" if s is None else "Different", rule, set_by.get(source[t][at], source[t][at])])

    return Sheet(
        "Differences", ["Month", "Row in file", "Nominal", "Sub Nominal", "Description", "Accounted value", "Tag column", "Actual tag", "System tag",
                        "Difference", "System rule", "Actual tag set by"],
        ["text", "integer", "text", "text", "text", "number"] + ["text"] * 6, rows,
        also=[
            Sheet("By month", ["Month", "Lines", "Lines with an actual tag", "All the same", "With a different tag", "System left blank", "Value of different lines", "Accuracy %", "Coverage %"],
                  ["text"] + ["count"] * 5 + ["number"] * 3,
                  [[m["period"], m["all"], m["compared"], m["right"], m["different"], m["blank"], m["value_different"], m["rates"]["accuracy"], m["rates"]["coverage"]]
                   for m in found["months"]]),
            Sheet("By tag column", ["Tag column", "Actual tags", "System gave", "Same", "Different", "Accuracy %", "Coverage %"], ["text"] + ["count"] * 4 + ["number"] * 2,
                  [[c["name"], c["actual"], c["given"], c["same"], c["different"], c["rates"]["accuracy"], c["rates"]["coverage"]] for c in found["columns"]]),
            Sheet("Variance by tag", ["Tag column", "Tag", "Actual lines", "System lines", "Variance lines", "Actual value", "System value", "Variance value"],
                  ["text", "text", "count", "count", "count", "number", "number", "number"],
                  [[t["column"], t["tag"], t["actual_lines"], t["system_lines"], t["system_lines"] - t["actual_lines"],
                    t["actual_value"], t["system_value"], t["system_value"] - t["actual_value"]] for t in found["tags"]]),
        ])
