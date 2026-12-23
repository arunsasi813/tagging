"""The two rule tables, Mapping and Starts with, for each file."""
import json

from . import db
from .db import UserError
from .defaults import DATASETS, KINDS
from .values import norm, norm_header, to_text
from .workbook import Writer, read_table


def check_kind(kind):
    if kind not in KINDS:
        raise UserError("Choose Mapping or Starts with.")
    return kind


def layout(con, dataset, kind):
    """The file columns a rule table compares, in order, each with equals or starts_with."""
    return [dict(r) for r in con.execute(
        "SELECT r.col, r.op, c.name FROM rule_layout r JOIN columns c ON c.key = r.col "
        "WHERE r.dataset = ? AND r.kind = ? ORDER BY r.position", (db.check_dataset(dataset), check_kind(kind)))]


def heading(col):
    return f"{col['name']} starts with" if col["op"] == "starts_with" else col["name"]


def list_rules(con, dataset, kind):
    return [
        {"id": r["id"], "line_no": r["line_no"], "match": json.loads(r["match"]), "tags": json.loads(r["tags"])}
        for r in con.execute(
            "SELECT * FROM rules WHERE dataset = ? AND kind = ? AND active = 1 ORDER BY line_no",
            (db.check_dataset(dataset), check_kind(kind)))]


def _key(match):
    """Two lines with the same key would compete for the same file lines."""
    return tuple(sorted((c, norm(v)) for c, v in match.items()))


def _clean(con, dataset, kind, match, tags):
    cols = {c["col"]: c for c in layout(con, dataset, kind)}
    outs = {t["key"]: t for t in db.tag_columns(con, dataset)}
    match = {c: to_text(v) for c, v in match.items() if c in cols and to_text(v)}
    tags = {t: to_text(v) for t, v in tags.items() if t in outs and to_text(v)}
    if not match:
        raise UserError("Fill in at least one column to match on.")
    if not tags:
        raise UserError("Fill in at least one tag to give.")
    return match, tags


def _describe(match, names):
    return ", ".join(f"{names.get(c, c)} {v}" for c, v in match.items())


def save_rule(con, dataset, kind, match, tags, rule_id=None):
    match, tags = _clean(con, dataset, kind, match, tags)
    existing = list_rules(con, dataset, kind)
    for r in existing:
        if r["id"] != rule_id and _key(r["match"]) == _key(match):
            raise UserError(f"Line {r['line_no']} already matches exactly this. Edit that line instead.")
    values = (json.dumps(match), json.dumps(tags), db.now())
    if rule_id is None:
        line_no = max((r["line_no"] for r in existing), default=0) + 1
        return con.execute(
            "INSERT INTO rules(match, tags, updated_at, dataset, kind, line_no) VALUES(?,?,?,?,?,?)",
            values + (dataset, kind, line_no)).lastrowid
    if not any(r["id"] == rule_id for r in existing):
        raise UserError("This line has been removed. Reload the page.")
    con.execute("UPDATE rules SET match = ?, tags = ?, updated_at = ? WHERE id = ?", values + (rule_id,))
    return rule_id


def delete_rules(con, ids):
    con.executemany("UPDATE rules SET active = 0, updated_at = ? WHERE id = ?", [(db.now(), i) for i in ids])


def write_workbook(con, path, dataset, kind, with_rules):
    cols, tags = layout(con, dataset, kind), db.tag_columns(con, dataset)
    headers = [heading(c) for c in cols] + [t["name"] for t in tags]
    rows = []
    if with_rules:
        rows = [
            [r["match"].get(c["col"]) for c in cols] + [r["tags"].get(t["key"]) for t in tags]
            for r in list_rules(con, dataset, kind)]
    book = Writer(path)
    book.table(KINDS[kind], headers, ["text"] * len(headers), rows, added_from=len(cols))
    book.notes("How to fill in", [
        f"{KINDS[kind]} rules for the {DATASETS[dataset]} file",
        "One rule per row. Keep the header row as it is.",
        "Grey columns are compared with the uploaded file. Yellow columns are the tags the line gets.",
        "Leave a grey column blank to mean “anything”. Fill in at least one grey and one yellow column per row.",
        *[f"“{heading(c)}”: the file's {c['name']} must "
          + ("begin with this text." if c["op"] == "starts_with" else "be exactly this.") for c in cols],
        "Upper and lower case are treated the same.",
    ])
    book.close()


def import_workbook(con, path, dataset, kind, replace):
    """Load a filled-in template. Nothing is changed if any row has a problem."""
    cols, tags = layout(con, dataset, kind), db.tag_columns(con, dataset)
    names = {}
    for c in cols:
        names[norm_header(c["name"])] = names[norm_header(heading(c))] = c["col"]
    names |= {norm_header(t["name"]): t["key"] for t in tags}
    table = read_table(path, names, min_matches=2)
    missing = [heading(c) for c in cols if c["col"] not in table.index]
    missing += [t["name"] for t in tags if t["key"] not in table.index]
    if missing:
        raise UserError("The sheet is missing these columns: " + ", ".join(missing) + ". Download the template again and copy your lines in.")

    seen, problems, incoming = {}, [], []
    for row_no, cells in table.rows:
        value = {key: cells[pos] for key, pos in table.index.items()}
        try:
            match, out = _clean(con, dataset, kind,
                                {c["col"]: value[c["col"]] for c in cols}, {t["key"]: value[t["key"]] for t in tags})
        except UserError as e:
            problems.append(f"Row {row_no}: {e.message}")
            continue
        key = _key(match)
        if key in seen:
            problems.append(f"Row {row_no}: matches the same as row {seen[key]}. Keep only one of them.")
        seen[key] = row_no
        incoming.append((key, match, out))
    if problems:
        raise UserError(f"Nothing was loaded. Fix {db.plural(len(problems), 'row')} in the Excel file first.", problems[:50])
    if not incoming:
        raise UserError("The sheet has no lines under the header.")

    existing = {_key(r["match"]): r for r in list_rules(con, dataset, kind)}
    next_no = 1 if replace else max((r["line_no"] for r in existing.values()), default=0) + 1
    result = {"added": 0, "updated": 0, "unchanged": 0, "removed": 0}
    for key, match, out in incoming:
        old = existing.pop(key, None)
        if old is None:
            con.execute(
                "INSERT INTO rules(dataset, kind, line_no, match, tags, updated_at) VALUES(?,?,?,?,?,?)",
                (dataset, kind, next_no, json.dumps(match), json.dumps(out), db.now()))
            result["added"] += 1
        else:
            result["unchanged" if old["tags"] == out else "updated"] += 1
            con.execute(
                "UPDATE rules SET line_no = ?, match = ?, tags = ?, updated_at = ? WHERE id = ?",
                (next_no if replace else old["line_no"], json.dumps(match), json.dumps(out), db.now(), old["id"]))
            if not replace:
                continue
        next_no += 1
    if replace:
        delete_rules(con, [r["id"] for r in existing.values()])
        result["removed"] = len(existing)
    return result


def set_layout(con, dataset, kind, cols):
    known = {c["key"]: c["name"] for c in db.upload_columns(con)}
    if not cols:
        raise UserError("Keep at least one column to match on.")
    if len({c["col"] for c in cols}) != len(cols):
        raise UserError("Each column can be used once per table.")
    for c in cols:
        if c["col"] not in known or c["op"] not in ("equals", "starts_with"):
            raise UserError("Choose a column from the list.")
    kept = {c["col"] for c in cols}
    used = {}
    for r in list_rules(con, dataset, kind):
        for c in r["match"]:
            if c not in kept:
                used[c] = used.get(c, 0) + 1
    if used:
        raise UserError("Still in use: " + ", ".join(
            f"{known.get(c, c)} is filled in on {db.plural(n, 'line')}" for c, n in used.items()) + ". Clear it there first.")
    con.execute("DELETE FROM rule_layout WHERE dataset = ? AND kind = ?", (db.check_dataset(dataset), check_kind(kind)))
    con.executemany(
        "INSERT INTO rule_layout VALUES(?,?,?,?,?)",
        [(dataset, kind, c["col"], c["op"], i) for i, c in enumerate(cols)])


class RuleTable:
    """One rule table, indexed so that a file line is compared by lookup instead of rule by rule.

    When several rules fit a line, the closest one wins: in Mapping, the rule with the most columns
    filled in; in Starts with, the rule with the longest text. A tie goes to the higher line.
    """

    def __init__(self, con, dataset, kind):
        self.kind = kind
        ops = {c["col"]: c["op"] for c in layout(con, dataset, kind)}
        groups = {}
        for r in list_rules(con, dataset, kind):
            shape, key, length = [], [], 0
            for col, op in ops.items():
                want = norm(r["match"].get(col))
                if want:
                    cut = len(want) if op == "starts_with" else None
                    shape.append((col, cut))
                    key.append(want)
                    length += cut or 0
            if shape:
                rank = (-length, -len(shape)) if kind == "starts_with" else (-len(shape), -length)
                groups.setdefault((rank, tuple(shape)), {})[tuple(key)] = r
        self.groups = [(rank, shape, table) for (rank, shape), table in sorted(groups.items(), key=lambda g: g[0])]
        self.cols = sorted({col for _, shape, _ in self.groups for col, _ in shape})
        self._memo = {}

    def best(self, line):
        values = tuple(norm(line[c]) for c in self.cols)
        if values not in self._memo:
            if len(self._memo) > 200_000:
                self._memo.clear()
            self._memo[values] = self._find(dict(zip(self.cols, values)))
        return self._memo[values]

    def _find(self, values):
        found, found_rank = None, None
        for rank, shape, table in self.groups:
            if found and rank != found_rank:
                break
            hit = table.get(tuple(values[col][:cut] for col, cut in shape))
            if hit and (found is None or hit["line_no"] < found["line_no"]):
                found, found_rank = hit, rank
        return found
