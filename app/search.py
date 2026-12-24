"""Looking up lines that are already tagged, across every month. Used by the search window."""
from . import db
from .defaults import NOMINAL, VALUE
from .query import Fields, Sql, lines_of

PAGE = 60


def tagged_lines(con, dataset, text, all_columns=False, page=1):
    """Tagged lines whose description has the words searched for.

    When no line has every word, the lines with the most of them are returned instead.
    """
    fields = Fields(con, dataset)
    tags = [t["key"] for t in fields.tags]
    words = (text or "").split()[:12]
    where_to_look = [f for f in fields.map.values() if f.kind != "info" and f.dtype == "text"] if all_columns else [fields["c_description"]]
    shown = ["period", "row_no", NOMINAL, "c_description", VALUE, "tagged_by", *tags]
    needs = fields.needs(*shown, "status", *(f.key for f in where_to_look))
    look_in = " || ' ' || ".join(f"ifnull({f.sql}, '')" for f in where_to_look)
    score = " + ".join([f"(instr(lower({look_in}), lower(?)) > 0)::INT"] * len(words)) or "0"
    tagged = f"{fields['status'].sql} <> 'Untagged'"
    with Sql(l=lines_of(con, dataset, db.active_batches(con, dataset), needs)) as sql:
        best = sql.row(f"SELECT max({score}) FROM l WHERE {tagged}", words)[0]
        if best is None or words and not best:
            return {"words": len(words), "matched": 0, "total": 0, "rows": [], "tags_used": [], "page": 1, "size": PAGE}
        found = f"FROM l WHERE {tagged} AND {score} = ?"
        params = [*words, best]
        total = sql.row(f"SELECT COUNT(*) {found}", params)[0]
        rows = sql.dicts(
            f"SELECT {', '.join(f'{fields[k].sql} AS {k}' for k in shown)} {found} "
            f"ORDER BY l.period DESC, l.row_no LIMIT {PAGE} OFFSET {(max(page, 1) - 1) * PAGE}", params)
        listed = ", ".join("l." + t for t in tags)
        used = sql.rows(f"SELECT COUNT(*) AS n, {listed} {found} GROUP BY {listed} ORDER BY n DESC LIMIT 6", params)
    return {
        "words": len(words), "matched": best, "total": total, "rows": rows, "page": page, "size": PAGE,
        "tags_used": [{"lines": n, "tags": {t: v for t, v in zip(tags, values) if v is not None}} for n, *values in used]}
