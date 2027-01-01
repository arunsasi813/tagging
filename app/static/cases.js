// A case of a step with conditions: what a line has to have, and the tags it then gets.
import { api, busy, count, describeFilter, dialog, errorNote, fieldsOf, fill, h, icon, iconButton, isNumber, month, opsFor, select, state, tagInputs, tagPills, toast } from "./ui.js";

const fieldsFor = (file) => fieldsOf(file).filter((f) => f.tag || f.key.startsWith("c_"));
const blank = () => ({ col: "c_description", op: "contains", value: "" });

/** The conditions in words, and the tags: how a case looks in the list. */
export function caseSummary(file, rule) {
  const { all, conditions } = rule.match;
  return h("div", { class: "case-text" },
    h("div", { class: "chips" }, conditions.flatMap((c, i) => [i > 0 && h("span", { class: "joiner" }, all ? "and" : "or"), h("span", { class: "chip plain" }, describeFilter(file, c))])),
    h("div", { class: "row tight-row" }, icon("next", 16), tagPills(file, rule.tags)));
}

/** Boxes to fill in conditions with. Returns {el, value()}; `onchange` runs while they are being changed. */
export function conditionsEditor(file, match, onchange) {
  const fields = fieldsFor(file), known = new Map(fields.map((f) => [f.key, f]));
  const given = (match?.conditions || []).filter((c) => known.has(c.col)).map((c) => ({ ...c, value: c.value ?? "" }));
  const conditions = given.length ? given : [blank()];
  let all = match?.all ?? true;
  const rows = h("div", { class: "conditions" }), el = h("div", { class: "stack tight" });

  function draw(focus) {
    fill(el, h("div", { class: "row" }, h("span", {}, "A line gets these tags when"),
      select([["all", "all"], ["any", "any"]], all ? "all" : "any", { "aria-label": "All or any", onchange: (e) => { all = e.target.value === "all"; draw(); onchange?.(); } }), h("span", {}, conditions.length === 1 ? "of this holds:" : "of these hold:")),
    rows, h("div", {}, h("button", { type: "button", class: "quiet little", onclick: () => { conditions.push({ ...blank(), col: conditions.at(-1).col }); draw(conditions.length - 1); onchange?.(); } }, icon("plus", 15), "Add a condition")));
    fill(rows, conditions.map((c, i) => {
      const field = known.get(c.col), ops = opsFor(field.tag ? "text" : field.dtype);
      if (!ops.some(([op]) => op === c.op)) c.op = ops[0][0];
      const value = h("input", { value: c.value, "aria-label": "Value", hidden: c.op.endsWith("blank"), autocomplete: "off",
        type: field.dtype === "date" && c.op !== "one_of" ? "date" : "text", placeholder: isNumber(field.dtype) ? "0.00" : c.op === "matches" ? "REFUND%UK" : c.op === "one_of" ? "a, b, c" : "Value",
        oninput: () => { c.value = value.value; onchange?.(); } });
      const row = h("div", { class: "condition" }, h("span", { class: "joiner" }, i ? (all ? "and" : "or") : ""),
        select(fields.map((f) => [f.key, f.name]), c.col, { "aria-label": "Column", onchange: (e) => { const was = known.get(c.col); c.col = e.target.value; if (known.get(c.col).dtype !== was.dtype) c.value = ""; draw(i); onchange?.(); } }),
        select(ops, c.op, { "aria-label": "Comparison", onchange: (e) => { c.op = e.target.value; draw(i); onchange?.(); } }), value,
        conditions.length > 1 ? iconButton("close", "Remove this condition", () => { conditions.splice(i, 1); draw(); onchange?.(); }, "quiet little square") : h("span", {}));
      if (focus === i) queueMicrotask(() => value.focus());
      return row;
    }));
  }
  draw();
  return { el, value: () => ({ all, conditions: conditions.map((c) => ({ col: c.col, op: c.op, value: c.op.endsWith("blank") ? null : c.value })) }) };
}

/** The editor with a count of the lines it fits under it, for the month the person has open. */
export function countedEditor(file, step, match) {
  const note = h("p", { class: "fits small muted" });
  let typing, asked = 0;
  async function check() {
    const mine = ++asked, now = editor.value();
    if (!state.period || state.file !== file || now.conditions.some((c) => c.value !== null && !c.value.trim())) return fill(note, "Fill in the conditions to see how many lines they fit.");
    try {
      const found = await api("count_case", { step_id: step.id, match: now, period: state.period });
      if (mine !== asked) return;
      fill(note, found.lines == null ? "How many lines this fits depends on the tags that come before it. Use Test run to see it." : [h("b", {}, count(found.lines)), ` of ${count(found.of)} lines in ${month(state.period)} fit.`]);
    } catch (e) { if (mine === asked) fill(note, e.message); }
  }
  const editor = conditionsEditor(file, match, () => { clearTimeout(typing); typing = setTimeout(check, 350); });
  check();
  return { el: [editor.el, note], value: editor.value };
}

/** Add or change a case. */
export function caseDialog({ file, step, rule, match, tags, suggestions, onsaved }) {
  let editor, outputs;
  const body = h("div", { class: "stack" }), message = h("div", {});
  function draw(from, given) {
    editor = countedEditor(file, step, from);
    outputs = tagInputs(file, given || {}, suggestions);
    fill(body, editor.el, h("h3", {}, "Tags to give"), h("div", { class: "row", style: "align-items:flex-end" }, outputs.el), message);
  }
  draw(rule?.match || match, rule?.tags || tags);
  const save = (close, again) => (e) => busy(e.currentTarget, "Saving…", async () => {
    try { await api("save_case", { step_id: step.id, rule_id: rule?.id ?? null, match: editor.value(), tags: outputs.values() }); }
    catch (error) { return fill(message, errorNote(error)); }
    await onsaved();
    if (!again) return close();
    fill(message); draw(null, {}); toast("Case saved. Fill in the next one.");
  });
  const el = dialog(rule ? `Case ${rule.line_no} of ${step.name}` : `New case for ${step.name}`, body, (close) => [
    !rule && h("button", { onclick: save(close, true) }, "Save and add another"), h("button", { class: "primary", onclick: save(close) }, "Save case")]);
  el.classList.add("roomy");
  return el;
}
