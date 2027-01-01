import { api, busy, choice, confirm, count, empty, errorNote, fieldsOf, fileName, fill, filterEditor, h, head, icon, iconButton, meta, month, noPeriods, note, resultTable, saveButton, select, state, tagsOf, toast } from "../ui.js";

const VALUE = "c_accounted_value_sum";
const blank = () => ({ dataset: state.file || "flown", type: "summary", rows: [tagsOf(state.file || "flown")[0].key], column: null, values: [{ col: VALUE, agg: "sum" }], columns: ["c_nominal", "c_description", VALUE], filters: [], totals: true, decimals: 2 });

export async function render(root) {
  const reports = await api("get_reports");
  const periods = [...new Set(meta.periods.map((p) => p.period))].sort();
  if (!periods.length) return fill(root, head("Reports"), noPeriods());
  if (!periods.includes(state.reportFrom)) state.reportFrom = periods[0];
  if (!periods.includes(state.reportTo)) state.reportTo = periods.at(-1);
  const list = h("div", { class: "list" }), view = h("div", { class: "stack" });
  const main = document.getElementById("main");
  let current = reports.find((r) => r.id === state.report) || reports[0];

  const drawList = () => fill(list, reports.map((r) => h("button", { "aria-current": r === current ? "true" : null, onclick: () => open(r) }, r.name)));

  function open(report) {
    current = report; state.report = report?.id; drawList();
    if (!report) return fill(view, empty(h("p", {}, "No reports. Make a new one to get started.")));
    main.dataset.file = report.definition.dataset;
    const result = h("div", { class: "stack" });
    const pick = (key, label) => h("label", { class: "row" }, label, select(periods.map((p) => [p, month(p)]), state[key], { onchange: (e) => { state[key] = e.target.value; load(); } }));
    const what = () => ({ report_id: report.id, period_from: state.reportFrom, period_to: state.reportTo });
    const load = () => run(report.definition, result);
    fill(view, h("section", { class: "panel stack" },
      h("div", { class: "row spread" }, h("div", { class: "row" }, h("h2", {}, report.name), fileName(report.definition.dataset)),
        h("div", { class: "row" }, h("button", { onclick: () => editor(report) }, icon("edit", 16), "Edit"),
          iconButton("copy", "Duplicate this report", () => editor({ name: `${report.name} copy`, definition: report.definition })),
          iconButton("trash", "Delete this report", () => confirm(`Delete ${report.name}?`, "Only the report set-up is deleted. The data stays.", "Delete report",
            async () => { await api("delete_report", { report_id: report.id }); state.report = null; render(root); }, true), "quiet square danger"))),
      h("div", { class: "row spread" }, h("div", { class: "row" }, pick("reportFrom", "From"), pick("reportTo", "to")),
        h("div", { class: "row" }, h("button", { title: "Add this report to History as it is now", onclick: (e) => busy(e.currentTarget, "Keeping…", async () => { await api("keep_report", what()); toast("Kept in History."); }) }, icon("keep", 16), "Keep a copy"),
          saveButton([icon("save", 16), "Save to Excel"], "save_report_workbook", what, { class: "primary" })))),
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
        keys.map((k, i) => h("span", { class: "chip" }, named[k] || k, h("button", { type: "button", "aria-label": `Remove ${named[k]}`, onclick: () => { onchange(keys.filter((_, j) => j !== i)); draw(); } }, icon("close", 14)))),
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
            const id = await api("save_report", { name: name.value, definition: d, report_id: report.id ?? null });
            state.report = id; toast("Report saved."); await render(root);
          }) }, "Save report"),
          h("button", { onclick: () => run(d, preview) }, "Preview"), h("button", { class: "quiet", onclick: () => open(report.id ? report : reports[0]) }, "Cancel")));
    }
    draw();
    fill(view, h("div", { class: "panel stack" }, h("h2", {}, report.id ? "Edit report" : "New report"), form), preview);
    name.focus();
  }

  fill(root, head("Reports", "Totals and lists from every uploaded month. What you save to Excel is also kept in History.", h("button", { class: "primary", onclick: () => editor({ name: "", definition: blank() }) }, icon("plus", 17), "New report")), h("div", { class: "beside" }, list, view));
  open(current);
}

let asked = 0;
async function run(definition, into) {
  const mine = ++asked;
  fill(into, h("p", { class: "muted" }, "Working…"));
  let r;
  try { r = await api("run_report", { definition, period_from: state.reportFrom, period_to: state.reportTo }); }
  catch (e) { if (mine === asked) fill(into, errorNote(e)); return; }
  if (mine !== asked) return;
  fill(into, r.row_count > r.rows.length && note("", `Showing the first ${count(r.rows.length)} of ${count(r.row_count)} rows. The Excel file has them all, and the totals below cover them all.`),
    resultTable(r, { ...definition, summary: definition.type === "summary" }));
}
