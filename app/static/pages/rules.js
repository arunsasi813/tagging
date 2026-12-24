import { api, busy, choice, confirm, count, dialog, errorNote, fileChoice, fill, h, head, meta, saveButton, sendFile, state, table, tagInputs, tagsOf, toast } from "../ui.js";

const KINDS = [["mapping", "Mapping"], ["starts_with", "Starts with"]];
const SHOWN = 500;
const heading = (c) => (c.op === "starts_with" ? `${c.name} starts with` : c.name);

export async function render(root) {
  state.kind ??= "mapping";
  const redraw = () => render(root), files = fileChoice(redraw);
  const file = state.file, kind = state.kind, what = { dataset: file, kind }, columns = meta.layout[file][kind];
  const [rules, suggestions] = await Promise.all([api("get_rules", what), api("suggestions", { dataset: file })]);
  const list = h("div", { class: "stack" });
  const edit = (rule) => ruleDialog({ file, kind, rule, match: rule?.match || {}, tags: rule?.tags || {}, suggestions, onsaved: () => { toast("Line saved."); redraw(); } });
  const search = h("input", { type: "search", class: "grow", placeholder: "Search these lines…", "aria-label": "Search rules", oninput: draw });

  function draw() {
    const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    const found = rules.filter((r) => { const text = [...Object.values(r.match), ...Object.values(r.tags)].join(" ").toLowerCase(); return words.every((w) => text.includes(w)); });
    fill(list, table([
      { name: "Line", dtype: "count", cell: (r) => r.line_no },
      ...columns.map((c) => ({ name: heading(c), cell: (r) => r.match[c.col] ?? h("span", { class: "muted" }, "any") })),
      ...tagsOf(file).map((t) => ({ name: t.name, tag: true, cell: (r) => r.tags[t.key] ?? "" })),
      { name: "", cell: (r) => h("div", { class: "row", style: "flex-wrap:nowrap" }, h("button", { class: "link", onclick: () => edit(r) }, "Edit"),
        h("button", { class: "link danger", onclick: () => confirm(`Delete line ${r.line_no}?`, "Months already tagged keep their tags until you rerun them.", "Delete line",
          async () => { await api("delete_rules", { ids: [r.id] }); redraw(); }, true) }, "Delete")) },
    ], found.slice(0, SHOWN), { empty: rules.length ? "No lines match your search." : "No lines yet. Add them one by one, or save the template, fill it in and upload it." }),
    found.length > SHOWN && h("p", { class: "muted" }, `Showing the first ${SHOWN} of ${count(found.length)}. Search to find the others.`));
  }
  draw();

  fill(root,
    head("Rules", "Mapping runs first. Starts with fills in what Mapping left blank. Whatever is left is tagged by hand.", files,
      choice("Rule table", KINDS, kind, (k) => { state.kind = k; redraw(); })),
    h("div", { class: "row" }, search, h("button", { class: "primary", onclick: () => edit(null) }, "Add line"), h("button", { onclick: () => uploadDialog(what, redraw) }, "Upload Excel"),
      saveButton("Save template", "save_rules_workbook", { ...what, template: true }), rules.length > 0 && saveButton("Save lines to Excel", "save_rules_workbook", { ...what, template: false })),
    list,
    h("p", { class: "muted small" }, kind === "mapping" ? "When several lines fit, the one with the most columns filled in wins." : "When several lines fit, the one with the longest text wins.",
      " New and changed lines are used on the next upload. For a month already uploaded, use Test run. The columns compared here can be changed in Settings."));
}

/** Add or edit one rule. With kind null (coming from Tag lines) the person also chooses the table. */
export function ruleDialog({ file, kind, rule, match, tags, suggestions, onsaved }) {
  let table = kind || "mapping", fields, outputs;
  const body = h("div", { class: "stack" }), message = h("div", {});
  function draw() {
    const cols = meta.layout[file][table];
    fields = cols.map((c) => [c, h("input", { value: match[c.col] ?? "", placeholder: "any", autocomplete: "off" })]);
    outputs = tagInputs(file, outputs?.values() || tags, suggestions);
    fill(body, !kind && choice("Rule table", KINDS, table, (k) => { table = k; draw(); }),
      h("h3", {}, "When the line has"), h("div", { class: "row", style: "align-items:flex-end" }, fields.map(([c, input]) => h("label", { class: "field grow" }, heading(c), input))),
      !kind && h("p", { class: "small muted" }, "Filled in from the line you selected. Clear a box to match anything, or shorten the text to match more lines."),
      h("h3", {}, "Give it"), h("div", { class: "row", style: "align-items:flex-end" }, outputs.el), message);
  }
  draw();
  const save = (close, again) => (e) => busy(e.currentTarget, "Saving…", async () => {
    const data = { match: Object.fromEntries(fields.map(([c, i]) => [c.col, i.value])), tags: outputs.values() };
    try { await api("save_rule", { dataset: file, kind: table, rule_id: rule?.id ?? null, ...data }); }
    catch (error) { return fill(message, errorNote(error)); }
    onsaved();
    if (!again) return close();
    match = {}; fill(message); draw(); fields[0][1].focus();
  });
  dialog(rule ? `Edit line ${rule.line_no}` : "Add a rule line", body, (close) => [
    !rule && kind && h("button", { onclick: save(close, true) }, "Save and add another"), h("button", { class: "primary", onclick: save(close) }, "Save line")]);
}

function uploadDialog(what, redraw) {
  const file = h("input", { type: "file", accept: ".xlsx,.xlsm" }), message = h("div", {});
  const add = h("input", { type: "radio", name: "mode", checked: true }), replace = h("input", { type: "radio", name: "mode" });
  dialog("Upload rule lines from Excel", h("div", { class: "stack" },
    h("label", { class: "field" }, "Filled-in template", file),
    h("label", { class: "check" }, add, h("span", {}, "Add to the lines here. Lines that match the same thing are updated.")),
    h("label", { class: "check" }, replace, h("span", {}, "Replace all the lines here with the ones in the file.")), message),
  (close) => h("button", { class: "primary", onclick: (e) => {
    if (!file.files[0]) return file.focus();
    return busy(e.currentTarget, "Loading…", async () => {
      try {
        const r = await api("upload_rules", { ...what, replace: replace.checked, token: await sendFile(file.files[0]) });
        close(); toast(`${count(r.added)} added, ${count(r.updated)} updated, ${count(r.unchanged)} unchanged, ${count(r.removed)} removed.`); redraw();
      } catch (error) { fill(message, errorNote(error)); }
    });
  } }, "Upload lines"));
}
