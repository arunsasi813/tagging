import { api, busy, choice, confirm, count, downloadButton, errorNote, fieldsOf, filterEditor, fill, h, head, isNumber, meta, month, noPeriods, note, select, show, state, table, tagsOf, toast } from "../ui.js";

const VALUE = "c_accounted_value_sum";
const blank = () => ({ dataset: state.file || "flown", type: "summary", rows: [tagsOf(state.file || "flown")[0].key], column: null, values: [{ col: VALUE, agg: "sum" }], columns: ["c_nominal", "c_description", VALUE], filters: [], totals: true, decimals: 2 });

export async function render(root) {
  const reports = await api("reports");
  const periods = [...new Set(meta.periods.map((p) => p.period))].sort();
  if (!periods.length) return fill(root, head("Reports"), noPeriods());
  if (!periods.includes(state.reportFrom)) state.reportFrom = periods[0];
  if (!periods.includes(state.reportTo)) state.reportTo = periods.at(-1);
  const list = h("div", { class: "report-list" }), view = h("div", { class: "stack" });
  const main = document.getElementById("main");
  let current = reports.find((r) => r.id === state.report) || reports[0];

  const drawList = () => fill(list, reports.map((r) => h("button", { "aria-current": r === current ? "true" : null, onclick: () => open(r) }, r.name)),
    h("button", { class: "link", onclick: () => editor({ name: "", definition: blank() }) }, "New report"));

  function open(report) {
    current = report; state.report = report?.id; drawList();
    if (!report) return fill(view, h("div", { class: "panel empty" }, "No reports. Make a new one to get started."));
    main.dataset.file = report.definition.dataset;
    const result = h("div", { class: "stack" });
    const pick = (key, label) => h("label", { class: "row" }, label, select(periods.map((p) => [p, month(p)]), state[key], { onchange: (e) => { state[key] = e.target.value; load(); } }));
    const load = () => run(report.definition, result);
    fill(view,
      h("div", { class: "row spread" }, h("div", { class: "row" }, h("h2", {}, report.name), h("span", { class: "file-name" }, meta.datasets[report.definition.dataset])),
        h("div", { class: "row" }, h("button", { onclick: () => editor(report) }, "Edit report"),
          h("button", { onclick: () => editor({ name: `${report.name} copy`, definition: report.definition }) }, "Duplicate"),
          h("button", { class: "danger", onclick: () => confirm(`Delete ${report.name}?`, "Only the report set-up is deleted. The data stays.", "Delete report",
            async () => { await api(`reports/${report.id}`, { method: "DELETE" }); state.report = null; render(root); }, true) }, "Delete"))),
      h("div", { class: "row spread" }, h("div", { class: "row" }, pick("reportFrom", "From"), pick("reportTo", "to")),
        downloadButton("Download Excel", () => `reports/${report.id}/download?period_from=${state.reportFrom}&period_to=${state.reportTo}`, { class: "primary" })),
      result);
    load();
  }

  function editor(report) {
    const d = structuredClone(report.definition), form = h("div", { class: "stack" }), preview = h("div", { class: "stack" });
    const name = h("input", { value: report.name, placeholder: "For example: Flown by route" });
    current = report.id ? report : null; drawList();
    function draw() {
      main.dataset.file = d.dataset;
      const fields = fieldsOf(d.dataset), named = Object.fromEntries(fields.map((f) => [f.key, f.name]));
      const chips = (label, keys, options, onchange) => h("div", { class: "field stack tight" }, h("h3", {}, label), h("div", { class: "chips" },
        keys.map((k, i) => h("span", { class: "chip" }, named[k] || k, h("button", { type: "button", "aria-label": `Remove ${named[k]}`, onclick: () => { onchange(keys.filter((_, j) => j !== i)); draw(); } }, "×"))),
        select([["", "Add a column…"], ...options.filter((f) => !keys.includes(f.key)).map((f) => [f.key, f.name])], "", { "aria-label": `${label}: add a column`, onchange: (e) => { onchange([...keys, e.target.value]); draw(); } })));
      const hasCount = d.values.some((v) => v.agg === "count"), sums = d.values.filter((v) => v.agg === "sum").map((v) => v.col);
      const setValues = (keys, withCount) => { d.values = [...keys.map((col) => ({ col, agg: "sum" })), ...(withCount ? [{ col: "", agg: "count" }] : [])]; };
      fill(form,
        h("div", { class: "row", style: "align-items:flex-end;gap:16px" }, h("label", { class: "field grow" }, "Report name", name),
          choice("File", Object.entries(meta.datasets), d.dataset, (file) => {
            const tags = new Set(tagsOf(d.dataset).map((t) => t.key)), first = tagsOf(file)[0].key, swap = (keys) => [...new Set(keys.map((k) => (tags.has(k) ? first : k)))];
            Object.assign(d, { dataset: file, rows: swap(d.rows), columns: swap(d.columns), column: tags.has(d.column) ? null : d.column, filters: d.filters.filter((f) => !tags.has(f.col)) });
            draw();
          }),
          choice("Kind of report", [["summary", "Totals"], ["detail", "List of lines"]], d.type, (type) => { d.type = type; draw(); })),
        d.type === "summary" ? [
          chips("One row for each", d.rows, fields, (k) => { d.rows = k; }),
          h("label", { class: "field" }, "Spread across the top", h("div", {}, select([["", "Nothing"], ...fields.map((f) => [f.key, f.name])], d.column || "", { onchange: (e) => { d.column = e.target.value || null; } }))),
          chips("Add up", sums, fields.filter((f) => f.dtype === "number" || f.dtype === "integer" && f.key !== "row_no"), (k) => setValues(k, hasCount)),
          h("label", { class: "check" }, h("input", { type: "checkbox", checked: hasCount, onchange: (e) => setValues(sums, e.target.checked) }), "Also count the lines"),
        ] : chips("Columns to list, in order", d.columns, fields, (k) => { d.columns = k; }),
        h("div", { class: "stack tight" }, h("h3", {}, "Only include lines where"), filterEditor(d.dataset, d.filters, (filters) => { d.filters = filters; draw(); })),
        h("div", { class: "row", style: "gap:20px" }, h("label", { class: "check" }, h("input", { type: "checkbox", checked: d.totals, onchange: (e) => { d.totals = e.target.checked; } }), "Show a total row"),
          h("label", { class: "row" }, "Decimals", select([["2", "2"], ["0", "None"]], String(d.decimals), { onchange: (e) => { d.decimals = +e.target.value; } }))),
        h("div", { class: "row" },
          h("button", { class: "primary", onclick: (e) => busy(e.currentTarget, "Saving…", async () => {
            const { id } = await api(report.id ? `reports/${report.id}` : "reports", { method: report.id ? "PUT" : "POST", body: { name: name.value, definition: d } });
            state.report = id; toast("Report saved."); await render(root);
          }) }, "Save report"),
          h("button", { onclick: () => run(d, preview) }, "Preview"), h("button", { class: "link", onclick: () => open(report.id ? report : reports[0]) }, "Cancel")));
    }
    draw();
    fill(view, h("h2", {}, report.id ? "Edit report" : "New report"), h("div", { class: "panel" }, form), preview);
    name.focus();
  }

  fill(root, head("Reports", "Totals and lists from every uploaded month. Change any of these, or make your own."), h("div", { class: "report-page" }, list, view));
  open(current);
}

let asked = 0;
async function run(definition, into) {
  const mine = ++asked;
  fill(into, h("p", { class: "muted" }, "Working…"));
  let r;
  try { r = await api("reports/run", { body: { definition, period_from: state.reportFrom, period_to: state.reportTo } }); }
  catch (e) { if (mine === asked) fill(into, errorNote(e)); return; }
  if (mine !== asked) return;
  const tags = new Set(tagsOf(definition.dataset).map((t) => t.name));
  const columns = r.headers.map((name, i) => ({ name: /^\d{4}-\d\d$/.test(name) ? month(name) : name, dtype: r.types[i], tag: tags.has(name),
    cell: (row) => (definition.type === "summary" && isNumber(r.types[i]) && row[i] == null ? "–" : /^\d{4}-\d\d$/.test(row[i]) ? month(row[i]) : show(row[i], r.types[i], definition.decimals)) }));
  fill(into, r.row_count > r.rows.length && note("", `Showing the first ${count(r.rows.length)} of ${count(r.row_count)} rows. The Excel download has them all, and the totals below cover them all.`),
    table(columns, r.rows, { total: r.total, decimals: definition.decimals, empty: "No lines for these months and filters." }));
}
