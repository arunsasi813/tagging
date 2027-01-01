"""Looking up lines by the words in them: open ones, tagged ones or all, in one month or every month. Used by the search window."""
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from . import db, similar
from .defaults import NOMINAL, VALUE
from .query import Fields, Sql, has_word, lines_of

PAGE = 100
SHOWN_GROUPS = 100
SCOPES = {"open": "<> 'Tagged'", "tagged": "= 'Tagged'", "all": "IS NOT NULL"}


class Found:
    """The lines that have the words looked for. When no line has every word, the ones with the most of them."""

    def __init__(self, con, dataset, text, scope, period, all_columns, only=None):
        """`only` keeps to these lines: {month: [row numbers]}."""
        self.con, self.dataset, self.fields, self.only = con, dataset, Fields(con, dataset), only
        months = [period] if period else only
        self.batches = [db.active_batch(con, dataset, p) for p in months] if months else db.active_batches(con, dataset)
        self.words = list(dict.fromkeys((text or "").lower().split()))[:12]
        look_in = [f for f in self.fields.map.values() if f.kind != "info" and f.dtype == "text"] if all_columns else [self.fields["c_description"]]
        parts = [has_word(look_in, w) for w in self.words]
        self.score, self.params = " + ".join(f"{part}::INT" for part, _ in parts) or "0", [v for _, values in parts for v in values]
        self.scope = f"{self.fields['status'].sql} {SCOPES[scope]}"
        self.needs = self.fields.needs("status", *(f.key for f in look_in))
        self.matched = 0

    def lines(self, sort, descending, page):
        """One page of lines, with the totals and the tags that are on them."""
        tags, f = [t["key"] for t in self.fields.tags], self.fields
        shown = ["period", "row_no", NOMINAL, "c_description", VALUE, "status", "tagged_by", *tags]
        table = lines_of(self.con, self.dataset, self.batches, f.needs(*shown, *([sort] if sort else [])) | self.needs)
        table = table.append_column("pos", pa.array(np.arange(table.num_rows)))
        if self.only:
            table = pa.concat_tables([table.filter((pc.field("period") == p) & pc.field("row_no").isin(rows)) for p, rows in self.only.items()])
        listed = ", ".join("l." + t for t in tags)
        with Sql(l=table) as sql:
            # Looking for the words is the slow part, so that is done once; the rest works on what was found.
            sql.run(f"CREATE TEMP TABLE hit AS SELECT l.pos, l.period, l.row_no, l.{VALUE} AS value, {f[sort].sql if sort else 'NULL'} AS sort, {listed}, "
                    f"{self.score} AS score FROM l WHERE {self.scope}" + (" AND score > 0" if self.words else ""), self.params)
            self.matched = sql.row("SELECT max(score) FROM hit")[0] or 0
            sql.run("DELETE FROM hit WHERE score < ?", [self.matched])
            total, value = sql.row("SELECT COUNT(*), fsum(value) FROM hit")
            sql.run(f"CREATE TEMP TABLE page AS SELECT row_number() OVER () AS place, pos FROM (SELECT pos FROM hit ORDER BY sort IS NULL, sort {'DESC' if descending else 'ASC'}, "
                    f"period DESC, row_no LIMIT {PAGE} OFFSET {(max(page, 1) - 1) * PAGE})")
            rows = sql.dicts(f"SELECT {', '.join(f'{f[k].sql} AS {k}' for k in shown)} FROM l JOIN page USING (pos) ORDER BY place")
            used = sql.rows(f"SELECT COUNT(*) AS n, {listed} FROM hit l WHERE {' OR '.join(f'l.{t} IS NOT NULL' for t in tags)} GROUP BY ALL ORDER BY n DESC, {listed} LIMIT 6")
        return {"total": total, "value": value or 0, "rows": rows, "page": page, "size": PAGE,
                "tags_used": [{"lines": n, "tags": {t: v for t, v in zip(tags, values) if v is not None}} for n, *values in used]}

    def groups(self, percent, ignore_numbers, shown):
        with Sql(l=lines_of(self.con, self.dataset, self.batches, self.needs)) as sql:
            where, params = self._best(sql)
        return similar.groups(self.con, self.dataset, self.batches, percent, ignore_numbers, where, params, self.needs, shown)

    def _best(self, sql):
        """The condition that finds the lines, once it is known how many of the words any line has."""
        if not self.words:
            return self.scope, []
        self.matched = sql.row(f"SELECT max({self.score}) FROM l WHERE {self.scope}", self.params)[0] or 0
        if not self.matched:
            return "FALSE", []
        return f"{self.scope} AND {self.score} = {self.matched}", self.params
