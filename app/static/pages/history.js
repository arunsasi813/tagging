import { api, choice, count, empty, errorNote, fileName, fill, h, head, icon, iconButton, meta, month, note, resultTable, saveButton, table, when } from "../ui.js";

const KINDS = { report: "Report", tagged: "Tagged file", test_run: "Test run", compare: "Comparison" };
const STATES = { active: "In use", replaced: "Replaced", removed: "Removed" };
let tab = "generated";

export async function render(root) {
  const { generated, uploads } = await api("history");
  const body = h("div", { class: "stack" });
  const span = (g) => (g.period_from === g.period_to ? month(g.period_from) : `${month(g.period_from)} to ${month(g.period_to)}`);
  const search = h("input", { type: "search", placeholder: "Search by name, file or month…", "aria-label": "Search history", oninput: draw });
  const matching = (rows, text) => { const words = search.value.toLowerCase().split(/\s+/).filter(Boolean); return rows.filter((r) => words.every((w) => text(r).toLowerCase().includes(w))); };

  function draw() {
    fill(body, tab === "generated"
      ? table([
        { name: "Name", cell: (g) => h("strong", {}, g.name) }, { name: "Kind", cell: (g) => KINDS[g.kind] }, { name: "File", cell: (g) => fileName(g.dataset) },
        { name: "Months", cell: span }, { name: "Rows", dtype: "count", cell: (g) => count(g.row_count) }, { name: "Made", cell: (g) => when(g.created_at) },
        { name: "", actions: true, cell: (g) => h("div", { class: "row-actions" }, h("button", { class: "quiet little", onclick: () => view(root, g, span(g)) }, icon("eye", 15), "View"),
          saveButton([icon("save", 15), "Save to Excel"], "save_kept", { kept_id: g.id }, { class: "quiet little" })) },
      ], matching(generated, (g) => `${g.name} ${KINDS[g.kind]} ${meta.datasets[g.dataset]} ${span(g)}`), { empty: generated.length ? "Nothing matches your search." : "Nothing here yet. Every report, tagged file and test run you save to Excel is kept here exactly as it was." })
      : table([
        { name: "Month", cell: (u) => h("strong", {}, month(u.period)) }, { name: "File", cell: (u) => fileName(u.dataset) }, { name: "Uploaded file", cell: (u) => u.filename },
        { name: "Lines", dtype: "count", cell: (u) => count(u.line_count) }, { name: "Uploaded", cell: (u) => when(u.uploaded_at) }, { name: "Status", cell: (u) => h("span", { class: u.state === "active" ? null : "muted" }, STATES[u.state]) },
        { name: "", actions: true, cell: (u) => h("div", { class: "row-actions" }, saveButton([icon("save", 15), "As uploaded"], "save_upload", { batch_id: u.id, tagged: false }, { class: "quiet little" }),
          saveButton([icon("save", 15), "With tags"], "save_upload", { batch_id: u.id, tagged: true }, { class: "quiet little" })) },
      ], matching(uploads, (u) => `${u.filename} ${meta.datasets[u.dataset]} ${month(u.period)} ${STATES[u.state]}`), { empty: uploads.length ? "Nothing matches your search." : "No files have been uploaded yet." }));
  }
  draw();
  fill(root, head("History", "Everything you generated and uploaded, kept as it was at the time. Save any of it to Excel again."),
    h("div", { class: "row spread" }, choice("Show", [["generated", `Reports and files ${count(generated.length)}`], ["uploads", `Uploads ${count(uploads.length)}`]], tab, (t) => { tab = t; render(root); }),
      h("div", { class: "searchbox", style: "width:min(340px,100%)" }, icon("search", 16), search)), body);
}

async function view(root, g, span) {
  const body = h("div", { class: "stack" }, h("p", { class: "muted" }, "Opening…"));
  fill(root, h("header", { class: "head" }, h("div", { class: "row nowrap" }, iconButton("back", "Back to History", () => render(root)), h("div", {}, h("h1", {}, g.name), h("p", { class: "muted" }, `${KINDS[g.kind]}, ${meta.datasets[g.dataset]}, ${span}. Made ${when(g.created_at)}.`))),
    saveButton([icon("save"), "Save to Excel"], "save_kept", { kept_id: g.id }, { class: "primary" })), body);
  try {
    const r = await api("view_kept", { kept_id: g.id });
    const more = r.row_count > r.rows.length && note("", `Showing the first ${count(r.rows.length)} of ${count(r.row_count)} rows. The Excel file has them all.`);
    fill(body, !r.also.length && more,
      r.also.map((a) => [h("h2", {}, a.title), resultTable(a, r)]), r.also.length > 0 && [h("h2", {}, "Differences"), more],
      r.rows.length ? resultTable(r, r) : empty(h("p", {}, "This one has no rows.")));
  } catch (e) { fill(body, errorNote(e)); }
}
