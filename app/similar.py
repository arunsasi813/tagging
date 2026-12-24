"""Grouping untagged lines by how alike their descriptions are, and suggesting tags from past tagging."""
import re
import threading
from collections import Counter, OrderedDict, defaultdict
from functools import lru_cache

import numpy as np
from rapidfuzz import fuzz, process

from . import db, store
from .defaults import NOMINAL, VALUE
from .query import Fields, Sql, lines_of
from .values import norm

BLOCK = 256
NEAR = 5             # descriptions within this many points of the closest one also get a say
OTHER_NOMINAL = 0.85  # a match under another nominal counts for less


@lru_cache(maxsize=200_000)
def clean(text, ignore_numbers=True):
    """The part of a description that is compared. Case and spacing never matter."""
    whole = norm(text)
    if not ignore_numbers:
        return whole
    words = [w for w in re.sub(r"\d+", " ", whole).split() if any(c.isalpha() for c in w)]
    return " ".join(words) or whole


def alike(some, others, at_least):
    """How alike each pair is, from 0 to 100; anything under `at_least` comes out as 0."""
    return process.cdist(some, others, scorer=fuzz.ratio, score_cutoff=at_least, dtype=np.float32, workers=-1)


# ---------------------------------------------------------------- grouping

def group_texts(counts, percent):
    """Group texts around the most common ones. Returns {text: (the text its group formed around, how alike)}."""
    texts = [t for t, _ in sorted(counts.items(), key=lambda c: (-c[1], c[0]))]
    if percent >= 100:
        return {t: (t, 100.0) for t in texts}
    owner, left = {}, np.arange(len(texts))
    pool = np.array(texts, dtype=object)
    while len(left):
        leaders = left[:BLOCK]
        scores = alike(pool[leaders], pool[left], percent)
        for i, leader in enumerate(leaders):
            if leader in owner:
                continue
            for at in np.nonzero(scores[i] >= percent)[0]:
                owner.setdefault(left[at], (leader, float(scores[i][at])))
            owner[leader] = (leader, 100.0)
        left = np.array([i for i in left if i not in owner], dtype=int)
    return {texts[i]: (texts[leader], score) for i, (leader, score) in owner.items()}


def groups(con, batch, percent, ignore_numbers, filters, search):
    """The lines the filters match, grouped by description. Largest groups first."""
    dataset = batch["dataset"]
    fields = Fields(con, dataset)
    tags = [t["key"] for t in fields.tags]
    where, params = fields.where(filters, search)
    with Sql(l=lines_of(con, dataset, [batch])) as sql:
        rows = sql.rows(
            f"SELECT l.row_no, l.{NOMINAL}, l.c_description, l.{VALUE}, {', '.join('l.' + t for t in tags)} "
            f"FROM l WHERE {where} ORDER BY l.row_no", params)
    texts = Counter(clean(r[2], ignore_numbers) for r in rows)
    owner = group_texts(texts, percent)
    found = {}
    for row_no, nominal, description, value, *have in rows:
        leader, score = owner[clean(description, ignore_numbers)]
        g = found.setdefault(leader, {
            "ids": [], "value": 0.0, "nominals": Counter(), "wordings": Counter(), "alike": 100.0, "keys": Counter()})
        g["ids"].append(row_no)
        g["value"] += value or 0
        g["nominals"][nominal] += 1
        g["wordings"][description] += 1
        g["alike"] = min(g["alike"], score)
        g["keys"][nominal, description, tuple(have)] += 1
    return sorted(found.values(), key=lambda g: (-len(g["ids"]), -abs(g["value"])))


# ---------------------------------------------------------------- suggestions

class Past:
    """Everything tagged so far for one file, boiled down to distinct (nominal, description, tags)."""

    def __init__(self, tags, parts):
        self.tags = tags
        merged = {}
        for part in parts:  # newest month first, so examples are recent
            for key, (lines, example) in part.items():
                if key in merged:
                    merged[key][0] += lines
                else:
                    merged[key] = [lines, example]
        self.by_text = defaultdict(list)
        for (nominal, text, tagged), (lines, example) in merged.items():
            self.by_text[text].append((nominal, tagged, lines, example))
        self.texts = np.array(list(self.by_text), dtype=object)


_parts = OrderedDict()  # (path, revision, required tags) -> what one month adds
_lock = threading.Lock()


def _month(con, batch, required):
    key = (str(store.path_of(batch)), batch["revision"], tuple(required))
    with _lock:
        if key in _parts:
            return _parts[key]
    fields = Fields(con, batch["dataset"])
    tags = [t["key"] for t in fields.tags]
    wanted = {NOMINAL, "c_description", VALUE, *tags}
    listed = ", ".join("l." + t for t in tags)
    part = {}
    with Sql(l=lines_of(con, batch["dataset"], [batch], wanted)) as sql:
        # Numbers never matter here, so lines that differ only in numbers are added up by the database first.
        for nominal, shape, lines, row_no, description, value, *tagged in sql.rows(
                f"SELECT l.{NOMINAL}, regexp_replace(l.c_description, '[0-9]+', '0', 'g') AS shape, COUNT(*), MIN(l.row_no), "
                f"arg_min(l.c_description, l.row_no), arg_min(l.{VALUE}, l.row_no), {listed} "
                f"FROM l WHERE {fields['status'].sql} = 'Tagged' AND l.c_description IS NOT NULL GROUP BY l.{NOMINAL}, shape, {listed}"):
            entry = part.setdefault((nominal, clean(shape), tuple(tagged)), [0, None])
            entry[0] += lines
            if entry[1] is None:
                entry[1] = {"period": batch["period"], "row_no": row_no, "nominal": nominal, "description": description, "value": value}
    with _lock:
        for old in [k for k in _parts if k[0] == key[0]]:
            del _parts[old]
        _parts[key] = part
        while len(_parts) > 60:
            _parts.popitem(last=False)
    return part


_past = {}  # dataset -> (which months at which revision, Past)


def past(con, dataset):
    batches = db.active_batches(con, dataset)
    required = [t["key"] for t in db.tag_columns(con, dataset) if t["required"]]
    version = [(str(store.path_of(b)), b["revision"]) for b in batches], required
    if _past.get(dataset, (None,))[0] != version:
        parts = [_month(con, b, required) for b in reversed(batches)]
        _past[dataset] = version, Past([t["key"] for t in db.tag_columns(con, dataset)], parts)
    return _past[dataset][1]


def suggest(known, keys, at_least):
    """Suggest tags for each distinct (nominal, description, tags it already has).

    The percentage is how alike the closest tagged description is, times how often lines like it got the
    same tags. It is lower when the only match is under another nominal. Returns {key: suggestion}.
    """
    found = {}
    keys = [k for k in dict.fromkeys(keys) if k[1]]
    if not len(known.texts) or not keys:
        return found
    texts = list(dict.fromkeys(clean(k[1]) for k in keys))
    by_text = defaultdict(list)
    for k in keys:
        by_text[clean(k[1])].append(k)
    for start in range(0, len(texts), BLOCK):
        block = texts[start:start + BLOCK]
        scores = alike(np.array(block, dtype=object), known.texts, max(at_least, 1))
        for text, row in zip(block, scores):
            near = np.nonzero(row)[0]
            near = near[np.argsort(-row[near])]
            for key in by_text[text]:
                best = _best(known, key, near, row)
                if best and best["percent"] >= at_least:
                    found[key] = best
    return found


def _best(known, key, near, scores):
    nominal, _, have = key
    for same_nominal in (True, False):
        votes, closest, top = Counter(), {}, None
        for at in near:
            score = float(scores[at])
            if top is not None and score < top - NEAR:
                break
            for other, tagged, lines, example in known.by_text[known.texts[at]]:
                if (other == nominal) != same_nominal or any(h is not None and h != t for h, t in zip(have, tagged)):
                    continue
                top = score if top is None else top
                votes[tagged] += lines
                closest.setdefault(tagged, (score, example))
        if votes:
            tagged, agree = max(votes.items(), key=lambda v: (v[1], closest[v[0]][0]))
            score, example = closest[tagged]
            share = agree / votes.total()
            return {
                "tags": {t: v for t, v in zip(known.tags, tagged) if v is not None},
                "percent": int(score * share * (1 if same_nominal else OTHER_NOMINAL)),
                "alike": int(score), "agree": agree, "of": votes.total(), "same_nominal": same_nominal, "example": example}
    return None


def suggest_for_group(suggestions, keys):
    """One suggestion for a whole group: the most common one, marked down for lines that point elsewhere."""
    totals = defaultdict(lambda: [0.0, None])
    for key, lines in keys.items():
        s = suggestions.get(key)
        if s:
            entry = totals[tuple(sorted(s["tags"].items()))]
            entry[0] += s["percent"] * lines
            if entry[1] is None or s["percent"] > entry[1]["percent"]:
                entry[1] = s
    if not totals:
        return None
    weight, best = max(totals.values(), key=lambda e: e[0])
    return best | {"percent": int(weight / keys.total())}
