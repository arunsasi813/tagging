import { api, busy, confirm, count, describeFilter, dialog, empty, errorNote, fieldsOf, fileChoice, fileName, fill, filterEditor, h, head, icon, iconButton, loadMeta, meta, saveButton, select, sendFile, state, table, tagInputs, tagsOf, toast } from "../ui.js";

const SHOWN = 500;
const SIGNS = [["REFUND", "exactly this"], ["REFUND%", "starts with"], ["%REFUND", "ends with"], ["%REFUND%", "anywhere"], ["REFUND%UK", "starts and ends with"], ["REF*ND", "* is one character"]];
export const signs = () => h("div", { class: "signs small" }, SIGNS.map(([text, meaning]) => h("span", {}, h("code", {}, text), ` ${meaning}`)));
/** A line's text as a rule: words with numbers in them change every time, so they become %. */
const asRule = (text) => { const made = (text || "").trim().split(/\s+/).map((w) => (/\d/.test(w) ? "%" : w)).join(" ").replace(/%( %)+/g, "%"); return made === "%" ? text : made; };
/** The Mapping and Starts steps are filled from a file of that name. */
const FILES = { mapping: "Mapping", starts: "Starts" };

export async function render(root) {
  const redraw = async () => { await loadMeta(); await render(root); };
  const files = fileChoice(redraw), file = state.file, steps = meta.steps[file];
  const current = steps.find((s) => s.id === state.step) || steps[0];
  const list = h("ol", { class: "steps" }), view = h("div", { class: "stack" });

  const move = (at, by) => async () => {
    const ids = steps.map((s) => s.id);
    [ids[at], ids[at + by]] = [ids[at + by], ids[at]];
    try { await api("order_steps", { dataset: file, ids }); } catch (e) { toast(e.message, true); }
    redraw();
  };
  const stop = (cls, number, body, extra) => h("li", { class: cls.name, "aria-current": cls.current ? "true" : null }, h("div", { class: "stop" }, body(h("b", { class: "n" }, number)), extra));
  fill(list, steps.map((s, at) => stop({ name: s.on ? null : "off", current: s === current }, at + 1,
    (number) => h("button", { onclick: () => { state.step = s.id; render(root); } }, number, h("span", {}, h("span", { class: "title" }, s.name), h("span", { class: "small muted" }, `${count(s.rules)} ${s.rules === 1 ? "rule" : "rules"}${s.on ? "" : ", switched off"}`))),
    steps.length > 1 && h("div", { class: "moves" }, h("button", { title: "Move earlier", "aria-label": `Move ${s.name} earlier`, disabled: at === 0, onclick: move(at, -1) }, icon("back", 15)),
      h("button", { title: "Move later", "aria-label": `Move ${s.name} later`, disabled: at === steps.length - 1, onclick: move(at, 1) }, icon("next", 15))))),
  stop({ name: "new" }, icon("plus", 17), (number) => h("button", { onclick: () => stepDialog(file, null, (id) => { state.step = id; redraw(); }) }, number, h("span", {}, h("span", { class: "title" }, "Add a step"), h("span", { class: "small muted" }, "With rules of its own")))),
  stop({ name: "last" }, icon("hand", 17), (number) => [number, h("span", {}, h("span", { class: "title" }, "Tag by hand"), h("span", { class: "small muted" }, "Whatever is still blank"))]));

  fill(root, head("Auto tagging", "Every line goes through these steps in order. Each step only fills in tags that the ones before it left blank.", files), list, view);
  if (!current) return fill(view, empty(h("p", {}, "There are no steps. Add one to start tagging automatically.")));
  await showStep(view, file, current, redraw);
}

async function showStep(view, file, step, redraw) {
  const title = h("div", { class: "row spread" }, h("div", { class: "row" }, h("h2", {}, step.name), !step.on && h("span", { class: "chip plain" }, "Switched off")),
    h("button", { onclick: () => stepDialog(file, step, redraw) }, icon("settings", 16), "Step settings"));
  const limits = step.scope.length > 0 && h("div", { class: "chips" }, h("span", { class: "muted" }, "Only for lines where"), step.scope.map((f) => h("span", { class: "chip plain" }, describeFilter(file, f))));
  if (step.role) {
    return fill(view, title, limits, h("section", { class: "panel stack" },
      h("p", {}, `This step uses the ${FILES[step.role]} master: ${count(step.rules)} ${step.rules === 1 ? "rule" : "rules"} for ${meta.datasets[file]}.`),
      h("div", {}, h("button", { class: "primary", onclick: () => { state.master = step.role; location.hash = "#/masters"; } }, icon("masters", 16), `Open the ${FILES[step.role]} master`))));
  }
  const [rules, suggestions] = await Promise.all([api("get_rules", { step_id: step.id }), api("tags_in_use", { dataset: file })]);
  const list = h("div", { class: "stack" });
  const edit = (rule) => ruleDialog({ file, step, rule, match: rule?.match || {}, tags: rule?.tags || {}, suggestions, onsaved: () => { toast("Rule saved."); redraw(); } });
  const search = h("input", { type: "search", placeholder: "Search these rules…", "aria-label": "Search rules", oninput: draw });

  function draw() {
    const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    const found = rules.filter((r) => { const text = [...Object.values(r.match), ...Object.values(r.tags)].join(" ").toLowerCase(); return words.every((w) => text.includes(w)); });
    fill(list, table([
      { name: "Line", dtype: "count", cell: (r) => r.line_no },
      ...step.columns.map((c) => ({ name: c.name, cell: (r) => r.match[c.col] ?? h("span", { class: "muted" }, "any") })),
      ...tagsOf(file).map((t) => ({ name: t.name, tag: true, cell: (r) => r.tags[t.key] ?? "" })),
      { name: "", actions: true, cell: (r) => h("div", { class: "row-actions" }, iconButton("edit", `Edit line ${r.line_no}`, () => edit(r), "quiet little square"),
        iconButton("trash", `Delete line ${r.line_no}`, () => confirm(`Delete line ${r.line_no}?`, "Months already tagged keep their tags until you rerun them.", "Delete line",
          async () => { await api("delete_rules", { ids: [r.id] }); redraw(); }, true), "quiet little square danger")) },
    ], found.slice(0, SHOWN), { empty: rules.length ? "No rules match your search." : "No rules in this step yet. Add them one by one, or save the template, fill it in and load it." }),
    found.length > SHOWN && h("p", { class: "muted" }, `Showing the first ${SHOWN} of ${count(found.length)}. Search to find the others.`));
  }
  draw();
  fill(view, title, limits,
    h("div", { class: "row" }, h("div", { class: "searchbox grow" }, icon("search", 16), search), h("button", { class: "primary", onclick: () => edit(null) }, icon("plus", 16), "Add rule"),
      h("button", { onclick: () => ruleFileDialog(step, redraw) }, icon("sheet", 16), "Load Excel"),
      saveButton("Save template", "save_rules_workbook", { step_id: step.id, template: true }),
      rules.length > 0 && saveButton("Save rules to Excel", "save_rules_workbook", { step_id: step.id, template: false })),
    step.columns.some((c) => c.op === "pattern") && signs(),
    list,
    h("p", { class: "muted small" }, "When several rules of a step fit a line, the one with the most letters wins, then the one with the most columns filled in. Codes match with or without leading zeros, so a Sub that Excel turned from 00000 into 0 still works. New rules are used on the next upload. For a month already uploaded, use Test run."));
}

/** Add or change a step: its name, the columns its rules compare, and which lines it looks at. */
function stepDialog(file, step, ondone) {
  const name = h("input", { value: step?.name || "", placeholder: "For example: Refunds first" });
  let columns = (step?.columns || [{ col: "c_nominal", op: "equals" }]).map(({ col, op }) => ({ col, op })), scope = step?.scope || [];
  const on = h("input", { type: "checkbox", checked: step?.on ?? true });
  const rows = h("div", { class: "stack tight" }), limits = h("div", {}), message = h("div", {});
  const drawColumns = () => fill(rows, columns.map((c, i) => h("div", { class: "row nowrap" },
    select(meta.columns.map((m) => [m.key, m.name]), c.col, { "aria-label": "Column", onchange: (e) => { c.col = e.target.value; } }),
    select([["equals", "is"], ["pattern", "matches text with % and *"]], c.op, { "aria-label": "Comparison", onchange: (e) => { c.op = e.target.value; } }),
    iconButton("close", "Remove this column", () => { columns = columns.filter((_, j) => j !== i); drawColumns(); }))),
  h("div", {}, h("button", { type: "button", class: "quiet little", onclick: () => { columns.push({ col: meta.columns.find((m) => !columns.some((c) => c.col === m.key)).key, op: "equals" }); drawColumns(); } }, icon("plus", 15), "Add a column")));
  const drawScope = () => fill(limits, filterEditor(file, scope, (f) => { scope = f; drawScope(); }, fieldsOf(file).filter((f) => f.tag || f.key.startsWith("c_"))));
  drawColumns(); drawScope();
  const el = dialog(step ? "Step settings" : "Add a step", h("div", { class: "stack" },
    h("label", { class: "field" }, "Name", name),
    h("div", { class: "stack tight" }, h("h3", {}, "Its rules compare these columns"), rows),
    h("div", { class: "stack tight" }, h("h3", {}, "Only for lines where (optional)"), h("p", { class: "small muted" }, "Leave empty to look at every line. You can also use a tag that an earlier step gives."), limits),
    h("label", { class: "check" }, on, "Use this step"), message),
  (close) => [
    step && !step.role && h("button", { class: "danger", style: "margin-right:auto;order:-1", onclick: () => { close(); confirm(`Delete the step ${step.name}?`, `Its ${count(step.rules)} rules go with it. Months already tagged keep their tags until you rerun them.`, "Delete step", async () => { await api("delete_step", { step_id: step.id }); ondone(); }, true); } }, "Delete step"),
    h("button", { class: "primary", onclick: (e) => busy(e.currentTarget, "Saving…", async () => {
      try {
        const id = await api("save_step", { dataset: file, name: name.value, columns, scope, on: on.checked, step_id: step?.id ?? null });
        close(); toast("Step saved."); ondone(id);
      } catch (error) { fill(message, errorNote(error)); }
    }) }, "Save step")]);
  if (!step) name.focus();
  return el;
}

/** Add or edit one rule. Without a step (coming from Tag lines) the person also chooses which step it goes in. */
export function ruleDialog({ file, step, rule, line, match, tags, suggestions, onsaved }) {
  const steps = meta.steps[file];
  let into = step || steps.find((s) => s.on) || steps[0], fields, outputs;
  if (!into) return toast("Add a step on the Auto tagging page first.", true);
  const body = h("div", { class: "stack" }), message = h("div", {});
  function draw() {
    fields = into.columns.map((c) => [c, h("input", { value: (line && c.op === "pattern" ? asRule(match[c.col]) : match[c.col]) ?? "", placeholder: "any", autocomplete: "off" })]);
    outputs = tagInputs(file, outputs?.values() || tags, suggestions);
    fill(body, !step && h("label", { class: "field" }, "Step", select(steps.map((s, i) => [String(s.id), `${i + 1}. ${s.name}`]), String(into.id), { onchange: (e) => { into = steps.find((s) => s.id === +e.target.value); draw(); } })),
      h("h3", {}, "When the line has"), h("div", { class: "row", style: "align-items:flex-end" }, fields.map(([c, input]) => h("label", { class: "field grow" }, c.name, input))),
      line && h("p", { class: "small muted" }, "Filled in from the line you selected, with % in place of numbers. Clear a box to match anything."),
      into.columns.some((c) => c.op === "pattern") && signs(),
      h("h3", {}, "Give it"), h("div", { class: "row", style: "align-items:flex-end" }, outputs.el), message);
  }
  draw();
  const save = (close, again) => (e) => busy(e.currentTarget, "Saving…", async () => {
    const data = { match: Object.fromEntries(fields.map(([c, i]) => [c.col, i.value])), tags: outputs.values() };
    try { await api("save_rule", { step_id: into.id, rule_id: rule?.id ?? null, ...data }); }
    catch (error) { return fill(message, errorNote(error)); }
    onsaved();
    if (!again) return close();
    match = {}; fill(message); draw(); fields[0][1].focus();
  });
  dialog(rule ? `Edit line ${rule.line_no}` : "Add a rule", body, (close) => [
    !rule && step && h("button", { onclick: save(close, true) }, "Save and add another"), h("button", { class: "primary", onclick: save(close) }, "Save rule")]);
}

/** Load a rule file into its step (the Starts file fills the BS and the Flown step at once). */
export function ruleFileDialog(step, ondone) {
  const name = FILES[step.role] || step.name;
  const file = h("input", { type: "file", accept: ".xlsx,.xlsm" }), message = h("div", {});
  const replace = h("input", { type: "radio", name: "mode", checked: step.rules === 0 }), add = h("input", { type: "radio", name: "mode", checked: step.rules > 0 });
  dialog(`Load the ${name} file`, h("div", { class: "stack" },
    h("label", { class: "field" }, "Excel file", file),
    h("label", { class: "check" }, add, h("span", {}, "Add to the rules here. Rules for the same lines are updated.")),
    h("label", { class: "check" }, replace, h("span", {}, "Replace all the rules here with the ones in the file. Rules made in the app go too.")), message),
  (close) => h("button", { class: "primary", onclick: (e) => {
    if (!file.files[0]) return file.focus();
    return busy(e.currentTarget, "Loading…", async () => {
      try {
        const r = await api("upload_rules", { step_id: step.id, replace: replace.checked, token: await sendFile(file.files[0]) });
        close(); report(name, r); ondone();
      } catch (error) { fill(message, errorNote(error)); }
    });
  } }, "Load file"));
}

function report(name, r) {
  const numbers = (x) => [["added", x.added], ["updated", x.updated], ["unchanged", x.unchanged], ["removed", x.removed]].filter(([, n]) => n).map(([word, n]) => `${count(n)} ${word}`).join(", ") || "no rules";
  const rows = (list) => `${list.slice(0, 15).join(", ")}${list.length > 15 ? "…" : ""}`;
  const remarks = [
    r.blank.length > 0 && `${count(r.blank.length)} ${r.blank.length === 1 ? "row has" : "rows have"} no tag to give, so ${r.blank.length === 1 ? "it was" : "they were"} left out: row ${rows(r.blank)}.`,
    r.repeated > 0 && `${count(r.repeated)} ${r.repeated === 1 ? "row repeats" : "rows repeat"} an earlier row and ${r.repeated === 1 ? "was" : "were"} left out.`,
    r.missing.length > 0 && `Not in the file, so these tags stay blank: ${r.missing.join(", ")}.`,
    r.ignored.length > 0 && `Columns the app does not use: ${r.ignored.join(", ")}.`,
  ].filter(Boolean);
  if (!remarks.length) return toast(`${name} loaded. ${r.loaded.map((x) => `${meta.datasets[x.dataset]}: ${numbers(x)}`).join(". ")}.`);
  dialog(`${name} loaded`, h("div", { class: "stack" },
    h("dl", { class: "facts" }, r.loaded.map((x) => [h("dt", {}, fileName(x.dataset)), h("dd", {}, numbers(x))])),
    h("ul", {}, remarks.map((t) => h("li", {}, t)))), () => null, "Close");
}
