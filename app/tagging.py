"""Running the steps over a period, comparing without saving (test run), and tagging by hand."""
from dataclasses import dataclass, field

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from . import db, rules, store
from .db import UserError, source_key
from .defaults import VALUE
from .query import Fields, Sql, lines_of, norm_code_sql, norm_sql, text_sql
from .values import to_text

KEPT = ("manual", "suggestion", "file")  # set or accepted by a person, or in the uploaded file; a rerun leaves these alone
KINDS = (None, "new", "changed", "removed", "kept", "same")  # same: only the source differs
NEW, CHANGED, REMOVED, WAS_KEPT, SAME = range(1, 6)


@dataclass
class Outcome:
    """What the steps give, one array per tag column with an entry for every line."""
    table: pa.Table                              # the lines with their new tags
    old: dict = field(default_factory=dict)      # {tag: what the line has now}
    new: dict = field(default_factory=dict)      # {tag: what the steps give}
    kind: dict = field(default_factory=dict)     # {tag: what that means, a place in KINDS}
    rule: dict = field(default_factory=dict)     # {tag: which rule gave it, a place in labels; -1 is none}
    labels: list = field(default_factory=list)   # the rules, as people see them
    sources: list = field(default_factory=list)  # the step each of those rules is in

    def changed(self):
        return any(((k != 0) & (k != WAS_KEPT)).any() for k in self.kind.values())

    def count_lines(self):
        """How many lines have at least one change of each kind."""
        return {KINDS[n]: int(np.logical_or.reduce([k == n for k in self.kind.values()]).sum()) for n in (NEW, CHANGED, REMOVED, WAS_KEPT)}

    def differences(self, names, *columns):
        """Every difference as a table: pos, tag, kind, old, new, rule, and these columns of the line."""
        labels, parts = pa.array(self.labels, pa.string()), []
        for t, kind in self.kind.items():
            at = np.nonzero((kind != 0) & (kind != SAME))[0]
            rule = self.rule[t][at]
            parts.append(pa.table({
                "pos": at, "tag": pa.array([names[t]] * len(at), pa.string()), "kind": pa.array([KINDS[k] for k in kind[at]], pa.string()),
                "old": self.old[t].take(at), "new": self.new[t].take(at), "rule": labels.take(pa.array(rule, mask=rule < 0))}))
        found = pa.concat_tables(parts).sort_by([("pos", "ascending")])
        for c in columns:
            found = found.append_column(c, self.table.column(c).take(found.column("pos")))
        return found


def _plain(table, key):
    """A text column as one array."""
    if key not in table.column_names:
        return pa.nulls(table.num_rows, pa.string())
    return pa.chunked_array(table.column(key)).cast(pa.string()).combine_chunks()


def _one_of(array, values):
    return pc.is_in(array, value_set=pa.array(values, pa.string())).to_numpy(zero_copy_only=False)


def _only(array, mask):
    """The array with blanks where the mask does not hold."""
    return pc.if_else(pa.array(mask), array, None)


def run_steps(con, dataset, table, overwrite=False, only_blank=False, chosen=None):
    """Work out every tag again from the steps, in order. Returns an Outcome; saves nothing.

    A later step only fills what earlier steps left blank. The test run and the rerun both use this,
    so a rerun does exactly what the test run showed. With `only_blank` every tag that is there stays.
    `chosen` limits it to the steps with these ids.
    """
    n, steps, tags = table.num_rows, rules.load_steps(con, dataset), [t["key"] for t in db.tag_columns(con, dataset)]
    steps = [s for s in steps if chosen is None or s.id in chosen]
    old, source = {t: _plain(table, t) for t in tags}, {t: _plain(table, source_key(t)) for t in tags}
    is_kept = {t: pc.is_valid(old[t]).to_numpy(zero_copy_only=False) if only_blank else _one_of(source[t], KEPT) for t in tags}
    kept = {t: _only(old[t], is_kept[t]) for t in tags}
    given = {t: np.full(n, -1) for t in tags}                          # which rule gave it, counted over all steps
    labels, sources, gives = [], [], {t: [] for t in tags}             # of each of those rules
    lines = _compared(con, dataset, table, steps)

    def now(t):
        """A tag as it stands while the steps run."""
        ruled = _take(gives[t], given[t])
        return pc.coalesce(ruled, kept[t]) if overwrite else pc.coalesce(kept[t], ruled)

    for step in steps:
        first = len(labels)
        for rule in step.rules:
            labels.append(step.label(rule))
            sources.append(f"step:{step.id}")
            for t in tags:
                gives[t].append(rule["tags"].get(t))
        with Sql(l=lines) as sql:
            stale = step.looks_at_tags
            for at, rule in _with_fresh_tags(step, sql, lines, tags, now, stale):
                rule = rule + first
                for t in tags:
                    has = np.array([v is not None for v in gives[t]], dtype=bool)[rule]
                    free = has & (given[t][at] < 0)
                    given[t][at[free]] = rule[free]

    outcome = Outcome(table, old=old, rule=given, labels=labels, sources=sources)
    for t in tags:
        new, ruled = _take(gives[t], given[t]), given[t] >= 0
        new_source = _take(sources, given[t])
        was = pc.is_valid(old[t]).to_numpy(zero_copy_only=False)
        differs = ~pc.equal(pc.fill_null(old[t], "\0"), pc.fill_null(new, "\0")).to_numpy(zero_copy_only=False)
        other_source = ~pc.equal(pc.fill_null(source[t], "\0"), pc.fill_null(new_source, "\0")).to_numpy(zero_copy_only=False)
        by_rule = np.where(~was, NEW, np.where(ruled, CHANGED, REMOVED))
        by_person = np.where(ruled, CHANGED if overwrite else WAS_KEPT, 0)
        kind = np.where(differs, np.where(is_kept[t], by_person, by_rule), np.where(~is_kept[t] & other_source, SAME, 0))
        write = (kind != 0) & (kind != WAS_KEPT)
        outcome.new[t], outcome.kind[t] = new, kind
        table = store.with_column(table, t, store.as_kept(t, pc.if_else(pa.array(write), new, old[t])))
        table = store.with_column(table, source_key(t), store.as_kept(source_key(t), pc.if_else(pa.array(write), new_source, source[t])))
    outcome.table = table
    return outcome


def _take(values, places):
    return pa.array(values or [None], pa.string()).take(pa.array(places, mask=places < 0))


def _compared(con, dataset, table, steps):
    """The columns the steps look at, with the texts that rules compare made ready once."""
    fields, lines = Fields(con, dataset), {"pos": pa.array(np.arange(table.num_rows))}
    for key in {c for s in steps for c in s.columns}:
        if not store.is_tag(key):
            lines[key] = table.column(key) if key in table.column_names else pa.nulls(table.num_rows, pa.string())
    lines = pa.table(lines)
    texts = sorted({c for s in steps for c in s.texts})
    if texts:
        with Sql(l=lines) as sql:
            ready = sql.table(f"SELECT pos, {', '.join(f'coalesce({norm_sql(text_sql(fields[c]))}, {chr(39) * 2}) AS text_{c}' for c in texts)} FROM l ORDER BY pos")
        with Sql(l=ready) as sql:
            ready = sql.table(f"SELECT *, {', '.join(f'{norm_code_sql(f'text_{c}')} AS code_{c}' for c in texts)} FROM l ORDER BY pos")
        for c in ready.column_names[1:]:
            lines = lines.append_column(c, ready.column(c))
    return lines


def _with_fresh_tags(step, sql, lines, tags, now, needed):
    """Run a step. When it looks at tags, its cases see the ones that earlier steps and cases gave."""
    def refresh():
        if needed:
            sql.add("l", pa.table({c: lines.column(c) for c in lines.column_names} | {t: now(t) for t in tags}))
    refresh()
    for found in step.find(sql):
        yield found
        if step.kind == "conditions":
            refresh()


def auto_tag(con, batch, chosen=None):
    """Run the steps on what is still blank. Tags that are there stay, whoever gave them.

    Returns how many lines got a tag, and how many from each step.
    """
    steps = {s["id"]: s["name"] for s in rules.list_steps(con, batch["dataset"]) if s["on"]}
    chosen = list(steps) if chosen is None else chosen
    if not set(chosen) <= set(steps):
        raise UserError("The steps have changed. Open the page again.")
    if not chosen:
        raise UserError("Choose at least one step to run.")
    outcome = run_steps(con, batch["dataset"], store.load(batch), only_blank=True, chosen=set(chosen))
    if outcome.changed():
        store.save_tags(con, batch, outcome.table)
    step_of = np.array([*outcome.sources, None], dtype=object)  # the last one is for lines without a rule
    by = {i: np.zeros(batch["line_count"], dtype=bool) for i in steps if i in chosen}
    for t, kind in outcome.kind.items():
        given = np.where(kind == NEW, step_of[outcome.rule[t]], None)
        for i in by:
            by[i] |= given == f"step:{i}"
    return {"filled": outcome.count_lines()["new"], "steps": [{"name": steps[i], "lines": int(found.sum())} for i, found in by.items()]}


def rerun(con, batch, overwrite=False):
    """Save what the steps give. Returns how many lines changed, by kind."""
    outcome = run_steps(con, batch["dataset"], store.load(batch), overwrite)
    if outcome.changed():
        store.save_tags(con, batch, outcome.table)
    return outcome.count_lines()


def test_run(con, batch, overwrite=False):
    """What a rerun would change. Nothing is saved."""
    names = {t["key"]: t["name"] for t in db.tag_columns(con, batch["dataset"])}
    outcome = run_steps(con, batch["dataset"], store.load(batch), overwrite)
    columns = [c for c in outcome.table.column_names if not store.is_tag(c)]
    changes = outcome.differences(names, *columns)
    with Sql(c=changes) as sql:
        groups = sql.dicts(f"SELECT kind, tag AS column, old, new, rule, COUNT(*) AS lines, coalesce(SUM({VALUE}), 0) AS value "
                           "FROM c GROUP BY ALL ORDER BY lines DESC, kind, tag, old, new, rule")
    return {"lines_checked": batch["line_count"], "counts": outcome.count_lines(), "groups": groups, "changes": changes}


# ---------------------------------------------------------------- by hand

def chosen_rows(con, batch, expected, ids=None, filters=None, search=None):
    """The row numbers a person has selected: `ids`, or everything the filters match."""
    row_nos = store.columns(batch, {"row_no"})["row_no"].to_numpy()
    if ids is not None:
        if not ids:
            raise UserError("Select at least one line first.")
        found = row_nos[np.isin(row_nos, np.array(ids, dtype=np.int64))]
    else:
        fields = Fields(con, batch["dataset"])
        where, params = fields.where(filters, search)
        needs = fields.needs("row_no", filters=filters or []) | fields.searched(search)
        with Sql(l=lines_of(con, batch["dataset"], [batch], needs)) as sql:
            found = np.sort(sql.arrays(f"SELECT l.row_no FROM l WHERE {where}", params)["row_no"])
    if len(found) != expected:
        raise UserError(f"The list has changed: {len(found)} lines now match instead of {expected}. Check it and try again.")
    return found


def set_tags(con, batch, rows, given, source, only_blank=False):
    """Put tags on lines: `given` is {tag column: one value, or one for each row}. Returns how many lines changed."""
    table = store.load(batch)
    row_nos = table.column("row_no").to_numpy()
    order = np.argsort(row_nos, kind="stable")
    at = order[np.searchsorted(row_nos, rows, sorter=order)] if len(rows) else np.array([], dtype=int)
    touched = np.zeros(len(at), dtype=bool)
    for t in [t["key"] for t in db.tag_columns(con, batch["dataset"]) if t["key"] in given]:
        tags, sources = store.texts(table, t), store.texts(table, source_key(t))
        new = given[t] if isinstance(given[t], np.ndarray) else np.full(len(at), given[t], dtype=object)
        put = np.array([bool(v) for v in new], dtype=bool)
        if only_blank:
            put &= np.array([v is None for v in tags[at]], dtype=bool)
        tags[at[put]], sources[at[put]] = new[put], source
        touched |= put
        table = store.with_column(table, t, pa.array(tags, pa.string()))
        table = store.with_column(table, source_key(t), pa.array(sources, pa.string()))
    if touched.any():
        store.save_tags(con, batch, table)
    return int(touched.sum())


def tag_by_hand(con, batch, values, **selection):
    allowed = {t["key"] for t in db.tag_columns(con, batch["dataset"])}
    values = {k: to_text(v) for k, v in values.items() if k in allowed and to_text(v)}
    if not values:
        raise UserError("Fill in at least one tag.")
    return set_tags(con, batch, chosen_rows(con, batch, **selection), values, "manual")


def reset_to_rules(con, batch, **selection):
    """Drop hand-made, accepted and uploaded tags on the selected lines, then let the steps tag them again."""
    found, table = chosen_rows(con, batch, **selection), store.load(batch)
    tags = [t["key"] for t in db.tag_columns(con, batch["dataset"])]
    at = np.nonzero(np.isin(table.column("row_no").to_numpy(), found))[0]
    part = table.take(at)
    for t in tags:
        by_rule = ~_one_of(_plain(part, source_key(t)), KEPT)
        for key in (t, source_key(t)):
            part = store.with_column(part, key, _only(_plain(part, key), by_rule))
    part = run_steps(con, batch["dataset"], part).table
    for t in tags:
        for key in (t, source_key(t)):
            whole = store.texts(table, key)
            whole[at] = store.texts(part, key)
            table = store.with_column(table, key, pa.array(whole, pa.string()))
    store.save_tags(con, batch, table)
    return len(found)
