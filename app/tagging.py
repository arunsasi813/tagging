"""Running the steps over a period, comparing without saving (test run), and tagging by hand."""
from dataclasses import dataclass

import pyarrow as pa

from . import db, rules, store
from .db import UserError, source_key
from .defaults import VALUE
from .query import Fields, Sql, lines_of
from .values import to_text

KEPT = ("manual", "suggestion", "file")  # set or accepted by a person, or in the uploaded file; a rerun leaves these alone


@dataclass
class Change:
    at: int         # position of the line in the table
    tag: str
    old: str | None
    new: str | None
    source: str | None
    kind: str       # new, changed, removed, kept, or same (only the source differs)
    rule: str | None


def run_steps(con, dataset, table, overwrite=False, only=None):
    """Work out every tag again from the steps, in order. Returns (new table, changes); saves nothing.

    A later step only fills what earlier steps left blank. The test run and the rerun both use this,
    so a rerun does exactly what the test run showed. `only` limits it to these row numbers.
    """
    steps = rules.load_steps(con, dataset)
    tags = [t["key"] for t in db.tag_columns(con, dataset)]
    values = {t: store.values(table, t) for t in tags}
    sources = {t: store.values(table, source_key(t)) for t in tags}
    lines = {c: store.values(table, c) for s in steps for c in s.cols if c not in values}
    changes = []
    for at, row_no in enumerate(table.column("row_no").to_pylist()):
        if only is not None and row_no not in only:
            continue
        kept = {t: values[t][at] for t in tags if sources[t][at] in KEPT}
        given = {}  # tag -> (value, step, rule)

        def get(col):
            if col not in values:
                return lines[col][at]
            ruled = given[col][0] if col in given else None
            return (ruled or kept.get(col)) if overwrite else (kept.get(col) or ruled)

        for step in steps:
            if len(given) == len(tags):
                break
            rule = step.best(get)
            if rule:
                for t, value in rule["tags"].items():
                    if t in values:
                        given.setdefault(t, (value, step, rule))
        for t in tags:
            old, old_source = values[t][at], sources[t][at]
            new, step, rule = given.get(t, (None, None, None))
            source = f"step:{step.id}" if step else None
            if t in kept:
                if new is None or new == old:
                    continue
                kind = "changed" if overwrite else "kept"
            elif old != new:
                kind = "new" if old is None else "removed" if new is None else "changed"
            elif old_source != source:
                kind = "same"
            else:
                continue
            changes.append(Change(at, t, old, new, source, kind, f"{step.name}, line {rule['line_no']}" if step else None))
    for c in changes:
        if c.kind != "kept":
            values[c.tag][c.at], sources[c.tag][c.at] = c.new, c.source
    return _with_tags(table, values, sources), changes


def _with_tags(table, values, sources):
    for t in values:
        table = store.with_column(table, t, pa.array(values[t], pa.string()))
        table = store.with_column(table, source_key(t), pa.array(sources[t], pa.string()))
    return table


def _count_lines(changes):
    lines = {kind: len({c.at for c in changes if c.kind == kind}) for kind in ("new", "changed", "removed", "kept")}
    return lines


def rerun(con, batch, overwrite=False, only=None):
    """Save what the steps give. Returns how many lines changed, by kind."""
    table, changes = run_steps(con, batch["dataset"], store.load(batch), overwrite, only)
    if any(c.kind != "kept" for c in changes):
        store.save(con, batch, table)
    return _count_lines(changes)


def test_run(con, batch, overwrite=False):
    """What a rerun would change. Nothing is saved."""
    names = {t["key"]: t["name"] for t in db.tag_columns(con, batch["dataset"])}
    table = store.load(batch)
    changes = [c for c in run_steps(con, batch["dataset"], table, overwrite)[1] if c.kind != "same"]
    amounts, groups = store.values(table, VALUE), {}
    for c in changes:
        g = groups.setdefault((c.kind, names[c.tag], c.old, c.new, c.rule), [0, 0.0])
        g[0] += 1
        g[1] += amounts[c.at] or 0
    return {
        "lines_checked": batch["line_count"],
        "counts": _count_lines(changes),
        "groups": [
            dict(zip(("kind", "column", "old", "new", "rule"), key), lines=n, value=v)
            for key, (n, v) in sorted(groups.items(), key=lambda g: -g[1][0])],
        "changes": changes, "names": names, "table": table,
    }


# ---------------------------------------------------------------- by hand

def chosen_rows(con, batch, expected, ids=None, filters=None, search=None):
    """The row numbers a person has selected: `ids`, or everything the filters match."""
    if ids is not None:
        if not ids:
            raise UserError("Select at least one line first.")
        found = set(ids) & set(store.load(batch).column("row_no").to_pylist())
    else:
        where, params = Fields(con, batch["dataset"]).where(filters, search)
        with Sql(l=lines_of(con, batch["dataset"], [batch])) as sql:
            found = {r[0] for r in sql.rows(f"SELECT l.row_no FROM l WHERE {where}", params)}
    if len(found) != expected:
        raise UserError(f"The list has changed: {len(found)} lines now match instead of {expected}. Check it and try again.")
    return found


def set_tags(con, batch, per_row, source, only_blank=False):
    """Put tags on lines: {row number: {tag column: value}}. Returns how many lines changed."""
    table = store.load(batch)
    tags = [t["key"] for t in db.tag_columns(con, batch["dataset"])]
    values = {t: store.values(table, t) for t in tags}
    sources = {t: store.values(table, source_key(t)) for t in tags}
    changed = 0
    for at, row_no in enumerate(table.column("row_no").to_pylist()):
        touched = False
        for t, value in (per_row.get(row_no) or {}).items():
            if t in values and value and not (only_blank and values[t][at] is not None):
                values[t][at], sources[t][at], touched = value, source, True
        changed += touched
    if changed:
        store.save(con, batch, _with_tags(table, values, sources))
    return changed


def tag_by_hand(con, batch, values, **selection):
    allowed = {t["key"] for t in db.tag_columns(con, batch["dataset"])}
    values = {k: to_text(v) for k, v in values.items() if k in allowed and to_text(v)}
    if not values:
        raise UserError("Fill in at least one tag.")
    return set_tags(con, batch, dict.fromkeys(chosen_rows(con, batch, **selection), values), "manual")


def reset_to_rules(con, batch, **selection):
    """Drop hand-made, accepted and uploaded tags on the selected lines, then let the steps tag them again."""
    found = chosen_rows(con, batch, **selection)
    table = store.load(batch)
    tags = [t["key"] for t in db.tag_columns(con, batch["dataset"])]
    values = {t: store.values(table, t) for t in tags}
    sources = {t: store.values(table, source_key(t)) for t in tags}
    for at, row_no in enumerate(table.column("row_no").to_pylist()):
        if row_no in found:
            for t in tags:
                if sources[t][at] in KEPT:
                    values[t][at] = sources[t][at] = None
    table, _ = run_steps(con, batch["dataset"], _with_tags(table, values, sources), only=found)
    store.save(con, batch, table)
    return len(found)
