"""How close the system comes: runs the steps on lines as if nobody had tagged them yet, and holds the result
against the tags those lines really have. Only reads, never changes anything."""
import hashlib
import json
import math
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass, field

import numpy as np
import pyarrow as pa

from . import db, rules, store, tagging
from .db import UserError, source_key
from .defaults import NOMINAL, VALUE
from .generated import Sheet
from .query import Fields, Sql, norm_sql

FIRST = 500     # differences shown line by line; Excel gets them all
BLANK = "(blank)"
_months = OrderedDict()  # (file, revision, rules) -> Month


def _held_against(con, dataset, table):
    """Opens SQL with the table `d`: one row for each actual tag, next to what the steps give by themselves."""
    tags = [t["key"] for t in db.tag_columns(con, dataset)]
    blank, bare = pa.nulls(table.num_rows, pa.string()), table
    for t in tags:
        bare = store.with_column(store.with_column(bare, t, blank), source_key(t), blank)
    done = tagging.run_steps(con, dataset, bare)
    lines = {"pos": pa.array(np.arange(table.num_rows))} | {k: table.column(k) if k in table.column_names else blank for k in (
        "row_no", NOMINAL, "c_sub_nominal", "c_description", VALUE)}
    for t in tags:
        lines |= {f"a_{t}": table.column(t) if t in table.column_names else blank, f"by_{t}": table.column(source_key(t)) if t in table.column_names else blank,
                  f"s_{t}": done.new[t], f"r_{t}": pa.array(done.rule[t])}
    sql = Sql(l=pa.table(lines), labels=pa.table({"r": np.arange(len(done.labels)), "label": pa.array(done.labels, pa.string())}))
    sql.run("CREATE TEMP TABLE d AS SELECT d.* EXCLUDE (r), label AS rule, CASE WHEN system IS NULL THEN 'blank' "
            f"WHEN {norm_sql('actual')} = {norm_sql('system')} THEN 'same' ELSE 'different' END AS kind FROM ("
            + " UNION ALL ".join(f"SELECT pos, {n} AS place, '{t}' AS tag, a_{t} AS actual, by_{t} AS set_by, s_{t} AS system, r_{t} AS r, {VALUE} AS value FROM l WHERE a_{t} IS NOT NULL"
                                 for n, t in enumerate(tags)) + ") d LEFT JOIN labels USING (r)")
    return sql


@dataclass
class Month:
    period: str
    lines: Counter = field(default_factory=Counter)      # all, compared, right, different, blank
    value_different: float = 0.0
    columns: dict = field(default_factory=lambda: defaultdict(Counter))             # tag column -> actual, given, same
    tags: dict = field(default_factory=lambda: defaultdict(lambda: [0, 0.0, 0, 0.0]))  # (column, tag) -> actual lines, value, system lines, value
    pairs: dict = field(default_factory=lambda: defaultdict(lambda: [0, 0.0, None]))   # (column, actual, system, rule) -> lines, value, example
    first: dict = field(default_factory=lambda: {"different": [], "blank": []})


def _month(con, batch, version):
    key = (str(store.path_of(batch)), batch["tags_path"], batch["revision"], version)
    if key in _months:
        _months.move_to_end(key)
        return _months[key]
    m = Month(batch["period"])
    with _held_against(con, batch["dataset"], store.load(batch)) as sql:
        m.lines["all"] = batch["line_count"]
        for result, n, value in sql.rows(
                "SELECT CASE WHEN different THEN 'different' WHEN blank THEN 'blank' ELSE 'right' END AS result, count(*), fsum(value) FROM "
                "(SELECT bool_or(kind = 'different') AS different, bool_or(kind = 'blank') AS blank, any_value(value) AS value FROM d GROUP BY pos) GROUP BY result"):
            m.lines[result] = n
            m.lines["compared"] += n
            if result == "different":
                m.value_different = value or 0
        for t, actual, given, same in sql.rows("SELECT tag, count(*), count(system), count(*) FILTER (kind = 'same') FROM d GROUP BY tag"):
            m.columns[t].update(actual=actual, given=given, same=same)
        for t, tag, n, value in sql.rows("SELECT tag, actual, count(*), fsum(value) FROM d GROUP BY tag, actual"):
            m.tags[t, tag][0:2] = n, value or 0
        # The same tag in other capitals is the same tag.
        for t, tag, n, value in sql.rows("SELECT tag, CASE WHEN kind = 'same' THEN actual ELSE system END AS given, count(*), fsum(value) FROM d GROUP BY tag, given"):
            m.tags[t, tag][2:4] = n, value or 0
        for t, actual, system, rule, n, value, example in sql.rows(
                "SELECT tag, actual, system, rule, count(*), fsum(d.value), arg_min(l.c_description, pos) FROM d JOIN l USING (pos) WHERE kind <> 'same' "
                "GROUP BY tag, actual, system, rule ORDER BY min(pos), min(place)"):
            m.pairs[t, actual, system, rule] = [n, value or 0, example]
        for kind in m.first:
            m.first[kind] = [(t, a, s, rule, dict(zip(("row_no", NOMINAL, "c_description", VALUE), line))) for t, a, s, rule, *line in sql.rows(
                f"SELECT tag, actual, system, rule, l.row_no, l.{NOMINAL}, l.c_description, l.{VALUE} FROM d JOIN l USING (pos) WHERE kind = ? ORDER BY pos, place LIMIT {FIRST}", [kind])]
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
        with _held_against(con, dataset, store.load(batch)) as sql:
            for row_no, nominal, sub, description, value, t, a, system, kind, rule, source in sql.rows(
                    f"SELECT l.row_no, l.{NOMINAL}, l.c_sub_nominal, l.c_description, l.{VALUE}, tag, actual, system, kind, rule, set_by "
                    "FROM d JOIN l USING (pos) WHERE kind <> 'same' ORDER BY pos, place"):
                rows.append([batch["period"], row_no, nominal, sub, description, value, names[t], a, system,
                             "System left it blank" if kind == "blank" else "Different", rule, set_by.get(source, source)])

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
