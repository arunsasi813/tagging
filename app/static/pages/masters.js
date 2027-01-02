// The permanent tables: Mapping, Starts and Nominals. They stay until someone changes them and are used for every month.
import { api, band, busy, choice, confirm, count, dialog, errorNote, fileName, fill, h, icon, iconButton, loadMeta, meta, note, saveButton, sendFile, state, table, tagsOf, toast, when } from "../ui.js";
import { ruleDialog, ruleFileDialog, signs } from "./rules.js";

const TABS = [["mapping", "Mapping"], ["starts", "Starts"], ["nominals", "Nominals"]];
const SHOWN = 500;
const ABOUT = {
  mapping: "For BS. A line's Nominal and Sub decide its Account, Primary Tag, Secondary Tag, Forward Sales and MD report. A blank Sub means any Sub.",
  starts: "For BS and Flown. Runs after Mapping and fills what is still blank, going by the text in the description. For Flown, the Primary Tag goes into TAG.",
  nominals: "Which nominals belong to BS and which to Flown. A nominal can be on one list only, and a file with the other list's nominals is refused.",
};

export async function render(root) {
  const tab = state.master || "mapping", body = h("div", { class: "stack" });
  delete document.getElementById("main").dataset.file;
  const redraw = async () => { await loadMeta(); await render(root); };
  const rows = (file, role) => meta.steps[file].find((s) => s.role === role)?.rules || 0, { lists } = await api("get_nominals");
  const sizes = { mapping: `${count(rows("bs", "mapping"))} rows for BS`, starts: `${count(rows("bs", "starts"))} rows for BS, ${count(rows("flown", "starts"))} for Flown`, nominals: `${count(lists.bs.length)} for BS, ${count(lists.flown.length)} for Flown` };
  fill(root, band("yellow", "Masters", "Your permanent tables. They stay from month to month and are used every time you run auto tag, until you change them here."),
    h("div", { class: "decks", role: "group", "aria-label": "Master" }, TABS.map(([key, name]) => h("button", { "aria-pressed": String(key === tab), "aria-label": name, onclick: () => { state.master = key; render(root); } }, h("b", {}, name), h("span", {}, sizes[key])))),
    h("p", { class: "muted" }, ABOUT[tab]), body);
  await (tab === "nominals" ? nominals(body) : rules(body, tab, redraw));
}

const searching = (text, draw) => h("input", { type: "search", placeholder: text, "aria-label": text, oninput: draw });
const matches = (words, text) => words.every((w) => text.toLowerCase().includes(w));
const wordsOf = (input) => input.value.toLowerCase().split(/\s+/).filter(Boolean);

// ---------------------------------------------------------------- Mapping and Starts

async function rules(body, role, redraw) {
  // Starts is one table for both files, the way it is in Excel. Each half belongs to that file's own step.
  const steps = (role === "starts" ? ["bs", "flown"] : ["bs"]).map((file) => ({ file, step: meta.steps[file].find((s) => s.role === role) })).filter((x) => x.step);
  const loaded = await Promise.all(steps.map(({ step }) => api("get_rules", { step_id: step.id })));
  const suggestions = Object.fromEntries(await Promise.all(steps.map(async ({ file }) => [file, await api("tags_in_use", { dataset: file })])));
  const all = steps.flatMap(({ file, step }, i) => loaded[i].map((r) => ({ ...r, file, step, shown: file === "flown" ? { t_primary_tag: r.tags.t_tag } : r.tags })));
  const edit = (file, step, rule) => ruleDialog({ file, step, rule, match: rule?.match || {}, tags: rule?.tags || {}, suggestions: suggestions[file], onsaved: () => { toast("Saved in the master."); redraw(); } });
  const columns = new Map(steps.flatMap(({ step }) => step.columns).map((c) => [c.col, c]));
  const tags = tagsOf("bs").filter((t) => role === "mapping" || ["t_primary_tag", "t_secondary_tag"].includes(t.key) || all.some((r) => r.shown[t.key]));
  const list = h("div", { class: "stack" });
  const search = searching(`Search ${role === "starts" ? "Starts" : "Mapping"}…`, draw);

  function draw() {
    const words = wordsOf(search), found = all.filter((r) => matches(words, [meta.datasets[r.file], ...Object.values(r.match), ...Object.values(r.tags)].join(" ")));
    fill(list, table([
      ...(role === "starts" ? [{ name: "Applicable", cell: (r) => fileName(r.file) }] : []),
      ...[...columns.values()].map((c) => ({ name: c.label || c.name, cell: (r) => r.match[c.col] ?? h("span", { class: "muted" }, "any") })),
      ...tags.map((t) => ({ name: t.name, tag: true, cell: (r) => r.shown[t.key] ?? "" })),
      { name: "", actions: true, cell: (r) => h("div", { class: "row-actions" }, iconButton("edit", "Change this row", () => edit(r.file, r.step, r), "quiet little square"),
        iconButton("trash", "Delete this row", () => confirm("Delete this row from the master?", "Months already tagged keep their tags until you rerun them.", "Delete row",
          async () => { await api("delete_rules", { ids: [r.id] }); redraw(); }, true), "quiet little square danger")) },
    ], found.slice(0, SHOWN), { empty: all.length ? "No rows match your search." : "This master is empty. Load your Excel file, or add rows one by one." }),
    found.length > SHOWN && h("p", { class: "muted" }, `Showing the first ${SHOWN} of ${count(found.length)}. Search to find the others.`));
  }
  draw();
  const main = { ...steps[0].step, rules: all.length }, newest = steps.map((x) => x.step.updated_at).filter(Boolean).sort().at(-1);
  fill(body,
    h("div", { class: "row" }, h("div", { class: "searchbox grow" }, icon("search", 16), search),
      steps.map(({ file, step }) => h("button", { class: steps.length === 1 ? "primary" : "", onclick: () => edit(file, step, null) }, icon("plus", 16), steps.length === 1 ? "Add row" : `Add ${meta.datasets[file]} row`)),
      h("button", { class: all.length ? "" : "primary", onclick: () => ruleFileDialog(main, redraw) }, icon("sheet", 16), "Load Excel"),
      saveButton("Save template", "save_rules_workbook", { step_id: main.id, template: true }),
      all.length > 0 && saveButton("Save to Excel", "save_rules_workbook", { step_id: main.id, template: false })),
    role === "starts" && signs(), list,
    h("p", { class: "muted small" }, newest ? `${count(all.length)} rows, last changed ${when(newest)}. ` : "", "A change is used the next time you press Run auto tag. To see what it would change on lines that are tagged already, open Test run."));
}

// ---------------------------------------------------------------- Nominals

async function nominals(body) {
  const { lists, only_in_mapping: unlisted } = await api("get_nominals"), reload = () => { const size = document.querySelector(".decks button:last-child span"); return nominals(body).then(async () => { const now = (await api("get_nominals")).lists; if (size) size.textContent = `${count(now.bs.length)} for BS, ${count(now.flown.length)} for Flown`; }); };
  const all = Object.entries(lists).flatMap(([file, found]) => found.map((n) => ({ ...n, file }))).sort((a, b) => a.nominal.localeCompare(b.nominal));
  let file = state.nominalFile || "bs";
  const box = h("input", { placeholder: "For example 21010, or several with commas between", "aria-label": "Nominal to add", class: "grow" });
  const pick = h("div", {});
  const drawPick = () => fill(pick, choice("List", Object.entries(meta.datasets), file, (f) => { file = state.nominalFile = f; pick.dataset.file = f; drawPick(); box.focus(); }, "files"));
  pick.dataset.file = file; drawPick();
  const add = (dataset, values, button) => busy(button, "Adding…", async () => {
    const added = await api("add_nominals", { dataset, nominals: values });
    toast(added ? `${count(added)} added to the ${meta.datasets[dataset]} list.` : "Already on the list."); await reload(); body.querySelector("input[aria-label='Nominal to add']").focus();
  });
  const list = h("div", { class: "stack" }), search = searching("Search nominals…", draw);
  function draw() {
    const words = wordsOf(search), found = all.filter((n) => matches(words, `${n.nominal} ${meta.datasets[n.file]}`));
    fill(list, table([
      { name: "Nominal", cell: (n) => h("strong", {}, n.nominal) }, { name: "Applicable", cell: (n) => fileName(n.file) }, { name: "Added", cell: (n) => when(n.added_at) },
      { name: "", actions: true, cell: (n) => h("div", { class: "row-actions" }, iconButton("trash", `Remove ${n.nominal}`, () => confirm(`Remove ${n.nominal} from the ${meta.datasets[n.file]} list?`, "Saved lines are not changed. The app asks about this nominal the next time it is in a file.", "Remove nominal",
        async () => { await api("remove_nominals", { nominals: [n.nominal] }); reload(); }, true), "quiet little square danger")) },
    ], found.slice(0, SHOWN), { empty: all.length ? "No nominals match your search." : "No nominals yet. Add them above, load them from Excel, or let the app ask when you upload a file." }),
    found.length > SHOWN && h("p", { class: "muted" }, `Showing the first ${SHOWN} of ${count(found.length)}. Search to find the others.`));
  }
  draw();
  fill(body,
    h("form", { class: "panel row", onsubmit: (e) => { e.preventDefault(); box.value.trim() ? add(file, box.value.split(/[\s,;]+/), e.submitter) : box.focus(); } },
      h("strong", {}, "Add nominals"), box, h("span", { class: "muted" }, "to"), pick, h("button", { class: "primary" }, icon("plus", 16), "Add")),
    unlisted.length > 0 && note("", h("div", { class: "row spread" }, h("span", {}, `${count(unlisted.length)} ${unlisted.length === 1 ? "nominal is" : "nominals are"} in the Mapping master but on no list: ${unlisted.slice(0, 8).join(", ")}${unlisted.length > 8 ? "…" : ""}`),
      h("button", { class: "little", onclick: (e) => add("bs", unlisted, e.currentTarget) }, "Put them on the BS list"))),
    h("div", { class: "row" }, h("div", { class: "searchbox grow" }, icon("search", 16), search), h("button", { onclick: () => loadDialog(reload, all.length) }, icon("sheet", 16), "Load Excel"),
      saveButton("Save template", "save_nominals_workbook", { template: true }), all.length > 0 && saveButton("Save to Excel", "save_nominals_workbook", { template: false })),
    list, h("p", { class: "muted small" }, `BS ${count(lists.bs.length)}, Flown ${count(lists.flown.length)}. Nominals match with or without leading zeros.`));
}

function loadDialog(reload, has) {
  const file = h("input", { type: "file", accept: ".xlsx,.xlsm" }), message = h("div", {});
  const add = h("input", { type: "radio", name: "mode", checked: true }), replace = h("input", { type: "radio", name: "mode" });
  dialog("Load nominals from Excel", h("div", { class: "stack" }, h("p", { class: "muted" }, "Two columns: Nominal, and Applicable (BS or Flown)."), h("label", { class: "field" }, "Excel file", file),
    has > 0 && [h("label", { class: "check" }, add, "Add to the nominals here"), h("label", { class: "check" }, replace, "Replace all the nominals here with the ones in the file")], message),
  (close) => h("button", { class: "primary", onclick: (e) => {
    if (!file.files[0]) return file.focus();
    return busy(e.currentTarget, "Loading…", async () => {
      try { const r = await api("upload_nominals", { token: await sendFile(file.files[0]), replace: replace.checked }); close(); toast(`${count(r.added)} added, ${count(r.unchanged)} already there, ${count(r.removed)} removed.`); reload(); }
      catch (error) { fill(message, errorNote(error)); }
    });
  } }, "Load file"));
}
