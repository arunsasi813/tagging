import { amount, api, band, busy, choice, confirm, count, describeFilter, dialog, empty, fieldsOf, fileChoice, fill, filterEditor, h, head, icon, iconButton, isNumber, lines, meta, month, noPeriods, percentBadge, periodChoice, picked as handed, show, state, tagInputs, tagPills, tagsOf, toast, pill } from "../ui.js";
import { autoTagButton } from "../autotag.js";
import { ruleDialog } from "./rules.js";

const START = ["c_nominal", "c_sub_nominal", "c_analysis_key", "c_description", "c_accounted_value_sum", "c_currency", "c_gl_date", "c_journal_name", "c_customer_supplier_name", "tagged_by"];
const TABS = {
  todo: ["To tag", [{ col: "status", op: "not_equals", value: "Tagged" }]], tagged: ["Tagged", [{ col: "status", op: "equals", value: "Tagged" }]],
  person: ["By hand", [{ col: "tagged_by", op: "one_of", value: "Manual, Suggestion" }]], all: ["All", []],
};
const SIZE = 100;

export async function render(root) {
  const redraw = () => render(root);
  const files = fileChoice(redraw), periods = periodChoice(redraw);
  if (!periods) return fill(root, head("Tag lines", null, files), noPeriods());

  const file = state.file, period = state.period, tags = tagsOf(file), standard = meta.options;
  const view = { tab: "todo", mode: state.mode || "lines", search: "", filters: [], filtering: false, sort: "row_no", descending: false, page: 1,
    percent: standard.group_percent, ignoreNumbers: standard.ignore_numbers, shown: 100, accept: standard.accept_percent };
  const known = new Map(fieldsOf(file).map((f) => [f.key, f]));
  const columnsKey = `columns_${file}`;
  const shownColumns = () => (state[columnsKey] || START).filter((k) => known.has(k)).map((k) => known.get(k));
  const grouping = () => view.tab === "todo" && view.mode === "groups";
  let data, chosen = new Set(), everything = false, lastPick = null, asked = 0, suggestions = {};
  const loaded = new Map();   // row number -> line, for every line on screen
  const cells = new Map();    // row number -> where its suggestion goes
  const opened = new Set();   // groups that are unfolded, by their first row number

  const query = () => ({ dataset: file, period, filters: [...TABS[view.tab][1], ...view.filters], search: view.search });
  const pick = (ids) => ({ ...query(), batch: data.batch, ids, expected: ids.length });
  const refreshTags = async () => { suggestions = await api("tags_in_use", { dataset: file }); };

  async function load(change = {}) {
    const mine = ++asked;
    if (!("page" in change)) view.page = 1;
    if (!("shown" in change) && !("keep" in change)) { view.shown = 100; opened.clear(); }
    delete change.keep;
    Object.assign(view, change);
    // Say what is going on when it takes longer than a moment.
    const slow = setTimeout(() => { body.dataset.wait = grouping() ? "Grouping descriptions…" : "Loading…"; }, 250);
    try {
      const result = grouping()
        ? await api("groups", { ...query(), percent: view.percent, ignore_numbers: view.ignoreNumbers, shown: view.shown })
        : await api("lines", { ...query(), sort: view.sort, descending: view.descending, page: view.page, size: SIZE });
      if (mine !== asked) return;
      data = result; chosen = new Set(); everything = false; lastPick = null; loaded.clear();
      (data.rows || []).forEach((r) => loaded.set(r.row_no, r));
    } catch (e) { if (mine === asked) toast(e.message, true); return; }
    finally { clearTimeout(slow); if (mine === asked) delete body.dataset.wait; }
    draw();
    if (view.tab === "todo" && !grouping()) suggestFor(mine);
  }
  /** The list is there at once; what past tagging suggests for it is filled in as soon as it is known. */
  async function suggestFor(mine) {
    const ids = data.rows.filter((r) => r.status !== "Tagged").map((r) => r.row_no);
    const found = ids.length ? await api("suggestions_for", { dataset: file, rows: { [period]: ids } }).catch((e) => (toast(e.message, true), { [period]: {} })) : { [period]: {} };
    if (mine !== asked) return;
    for (const r of data.rows) { r.suggestion = found[period][r.row_no] || null; fill(cells.get(r.row_no), suggestionCell(r.suggestion, () => [r.row_no], r)); }
    if (chosen.size) drawBar();
  }
  const after = async (message) => { toast(message); api("lines_changed", { dataset: file, window: "search" }); await refreshTags(); await load({ page: view.tab === "todo" ? 1 : view.page, keep: true }); };

  // ---------------------------------------------------------------- the page around the list
  const body = h("div", { class: "work" }), bar = h("div", {}), acceptBar = h("div", {});
  const hint = h("div", { class: "field-box hint stack tight" }, h("h3", {}, "Tagging by hand"), h("p", { class: "small muted" }, "Click a line to select it, or Shift-click for a range. Then give all of them the same tags here."));
  let typing;
  const search = h("input", { type: "search", placeholder: "Search nominal, description, supplier, invoice…", "aria-label": "Search lines",
    oninput: () => { clearTimeout(typing); typing = setTimeout(() => load({ search: search.value }), 300); } });

  function draw() {
    const s = data.counts, tabs = { todo: s.to_tag, tagged: s.status.Tagged, person: s.by.filter((b) => ["Manual", "Suggestion"].includes(b.name)).reduce((n, b) => n + b.lines, 0), all: s.lines };
    fill(body,
      h("section", { class: "sheet" },
        h("div", { class: "row spread" },
          choice("Show", Object.entries(TABS).map(([k, [name]]) => [k, `${name} ${count(tabs[k])}`]), view.tab, (tab) => load({ tab })),
          view.tab === "todo" && choice("View", [["lines", "Lines"], ["groups", "Groups"]], view.mode, (mode) => { state.mode = mode; load({ mode }); })),
        h("div", { class: "row" }, h("div", { class: "searchbox grow" }, icon("search", 17), search),
          !view.filtering && view.filters.map((f, i) => h("span", { class: "chip" }, describeFilter(file, f), h("button", { "aria-label": "Remove filter", onclick: () => load({ filters: view.filters.filter((_, j) => j !== i) }) }, icon("close", 14)))),
          h("button", { "aria-expanded": String(view.filtering), onclick: () => { view.filtering = !view.filtering; draw(); } }, icon("filter", 17), view.filtering ? "Hide" : "Filter"),
          !grouping() && h("button", { onclick: chooseColumns }, icon("columns", 17), "Columns")),
        view.filtering && h("div", { class: "field-box" }, filterEditor(file, view.filters, (filters) => load({ filters }))),
        grouping() && groupBar(),
        grouping() ? groupTable() : lineTable(),
        footer()),
      h("aside", { class: "inspector", "aria-label": "Tagging" }, bar, view.tab === "todo" && acceptBar, hint));
    drawBar();
    if (view.tab === "todo") drawAccept();
  }

  function footer() {
    if (grouping()) {
      return h("div", { class: "row spread" }, h("span", { class: "muted" }, `${lines(data.lines)} in ${count(data.total)} ${data.total === 1 ? "group" : "groups"}, accounted value ${amount(data.value)}`),
        data.partly && h("span", { class: "muted small" }, "There are too many different descriptions to compare all of them, so the least common ones stand by themselves. Search or filter to group those too."),
        data.groups.length < data.total && h("button", { onclick: () => load({ shown: view.shown + 200 }) }, `Show more groups (${count(data.total - data.groups.length)} left)`));
    }
    const pages = Math.max(1, Math.ceil(data.total / SIZE));
    return h("div", { class: "row spread" }, h("span", { class: "muted" }, `${lines(data.total)}, accounted value ${amount(data.value)}`),
      pages > 1 && h("div", { class: "row" }, h("button", { class: "little", disabled: view.page === 1, onclick: () => load({ page: view.page - 1 }) }, "Previous"),
        `Page ${count(view.page)} of ${count(pages)}`, h("button", { class: "little", disabled: view.page === pages, onclick: () => load({ page: view.page + 1 }) }, "Next")));
  }
  const nothing = () => empty(view.tab === "todo" && !view.search && !view.filters.length
    ? [h("h2", {}, "All done"), h("p", {}, `Every ${meta.datasets[file]} line for ${month(period)} is tagged.`)] : h("p", {}, "No lines match."));

  // ---------------------------------------------------------------- grouping by description
  function groupBar() {
    const number = h("input", { type: "number", class: "percent", min: 50, max: 100, value: view.percent, "aria-label": "Grouping percentage", onchange: () => set(number.value) });
    const slider = h("input", { type: "range", min: 50, max: 100, value: view.percent, "aria-label": "Grouping percentage", oninput: () => { number.value = slider.value; }, onchange: () => set(slider.value) });
    const set = (v) => load({ percent: Math.min(100, Math.max(50, Math.round(+v) || standard.group_percent)) });
    const changed = view.percent !== standard.group_percent || view.ignoreNumbers !== standard.ignore_numbers;
    return h("div", { class: "toolbar" },
      h("div", { class: "row" }, h("strong", {}, "Group descriptions at least"), slider, number, h("strong", {}, "% alike")),
      h("div", { class: "row" }, h("label", { class: "check" }, h("input", { type: "checkbox", checked: view.ignoreNumbers, onchange: (e) => load({ ignoreNumbers: e.target.checked }) }), "Ignore numbers"),
        changed && h("button", { class: "quiet little", onclick: () => load({ percent: standard.group_percent, ignoreNumbers: standard.ignore_numbers }) }, icon("undo", 15), `Back to standard (${standard.group_percent}%)`)));
  }

  function groupTable() {
    if (!data.groups.length) return nothing();
    const rows = data.groups.flatMap((g) => groupRows(g));
    const box = h("input", { type: "checkbox", "aria-label": "Select every group shown", onchange: () => { data.groups.forEach((g) => g.ids.forEach((i) => (box.checked ? chosen.add(i) : chosen.delete(i)))); mark(); } });
    marks = [() => { const all = data.groups.every((g) => g.ids.every((i) => chosen.has(i))); box.checked = all; box.indeterminate = !all && chosen.size > 0; }, ...rows.map((r) => r.mark).filter(Boolean)];
    const el = h("div", { class: "scroll", tabindex: "0" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, box), h("th", {}, "Description"), h("th", { class: "num" }, "Lines"), h("th", {}, "Suggested tag"), h("th", {}),
      h("th", { class: "num" }, "Accounted value"), h("th", {}, "Nominal"))), h("tbody", {}, rows.map((r) => r.tr))));
    mark();
    return el;
  }

  function groupRows(g) {
    const key = g.ids[0], box = h("input", { type: "checkbox", "aria-label": `Select the group ${g.description || "without a description"}`, onclick: (e) => e.stopPropagation(), onchange: () => { g.ids.forEach((i) => (box.checked ? chosen.add(i) : chosen.delete(i))); mark(); } });
    const inside = h("td", { class: "nest", colspan: 7 }), below = h("tr", { hidden: !opened.has(key) }, inside), arrow = h("span", { class: "icon" });
    const turn = () => arrow.replaceChildren(icon(opened.has(key) ? "down" : "right", 16));
    async function unfold() {
      turn(); below.hidden = !opened.has(key);
      if (below.hidden || inside.hasChildNodes()) return;
      fill(inside, h("p", { class: "muted small", style: "padding:10px" }, "Loading…"));
      const some = g.ids.slice(0, SIZE);
      const found = await api("lines", { dataset: file, period, filters: [{ col: "row_no", op: "one_of", value: some.join(",") }], suggest: true, size: SIZE }).catch((e) => toast(e.message, true));
      if (!found) return;
      found.rows.forEach((r) => loaded.set(r.row_no, r));
      const made = linesInside(found.rows);
      marks.push(...made.marks);
      fill(inside, h("div", {}, made.el), g.ids.length > some.length && h("p", { class: "muted small", style: "padding:8px 12px" }, `Showing the first ${SIZE} of ${count(g.ids.length)} lines. Selecting the group selects all of them.`));
      mark();
    }
    const tr = h("tr", { onclick: () => { opened.has(key) ? opened.delete(key) : opened.add(key); unfold(); }, style: "cursor:pointer" },
      h("td", { onclick: (e) => e.stopPropagation() }, box),
      h("td", { class: "wide" }, h("div", { class: "row nowrap" }, arrow, h("div", {}, h("div", {}, g.description || h("span", { class: "muted" }, "(no description)")),
        g.wordings > 1 && h("div", { class: "sub" }, `${count(g.wordings)} wordings${g.alike < 100 ? `, at least ${g.alike}% alike` : view.ignoreNumbers ? ", only the numbers differ" : ""}`)))),
      h("td", { class: "num" }, count(g.ids.length)),
      h("td", {}, suggestionCell(g.suggestion, () => { const part = g.ids.filter((i) => chosen.has(i)); return part.length ? part : g.ids; })),
      h("td", {}, searchButton(g.description)), h("td", { class: "num" }, amount(g.value)),
      h("td", { title: g.nominals.join(", ") }, g.nominals.slice(0, 2).join(", "), g.nominals.length > 2 && h("span", { class: "muted" }, ` +${g.nominals.length - 2}`)));
    unfold();
    return [{ tr, mark: () => { const n = g.ids.filter((i) => chosen.has(i)).length; box.checked = n === g.ids.length; box.indeterminate = n > 0 && n < g.ids.length; tr.classList.toggle("picked", n > 0); } }, { tr: below }];
  }

  function linesInside(rows) {
    const columns = shownColumns().filter((f) => !f.tag && f.key !== "tagged_by");
    const marks = [], plain = (f) => h("th", { class: isNumber(f.dtype) ? "num" : null }, f.name);
    const el = h("table", { class: "clickable" }, h("thead", {}, h("tr", {}, h("th", {}), ordered(columns).slice(0, 2).flat().map(plain), tags.map((t) => h("th", {}, t.name)), ordered(columns)[2].map(plain))),
      h("tbody", {}, rows.map((r) => { const { tr, mark: m } = lineRow(r, columns, [], () => toggle([r.row_no], !chosen.has(r.row_no))); marks.push(m); return tr; })));
    return { el: h("div", { style: "overflow-x:auto" }, el), marks };
  }

  // ---------------------------------------------------------------- line by line
  let marks = [];
  const mark = () => { marks.forEach((m) => m()); drawBar(); };
  const toggle = (ids, on) => { ids.forEach((i) => (on ? chosen.add(i) : chosen.delete(i))); everything = false; mark(); };

  // The description comes first with the suggestion right beside it, then the value: that is what people decide by.
  const only = (columns, key) => columns.filter((f) => f.key === key), DESCRIPTION = "c_description", VALUE = "c_accounted_value_sum";
  const ordered = (columns) => [only(columns, DESCRIPTION), only(columns, VALUE), columns.filter((f) => ![DESCRIPTION, VALUE].includes(f.key))];
  function lineRow(r, columns, extra, onpick) {
    const box = h("input", { type: "checkbox", "aria-label": `Select row ${r.row_no}` }), [lead, value, rest] = ordered(columns);
    const cell = (f) => h("td", { class: [isNumber(f.dtype) && "num", f.key === "c_description" && "wide"].filter(Boolean).join(" ") || null }, show(r[f.key], f.dtype));
    const tr = h("tr", { onmousedown: (e) => e.shiftKey && e.preventDefault(), onclick: (e) => onpick(e) }, h("td", {}, box), lead.map(cell), extra, value.map(cell),
      tags.map((t) => h("td", {}, r[t.key] && pill(r[t.key]))), rest.map(cell));
    return { tr, mark: () => { box.checked = chosen.has(r.row_no); tr.classList.toggle("picked", box.checked); } };
  }

  function lineTable() {
    if (!data.rows.length) return nothing();
    const columns = shownColumns().filter((f) => !f.tag), todo = view.tab === "todo", ids = data.rows.map((r) => r.row_no);
    const made = data.rows.map((r, at) => lineRow(r, columns, todo && [cells.set(r.row_no, h("td", {}, h("span", { class: "muted small" }, "…"))).get(r.row_no), h("td", { onclick: (e) => e.stopPropagation() }, searchButton(r.c_description))], (e) => {
      const from = e.shiftKey && lastPick != null ? Math.min(at, lastPick) : at, to = e.shiftKey && lastPick != null ? Math.max(at, lastPick) : at;
      lastPick = at;
      toggle(ids.slice(from, to + 1), !chosen.has(r.row_no));
    }));
    const all = h("input", { type: "checkbox", "aria-label": "Select every line on this page", onchange: () => toggle(ids, all.checked) });
    marks = [() => { const n = ids.filter((i) => chosen.has(i)).length; all.checked = n === ids.length; all.indeterminate = n > 0 && n < ids.length; }, ...made.map((m) => m.mark)];
    const arrow = (f) => (view.sort === f.key ? (view.descending ? " ↓" : " ↑") : "");
    const sorter = (f) => h("th", { class: [isNumber(f.dtype) && "num", f.tag && "tag"].filter(Boolean).join(" ") || null, "aria-sort": view.sort === f.key ? (view.descending ? "descending" : "ascending") : null },
      h("button", { onclick: () => load({ sort: f.key, descending: view.sort === f.key && !view.descending }) }, f.name + arrow(f)));
    const el = h("div", { class: "scroll clickable", tabindex: "0" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, all), ordered(columns)[0].map(sorter), todo && [h("th", {}, "Suggested tag"), h("th", {})], ordered(columns)[1].map(sorter), tags.map((t) => sorter(known.get(t.key))), ordered(columns)[2].map(sorter))),
      h("tbody", {}, made.map((m) => m.tr))));
    mark();
    return el;
  }

  const searchButton = (text) => iconButton("search", "Find lines like this in a window of its own", (e) => { e.stopPropagation(); openSearch(text); }, "quiet little square");
  const openSearch = (text) => api("open_search", { dataset: file, text: (text || "").split(/\s+/).filter((w) => w && !/\d/.test(w)).join(" ") || text || "" }).catch((e) => toast(e.message, true));

  // ---------------------------------------------------------------- suggestions from past tagging
  /** Accepting only fills what is still blank, so for one line only those tags are shown. */
  function suggestionCell(s, ids, line = {}) {
    if (!s) return h("span", { class: "muted small" }, "–");
    const like = s.example;
    const why = `The closest tagged line is ${s.alike}% alike${s.same_nominal ? "" : ", but under another nominal"}. ${count(s.agree)} of ${count(s.of)} lines like it have ${tags.length > 1 ? "these tags" : "this tag"}.`;
    return h("div", { onclick: (e) => e.stopPropagation() }, h("div", { class: "suggestion" }, h("button", { class: "little square", title: "Accept this suggestion", "aria-label": "Accept this suggestion", onclick: (e) => busy(e.currentTarget, "…", async () => {
        const done = await api("accept_suggestion", { selection: pick(ids()), tags: s.tags });
        await after(`${lines(done.lines)} tagged.`);
      }) }, icon("check", 16)), percentBadge(s.percent, why), h("div", { class: "pills" }, tagPills(file, Object.fromEntries(Object.entries(s.tags).filter(([key]) => !line[key]))))),
    h("div", { class: "example", title: `${why}\nExample: ${like.description} (${month(like.period)}, row ${like.row_no})` }, `Like “${like.description}”, ${month(like.period)}`));
  }

  let counting = 0;
  async function drawAccept() {
    const mine = ++counting;
    if (!data.counts.to_tag) return fill(acceptBar), (acceptBar.className = "");
    // The bar takes its place straight away, so that the list does not move under the mouse when the count arrives.
    acceptBar.className = "panel accept";
    if (!acceptBar.hasChildNodes()) fill(acceptBar, h("div", { class: "inner stack tight" }, h("div", { class: "big" }, "…"), h("p", { class: "muted" }, "Looking for suggestions from past tagging")));
    const selection = { ...query(), batch: data.batch, expected: 0 };
    const { lines: n } = await api("count_suggestions", { selection, percent: view.accept }).catch(() => ({ lines: 0 }));
    if (mine !== counting) return;
    const number = h("input", { type: "number", class: "percent", min: 50, max: 100, value: view.accept, "aria-label": "Lowest percentage to accept", onchange: () => { view.accept = Math.min(100, Math.max(50, Math.round(+number.value) || 95)); drawAccept(); } });
    fill(acceptBar, h("div", { class: "inner stack" },
      h("div", {}, h("div", { class: "big" }, count(n)), h("p", { class: "muted" }, `${n === 1 ? "line has" : "lines have"} a suggestion from past tagging`)),
      h("label", { class: "row nowrap" }, "At least", number, "% sure"),
      h("button", { class: n ? "primary" : "", disabled: !n, onclick: () => confirm(`Accept ${n === 1 ? "1 suggestion" : `${count(n)} suggestions`}?`, `Each line gets its own suggested tag. Only suggestions of ${view.accept}% or more are used, and tags a line already has are kept.`, `Tag ${lines(n)}`,
        async () => { const done = await api("accept_all_suggestions", { selection: { ...selection, expected: n }, percent: view.accept }); await after(`${lines(done.lines)} tagged.`); }) }, icon("check", 17), n ? `Accept all ${count(n)}` : "None this sure")));
  }

  // ---------------------------------------------------------------- the bar that tags the selected lines
  let inputs;
  const selection = () => (everything ? { ...query(), batch: data.batch, expected: data.total } : pick([...chosen]));
  function chosenValue() {
    if (everything) return data.value;
    if (!grouping()) return [...chosen].reduce((sum, i) => sum + (loaded.get(i)?.c_accounted_value_sum || 0), 0);
    return data.groups.reduce((sum, g) => {
      const value = (ids) => ids.reduce((s, i) => s + (loaded.get(i)?.c_accounted_value_sum || 0), 0);
      const on = g.ids.filter((i) => chosen.has(i));
      if (on.length === g.ids.length) return sum + g.value;
      // Lines can only be ticked or unticked one by one once they are loaded, so one of the two sides is fully known.
      return sum + (on.every((i) => loaded.has(i)) ? value(on) : g.value - value(g.ids.filter((i) => !chosen.has(i))));
    }, 0);
  }
  function drawBar() {
    hint.hidden = chosen.size > 0;
    if (!chosen.size) return fill(bar), (bar.className = "");
    const typed = bar.hasChildNodes() ? inputs.values() : handed.file === file ? handed.tags : {};
    if (handed.file === file) handed.file = handed.tags = null;
    bar.className = "tagbar ready";
    inputs = tagInputs(file, typed, suggestions);
    const n = everything ? data.total : chosen.size, seen = [...chosen].map((i) => loaded.get(i)).filter(Boolean);
    const first = seen[0] || data.groups?.find((g) => chosen.has(g.ids[0]));
    const found = first?.suggestion, mine = seen.some((r) => tags.some((t) => ["manual", "suggestion", "file"].includes(r[`s_${t.key.slice(2)}`])));
    fill(bar,
      h("div", { class: "row spread nowrap", style: "align-items:flex-start" },
        h("div", {}, h("div", { class: "big" }, count(n)), h("div", { class: "muted small" }, `${n === 1 ? "line" : "lines"} selected, ${amount(chosenValue())}`)),
        iconButton("close", "Clear the selection", () => { chosen.clear(); everything = false; mark(); }, "little square")),
      !everything && !grouping() && chosen.size === data.rows.length && data.total > data.rows.length && h("button", { class: "little", onclick: () => { everything = true; drawBar(); } }, `Select all ${count(data.total)} matching lines`),
      h("form", { onsubmit: (e) => { e.preventDefault(); apply(e.submitter); } },
        found && h("button", { type: "button", class: "quiet little", style: "justify-content:flex-start;height:auto;flex-wrap:wrap;white-space:normal;padding-block:8px", title: `Like “${found.example.description}”, ${month(found.example.period)}`, onclick: () => inputs.fill(found.tags) }, `Fill in the ${found.percent}% suggestion`, tagPills(file, found.tags)),
        h("div", { class: "boxes" }, inputs.el), h("button", { class: "primary" }, icon("tag", 17), `Tag ${lines(n)}`),
        h("div", { class: "wrap" },
          h("button", { type: "button", class: "little", onclick: () => openSearch(first?.c_description ?? first?.description) }, icon("search", 15), "Find similar"),
          h("button", { type: "button", class: "little", onclick: () => makeRule(first) }, icon("plus", 15), "Make a rule")),
        mine && h("button", { type: "button", class: "quiet little", onclick: () => confirm("Give these lines back to the rules?", `Tags made by hand, accepted or uploaded on ${lines(n)} are removed, and the auto tagging steps run on them again.`, "Use the rules",
          async () => { await api("reset_lines", { selection: selection() }); await after("The steps have tagged these lines again."); }) }, "Use the rules instead")),
      tags.length > 1 && h("p", { class: "small muted" }, "A box left empty keeps what the line already has."));
  }
  function apply(button) {
    const values = inputs.values();
    if (!Object.values(values).some(Boolean)) return inputs.first.focus();
    return busy(button, "Tagging…", async () => { const done = await api("tag_lines", { selection: selection(), values }); await after(`${lines(done.lines)} tagged.`); });
  }
  async function makeRule(first) {
    const line = first?.row_no ? first : (await api("lines", { dataset: file, period, filters: [{ col: "row_no", op: "equals", value: String(first.ids[0]) }], size: 1 })).rows[0];
    ruleDialog({ file, line, match: line, tags: inputs.values(), suggestions, onsaved: () => toast("Rule saved. Press Run auto tag to use it on what is still blank.") });
  }
  /** Lines were tagged in the search window (Desk.lines_changed). */
  window.linesChanged = (dataset) => { if (dataset === file) { refreshTags(); load({ page: view.page, keep: true }); } };
  /** Called from the search window (Desk.use_tags). */
  window.useTags = ({ dataset, tags: found }) => {
    if (dataset === file && chosen.size) { inputs.fill(found); toast("Tags filled in from the search window."); return "filled"; }
    Object.assign(handed, { file: dataset, tags: found });
    toast(dataset === file ? "Tags ready. Select lines to use them." : `Tags ready for ${meta.datasets[dataset]}. Switch to that file and select lines.`);
    return "waiting";
  };

  function chooseColumns() {
    const now = new Set(shownColumns().map((f) => f.key));
    const boxes = [...known.values()].filter((f) => !f.tag && f.key !== "period").map((f) => [f.key, h("input", { type: "checkbox", checked: now.has(f.key) }), f.name]);
    dialog("Columns to show", h("div", { class: "columns" }, boxes.map(([, box, name]) => h("label", { class: "check" }, box, name))),
      (close) => h("button", { class: "primary", onclick: () => { state[columnsKey] = boxes.filter(([, b]) => b.checked).map(([k]) => k); close(); draw(); } }, "Show these"));
  }

  fill(root, band("slim", "Tag lines", null, files, periods, h("button", { onclick: () => openSearch("") }, icon("search", 17), "Search lines"),
    autoTagButton(file, period, async () => { api("lines_changed", { dataset: file, window: "search" }); await Promise.all([refreshTags(), load({ keep: true })]); }, { class: "primary" })), body);
  await Promise.all([refreshTags(), load()]);
}
