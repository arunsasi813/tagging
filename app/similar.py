"""Grouping lines by how alike their descriptions are, and suggesting tags from past tagging.

Comparing every open line with everything ever tagged takes minutes once there are a million different
descriptions. So what was tagged before is kept in memory with an index (see History), which finds the
few hundred descriptions that can be a close match. Only those are compared letter by letter.
"""
import threading
import time
from collections import OrderedDict
from itertools import count

import numpy as np
import pyarrow as pa
from rapidfuzz import fuzz, process

from . import db, store
from .defaults import NOMINAL, VALUE
from .query import Fields, Sql, engine, lines_of, norm_sql

NEAR = 5              # descriptions within this many points of the closest one also get a say
OTHER_NOMINAL = 0.85  # a match under another nominal counts for less
SMALL = 5000          # up to this many descriptions under a nominal are all compared
SAME_KIND = 80        # with more, this many with the same frequent words,
SAME_WORD = 60        # and this many for each of a description's rarest words
FREQUENT = 200        # a word is frequent from this many descriptions on
BROAD = 0.02          # and really general when this part of them has it
AT_ONCE = 4000        # descriptions looked up in one go; what is on screen can come in between
MOST_GROUPED = 60_000  # different descriptions that are compared with each other when grouping


def clean_sql(sql, ignore_numbers=True):
    """The part of a description that is compared. Case and spacing never matter.

    Without the numbers, words like X7K2PQ go too: letters and digits through each other are a booking
    reference or something like it, and different on every line.
    """
    whole = norm_sql(sql)
    if not ignore_numbers:
        return whole
    text = f"regexp_replace(lower({sql}), '[\\pL0-9]*(\\pL[0-9]+\\pL|[0-9]\\pL+[0-9])[\\pL0-9]*', ' ', 'g')"
    blanks = "0123456789\t\n\r\u00a0\u202f"
    text = f"translate({text}, '{blanks}', '{' ' * len(blanks)}')"
    text = f"trim(regexp_replace(' ' || {text} || ' ', '( +[^\\pL ]+)* +', ' ', 'g'))"  # spaces, and words without a letter
    return f"coalesce(nullif({text}, ''), {whole})"


def _ratio(some, others, at_least):
    """How alike each pair is, from 0 to 100; anything under `at_least` comes out as 0."""
    return process.cdist(some, others, scorer=fuzz.ratio, score_cutoff=at_least, dtype=np.float32, workers=-1)


def _places(scores):
    """Where the scores are not 0: (rows, columns). Nearly all of them are, and this is quick at passing those by."""
    return np.divmod(np.flatnonzero(scores.ravel() != 0), scores.shape[1]) if scores.size else (np.zeros(0, int), np.zeros(0, int))


# ---------------------------------------------------------------- grouping

def group_texts(texts, percent):
    """Group different texts, the most common first, around the first ones that are at least this alike.

    Returns (place of the text each group formed around, how alike) for every text.
    """
    n = len(texts)
    owner, score = np.arange(n), np.full(n, 100, dtype=np.float32)
    if percent >= 100 or n < 2:
        return owner, score
    pool, size = np.array(texts, dtype=object), np.array([len(t) for t in texts])
    shortest = percent / (200 - percent)  # a text that is shorter than this part of the other cannot be this alike
    free, turn = np.ones(n, dtype=bool), np.full(n, -1)
    free[MOST_GROUPED:] = False           # beyond this only the same text is the same group
    at, last = 0, min(n, MOST_GROUPED)
    while at < last:
        leaders = np.nonzero(free[at:last])[0][:512] + at
        if not len(leaders):
            break
        at = leaders[-1] + 1
        low, high = size[leaders].min() * shortest, size[leaders].max() / shortest
        others = np.nonzero(free & (size >= low) & (size <= high))[0]
        others = others[others >= leaders[0]]
        found = _ratio(pool[leaders], pool[others], percent)
        row, col = _places(found)
        free[leaders], turn[leaders] = False, np.arange(len(leaders))
        taken = np.zeros(n, dtype=bool)   # leaders of this round that joined an earlier one
        starts = np.searchsorted(row, np.arange(len(leaders) + 1))
        for i in np.nonzero(np.diff(starts) > 1)[0] if len(row) else []:
            leader = leaders[i]
            if taken[leader]:
                continue
            members = others[col[starts[i]:starts[i + 1]]]
            marks = found[i, col[starts[i]:starts[i + 1]]]
            still = (free[members] | (turn[members] > i)) & ~taken[members]
            members, marks = members[still], marks[still]
            owner[members], score[members], free[members], taken[members] = leader, marks, False, True
        turn[leaders] = -1
    return owner, score


_grouped, _grouping = OrderedDict(), threading.Lock()  # (uploads, percent, ignore numbers, ...) -> {text: (text its group formed around, how alike)}


def _owners(sql, batches, percent, ignore_numbers):
    """Which group each text in `chosen` is in.

    The open lines of a month are always grouped together, whatever is filtered now. So groups stay the same
    while searching, and tagging some of the lines does not compare the rest again.
    """
    needed = [t for t, in sql.rows("SELECT text FROM chosen GROUP BY text ORDER BY count(*) DESC, length(text), text")]
    key = tuple(str(store.path_of(b)) for b in batches), percent, ignore_numbers
    with _grouping:
        known = _grouped.get(key)
        if known is None or any(t not in known for t in needed):
            texts = []
            if len(batches) == 1:
                texts = [t for t, in sql.rows("SELECT text FROM (SELECT " + clean_sql("coalesce(c_description, '')", ignore_numbers) +
                                              " AS text FROM open) GROUP BY text ORDER BY count(*) DESC, length(text), text")]
            if not set(needed) <= set(texts):
                key, texts = (*key, hash(tuple(needed))), needed
            if key not in _grouped:
                owner, score = group_texts(texts, percent)
                _grouped[key] = {t: (texts[o], float(s)) for t, o, s in zip(texts, owner, score)}
            known = _grouped[key]
            while len(_grouped) > 6:
                _grouped.popitem(last=False)
        _grouped.move_to_end(key)
    return pa.table({"text": pa.array(needed, pa.string()), "leader": pa.array([known[t][0] for t in needed], pa.string()),
                     "score": pa.array([known[t][1] for t in needed], pa.float32())})


def groups(con, dataset, batches, percent, ignore_numbers, where, params, needs, shown):
    """The lines that `where` holds for, grouped by description. Returns (totals, the largest groups, what is in them).

    A group has its line numbers as {month: [row numbers]}.
    """
    fields = Fields(con, dataset)
    tags = [t["key"] for t in fields.tags]
    needs = fields.needs("row_no", "status", NOMINAL, "c_description", VALUE, *tags) | needs
    clean = clean_sql("coalesce(c_description, '')", ignore_numbers)
    with Sql(l=lines_of(con, dataset, batches, needs)) as sql:
        listed = ", ".join("l." + t for t in tags)
        sql.run(f"CREATE TEMP TABLE chosen AS SELECT l.period, l.row_no, l.{NOMINAL} AS nominal, l.c_description AS description, l.{VALUE} AS value, "
                f"{clean} AS text, {fields['status'].sql} = 'Tagged' AS done, {listed} FROM l WHERE {where}", params)
        sql.run(f"CREATE TEMP VIEW open AS SELECT l.c_description FROM l WHERE {fields['status'].sql} <> 'Tagged'")
        sql.add("owners", _owners(sql, batches, percent, ignore_numbers))
        sql.run("CREATE TEMP TABLE grouped AS SELECT chosen.*, leader, score FROM chosen JOIN owners USING (text)")
        total, lines, value, wording = sql.row("SELECT COUNT(DISTINCT leader), COUNT(*), fsum(value), COUNT(DISTINCT text) FROM grouped")
        sql.run(f"CREATE TEMP TABLE top AS SELECT row_number() OVER (ORDER BY n DESC, abs(v) DESC, leader) AS g, * FROM ("
                f"SELECT leader, count(*) AS n, coalesce(fsum(value), 0) AS v, min(score) AS alike, count(DISTINCT coalesce(description, '')) AS wordings, count(*) FILTER (done) AS done FROM grouped GROUP BY leader) "
                f"ORDER BY g LIMIT {int(shown)}")
        found = {g: {"lines": n, "value": v, "alike": int(alike), "wordings": wordings, "done": done, "rows": {}, "nominals": [], "description": None}
                 for g, _, n, v, alike, wordings, done in sql.rows("SELECT * FROM top ORDER BY g")}
        for g, period, rows in sql.rows("SELECT g, period, list(row_no ORDER BY row_no) FROM grouped JOIN top USING (leader) GROUP BY g, period ORDER BY g, period"):
            found[g]["rows"][period] = rows
        for g, nominal, _ in sql.rows("SELECT g, nominal, count(*) AS n FROM grouped JOIN top USING (leader) GROUP BY g, nominal ORDER BY g, n DESC, nominal"):
            found[g]["nominals"].append(nominal)
        for g, description in sql.rows("SELECT g, arg_max(description, n) FROM (SELECT g, description, count(*) * 1000000000 - min(row_no) AS n FROM grouped JOIN top USING (leader) GROUP BY g, description) GROUP BY g"):
            found[g]["description"] = description
        for g, *values, n in sql.rows(f"SELECT g, {', '.join(tags)}, count(*) AS n FROM grouped JOIN top USING (leader) GROUP BY ALL ORDER BY g, n DESC"):
            if len(found[g].setdefault("tags", [])) < 3 and any(values):
                found[g]["tags"].append({"lines": n, "tags": {t: v for t, v in zip(tags, values) if v is not None}})
        members = sql.table(f"SELECT g, nominal, description, {', '.join(tags)}, count(*) AS n FROM grouped JOIN top USING (leader) GROUP BY ALL")
    return {"total": total, "lines": lines, "value": value or 0, "partly": wording > MOST_GROUPED and percent < 100}, list(found.values()), members


# ---------------------------------------------------------------- what was tagged before

class History:
    """Everything tagged so far in one file, in tables of the SQL engine:

    texts     every different (nominal, cleaned description), with the part of the index it is in
    entries   how many tagged lines of a month have that text and a set of tags, and the first of them
    asked     descriptions looked up so far, and pairs: what they look like
    The index is made in parts. The first has everything that was tagged at that time, later ones what
    was tagged since. So what has been looked up before only has to be compared with the newest part.
    """
    _numbers = count(1)

    def __init__(self, con, dataset):
        self.lock, self.name, self._sql = threading.RLock(), f"h{next(self._numbers)}", engine()
        self._small, self._counting = 0, threading.Lock()   # how many small questions are waiting: a large one lets them go first
        self.dataset, self.tags = dataset, [t["key"] for t in db.tag_columns(con, dataset)]
        self.months, self.parts, self.cutoff = {}, [], 100
        self.strings = np.empty(0, dtype=object)
        s, tags = self.name, ", ".join(f"{t} VARCHAR" for t in self.tags)
        for table in (f"texts(id INT, nominal VARCHAR, text VARCHAR, part INT)", "entries(id INT, tagset INT, period VARCHAR, lines INT, row_no BIGINT)",
                      f"tagsets(tagset INT, {tags})", "asked(q INT, nominal VARCHAR, text VARCHAR)", "done(q INT, part INT, other BOOLEAN)",
                      "pairs(q INT, id INT, score FLOAT, other BOOLEAN)", "words(part INT, nominal VARCHAR, word VARCHAR, n INT, total INT)",
                      "by_word(part INT, nominal VARCHAR, word VARCHAR, id INT)", "by_kind(part INT, broad BOOLEAN, nominal VARCHAR, kind UBIGINT, id INT)",
                      "small(part INT, nominal VARCHAR, id INT)", "typical(part INT, id INT)"):
            self._run(f"CREATE SCHEMA IF NOT EXISTS {s}")
            self._run(f"CREATE TABLE {s}.{table}")

    def _ask(self, sql, query, params, tables):
        for name, table in tables.items():
            sql.register(name, table)
        return sql.execute(query.replace("h.", self.name + "."), list(params))

    def _run(self, query, params=(), sql=None, **tables):
        return self._ask(sql or self._sql, query, params, tables).fetchall()

    def _arrays(self, query, params=(), sql=None, **tables):
        return self._ask(sql or self._sql, query, params, tables).fetchnumpy()

    def drop(self):
        with self.lock:
            self._run(f"DROP SCHEMA {self.name} CASCADE")
            self._sql.close()

    # ------------------------------------------------------------ keeping up with what is tagged

    def refresh(self, con):
        """Take in what was uploaded and tagged since the last time."""
        batches = {b["period"]: b for b in db.active_batches(con, self.dataset)}
        fields = Fields(con, self.dataset)
        now = {p: (b["id"], b["revision"], fields["status"].sql) for p, b in batches.items()}
        gone, fresh = [p for p in self.months if now.get(p) != self.months[p]], [p for p in now if now[p] != self.months.get(p)]
        if not gone and not fresh:
            return
        if gone:
            self._run(f"DELETE FROM h.entries WHERE period IN ({','.join('?' * len(gone))})", gone)
        if fresh:
            table = lines_of(con, self.dataset, [batches[p] for p in fresh], {"row_no", NOMINAL, "c_description", *self.tags})
            listed = ", ".join("l." + t for t in self.tags)
            self._run(f"CREATE OR REPLACE TEMP TABLE fresh AS SELECT coalesce(l.{NOMINAL}, '') AS nominal, {clean_sql('l.c_description')} AS text, l.period, {listed}, "
                      f"count(*) AS lines, min(l.row_no) AS row_no FROM l WHERE {fields['status'].sql} = 'Tagged' AND l.c_description IS NOT NULL GROUP BY ALL", l=table)
            self._sql.unregister("l")
            same = " AND ".join(f"f.{t} IS NOT DISTINCT FROM s.{t}" for t in self.tags)
            part = (self.parts[-1] if self.parts else 0) + 1
            self._run(f"INSERT INTO h.tagsets SELECT (SELECT count(*) FROM h.tagsets) + row_number() OVER (), * FROM (SELECT DISTINCT {', '.join(self.tags)} FROM fresh f "
                      f"WHERE NOT EXISTS (SELECT 1 FROM h.tagsets s WHERE {same}))")
            new = self._run("INSERT INTO h.texts SELECT (SELECT count(*) FROM h.texts) + row_number() OVER (ORDER BY nominal, text) - 1, nominal, text, ? FROM "
                            "(SELECT DISTINCT nominal, text FROM fresh ANTI JOIN h.texts USING (nominal, text))", [part])[0][0]
            self._run(f"INSERT INTO h.entries SELECT t.id, s.tagset, f.period, f.lines, f.row_no FROM fresh f JOIN h.texts t USING (nominal, text) JOIN h.tagsets s ON {same}")
            self._run("DROP TABLE fresh")
            if new:
                self.strings = np.concatenate([self.strings, self._arrays("SELECT text FROM h.texts WHERE part = ? ORDER BY id", [part])["text"]])
                self._index(part)
        self.months = now
        if len(self.parts) > 12:
            self._join_parts()

    def _join_parts(self):
        """Many small parts are slower than one. The first, large one stays unless the others have grown large too."""
        small = self._run("SELECT count(*) FROM h.texts WHERE part > 1")[0][0]
        part = 2 if small * 3 < len(self.strings) else 1
        again = tuple(p for p in self.parts if p >= part)
        for table in ("done", "words", "by_word", "by_kind", "small", "typical"):
            self._run(f"DELETE FROM h.{table} WHERE part >= ?", [part])
        self._run("DELETE FROM h.pairs WHERE id IN (SELECT id FROM h.texts WHERE part >= ?)", [part])
        self._run("UPDATE h.texts SET part = ? WHERE part >= ?", [part, part])
        self.parts = [p for p in self.parts if p not in again]
        self._index(part)

    def _index(self, part):
        """Find descriptions back by their words. Under a nominal with few of them that is not needed."""
        self._run("CREATE OR REPLACE TEMP TABLE sizes AS SELECT nominal, count(*)::INT AS total FROM h.texts WHERE part = ? GROUP BY nominal", [part])
        self._run(f"INSERT INTO h.small SELECT ?, nominal, id FROM h.texts JOIN sizes USING (nominal) WHERE part = ? AND total <= {SMALL}", [part, part])
        self._run(f"CREATE OR REPLACE TEMP TABLE has AS SELECT DISTINCT id, nominal, {_WORDS} AS word FROM h.texts WHERE part = ?", [part])
        self._run("DELETE FROM has WHERE word = ''")
        self._run("INSERT INTO h.words SELECT ?, nominal, word, count(*), any_value(total) FROM has JOIN sizes USING (nominal) GROUP BY nominal, word", [part])
        self._run(f"INSERT INTO h.by_word SELECT ?, nominal, word, id FROM has QUALIFY row_number() OVER (PARTITION BY nominal, word ORDER BY hash(id)) <= {SAME_WORD}", [part])
        for broad, frequent in ((False, f"n >= {FREQUENT}"), (True, f"n >= {BROAD} * total")):
            self._run(f"INSERT INTO h.by_kind SELECT ?, ?, nominal, kind, id FROM (SELECT id, any_value(nominal) AS nominal, bit_xor(hash(word)) AS kind "
                      f"FROM has JOIN h.words w USING (nominal, word) JOIN sizes USING (nominal) WHERE w.part = ? AND sizes.total > {SMALL} AND {frequent.replace('total', 'sizes.total')} GROUP BY id) "
                      f"QUALIFY row_number() OVER (PARTITION BY nominal, kind ORDER BY hash(id)) <= {SAME_KIND}", [part, broad, part])
        # A few of every kind, for descriptions that turn up under a nominal they were never seen under.
        self._run(f"INSERT INTO h.typical SELECT ?, id FROM (SELECT id, row_number() OVER (PARTITION BY nominal, kind ORDER BY hash(id)) AS n FROM h.by_kind WHERE part = ? AND broad "
                  f"UNION ALL SELECT id, row_number() OVER (PARTITION BY nominal ORDER BY hash(id)) / 10 AS n FROM h.small WHERE part = ?) ORDER BY n, hash(id) LIMIT 10000", [part, part, part])
        self._run("DROP TABLE has")
        self.parts.append(part)

    # ------------------------------------------------------------ finding look-alikes

    def _let_small_ones_first(self):
        waited = 0
        while self._small and waited < 400:  # two seconds at most
            time.sleep(0.005)
            waited += 1

    def _look_up(self, sql, other, small):
        """Compare the descriptions in `now(q)` with the parts of the index they were not compared with yet."""
        while True:
            if not small:
                self._let_small_ones_first()
            with self.lock:
                for part in self.parts:
                    self._run("CREATE OR REPLACE TEMP TABLE asking AS SELECT a.* FROM h.asked a SEMI JOIN now USING (q) ANTI JOIN "
                              f"(SELECT q FROM h.done WHERE part = ? AND other = ?) USING (q) ORDER BY q LIMIT {AT_ONCE}", [part, other], sql)
                    if self._run("SELECT count(*) FROM asking", sql=sql)[0][0]:
                        self._compare(sql, part, other)
                        self._run("INSERT INTO h.done SELECT q, ?, ? FROM asking", [part, other], sql)
                        break
                else:
                    return

    def _compare(self, sql, part, other):
        text = self._arrays("SELECT q, nominal, text FROM asking ORDER BY nominal, q", sql=sql)
        q, nominal, text = text["q"], text["nominal"], np.asarray(text["text"], dtype=object)
        found = []

        def everything(at, ids):
            """Compare each of these descriptions with each of these texts."""
            for i in range(0, len(at), 2000):
                scores = _ratio(text[at[i:i + 2000]], self.strings[ids], self.cutoff)
                row, col = _places(scores)
                found.append((q[at[i:i + 2000]][row], ids[col], scores[row, col]))

        self._run("CREATE OR REPLACE TEMP TABLE has AS SELECT DISTINCT q, nominal, " + _WORDS + " AS word FROM asking", sql=sql)
        if other:
            everything(np.arange(len(q)), self._arrays("SELECT id FROM h.typical WHERE part = ?", [part], sql)["id"])
            pairs = ("SELECT q, id FROM (SELECT q, word FROM has JOIN (SELECT word, sum(n) AS n FROM h.words WHERE part = $part GROUP BY word) USING (word) "
                     "QUALIFY row_number() OVER (PARTITION BY q ORDER BY n, word) <= 3) JOIN h.by_word b USING (word) WHERE b.part = $part "
                     "QUALIFY row_number() OVER (PARTITION BY q, word ORDER BY hash(id)) <= 200")
        else:
            few = self._arrays("SELECT nominal, id FROM h.small WHERE part = ? AND nominal IN (SELECT nominal FROM asking) ORDER BY nominal, id", [part], sql)
            for name in np.unique(few["nominal"]) if len(few["id"]) else []:
                everything(np.nonzero(nominal == name)[0], few["id"][few["nominal"] == name])
            self._run(f"CREATE OR REPLACE TEMP TABLE known_words AS SELECT q, nominal, word, n, total FROM has JOIN h.words w USING (nominal, word) WHERE w.part = ? AND total > {SMALL}", [part], sql)
            kind = "SELECT q, any_value(nominal) AS nominal, bit_xor(hash(word)) AS kind FROM known_words WHERE {} GROUP BY q"
            general = self._arrays(f"SELECT q, dense_rank() OVER (ORDER BY nominal, kind) AS k, nominal, kind FROM ({kind.format(f'n >= {BROAD} * total')}) ORDER BY k", sql=sql)
            texts = self._arrays("SELECT k.id, g.k FROM h.by_kind k JOIN (SELECT DISTINCT k, nominal, kind FROM general) g USING (nominal, kind) WHERE k.part = ? AND k.broad ORDER BY g.k", [part], sql,
                                 general=pa.table({"k": general["k"], "nominal": pa.array(general["nominal"], pa.string()), "kind": general["kind"]}))
            place = np.argsort(q)
            of_kind = place[np.searchsorted(q, general["q"], sorter=place)]
            for k in np.unique(texts["k"]):
                (a, b), (c, d) = np.searchsorted(general["k"], [k, k + 1]), np.searchsorted(texts["k"], [k, k + 1])
                everything(of_kind[a:b], texts["id"][c:d])
            pairs = (f"SELECT q, id FROM ({kind.format(f'n >= {FREQUENT}')}) JOIN h.by_kind k USING (nominal, kind) WHERE k.part = $part AND NOT k.broad "
                     f"UNION SELECT q, id FROM (SELECT q, nominal, word FROM known_words WHERE n < {5 * FREQUENT} "
                     "QUALIFY row_number() OVER (PARTITION BY q ORDER BY n, word) <= 4) JOIN h.by_word b USING (nominal, word) WHERE b.part = $part "
                     "UNION SELECT q, t.id FROM asking JOIN h.texts t USING (nominal, text) JOIN sizes_of z USING (nominal) WHERE t.part = $part")
            self._run(f"CREATE OR REPLACE TEMP TABLE sizes_of AS SELECT DISTINCT nominal FROM h.words WHERE part = ? AND total > {SMALL}", [part], sql)
        likely = self._arrays(pairs.replace("$part", str(int(part))), sql=sql)
        if len(likely["q"]):
            order = np.argsort(q)
            at = order[np.searchsorted(q, likely["q"], sorter=order)]
            scores = process.cpdist(text[at], self.strings[likely["id"]], scorer=fuzz.ratio, score_cutoff=self.cutoff, dtype=np.float32, workers=-1)
            keep = scores > 0
            found.append((likely["q"][keep], likely["id"][keep], scores[keep]))
        if found:
            qs, ids, scores = (np.concatenate(c) for c in zip(*found))
            self._run("INSERT INTO h.pairs SELECT DISTINCT q, id, score, ? FROM new_pairs", [other], sql, new_pairs=pa.table({"q": qs, "id": ids, "score": scores}))

    def suggest(self, lines, at_least):
        """Suggest tags for lines: a table with `pos`, nominal, description and the tags each line already has.

        The percentage is how alike the closest tagged description is, times how often lines like it got the
        same tags. It is lower when the only match is under another nominal. Returns an Arrow table with one
        row per line that has a suggestion.
        """
        small = lines.num_rows <= 1000
        sql = engine()
        with self._counting:
            self._small += small
        try:
            return self._suggest(sql, lines, max(at_least, 1), small)
        finally:
            sql.close()
            with self._counting:
                self._small -= small

    def _suggest(self, sql, lines, at_least, small):
        have = ", ".join(self.tags)
        with self.lock:
            if at_least < self.cutoff:
                self.cutoff = at_least
                self._run("DELETE FROM h.done")
                self._run("DELETE FROM h.pairs")
            self._run(f"CREATE TEMP TABLE lines AS SELECT pos, coalesce(nominal, '') AS nominal, {clean_sql('description')} AS text, {have} FROM new_lines WHERE description IS NOT NULL", sql=sql, new_lines=lines)
            self._run("INSERT INTO h.asked SELECT (SELECT count(*) FROM h.asked) + row_number() OVER (), * FROM (SELECT DISTINCT nominal, text FROM lines ANTI JOIN h.asked USING (nominal, text))", sql=sql)
        self._run(f"CREATE TEMP TABLE questions AS SELECT row_number() OVER () AS k, * FROM (SELECT DISTINCT q, {have} FROM lines JOIN h.asked USING (nominal, text))", sql=sql)
        self._run("CREATE TEMP TABLE answers(k BIGINT, tagset INT, percent INT, alike INT, agree BIGINT, total BIGINT, same_nominal BOOLEAN, period VARCHAR, row_no BIGINT)", sql=sql)
        fits = " AND ".join(f"(n.{t} IS NULL OR n.{t} = s.{t})" for t in self.tags)
        for other in (False, True):
            self._run("CREATE OR REPLACE TEMP TABLE now AS SELECT DISTINCT q FROM questions ANTI JOIN answers USING (k)", sql=sql)
            self._look_up(sql, other, small)
            self._run(f"""INSERT INTO answers
                WITH votes AS (SELECT n.k, e.tagset, p.score, e.lines, e.period, e.row_no FROM questions n JOIN h.pairs p USING (q) JOIN h.entries e USING (id)
                               JOIN h.tagsets s USING (tagset) WHERE p.other = ? AND p.score >= ? AND {fits} AND n.k NOT IN (SELECT k FROM answers)),
                     top AS (SELECT k, max(score) AS score FROM votes GROUP BY k),
                     near AS (SELECT v.* FROM votes v JOIN top USING (k) WHERE v.score >= top.score - {NEAR}),
                     sets AS (SELECT k, tagset, sum(lines) AS agree, max(score) AS score, arg_max({{'p': period, 'r': row_no}}, score * 1e7 + replace(period, '-', '')::INT) AS example
                              FROM near GROUP BY k, tagset)
                SELECT k, tagset, floor(score * agree / total * {OTHER_NOMINAL if other else 1} + 1e-4), floor(score), agree, total, ?, example.p, example.r
                FROM (SELECT *, sum(agree) OVER (PARTITION BY k) AS total FROM sets QUALIFY row_number() OVER (PARTITION BY k ORDER BY agree DESC, score DESC, tagset) = 1)""",
                      [other, at_least, not other], sql)
        self._run("DELETE FROM answers WHERE percent < ?", [at_least], sql)
        same = " AND ".join(f"l.{t} IS NOT DISTINCT FROM n.{t}" for t in self.tags)
        return sql.sql(
            f"SELECT l.pos, {', '.join(f's.{t}' for t in self.tags)}, a.percent, a.alike, a.agree, a.total, a.same_nominal, a.period, a.row_no "
            f"FROM lines l JOIN {self.name}.asked USING (nominal, text) JOIN questions n ON n.q = asked.q AND {same} JOIN answers a USING (k) JOIN {self.name}.tagsets s USING (tagset) ORDER BY l.pos"
        ).to_arrow_table()


_WORDS = "unnest(string_split_regex(text, '[^\\pL]+'))"
_histories, _opening = {}, threading.Lock()


def history(con, dataset):
    """The history of a file in the folder that is open."""
    key = dataset, str(db.data_dir()), tuple(t["key"] for t in db.tag_columns(con, dataset))
    with _opening:
        known = _histories.get(dataset)
        if not known or known[0] != key:
            if known:
                known[1].drop()
            _histories[dataset] = known = key, History(con, dataset)
    return known[1]


def prepare(con, dataset):
    """Read and index what was tagged before, so that the first suggestions do not have to wait for it."""
    found = history(con, dataset)
    with found.lock:
        found.refresh(con)


def suggest(con, dataset, lines, at_least):
    found = history(con, dataset)
    with found.lock:
        found.refresh(con)
    return found.suggest(lines, at_least)


def with_examples(con, dataset, suggestions):
    """Turn rows of suggest() into what the pages show, each with the past line that is closest."""
    batches = {b["period"]: b for b in db.active_batches(con, dataset)}
    tags, lines, ready = [t["key"] for t in db.tag_columns(con, dataset)], {}, []
    for s in suggestions:
        period = s["period"]
        if period not in lines:
            found = store.columns(batches[period], {"row_no", NOMINAL, "c_description", VALUE})
            lines[period] = found, found["row_no"].to_numpy()
        found, row_nos = lines[period]
        at = int(np.nonzero(row_nos == s["row_no"])[0][0])
        ready.append({
            "tags": {t: s[t] for t in tags if s[t] is not None}, "percent": s["percent"], "alike": s["alike"], "agree": int(s["agree"]), "of": int(s["total"]),
            "same_nominal": s["same_nominal"],
            "example": {"period": period, "row_no": s["row_no"], "nominal": found[NOMINAL][at].as_py(), "description": found["c_description"][at].as_py(),
                        "value": found[VALUE][at].as_py()}})
    return ready


def suggest_for_groups(con, dataset, members, at_least):
    """One suggestion for each group: the most common one, marked down for lines that point elsewhere. {group: suggestion}"""
    tags = [t["key"] for t in db.tag_columns(con, dataset)]
    members = members.append_column("pos", pa.array(np.arange(members.num_rows)))
    found = suggest(con, dataset, members.select(["pos", "nominal", "description", *tags]), at_least)
    listed = ", ".join("s." + t for t in tags)
    with Sql(s=found, m=members.select(["pos", "g", "n"])) as sql:
        best = sql.dicts(
            f"SELECT m.g, {listed}, sum(s.percent * m.n) AS weight, arg_max(struct_pack(percent := s.percent, alike := s.alike, agree := s.agree, total := s.total, "
            f"same_nominal := s.same_nominal, period := s.period, row_no := s.row_no), s.percent) AS example FROM s JOIN m USING (pos) GROUP BY m.g, {listed} "
            f"QUALIFY row_number() OVER (PARTITION BY m.g ORDER BY weight DESC) = 1")
        lines = dict(sql.rows("SELECT g, sum(n) FROM m GROUP BY g"))
    ready = with_examples(con, dataset, [b | b["example"] for b in best])
    return {b["g"]: r | {"percent": int(b["weight"] / lines[b["g"]])} for b, r in zip(best, ready)}
