"""Auto tagging steps, and the rule lines each step holds."""
import json

from . import db
from .db import UserError
from .defaults import DATASETS
from .query import Fields, fits
from .values import norm, norm_header, to_text
from .workbook import Writer, read_table


def list_steps(con, dataset):
    names = {c["key"]: c["name"] for c in db.upload_columns(con)}
    counts = dict(con.execute("SELECT step_id, COUNT(*) FROM rules WHERE active = 1 GROUP BY step_id").fetchall())
    return [
        {"id": s["id"], "name": s["name"], "on": s["state"] == "on", "scope": json.loads(s["scope"]), "rules": counts.get(s["id"], 0),
         "columns": [c | {"name": names.get(c["col"], c["col"])} for c in json.loads(s["columns"])]}
        for s in con.execute(
            "SELECT * FROM steps WHERE dataset = ? AND state <> 'deleted' ORDER BY position, id", (db.check_dataset(dataset),))]


def get_step(con, step_id):
    row = con.execute("SELECT dataset FROM steps WHERE id = ? AND state <> 'deleted'", (step_id,)).fetchone()
    if row is None:
        raise UserError("This step no longer exists. Open the page again.")
    return next(s for s in list_steps(con, row["dataset"]) if s["id"] == step_id) | {"dataset": row["dataset"]}


def save_step(con, dataset, name, columns, scope, on=True, step_id=None):
    """Add a step at the end, or change one."""
    name = (name or "").strip()
    if not name:
        raise UserError("Give the step a name.")
    if name.casefold() in ("manual", "suggestion", "uploaded file"):
        raise UserError(f"“{name}” already has a meaning in the app. Choose another name.")
    if any(s["name"].casefold() == name.casefold() and s["id"] != step_id for s in list_steps(con, dataset)):
        raise UserError(f"There is already a step called {name}.")
    fields = Fields(con, dataset)
    if not columns:
        raise UserError("Choose at least one column to compare.")
    if len({c["col"] for c in columns}) != len(columns):
        raise UserError("Each column can be used once per step.")
    for c in columns:
        if fields[c["col"]].kind != "upload" or c["op"] not in ("equals", "starts_with"):
            raise UserError("Choose a column from the list.")
    for f in scope:
        if fields[f["col"]].kind == "info":
            raise UserError(f"{fields[f['col']].name} cannot be used to limit a step.")
    fields.where(scope)
    if step_id is not None:
        kept, used = {c["col"] for c in columns}, {}
        for r in list_rules(con, step_id):
            for c in r["match"]:
                if c not in kept:
                    used[c] = used.get(c, 0) + 1
        if used:
            raise UserError("Still in use: " + ", ".join(
                f"{fields[c].name} is filled in on {db.plural(n, 'line')}" for c, n in used.items()) + ". Clear it there first.")
    stored = (name, json.dumps([{"col": c["col"], "op": c["op"]} for c in columns]), json.dumps(scope), "on" if on else "off")
    if step_id is None:
        return con.execute(
            "INSERT INTO steps(name, columns, scope, state, dataset, position) "
            "SELECT ?, ?, ?, ?, ?, ifnull(max(position), -1) + 1 FROM steps WHERE dataset = ?", (*stored, dataset, dataset)).lastrowid
    con.execute("UPDATE steps SET name = ?, columns = ?, scope = ?, state = ? WHERE id = ?", (*stored, get_step(con, step_id)["id"]))
    return step_id


def order_steps(con, dataset, ids):
    if sorted(ids) != sorted(s["id"] for s in list_steps(con, dataset)):
        raise UserError("The steps have changed. Open the page again.")
    con.executemany("UPDATE steps SET position = ? WHERE id = ?", list(enumerate(ids)))


def delete_step(con, step_id):
    step = get_step(con, step_id)
    con.execute("UPDATE steps SET state = 'deleted' WHERE id = ?", (step_id,))
    db.log(con, f"Deleted the {DATASETS[step['dataset']]} step {step['name']}")


def heading(col):
    return f"{col['name']} starts with" if col["op"] == "starts_with" else col["name"]


def list_rules(con, step_id):
    return [
        {"id": r["id"], "line_no": r["line_no"], "match": json.loads(r["match"]), "tags": json.loads(r["tags"])}
        for r in con.execute("SELECT * FROM rules WHERE step_id = ? AND active = 1 ORDER BY line_no", (step_id,))]


def _key(match):
    """Two lines with the same key would compete for the same file lines."""
    return tuple(sorted((c, norm(v)) for c, v in match.items()))


def _clean(con, step, match, tags):
    cols = {c["col"] for c in step["columns"]}
    outs = {t["key"] for t in db.tag_columns(con, step["dataset"])}
    match = {c: to_text(v) for c, v in match.items() if c in cols and to_text(v)}
    tags = {t: to_text(v) for t, v in tags.items() if t in outs and to_text(v)}
    if not match:
        raise UserError("Fill in at least one column to match on.")
    if not tags:
        raise UserError("Fill in at least one tag to give.")
    return match, tags


def save_rule(con, step_id, match, tags, rule_id=None):
    match, tags = _clean(con, get_step(con, step_id), match, tags)
    existing = list_rules(con, step_id)
    for r in existing:
        if r["id"] != rule_id and _key(r["match"]) == _key(match):
            raise UserError(f"Line {r['line_no']} already matches exactly this. Edit that line instead.")
    values = (json.dumps(match), json.dumps(tags), db.now())
    if rule_id is None:
        line_no = max((r["line_no"] for r in existing), default=0) + 1
        return con.execute(
            "INSERT INTO rules(match, tags, updated_at, step_id, line_no) VALUES(?,?,?,?,?)",
            values + (step_id, line_no)).lastrowid
    if not any(r["id"] == rule_id for r in existing):
        raise UserError("This line has been removed. Reload the page.")
    con.execute("UPDATE rules SET match = ?, tags = ?, updated_at = ? WHERE id = ?", values + (rule_id,))
    return rule_id


def delete_rules(con, ids):
    con.executemany("UPDATE rules SET active = 0, updated_at = ? WHERE id = ?", [(db.now(), i) for i in ids])


def write_workbook(con, path, step_id, with_rules):
    step = get_step(con, step_id)
    cols, tags = step["columns"], db.tag_columns(con, step["dataset"])
    headers = [heading(c) for c in cols] + [t["name"] for t in tags]
    rows = []
    if with_rules:
        rows = [
            [r["match"].get(c["col"]) for c in cols] + [r["tags"].get(t["key"]) for t in tags]
            for r in list_rules(con, step_id)]
    book = Writer(path)
    book.table("Rules", headers, ["text"] * len(headers), rows, added_from=len(cols))
    book.notes("How to fill in", [
        f"{step['name']}: rules for the {DATASETS[step['dataset']]} file",
        "One rule per row. Keep the header row as it is.",
        "Grey columns are compared with the uploaded file. Yellow columns are the tags the line gets.",
        "Leave a grey column blank to mean “anything”. Fill in at least one grey and one yellow column per row.",
        *[f"“{heading(c)}”: the file's {c['name']} must "
          + ("begin with this text." if c["op"] == "starts_with" else "be exactly this.") for c in cols],
        "Upper and lower case are treated the same.",
    ])
    book.close()


def import_workbook(con, path, step_id, replace):
    """Load a filled-in template. Nothing is changed if any row has a problem."""
    step = get_step(con, step_id)
    cols, tags = step["columns"], db.tag_columns(con, step["dataset"])
    names = {}
    for c in cols:
        names[norm_header(c["name"])] = names[norm_header(heading(c))] = c["col"]
    names |= {norm_header(t["name"]): t["key"] for t in tags}
    table = read_table(path, names, min_matches=2)
    missing = [heading(c) for c in cols if c["col"] not in table.index]
    missing += [t["name"] for t in tags if t["key"] not in table.index]
    if missing:
        raise UserError("The sheet is missing these columns: " + ", ".join(missing) + ". Save the template again and copy your lines in.")

    seen, problems, incoming = {}, [], []
    for row_no, cells in table.rows:
        value = {key: cells[pos] for key, pos in table.index.items()}
        try:
            match, out = _clean(con, step, {c["col"]: value[c["col"]] for c in cols}, {t["key"]: value[t["key"]] for t in tags})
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

    existing = {_key(r["match"]): r for r in list_rules(con, step_id)}
    next_no = 1 if replace else max((r["line_no"] for r in existing.values()), default=0) + 1
    result = {"added": 0, "updated": 0, "unchanged": 0, "removed": 0}
    for key, match, out in incoming:
        old = existing.pop(key, None)
        if old is None:
            con.execute(
                "INSERT INTO rules(step_id, line_no, match, tags, updated_at) VALUES(?,?,?,?,?)",
                (step_id, next_no, json.dumps(match), json.dumps(out), db.now()))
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


class Step:
    """One auto tagging step, indexed so that a file line is compared by lookup instead of rule by rule.

    When several rules of a step fit a line, the closest one wins: the one with the longest
    "starts with" text, then the one with the most columns filled in, then the higher line.
    """

    def __init__(self, con, step, dtypes):
        self.id, self.name, self.scope, self._dtypes = step["id"], step["name"], step["scope"], dtypes
        ops = {c["col"]: c["op"] for c in step["columns"]}
        groups = {}
        for r in list_rules(con, step["id"]):
            shape, key, length = [], [], 0
            for col, op in ops.items():
                want = norm(r["match"].get(col))
                if want:
                    cut = len(want) if op == "starts_with" else None
                    shape.append((col, cut))
                    key.append(want)
                    length += cut or 0
            if shape:
                groups.setdefault(((-length, -len(shape)), tuple(shape)), {})[tuple(key)] = r
        self.groups = [(rank, shape, table) for (rank, shape), table in sorted(groups.items(), key=lambda g: g[0])]
        self.cols = sorted({col for _, shape, _ in self.groups for col, _ in shape} | {f["col"] for f in self.scope})
        self._memo = {}

    def best(self, get):
        """The rule for a line, or None. `get` gives a column's value, including tags from earlier steps."""
        values = tuple(get(c) for c in self.cols)
        if values not in self._memo:
            if len(self._memo) > 200_000:
                self._memo.clear()
            line = dict(zip(self.cols, values))
            self._memo[values] = self._find(line) if fits(self.scope, self._dtypes, line.get) else None
        return self._memo[values]

    def _find(self, line):
        values = {c: norm(v) for c, v in line.items()}
        found, found_rank = None, None
        for rank, shape, table in self.groups:
            if found and rank != found_rank:
                break
            hit = table.get(tuple(values[col][:cut] for col, cut in shape))
            if hit and (found is None or hit["line_no"] < found["line_no"]):
                found, found_rank = hit, rank
        return found


def load_steps(con, dataset):
    dtypes = {c["key"]: c["dtype"] for c in db.upload_columns(con)}
    return [Step(con, s, dtypes) for s in list_steps(con, dataset) if s["on"]]
