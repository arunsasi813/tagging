import { amount, api, busy, confirm, count, dialog, fieldsOf, fileChoice, choice, filterEditor, fill, h, head, isNumber, lines, meta, month, noPeriods, periodChoice, show, state, tagInputs, tagsOf, toast } from "../ui.js";
import { ruleDialog } from "./rules.js";

const START = ["c_nominal", "c_sub_nominal", "c_analysis_key", "c_description", "c_accounted_value_sum", "c_currency", "c_gl_date", "c_journal_name", "c_customer_supplier_name", "tagged_by"];
const VIEWS = {
  todo: ["To tag", [{ col: "status", op: "not_equals", value: "Tagged" }]], tagged: ["Tagged", [{ col: "status", op: "equals", value: "Tagged" }]],
  manual: ["Tagged by hand", [{ col: "tagged_by", op: "equals", value: "Manual" }]], all: ["All", []],
};
const SIZE = 100;

export async function render(root) {
  const view = { tab: "todo", search: "", filters: [], sort: "row_no", descending: false, page: 1 };
  let data, picked = new Set(), everything = false, suggestions = {}, lastPick = null, asked = 0;
  const redraw = () => render(root);
  const files = fileChoice(redraw), periods = periodChoice(redraw);
  if (!periods) return fill(root, head("Tag lines", null, files), noPeriods());
  const file = state.file, period = state.period, body = h("div", { class: "stack" });
  const columnsKey = `columns_${file}`;
  const known = new Map(fieldsOf(file).map((f) => [f.key, f]));
  const shown = () => (state[columnsKey] || START).filter((k) => known.has(k)).map((k) => known.get(k));

  const query = () => ({ dataset: file, period, filters: [...VIEWS[view.tab][1], ...view.filters], search: view.search });
  async function load(change = {}) {
    const mine = ++asked;
    if (!("page" in change)) view.page = 1;
    Object.assign(view, change);
    const result = await api("lines", { ...query(), sort: view.sort, descending: view.descending, page: view.page, size: SIZE }).catch((e) => toast(e.message, true));
    if (!result || mine !== asked) return;
    data = result; picked = new Set(); everything = false; lastPick = null;
    draw();
  }
  const refreshTags = async () => { suggestions = await api("suggestions", { dataset: file }); };

  let typing;
  const search = h("input", { type: "search", class: "grow", placeholder: "Search nominal, description, supplier, invoice…", "aria-label": "Search lines",
    oninput: () => { clearTimeout(typing); typing = setTimeout(() => load({ search: search.value }), 300); } });

  function draw() {
    const s = data.counts.status, tabs = { todo: s.Untagged + s["Part tagged"], tagged: s.Tagged, manual: data.counts.tagged_by.Manual || 0, all: data.counts.lines };
    const pages = Math.max(1, Math.ceil(data.total / SIZE));
    fill(body,
      h("div", { class: "row spread" },
        choice("Show", Object.entries(VIEWS).map(([k, [name]]) => [k, `${name} (${count(tabs[k])})`]), view.tab, (tab) => load({ tab })),
        h("button", { onclick: chooseColumns }, "Columns")),
      h("div", { class: "row" }, search, filterEditor(file, view.filters, (filters) => load({ filters }))),
      data.total ? grid() : h("div", { class: "panel empty" }, view.tab === "todo" && !view.search && !view.filters.length ? `Every ${meta.datasets[file]} line for ${month(period)} is tagged.` : "No lines match."),
      h("div", { class: "row spread" }, h("span", {}, `${lines(data.total)}, accounted value ${amount(data.value)}`),
        pages > 1 && h("div", { class: "row" }, h("button", { disabled: view.page === 1, onclick: () => load({ page: view.page - 1 }) }, "Previous"),
          `Page ${count(view.page)} of ${count(pages)}`, h("button", { disabled: view.page === pages, onclick: () => load({ page: view.page + 1 }) }, "Next"))),
      bar);
    drawBar();
  }

  function grid() {
    const columns = [...tagsOf(file).map((t) => ({ ...known.get(t.key) })), ...shown().filter((f) => !f.tag)];
    const kind = (f) => [isNumber(f.dtype) && "num", f.tag && "tag", f.key === "c_description" && "wide"].filter(Boolean).join(" ") || null;
    const rows = data.rows.map((r) => {
      const box = h("input", { type: "checkbox", "aria-label": `Select row ${r.row_no}` });
      const tr = h("tr", { onmousedown: (e) => e.shiftKey && e.preventDefault(), onclick: (e) => pick(r.id, e.shiftKey) }, h("td", {}, box),
        columns.map((f) => h("td", { class: kind(f) }, show(r[f.key], f.dtype))));
      return { id: r.id, box, tr };
    });
    const all = h("input", { type: "checkbox", "aria-label": "Select every line on this page", onchange: () => {
      picked = all.checked ? new Set(rows.map((r) => r.id)) : new Set(); everything = false; mark(); } });
    function mark() {
      rows.forEach((r) => { r.box.checked = picked.has(r.id); r.tr.classList.toggle("picked", picked.has(r.id)); });
      all.checked = picked.size === rows.length; all.indeterminate = picked.size > 0 && picked.size < rows.length;
      drawBar();
    }
    function pick(id, range) {
      const at = rows.findIndex((r) => r.id === id), on = !picked.has(id);
      const from = range && lastPick != null ? Math.min(at, lastPick) : at, to = range && lastPick != null ? Math.max(at, lastPick) : at;
      for (let i = from; i <= to; i++) on ? picked.add(rows[i].id) : picked.delete(rows[i].id);
      lastPick = at; everything = false; mark();
    }
    const arrow = (f) => (view.sort === f.key ? (view.descending ? " ↓" : " ↑") : "");
    return h("div", { class: "scroll clickable", tabindex: "0" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, all), columns.map((f) => h("th", { class: kind(f), "aria-sort": view.sort === f.key ? (view.descending ? "descending" : "ascending") : null },
        h("button", { onclick: () => load({ sort: f.key, descending: view.sort === f.key && !view.descending }) }, f.name + arrow(f)))))),
      h("tbody", {}, rows.map((r) => r.tr))));
  }

  // ---- the bar that tags the selected lines
  const bar = h("div", {});
  let inputs;
  const selection = () => ({ dataset: file, period, expected: everything ? data.total : picked.size, ...(everything ? query() : { ids: [...picked] }) });
  function drawBar() {
    if (!picked.size) return fill(bar), (bar.className = "");
    bar.className = "tagbar stack tight";
    const typed = inputs?.values() || {};
    inputs = tagInputs(file, bar.hasChildNodes() ? typed : {}, suggestions);
    const chosen = data.rows.filter((r) => picked.has(r.id)), n = everything ? data.total : picked.size;
    const value = everything ? data.value : chosen.reduce((sum, r) => sum + (r.c_accounted_value_sum || 0), 0);
    fill(bar,
      h("div", { class: "row" }, h("strong", {}, `${lines(n)} selected`), h("span", { class: "muted" }, `accounted value ${amount(value)}`),
        !everything && picked.size === data.rows.length && data.total > data.rows.length && h("button", { class: "link", onclick: () => { everything = true; drawBar(); } }, `Select all ${count(data.total)} matching lines`)),
      h("form", { onsubmit: (e) => { e.preventDefault(); apply(e.submitter); } }, inputs.el, h("button", { class: "primary" }, `Tag ${lines(n)}`),
        h("button", { type: "button", onclick: () => makeRule(chosen[0]) }, "Make a rule from this"),
        chosen.some((r) => tagsOf(file).some((t) => ["manual", "file"].includes(r[`s_${t.key.slice(2)}`]))) &&
          h("button", { type: "button", class: "link", onclick: () => confirm("Give these lines back to the rules?", `Tags made by hand or uploaded on ${lines(n)} are removed, and the rules tag them again.`, "Use the rules",
            async () => { await api("reset_lines", { selection: selection() }); toast("The rules have tagged these lines again."); await load({ page: view.page }); }) }, "Use the rules instead")),
      tagsOf(file).length > 1 && h("p", { class: "small muted" }, "A box left empty keeps what the line already has."));
  }
  function apply(button) {
    const values = inputs.values();
    if (!Object.values(values).some(Boolean)) return inputs.first.focus();
    return busy(button, "Tagging…", async () => {
      const done = await api("tag_lines", { selection: selection(), values });
      toast(`${lines(done.lines)} tagged.`);
      await refreshTags();
      await load({ page: view.tab === "todo" ? 1 : view.page });
    });
  }
  function makeRule(line) {
    ruleDialog({ file, kind: null, match: line, tags: inputs.values(), suggestions, onsaved: () => toast(`Rule saved. Open Test run to use it on ${month(period)}.`) });
  }

  function chooseColumns() {
    const now = new Set(shown().map((f) => f.key));
    const boxes = [...known.values()].filter((f) => !f.tag && f.key !== "period").map((f) => [f.key, h("input", { type: "checkbox", checked: now.has(f.key) }), f.name]);
    dialog("Columns to show", h("div", { class: "columns" }, boxes.map(([, box, name]) => h("label", { class: "check" }, box, name))),
      (close) => h("button", { class: "primary", onclick: () => { state[columnsKey] = boxes.filter(([, b]) => b.checked).map(([k]) => k); close(); draw(); } }, "Show these"));
  }

  fill(root, head("Tag lines", "The rules have already run. Select lines and give them a tag; click a row to select it, Shift-click for a range.", files, periods), body);
  await Promise.all([refreshTags(), load()]);
}
