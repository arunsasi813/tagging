// The search window: finds any line by the words in it, as a list or in groups, and tags what is selected.
import { amount, api, busy, choice, confirm, count, errorNote, fill, h, icon, iconButton, lines, loadMeta, meta, month, percentBadge, select, tagInputs, tagPills, tagsOf, toast } from "./ui.js";

const main = document.getElementById("main"), results = h("div", { class: "stack results" }), bar = h("div", { class: "tagbar foot" });
const view = { dataset: "flown", text: "", scope: "all", period: "", all: false, mode: "lines", page: 1, shown: 100, sort: "", descending: false, pinned: true, percent: 85, ignoreNumbers: true };
const SCOPES = [["all", "All lines"], ["open", "Still to tag"], ["tagged", "Tagged"]];
let asked = 0, typing, data, inputs, ideas = {}, lastPick = null;
const chosen = new Map();  // month/row -> {value, done}: what is selected stays selected while searching on
const marks = [];          // what shows whether something is selected

const input = h("input", { type: "search", placeholder: "Words from the description…", "aria-label": "Search lines",
  oninput: () => { clearTimeout(typing); typing = setTimeout(() => find({ text: input.value }), 250); } });
const top = h("div", { class: "sticky stack tight" });

function drawTop() {
  main.dataset.file = view.dataset;
  const months = meta.periods.filter((p) => p.dataset === view.dataset).map((p) => p.period);
  if (!months.includes(view.period)) view.period = "";
  const pin = h("button", { class: "little", "aria-pressed": String(view.pinned), title: "Keep this window above the main one", onclick: async () => { view.pinned = !view.pinned; await api("pin_search", { on: view.pinned }); drawTop(); } },
    icon("pin", 15), view.pinned ? "Stays on top" : "Keep on top");
  fill(top, h("div", { class: "row" }, choice("File", Object.entries(meta.datasets), view.dataset, (dataset) => { clear(); find({ dataset }); }, "files"),
    choice("Which lines", SCOPES, view.scope, (scope) => find({ scope })),
    select([["", "Every month"], ...months.map((p) => [p, month(p)])], view.period, { "aria-label": "Month", onchange: (e) => find({ period: e.target.value }) }), h("span", { class: "push" }), pin),
  h("div", { class: "row nowrap" }, h("div", { class: "searchbox grow" }, icon("search", 17), input),
    h("label", { class: "check small", title: "Nominal, supplier, invoice and the other text columns" }, h("input", { type: "checkbox", checked: view.all, onchange: (e) => find({ all: e.target.checked }) }), "All columns")));
}

async function find(change = {}) {
  Object.assign(view, { page: 1, shown: 100 }, change);
  const mine = ++asked, ask = { dataset: view.dataset, text: view.text, scope: view.scope, period: view.period || null, all_columns: view.all };
  if ("dataset" in change || "scope" in change || "period" in change) drawTop();
  if (input.value !== view.text) input.value = view.text;
  if ("dataset" in change) { inputs = null; ideas = await api("tags_in_use", { dataset: view.dataset }); drawBar(); }
  const slow = setTimeout(() => { results.dataset.wait = view.mode === "groups" ? "Grouping descriptions…" : "Searching…"; }, 250);
  try {
    const found = view.mode === "groups" ? await api("find_groups", { ...ask, percent: view.percent, ignore_numbers: view.ignoreNumbers, shown: view.shown })
      : await api("find_lines", { ...ask, sort: view.sort, descending: view.descending, page: view.page });
    if (mine !== asked) return;
    data = found;
    draw();
    if (view.mode === "lines") suggestFor(found.rows, mine);
  } catch (e) { if (mine === asked) fill(results, errorNote(e)); }
  finally { clearTimeout(slow); if (mine === asked) delete results.dataset.wait; }
}

/** What past tagging suggests for the open lines, filled in once the list is there. */
const places = new Map();
async function suggestFor(rows, mine) {
  const open = {};
  for (const r of rows) if (r.status !== "Tagged") (open[r.period] ||= []).push(r.row_no);
  if (!Object.keys(open).length) return;
  const found = await api("suggestions_for", { dataset: view.dataset, rows: open }).catch(() => ({}));
  if (mine !== asked) return;
  for (const r of rows) {
    const s = found[r.period]?.[r.row_no], place = places.get(key(r.period, r.row_no));
    if (place) fill(place, s ? idea(s, { [r.period]: [r.row_no] }, r) : h("span", { class: "muted small" }, "No suggestion"));
  }
}
function idea(s, rows, line = {}) {
  const missing = Object.fromEntries(Object.entries(s.tags).filter(([k]) => !line[k]));
  return h("div", { class: "suggestion", onclick: (e) => e.stopPropagation() },
    h("button", { class: "little square", title: "Accept this suggestion", "aria-label": "Accept this suggestion", onclick: (e) => busy(e.currentTarget, "…", () => tag(rows, s.tags, true)) }, icon("check", 16)),
    percentBadge(s.percent, `Like “${s.example.description}”, ${month(s.example.period)}`), h("div", { class: "pills" }, tagPills(view.dataset, missing)));
}

// ---------------------------------------------------------------- results

const useButton = (tags) => h("button", { class: "little", title: "Put these tags in the boxes below, and in the ones on the Tag lines page", onclick: (e) => { e.stopPropagation(); use(tags); } }, "Use");
function use(tags) {
  inputs.fill(tags);
  api("use_tags", { dataset: view.dataset, tags }).catch(() => null);
  toast(chosen.size ? "Filled in below." : "Filled in below. Select the lines to give these tags to.");
}

function draw() {
  marks.length = 0; places.clear();
  const grouped = view.mode === "groups", total = grouped ? data.lines : data.total;
  const number = h("input", { type: "number", class: "percent", min: 50, max: 100, value: view.percent, "aria-label": "Grouping percentage", onchange: () => find({ percent: Math.min(100, Math.max(50, Math.round(+number.value) || 85)) }) });
  const head = h("div", { class: "row spread" }, h("span", {}, h("b", {}, lines(total)), h("span", { class: "muted" }, `${grouped ? ` in ${count(data.total)} ${data.total === 1 ? "group" : "groups"}` : ""}, accounted value ${amount(data.value)}`)),
    h("div", { class: "row" }, grouped && [h("span", { class: "small" }, "At least"), number, h("span", { class: "small" }, "% alike"),
      h("label", { class: "check small" }, h("input", { type: "checkbox", checked: view.ignoreNumbers, onchange: (e) => find({ ignoreNumbers: e.target.checked }) }), "Ignore numbers")],
    choice("View", [["lines", "Lines"], ["groups", "Groups"]], view.mode, (mode) => find({ mode }))));
  fill(results, data.matched < data.words && data.matched > 0 && h("div", { class: "note warn" }, `No line has every word. These have ${data.matched} of the ${data.words}.`), head,
    data.partly && h("p", { class: "small muted" }, "There are too many different descriptions to compare all of them, so the least common ones stand by themselves. Search for a word to group those too."),
    view.text && data.tags_used?.length > 0 && h("div", { class: "field-box used" }, h("h3", {}, "Tags these lines have"), data.tags_used.map((u) => h("div", { class: "row nowrap" }, h("div", { class: "pills" }, tagPills(view.dataset, u.tags)), h("span", { class: "muted small" }, lines(u.lines)), useButton(u.tags)))),
    total ? (grouped ? groupTable() : lineTable(data.rows, true)) : h("div", { class: "empty" }, h("h2", {}, "Nothing found"), h("p", {}, view.text ? "No line here has any of these words. Try fewer words, another month, or all columns." : "There are no lines here.")),
    pages());
  mark();
  if (view.page > 1) scrollTo(0, 0);
}

function pages() {
  if (view.mode === "groups") return data.groups.length < data.total && h("div", {}, h("button", { onclick: () => find({ shown: view.shown + 200 }) }, `Show more groups (${count(data.total - data.groups.length)} left)`));
  const n = Math.ceil(data.total / data.size);
  return n > 1 && h("div", { class: "row" }, h("button", { class: "little", disabled: view.page === 1, onclick: () => find({ page: view.page - 1 }) }, "Previous"), `Page ${count(view.page)} of ${count(n)}`,
    h("button", { class: "little", disabled: view.page === n, onclick: () => find({ page: view.page + 1 }) }, "Next"));
}

const key = (period, row) => `${period}/${row}`;
const pick = (items, on) => { for (const i of items) on ? chosen.set(i.key, i) : chosen.delete(i.key); mark(); };
function mark() { marks.forEach((m) => m()); drawBar(); }
function tickAll(items, label) {
  const box = h("input", { type: "checkbox", "aria-label": label, onclick: (e) => e.stopPropagation(), onchange: () => pick(items(), box.checked) });
  const set = () => { const all = items(), n = all.reduce((sum, i) => sum + chosen.has(i.key), 0); box.checked = n > 0 && n === all.length; box.indeterminate = n > 0 && n < all.length; return n; };
  return { box, set };
}

function lineTable(rows, whole) {
  const items = rows.map((r) => ({ key: key(r.period, r.row_no), value: r.c_accounted_value_sum || 0, done: r.status === "Tagged" }));
  const all = tickAll(() => items, "Select every line on this page");
  marks.push(all.set);
  const sorter = (col, name, cls) => h("th", { class: cls }, whole ? h("button", { onclick: () => find({ sort: col, descending: view.sort === col && !view.descending }) }, name + (view.sort === col ? (view.descending ? " ↓" : " ↑") : "")) : name);
  return h("div", { class: whole ? "scroll clickable" : "clickable" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, all.box), sorter("c_description", "Description"), h("th", {}, "Tags"), h("th", {}), sorter("c_accounted_value_sum", "Value", "num"), sorter("period", "Month"), sorter("c_nominal", "Nominal"), h("th", {}, "Tagged by"))),
    h("tbody", {}, rows.map((r, at) => {
      const box = h("input", { type: "checkbox", "aria-label": `Select row ${r.row_no} of ${month(r.period)}` }), done = r.status === "Tagged";
      const tags = Object.fromEntries(tagsOf(view.dataset).map((t) => [t.key, r[t.key]]).filter(([, v]) => v)), some = Object.keys(tags).length > 0;
      const place = !done && whole && h("div", {}, h("span", { class: "muted small" }, "…"));
      if (place) places.set(items[at].key, place);
      const tr = h("tr", { onmousedown: (e) => e.shiftKey && e.preventDefault(), onclick: (e) => {
        const from = e.shiftKey && lastPick != null ? Math.min(at, lastPick) : at, to = e.shiftKey && lastPick != null ? Math.max(at, lastPick) : at;
        lastPick = at; pick(items.slice(from, to + 1), !chosen.has(items[at].key));
      } }, h("td", {}, box), h("td", { class: "wide" }, marked(r.c_description || "(no description)")), h("td", { class: "tags" }, h("div", { class: "pills" }, tagPills(view.dataset, tags)), place),
      h("td", {}, some && useButton(tags)), h("td", { class: "num" }, amount(r.c_accounted_value_sum)), h("td", {}, month(r.period)), h("td", {}, r.c_nominal), h("td", { class: "muted" }, r.tagged_by));
      marks.push(() => { box.checked = chosen.has(items[at].key); tr.classList.toggle("picked", box.checked); });
      return tr;
    }))));
}

function groupTable() {
  return h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}), h("th", {}, "Description"), h("th", { class: "num" }, "Lines"), h("th", {}, "Tags on them"), h("th", {}), h("th", { class: "num" }, "Value"), h("th", {}, "Months"), h("th", {}, "Nominal"))),
    h("tbody", {}, data.groups.flatMap((g) => {
      const months = Object.keys(g.rows), share = g.value / g.lines;
      // Which of a group's lines are tagged is not known one by one, so a group counts as tagged when any of it is.
      const items = () => months.flatMap((p) => g.rows[p].map((row) => ({ key: key(p, row), value: share, done: g.done === g.lines, partly: g.done > 0 })));
      const tick = tickAll(items, `Select the group ${g.description || "without a description"}`);
      const inside = h("td", { class: "nest", colspan: 8 }), below = h("tr", { hidden: true }, inside), arrow = h("span", { class: "icon" }, icon("right", 16));
      const unfold = async () => {
        below.hidden = !below.hidden; arrow.replaceChildren(icon(below.hidden ? "right" : "down", 16));
        if (below.hidden || inside.hasChildNodes()) return;
        let left = 100; const some = {};
        for (const p of months.toReversed()) { const part = g.rows[p].slice(0, left); if (part.length) some[p] = part; left -= part.length; }
        fill(inside, h("p", { class: "muted small", style: "padding:10px" }, "Loading…"));
        const found = await api("find_lines", { dataset: view.dataset, only: some }).catch((e) => toast(e.message, true));
        if (found) fill(inside, h("div", {}, lineTable(found.rows, false)), g.lines > 100 && h("p", { class: "muted small", style: "padding:8px 12px" }, `Showing 100 of ${count(g.lines)} lines. Selecting the group selects all of them.`));
        mark();
      };
      const tr = h("tr", { style: "cursor:pointer", onclick: unfold }, h("td", { onclick: (e) => e.stopPropagation() }, tick.box),
        h("td", { class: "wide" }, h("div", { class: "row nowrap" }, arrow, h("div", {}, h("div", {}, marked(g.description || "(no description)")), g.wordings > 1 && h("div", { class: "sub" }, `${count(g.wordings)} wordings${g.alike < 100 ? `, at least ${g.alike}% alike` : ""}`)))),
        h("td", { class: "num" }, count(g.lines)),
        h("td", { class: "tags" }, (g.tags || []).map((t) => h("div", { class: "row nowrap tags-row" }, h("div", { class: "pills" }, tagPills(view.dataset, t.tags)), g.tags.length > 1 || t.lines < g.lines ? h("span", { class: "muted small" }, count(t.lines)) : null)),
          g.done < g.lines && (g.suggestion ? idea(g.suggestion, g.rows) : h("span", { class: "muted small" }, `${lines(g.lines - g.done)} still to tag`))),
        h("td", {}, g.tags?.length ? useButton(g.tags[0].tags) : null), h("td", { class: "num" }, amount(g.value)),
        h("td", { class: "months" }, h("span", {}, month(months[0])), months.length > 1 && h("span", {}, ` to ${month(months.at(-1))}`)), h("td", { title: g.nominals.join(", ") }, g.nominals.slice(0, 2).join(", "), g.nominals.length > 2 && ` +${g.nominals.length - 2}`));
      marks.push(() => tr.classList.toggle("picked", tick.set() > 0));
      return [tr, below];
    }))));
}

/** The description with the words searched for highlighted. */
function marked(text) {
  const words = view.text.split(/\s+/).filter(Boolean).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!words.length) return text;
  return text.split(new RegExp(`(${words.join("|")})`, "gi")).map((part, i) => (i % 2 ? h("mark", {}, part) : part));
}

// ---------------------------------------------------------------- tagging what is selected

const clear = () => { chosen.clear(); lastPick = null; };
function drawBar() {
  const n = chosen.size, typed = inputs?.values() || {};
  const button = h("button", { class: n ? "primary" : "", disabled: !n }, icon("tag", 17), n ? `Tag ${lines(n)}` : "Select lines to tag");
  if (!inputs) {
    inputs = tagInputs(view.dataset, typed, ideas);
    fill(bar, h("form", { onsubmit: (e) => { e.preventDefault(); apply(e.submitter); } }, h("div", { class: "boxes" }, inputs.el), h("span", { class: "go" })), h("div", { class: "muted small said" }));
  }
  bar.classList.toggle("ready", n > 0);
  fill(bar.querySelector(".go"), button);
  fill(bar.querySelector(".said"), n ? [`${lines(n)} selected, ${amount([...chosen.values()].reduce((sum, i) => sum + i.value, 0))}. `, h("button", { class: "quiet little", type: "button", onclick: () => { clear(); mark(); } }, "Clear the selection")]
    : "Click lines or tick groups to select them. What you select stays selected while you search for more.");
}
function apply(button) {
  const values = inputs.values();
  if (!Object.values(values).some(Boolean)) return inputs.first.focus();
  const rows = {}, had = [...chosen.values()].filter((i) => i.done || i.partly).length;
  for (const k of chosen.keys()) { const [p, row] = k.split("/"); (rows[p] ||= []).push(+row); }
  const go = () => tag(rows, values, false);
  if (!had) return busy(button, "Tagging…", go);
  confirm("Change tags that are already there?", `${chosen.size === 1 ? "This line has" : `${[...chosen.values()].some((i) => i.partly && !i.done) ? "Some" : count(had)} of the ${lines(chosen.size)} you selected ${had === 1 ? "has" : "have"}`} tags already. What you filled in takes their place. A box left empty keeps what a line has.`, `Tag ${lines(chosen.size)}`, go);
}
async function tag(rows, values, suggested) {
  const done = await api("tag_found", { picked: { dataset: view.dataset, rows, batches: data.batches }, values, suggested });
  toast(`${lines(done.lines)} tagged.`);
  if (!suggested) clear();
  else for (const [p, list] of Object.entries(rows)) for (const row of list) chosen.delete(key(p, row));
  api("lines_changed", { dataset: view.dataset, window: "main" }).catch(() => null);
  await find({ page: view.page, shown: view.shown });
}

/** Called from Python when the main window asks for another search. */
window.searchFor = ({ dataset, text }) => { if (dataset !== view.dataset) clear(); find({ dataset, text }); input.focus(); };
/** Lines were tagged in the main window. */
window.linesChanged = (dataset) => { if (dataset === view.dataset) find({ page: view.page, shown: view.shown }); };

try {
  await loadMeta();
  Object.assign(view, { percent: meta.options.group_percent, ignoreNumbers: meta.options.ignore_numbers }, JSON.parse(decodeURIComponent(location.hash.slice(1)) || "{}"));
  drawTop();
  fill(main, top, results, bar);
  await find({ dataset: view.dataset });
  input.focus();
} catch (e) { fill(main, errorNote(e)); }
