"""Auto tagging steps, and the rule lines each step holds."""
import json
import re

import numpy as np
import pyarrow as pa

from . import db, patterns
from .db import UserError
from .defaults import DATASETS, STARTS_FLOWN_TAG
from .query import Fields, Sql, condition, lines_of
from .values import norm, norm_code, norm_header, to_text
from .workbook import Writer, read_table


def list_steps(con, dataset):
    names = {c["key"]: c["name"] for c in db.upload_columns(con)}
    loaded = {r[0]: r for r in con.execute("SELECT step_id, COUNT(*), MAX(updated_at) FROM rules WHERE active = 1 GROUP BY step_id")}
    return [
        {"id": s["id"], "name": s["name"], "on": s["state"] == "on", "scope": json.loads(s["scope"]), "role": s["role"], "kind": s["kind"],
         "rules": loaded[s["id"]][1] if s["id"] in loaded else 0, "updated_at": loaded[s["id"]][2] if s["id"] in loaded else None,
         "columns": [c | {"name": names.get(c["col"], c["col"])} for c in json.loads(s["columns"])]}
        for s in con.execute(
            "SELECT * FROM steps WHERE dataset = ? AND state <> 'deleted' ORDER BY position, id", (db.check_dataset(dataset),))]


def get_step(con, step_id):
    row = con.execute("SELECT dataset FROM steps WHERE id = ? AND state <> 'deleted'", (step_id,)).fetchone()
    if row is None:
        raise UserError("This step no longer exists. Open the page again.")
    return next(s for s in list_steps(con, row["dataset"]) if s["id"] == step_id) | {"dataset": row["dataset"]}


def save_step(con, dataset, name, columns, scope, on=True, step_id=None, kind="rules"):
    """Add a step at the end, or change one. What kind a step is never changes."""
    name = (name or "").strip()
    if not name:
        raise UserError("Give the step a name.")
    if name.casefold() in ("manual", "suggestion", "uploaded file"):
        raise UserError(f"“{name}” already has a meaning in the app. Choose another name.")
    if any(s["name"].casefold() == name.casefold() and s["id"] != step_id for s in list_steps(con, dataset)):
        raise UserError(f"There is already a step called {name}.")
    fields = Fields(con, dataset)
    old = get_step(con, step_id) if step_id is not None else None
    kind = old["kind"] if old else kind
    if kind not in ("rules", "conditions"):
        raise UserError("Choose what kind of step this is.")
    if kind == "conditions":
        columns = []
    elif not columns:
        raise UserError("Choose at least one column to compare.")
    if len({c["col"] for c in columns}) != len(columns):
        raise UserError("Each column can be used once per step.")
    for c in columns:
        if fields[c["col"]].kind != "upload" or c["op"] not in ("equals", "pattern"):
            raise UserError("Choose a column from the list.")
    for f in scope:
        if fields[f["col"]].kind == "info":
            raise UserError(f"{fields[f['col']].name} cannot be used to limit a step.")
    fields.where(scope)
    if old and kind == "rules":
        labels = {c["col"]: {"label": c["label"]} for c in old["columns"] if c.get("label")}
        columns = [{"col": c["col"], "op": c["op"]} | labels.get(c["col"], {}) for c in columns]
        needed = {"mapping": "c_nominal", "starts": "c_description"}.get(old["role"])
        if needed and needed not in {c["col"] for c in columns}:
            raise UserError(f"{fields[needed].name} has to stay: the {old['name']} file is loaded into this step.")
        kept, used = {c["col"] for c in columns}, {}
        for r in list_rules(con, step_id):
            for c in r["match"]:
                if c not in kept:
                    used[c] = used.get(c, 0) + 1
        if used:
            raise UserError("Still in use: " + ", ".join(
                f"{fields[c].name} is filled in on {db.plural(n, 'line')}" for c, n in used.items()) + ". Clear it there first.")
    stored = (name, json.dumps(columns), json.dumps(scope), "on" if on else "off")
    if step_id is None:
        return con.execute(
            "INSERT INTO steps(name, columns, scope, state, dataset, kind, position) "
            "SELECT ?, ?, ?, ?, ?, ?, ifnull(max(position), -1) + 1 FROM steps WHERE dataset = ?", (*stored, dataset, kind, dataset)).lastrowid
    con.execute("UPDATE steps SET name = ?, columns = ?, scope = ?, state = ? WHERE id = ?", (*stored, step_id))
    return step_id


def order_steps(con, dataset, ids):
    if sorted(ids) != sorted(s["id"] for s in list_steps(con, dataset)):
        raise UserError("The steps have changed. Open the page again.")
    con.executemany("UPDATE steps SET position = ? WHERE id = ?", list(enumerate(ids)))


def delete_step(con, step_id):
    step = get_step(con, step_id)
    if step["role"]:
        raise UserError(f"The {step['name']} file is loaded into this step, so it cannot be deleted. You can switch it off instead.")
    con.execute("UPDATE steps SET state = 'deleted' WHERE id = ?", (step_id,))
    db.log(con, f"Deleted the {DATASETS[step['dataset']]} step {step['name']}")


def file_heading(col):
    """The column's heading in the rule file."""
    return col.get("label") or col["name"]


def list_rules(con, step_id):
    return [
        {"id": r["id"], "line_no": r["line_no"], "match": json.loads(r["match"]), "tags": json.loads(r["tags"])}
        for r in con.execute("SELECT * FROM rules WHERE step_id = ? AND active = 1 ORDER BY line_no", (step_id,))]


def _compared(text, op):
    return norm_code(text) if op == "equals" else patterns.parse(text).text


def _key(step, match):
    """Two rules with the same key would compete for the same file lines."""
    ops = {c["col"]: c["op"] for c in step["columns"]}
    return tuple(sorted((c, _compared(v, ops.get(c))) for c, v in match.items()))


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


def _clean_case(con, step, match, tags):
    """A rule of a step with conditions: {"all": bool, "conditions": [{col, op, value}]}."""
    fields = Fields(con, step["dataset"])
    conditions = [{"col": c["col"], "op": c["op"], "value": to_text(c.get("value"))} for c in match["conditions"]]
    if not conditions:
        raise UserError("Add at least one condition.")
    for c in conditions:
        if fields[c["col"]].kind == "info":
            raise UserError(f"{fields[c['col']].name} cannot be used in a condition.")
    fields.where(conditions)  # says what is wrong with a condition, if anything
    tags = {t: to_text(v) for t, v in tags.items() if t in {t["key"] for t in fields.tags} and to_text(v)}
    if not tags:
        raise UserError("Fill in at least one tag to give.")
    return {"all": bool(match["all"]), "conditions": conditions}, tags


def check_conditions(con):
    """Every condition still makes sense. A column that becomes a number cannot be compared with a word any more."""
    for dataset in DATASETS:
        fields = Fields(con, dataset)
        for step in list_steps(con, dataset):
            try:
                fields.where(step["scope"])
                for r in list_rules(con, step["id"]) if step["kind"] == "conditions" else []:
                    fields.where(r["match"]["conditions"])
            except UserError as e:
                raise UserError(f"The auto tagging step {step['name']} uses this column. {e.message}") from None


def count_case(con, step_id, match, batch):
    """How many lines of an upload a case fits, by itself, to check it while it is being written."""
    step = get_step(con, step_id)
    fields = Fields(con, step["dataset"])
    if any(fields[c["col"]].kind == "tag" for c in [*match["conditions"], *step["scope"]]):
        return None  # depends on what the other steps give
    parts = [conditions_sql(fields, match)] + ([fields.where(step["scope"])] if step["scope"] else [])
    needs = fields.needs("row_no", filters=[*match["conditions"], *step["scope"]])
    with Sql(l=lines_of(con, step["dataset"], [batch], needs)) as sql:
        return sql.row(f"SELECT COUNT(*) FROM l WHERE {' AND '.join(f'({p})' for p, _ in parts)}", [v for _, values in parts for v in values])[0]


def order_rules(con, step_id, ids):
    """Put the cases of a step with conditions in this order."""
    step = get_step(con, step_id)
    if step["kind"] != "conditions" or sorted(ids) != sorted(r["id"] for r in list_rules(con, step_id)):
        raise UserError("The cases have changed. Open the page again.")
    con.executemany("UPDATE rules SET line_no = ?, updated_at = ? WHERE id = ?", [(n, db.now(), i) for n, i in enumerate(ids, start=1)])


def save_rule(con, step_id, match, tags, rule_id=None):
    step = get_step(con, step_id)
    cases = step["kind"] == "conditions"
    match, tags = (_clean_case if cases else _clean)(con, step, match, tags)
    existing = list_rules(con, step_id)
    for r in existing if not cases else []:
        if r["id"] != rule_id and _key(step, r["match"]) == _key(step, match):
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
    for step in con.execute(f"SELECT DISTINCT step_id FROM rules JOIN steps ON steps.id = step_id AND kind = 'conditions' "
                            f"WHERE rules.id IN ({','.join('?' * len(ids))})", ids).fetchall():
        order_rules(con, step["step_id"], [r["id"] for r in list_rules(con, step["step_id"])])  # cases count 1, 2, 3


def _file_steps(con, step_id):
    """The steps that share this step's rule file: the Starts file holds both BS and Flown rules."""
    step = get_step(con, step_id)
    if step["kind"] == "conditions":
        raise UserError("A step with conditions is filled in on the page. It has no Excel file.")
    if step["role"] != "starts":
        return [step]
    return [get_step(con, r["id"]) for r in con.execute(
        "SELECT id FROM steps WHERE role = 'starts' AND state <> 'deleted' ORDER BY dataset")]


def write_workbook(con, path, step_id, with_rules):
    """The rules in the layout of their own file, so it can be filled in or changed and loaded again."""
    steps = _file_steps(con, step_id)
    shared = steps[0]["role"] == "starts"
    main = steps[0]  # for the shared file this is BS, which has every tag column the file can hold
    rows, used = [], set()
    for step in steps if with_rules else []:
        for r in list_rules(con, step["id"]):
            tags = r["tags"]
            if step["dataset"] == "flown" and shared:
                tags = {STARTS_FLOWN_TAG[0]: tags.get(STARTS_FLOWN_TAG[1])}
            rows.append({"applicable": DATASETS[step["dataset"]]} | r["match"] | tags)
            used |= {k for k, v in rows[-1].items() if v}
    cols = {c["col"]: c for step in steps for c in step["columns"]}
    tags = db.tag_columns(con, main["dataset"])
    if shared:  # Applicable, Text, Primary Tag, Secondary Tag, and anything else that rules made in the app use
        tags = [t for t in tags if t["key"] in ("t_primary_tag", "t_secondary_tag") or t["key"] in used]
    keys = (["applicable"] if shared else []) + list(cols) + [t["key"] for t in tags]
    headers = (["Applicable"] if shared else []) + [file_heading(c) for c in cols.values()] + [t["name"] for t in tags]
    book = Writer(path)
    book.table("Starts" if shared else main["name"][:31], headers, ["text"] * len(headers),
               [[r.get(k) for k in keys] for r in rows], added_from=len(headers) - len(tags))
    compared = {"equals": "be this code; leading zeros do not matter", "pattern": "match this text, see the examples below"}
    with_signs = any(c["op"] == "pattern" for c in cols.values())
    book.notes("How to fill in", [
        "Starts rules for BS and Flown" if shared else f"{main['name']} rules for {DATASETS[main['dataset']]}",
        "One rule per row. Keep the header row as it is.",
        "Grey columns say which lines a rule is for. Yellow columns are the tags those lines get.",
        *(["Applicable: BS or Flown. For Flown only the Primary Tag is used; it goes into the TAG column."] if shared else []),
        *[f"{file_heading(c)}: the line's {c['name']} must {compared[c['op']]}. Blank means any." for c in cols.values()],
        "Capitals and extra spaces do not matter.",
        *(["", "% stands for any text and * for any single character:", *(f"{text}     {meaning}" for text, meaning in patterns.HELP)] if with_signs else []),
    ])
    book.close()


def _applicable(value):
    words = set(re.findall(r"[a-z]+", norm(value)))
    if "both" in words:
        return list(DATASETS)
    found = [d for d in DATASETS if d in words]
    if not found or words - set(DATASETS) - {"and"}:
        raise UserError(f"Applicable has to be BS or Flown, not “{to_text(value) or 'blank'}”.")
    return found


def import_workbook(con, path, step_id, replace):
    """Load a rule file. Nothing is changed if any row has a problem."""
    steps = {s["dataset"]: s for s in _file_steps(con, step_id)}
    shared = len(steps) > 1
    main = steps["bs"] if shared else next(iter(steps.values()))
    names = {norm_header(t["name"]): t["key"] for t in db.tag_columns(con, main["dataset"])}
    for step in steps.values():
        for c in step["columns"]:
            names |= {norm_header(h): c["col"] for h in (c["name"], file_heading(c))}
    if shared:
        names["applicable"] = "applicable"
    if main["role"] == "mapping":
        names["conc"] = "conc"  # Nominal and Sub joined together: nothing the two columns do not say already
    table = read_table(path, names, min_matches=2)

    # Columns added to the Mapping or Starts step in the app are welcome in its file, but not needed.
    own = {"mapping": ("c_nominal", "c_sub_nominal"), "starts": ("c_description",)}.get(main["role"])
    needed = {c["col"]: file_heading(c) for c in main["columns"] if own is None or c["col"] in own}
    if shared:
        needed = {"applicable": "Applicable"} | needed
    missing = [h for key, h in needed.items() if key not in table.index]
    tag_names = {t["key"]: t["name"] for t in db.tag_columns(con, main["dataset"])}
    if missing or not set(tag_names) & set(table.index):
        raise UserError("The sheet is missing these columns: " + ", ".join(missing or ["at least one tag column, such as " + next(iter(tag_names.values()))]) + ".")
    expected = ("t_primary_tag", "t_secondary_tag") if shared else tag_names

    rows, problems, blank, repeated = {d: {} for d in steps}, [], [], 0
    for row_no, cells in table.rows:
        value = {key: cells[pos] for key, pos in table.index.items()}
        tags = {t: to_text(value.get(t)) for t in tag_names if to_text(value.get(t))}
        match = {c["col"]: to_text(value.get(c["col"])) for s in steps.values() for c in s["columns"] if to_text(value.get(c["col"]))}
        if not tags and not match:
            continue  # left-over formulas under the last row
        if not tags:
            blank.append(row_no)
            continue
        try:
            for dataset in _applicable(value["applicable"]) if shared else steps:
                step, given = steps[dataset], tags
                if shared and dataset == "flown":
                    given = {STARTS_FLOWN_TAG[1]: tags[STARTS_FLOWN_TAG[0]]} if STARTS_FLOWN_TAG[0] in tags else {}
                    if not given:
                        blank.append(row_no)
                        continue
                first = {"mapping": "c_nominal", "starts": "c_description"}.get(step["role"])
                if first and first not in match:
                    raise UserError(f"{next(file_heading(c) for c in step['columns'] if c['col'] == first)} is empty.")
                found, out = _clean(con, step, match, given)
                key = _key(step, found)
                if key not in rows[dataset]:
                    rows[dataset][key] = (row_no, found, out)
                elif rows[dataset][key][2] == out:
                    repeated += 1
                else:
                    raise UserError(f"is for the same lines as row {rows[dataset][key][0]}, but gives other tags.")
        except UserError as e:
            problems.append(f"Row {row_no}: {e.message}")
    if problems:
        raise UserError(f"Nothing was loaded. Fix {db.plural(len(problems), 'row')} in the Excel file first.", problems[:50])
    if not any(rows.values()):
        raise UserError("The sheet has no rows with tags under the header.")
    return {
        "loaded": [{"dataset": d, "step": steps[d]["name"]} | _store(con, steps[d], rows[d], replace) for d in steps],
        "blank": blank, "repeated": repeated, "ignored": table.extra,
        "missing": [tag_names[t] for t in expected if t not in table.index]}


def _store(con, step, incoming, replace):
    """Add or update a step's rules. With replace, rules that are not in the file go."""
    existing = {_key(step, r["match"]): r for r in list_rules(con, step["id"])}
    next_no = 1 if replace else max((r["line_no"] for r in existing.values()), default=0) + 1
    result = {"added": 0, "updated": 0, "unchanged": 0, "removed": 0}
    for key, (_, match, out) in incoming.items():
        old = existing.pop(key, None)
        if old is None:
            con.execute(
                "INSERT INTO rules(step_id, line_no, match, tags, updated_at) VALUES(?,?,?,?,?)",
                (step["id"], next_no, json.dumps(match), json.dumps(out), db.now()))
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


def mapped_nominals(con):
    """The nominals in the Mapping master, which are all BS: {as compared: as written}."""
    return {norm_code(r["match"]["c_nominal"]): r["match"]["c_nominal"] for s in list_steps(con, "bs") if s["role"] == "mapping"
            for r in list_rules(con, s["id"]) if "c_nominal" in r["match"]}


# ---------------------------------------------------------------- running the steps over many lines at once

class Step:
    """One switched-on auto tagging step, turned into SQL so that it looks at all lines together.

    A line gets the rule of the step that is closest to it: the one with the most letters (not counting
    % and *), an exact text before one with signs, then the one with the most columns filled in, then the
    higher line. In a step with conditions every rule that fits a line gives its tags, from top to bottom.
    """

    def __init__(self, con, step, fields):
        self.id, self.name, self.kind, self._fields = step["id"], step["name"], step["kind"], fields
        self.scope = fields.where(step["scope"]) if step["scope"] else None
        self.rules = list_rules(con, step["id"])
        uses = {f["col"] for f in step["scope"]}
        self.texts = set()  # columns compared as text
        if self.kind == "conditions":
            uses |= {c["col"] for r in self.rules for c in r["match"]["conditions"]}
        else:
            self._sort(step["columns"])
            uses |= self.texts
        self.columns = {need for col in uses for need in fields[col].needs}
        self.looks_at_tags = any(fields[col].kind == "tag" for col in uses)

    def _sort(self, columns):
        """Put the rules in the order they win, and apart by how they compare, so each kind is one lookup."""
        ranked = []
        for r in self.rules:
            shape, key, letters, signs = [], [], 0, False
            for c in columns:
                want = r["match"].get(c["col"])
                if not want:
                    continue
                if c["op"] == "equals":
                    shape.append((c["col"], "code", 0))
                    key.append(norm_code(want))
                    continue
                p = patterns.parse(want)
                shape.append((c["col"], p.kind, p.size if p.kind == "start" else 0))
                key.append(patterns.like(want) if p.kind == "other" else p.start)
                letters, signs = letters + p.size, signs or p.kind != "exact"
            if shape:
                ranked.append(((-letters, signs, -len(shape), r["line_no"]), tuple(shape), key, r))
        ranked.sort(key=lambda r: r[0])
        self.rules = [r for *_, r in ranked]
        self._lookups = {}
        for at, (_, shape, key, _) in enumerate(ranked):
            self._lookups.setdefault(shape, []).append([at, *key])
        self.texts = {col for shape in self._lookups for col, _, _ in shape}

    def label(self, rule):
        return f"{self.name}, {'case' if self.kind == 'conditions' else 'line'} {rule['line_no']}"

    def find(self, sql):
        """Yields (positions of lines, number of the rule for each). `l` holds the lines with the tags given so far."""
        where, params = self.scope or ("TRUE", [])
        if self.kind == "conditions":
            for at, rule in enumerate(self.rules):
                fits, more = conditions_sql(self._fields, rule["match"])
                found = sql.arrays(f"SELECT l.pos FROM l WHERE ({fits}) AND ({where})", [*more, *params])["pos"]
                yield found, np.full(len(found), at)
            return
        parts, values = [], []
        for n, (shape, rules) in enumerate(self._lookups.items()):
            sql.add(f"r{n}", pa.table([pa.array(c) for c in zip(*rules)], names=["rule", *(f"k{i}" for i in range(len(shape)))]))
            on = []
            for i, (col, kind, size) in enumerate(shape):
                left = {"code": f"l.code_{col}", "exact": f"l.text_{col}", "start": f"left(l.text_{col}, {size})", "other": f"l.text_{col}"}[kind]
                on.append(f"{left} LIKE r.k{i} ESCAPE '\\'" if kind == "other" else f"{left} = r.k{i}")
            parts.append(f"SELECT l.pos, r.rule FROM l JOIN r{n} r ON {' AND '.join(on)} WHERE {where}")
            values += params
        if parts:
            found = sql.arrays(f"SELECT pos, min(rule) AS rule FROM ({' UNION ALL '.join(parts)}) GROUP BY pos", values)
            yield found["pos"], found["rule"]


def conditions_sql(fields, match):
    """The conditions of one case as (sql, params): all of them have to hold, or any of them."""
    parts = [condition(fields[c["col"]], c["op"], c.get("value")) for c in match["conditions"]]
    return (" AND " if match["all"] else " OR ").join(f"({part})" for part, _ in parts), [v for _, values in parts for v in values]


def load_steps(con, dataset):
    fields = Fields(con, dataset)
    return [Step(con, s, fields) for s in list_steps(con, dataset) if s["on"]]
