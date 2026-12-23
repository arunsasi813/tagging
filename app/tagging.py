"""Applying the rules to a period, comparing without saving (test run), and tagging by hand."""
from collections import Counter

from . import db
from .db import UserError, source_key
from .defaults import VALUE
from .query import FROM, Fields
from .rules import RuleTable
from .values import to_text

KEPT = ("manual", "file")  # set by a person or in the uploaded file; a rerun leaves these alone


def plan(con, batch, overwrite=False, only=None):
    """Compare every line's saved tags with what the rules give now (or just the line ids in `only`).

    Yields (line, changes, rule ids) for lines where something differs. A change is
    (tag column, old, new, new source, kind). Both the test run and the rerun use this,
    so a rerun does exactly what the test run showed.
    """
    dataset = batch["dataset"]
    mapping, starts = RuleTable(con, dataset, "mapping"), RuleTable(con, dataset, "starts_with")
    tags = [t["key"] for t in db.tag_columns(con, dataset)]
    columns = [c["key"] for c in db.upload_columns(con)]
    wanted = ["id", "row_no", "mapping_rule_id", "starts_rule_id", *columns, *tags, *map(source_key, tags)]
    for line in con.execute(
            f"SELECT {', '.join(wanted)} FROM lines WHERE batch_id = ? ORDER BY row_no", (batch["id"],)).fetchall():
        if only is not None and line["id"] not in only:
            continue
        m = mapping.best(line)
        # Starts with only fills what Mapping left blank.
        s = starts.best(line) if m is None or any(t not in m["tags"] for t in tags) else None
        changes, sources = [], set()
        for t in tags:
            old, old_source = line[t], line[source_key(t)]
            if m and t in m["tags"]:
                new, source = m["tags"][t], "mapping"
            elif s and t in s["tags"]:
                new, source = s["tags"][t], "starts_with"
            else:
                new, source = None, None
            if old_source in KEPT:
                if new is None or new == old or not overwrite:
                    if new is not None and new != old:
                        changes.append((t, old, new, source, "kept"))
                    continue
                changes.append((t, old, new, source, "changed"))
            elif old != new:
                changes.append((t, old, new, source, "new" if old is None else "removed" if new is None else "changed"))
            elif old_source != source:
                changes.append((t, old, new, source, "same"))
            if source:
                sources.add(source)
        rule_ids = (m["id"] if "mapping" in sources else None, s["id"] if "starts_with" in sources else None)
        if changes or rule_ids != (line["mapping_rule_id"], line["starts_rule_id"]):
            yield line, changes, rule_ids, (m, s)


def rerun(con, batch, overwrite=False, only=None):
    """Save what the rules give. Returns how many lines changed, by kind."""
    tags = [t["key"] for t in db.tag_columns(con, batch["dataset"])]
    counts, updates = Counter(), []
    for line, changes, rule_ids, _ in plan(con, batch, overwrite, only):
        values = {}
        for t in tags:
            values[t], values[source_key(t)] = line[t], line[source_key(t)]
        for t, _, new, source, kind in changes:
            if kind != "kept":
                values[t], values[source_key(t)] = new, source
        for kind in {c[4] for c in changes}:
            counts[kind] += 1
        updates.append((*values.values(), *rule_ids, line["id"]))
    names = [n for t in tags for n in (t, source_key(t))]
    con.executemany(
        f"UPDATE lines SET {', '.join(n + ' = ?' for n in names)}, mapping_rule_id = ?, starts_rule_id = ? WHERE id = ?",
        updates)
    if updates:
        db.touch(con, batch["id"])
    return {k: counts[k] for k in ("new", "changed", "removed", "kept")}


def test_run(con, batch, overwrite=False):
    """What a rerun would change. Nothing is saved."""
    names = {t["key"]: t["name"] for t in db.tag_columns(con, batch["dataset"])}
    counts, groups, lines = Counter(), {}, []
    for line, changes, _, (m, s) in plan(con, batch, overwrite):
        changes = [c for c in changes if c[4] != "same"]
        for kind in {c[4] for c in changes}:
            counts[kind] += 1
        for t, old, new, source, kind in changes:
            rule = {"mapping": m, "starts_with": s}.get(source)
            label = f"{'Mapping' if source == 'mapping' else 'Starts with'} line {rule['line_no']}" if rule else None
            g = groups.setdefault((kind, names[t], old, new, label), [0, 0.0])
            g[0] += 1
            g[1] += line[VALUE] or 0
            lines.append((kind, names[t], old, new, label, line))
    return {
        "lines_checked": batch["line_count"],
        "counts": {k: counts[k] for k in ("new", "changed", "removed", "kept")},
        "groups": [
            dict(zip(("kind", "column", "old", "new", "rule"), key), lines=n, value=v)
            for key, (n, v) in sorted(groups.items(), key=lambda g: -g[1][0])],
        "differences": lines,
    }


def _selection(fields, batch, ids, filters, search):
    if ids is not None:
        if not ids:
            raise UserError("Select at least one line first.")
        return f"l.batch_id = ? AND l.id IN ({','.join('?' * len(ids))})", [batch["id"], *ids]
    where, params = fields.where(filters, search)
    return f"l.batch_id = ? AND {where}", [batch["id"], *params]


def _selected_ids(con, batch, ids, filters, search, expected):
    where, params = _selection(Fields(con, batch["dataset"]), batch, ids, filters, search)
    found = [r[0] for r in con.execute(f"SELECT l.id {FROM} WHERE {where}", params)]
    if len(found) != expected:
        raise UserError(f"The list has changed: {len(found)} lines now match instead of {expected}. Check it and try again.")
    return found


def tag_by_hand(con, batch, values, expected, ids=None, filters=None, search=None):
    allowed = {t["key"] for t in db.tag_columns(con, batch["dataset"])}
    values = {k: to_text(v) for k, v in values.items() if k in allowed and to_text(v)}
    if not values:
        raise UserError("Fill in at least one tag.")
    found = _selected_ids(con, batch, ids, filters, search, expected)
    sets = ", ".join(f"{k} = ?, {source_key(k)} = 'manual'" for k in values)
    con.executemany(f"UPDATE lines SET {sets} WHERE id = ?", [(*values.values(), i) for i in found])
    db.touch(con, batch["id"])
    return len(found)


def reset_to_rules(con, batch, expected, ids=None, filters=None, search=None):
    """Drop hand-made and uploaded tags on the selected lines, then let the rules tag them again."""
    found = _selected_ids(con, batch, ids, filters, search, expected)
    tags = [t["key"] for t in db.tag_columns(con, batch["dataset"])]
    for t in tags:
        con.executemany(
            f"UPDATE lines SET {t} = NULL, {source_key(t)} = NULL WHERE id = ? AND {source_key(t)} IN ('manual', 'file')",
            [(i,) for i in found])
    db.touch(con, batch["id"])
    rerun(con, batch, only=set(found))
    return len(found)
