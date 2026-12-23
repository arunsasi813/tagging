"""Fields that lines can be shown, filtered and reported by, and the SQL behind them."""
from dataclasses import dataclass

from . import db
from .db import UserError, source_key
from .values import to_number, to_text

OPS = {
    "equals", "not_equals", "one_of", "starts_with", "contains", "greater", "less", "blank", "not_blank",
}
FROM = "FROM lines l JOIN batches b ON b.id = l.batch_id"


@dataclass
class Field:
    key: str
    name: str
    dtype: str
    sql: str
    kind: str  # upload, tag or info


class Fields:
    def __init__(self, con, dataset):
        self.dataset = db.check_dataset(dataset)
        self.tags = db.tag_columns(con, dataset)
        self.map = {}
        for key, name, sql in [
            ("period", "Period", "b.period"),
            ("status", "Tag status", status_sql(self.tags)),
            ("tagged_by", "Tagged by", tagged_by_sql(self.tags)),
        ]:
            self.map[key] = Field(key, name, "text", sql, "info")
        self.map["row_no"] = Field("row_no", "Row in file", "integer", "l.row_no", "info")
        for t in self.tags:
            self.map[t["key"]] = Field(t["key"], t["name"], "text", "l." + t["key"], "tag")
        for c in db.upload_columns(con):
            self.map[c["key"]] = Field(c["key"], c["name"], c["dtype"], "l." + c["key"], "upload")

    def __getitem__(self, key) -> Field:
        # Every column name that reaches SQL passes through here.
        if key not in self.map:
            raise UserError(f"The column “{key}” no longer exists. Choose another one.")
        return self.map[key]

    def where(self, filters, search=None):
        """Turn filters into (sql, params). All filters must hold."""
        parts, params = [], []
        for f in filters or []:
            part, values = self._condition(self[f["col"]], f["op"], f.get("value"))
            parts.append(part)
            params += values
        for word in (search or "").split():
            text = " || ' ' || ".join(
                f"ifnull({f.sql}, '')" for f in self.map.values() if f.kind != "info" and f.dtype == "text")
            parts.append(f"instr(lower({text}), lower(?)) > 0")
            params.append(word)
        return " AND ".join(parts) or "1", params

    def _condition(self, field, op, value):
        sql = field.sql
        if op not in OPS:
            raise UserError(f"Unknown filter “{op}”.")
        if op == "blank":
            return f"{sql} IS NULL", []
        if op == "not_blank":
            return f"{sql} IS NOT NULL", []
        value = to_text(value)
        if value is None:
            raise UserError(f"Enter a value for the {field.name} filter, or remove it.")
        if field.dtype in ("number", "integer") and op in ("equals", "not_equals", "greater", "less", "one_of"):
            def cast(v):
                try:
                    return to_number(v)
                except ValueError:
                    raise UserError(f"{field.name} is a number column, so “{v}” cannot be used to filter it.") from None
            left, mark = sql, "?"
        else:
            def cast(v):
                return v
            left, mark = f"lower(CAST({sql} AS TEXT))", "lower(?)"
        if op == "equals":
            return f"{left} = {mark}", [cast(value)]
        if op == "not_equals":
            return f"({sql} IS NULL OR {left} <> {mark})", [cast(value)]
        if op == "greater":
            return f"{left} > {mark}", [cast(value)]
        if op == "less":
            return f"{left} < {mark}", [cast(value)]
        if op == "one_of":
            items = [cast(v.strip()) for v in value.split(",") if v.strip()]
            return f"{left} IN ({', '.join([mark] * len(items))})", items
        if op == "starts_with":
            return f"substr({left}, 1, length(?)) = {mark}", [value, value]
        return f"instr({left}, {mark}) > 0", [value]


def status_sql(tags):
    required = [t["key"] for t in tags if t["required"]]
    done = " AND ".join(f"l.{k} IS NOT NULL" for k in required)
    some = " OR ".join(f"l.{t['key']} IS NOT NULL" for t in tags)
    return f"CASE WHEN {done} THEN 'Tagged' WHEN {some} THEN 'Part tagged' ELSE 'Untagged' END"


def tagged_by_sql(tags):
    def used(source):
        return "(" + " OR ".join(f"l.{source_key(t['key'])} IS '{source}'" for t in tags) + ")"
    return (
        f"CASE WHEN {used('manual')} THEN 'Manual' WHEN {used('file')} THEN 'Uploaded file' "
        f"WHEN {used('mapping')} AND {used('starts_with')} THEN 'Mapping + Starts with' "
        f"WHEN {used('mapping')} THEN 'Mapping' WHEN {used('starts_with')} THEN 'Starts with' END")
