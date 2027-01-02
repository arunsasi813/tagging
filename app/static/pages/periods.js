import { flightPath } from "../art.js";
import { autoTagButton } from "../autotag.js";
import { amount, api, confirm, count, empty, fileName, fill, h, head, icon, iconButton, lines, loadMeta, meta, month, saveButton, splitBar, state, table, toast, when } from "../ui.js";

const go = (page, file, period) => () => { state.file = file; state.period = period; location.hash = `#/${page}`; };
const upload = (period) => () => { state.uploadPeriod = period; location.hash = "#/upload"; };

export async function render(root) {
  const { periods, activity } = await api("periods");
  const [latest, ...earlier] = periods;
  const files = Object.keys(meta.datasets);
  const remove = (period, file, f) => () => confirm(`Remove ${meta.datasets[file]} for ${month(period)}?`,
    `Its ${lines(f.lines)} will no longer count in reports. You can still save the file from History.`,
    "Remove file", async () => { await api("remove_file", { period, dataset: file }); await loadMeta(); toast("File removed."); render(root); }, true);
  const left = latest && files.reduce((n, f) => n + (latest.files[f]?.to_tag || 0), 0), missing = latest && files.filter((f) => !latest.files[f]);

  fill(root,
    head(latest ? month(latest.period) : "Overview",
      latest && [left ? `${lines(left)} left to tag.` : "Every line is tagged.", missing.length ? ` The ${missing.map((f) => meta.datasets[f]).join(" and ")} file is still to come.` : ""].join(""),
      h("a", { class: "button primary", href: "#/upload" }, icon("upload"), "Upload files")),
    !latest && empty(h("h2", {}, "Three steps to get going"),
      h("ol", { class: "start" },
        h("li", {}, h("b", {}, "Fill your masters once."), " Mapping, Starts and Nominals stay in the app and are used for every month."),
        h("li", {}, h("b", {}, "Add past data you already tagged."), " The app learns suggestions from it, and you can compare the system with it."),
        h("li", {}, h("b", {}, "Upload the month's BS and Flown files."), " Then press Run auto tag: the app tags what it can and leaves you the rest.")),
      h("div", { class: "row" }, h("a", { class: "button primary", href: "#/masters" }, icon("masters"), "Open Masters"), h("a", { class: "button", href: "#/past" }, icon("calendar"), "Add past data"), h("a", { class: "button", href: "#/upload" }, icon("upload"), "Upload files"))),
    latest && h("div", { class: "passes" }, files.map((file) => latest.files[file] ? pass(latest.period, file, latest.files[file], remove(latest.period, file, latest.files[file]), () => render(root)) : h("section", { class: "pass missing", "data-file": file },
      h("div", { class: "trip" }, h("div", { class: "big" }, meta.datasets[file]), h("p", {}, `The file for ${month(latest.period)} has not been uploaded yet.`),
        h("div", { style: "margin-top:12px" }, h("button", { class: "primary", onclick: upload(latest.period) }, icon("upload"), `Upload ${meta.datasets[file]}`)))))),
    latest && h("div", { class: "beside-wide" },
      earlier.length > 0 ? h("section", { class: "stack" }, h("h2", {}, "Earlier months"), table([
        { name: "Month", cell: (r) => h("strong", {}, month(r.period)) }, { name: "File", cell: (r) => fileName(r.file) },
        { name: "Lines", dtype: "count", cell: (r) => (r.f ? count(r.f.lines) : "") }, { name: "Accounted value", dtype: "number", cell: (r) => (r.f ? amount(r.f.value) : "") },
        { name: "Progress", cell: (r) => r.f && h("div", { "data-file": r.file }, splitBar(r.f, true)) },
        { name: "Left", dtype: "count", cell: (r) => (r.f ? count(r.f.to_tag) : "") },
        { name: "", actions: true, cell: (r) => r.f ? h("div", { class: "row-actions", "data-file": r.file },
          h("button", { class: "quiet little", onclick: go("lines", r.file, r.period) }, r.f.to_tag ? "Tag lines" : "View"),
          saveButton(icon("save", 16), "save_tagged", { period: r.period, dataset: r.file }, { class: "quiet little square", title: "Save to Excel", "aria-label": "Save to Excel" }),
          iconButton("trash", `Remove ${meta.datasets[r.file]} for ${month(r.period)}`, remove(r.period, r.file, r.f), "quiet little square danger"))
          : h("div", { class: "row-actions", "data-file": r.file }, h("button", { class: "quiet little", onclick: upload(r.period) }, "Upload")) },
      ], earlier.flatMap((p) => files.map((file) => ({ period: p.period, file, f: p.files[file] })))))
        : h("section", { class: "stack" }, h("h2", {}, "Earlier months"), empty(h("p", {}, "Add months you tagged before, and the app learns suggestions from them."), h("a", { class: "button", href: "#/past" }, icon("calendar"), "Add past data"))),
      activity.length > 0 && h("section", { class: "stack" }, h("h2", {}, "Recent activity"),
        h("ul", { class: "activity panel" }, activity.slice(0, 8).map((a) => h("li", {}, h("span", {}, a.text), h("time", {}, when(a.at))))))));
}

/** One file of the latest month as a boarding pass: how far it is, and on the stub what to do next. */
function pass(period, file, f, remove, redraw) {
  const figures = [["auto", "Automatic", f.auto], ["person", "By hand", f.person], ["open", "Left", f.to_tag]];
  return h("section", { class: "pass", "data-file": file, "aria-label": meta.datasets[file] },
    h("div", { class: "trip" },
      h("div", { class: "row spread nowrap" }, h("div", { class: "big" }, meta.datasets[file]), h("button", { class: "little square", title: `Remove ${meta.datasets[file]} for ${month(period)}`, "aria-label": `Remove ${meta.datasets[file]} for ${month(period)}`, onclick: remove }, icon("trash", 16))),
      flightPath(f, `${count(f.auto + f.person)} of ${count(f.lines)} lines tagged`),
      h("div", { class: "ports" }, h("span", {}, "Uploaded"), h("span", {}, "All tagged")),
      h("dl", {}, figures.map(([kind, name, n]) => h("div", {}, h("dt", {}, h("i", { class: kind }), name), h("dd", {}, count(n))))),
      h("div", { class: "from" }, `Accounted value ${amount(f.value)}`),
      h("div", { class: "from", title: f.filename }, `${f.filename}, ${when(f.uploaded_at)}`)),
    h("div", { class: "stub" },
      h("div", { class: `left-to-do big ${f.to_tag >= 100000 ? "longer" : f.to_tag >= 10000 ? "long" : ""}` }, f.to_tag ? count(f.to_tag) : "Done", h("small", {}, f.to_tag ? `of ${lines(f.lines)} left to tag` : `all ${lines(f.lines)} are tagged`)),
      // Nothing tagged by the steps yet: running them is what comes first.
      f.to_tag > 0 && !f.auto && autoTagButton(file, period, redraw, { class: "primary" }),
      h("button", { class: f.to_tag && !f.auto ? "" : "primary", onclick: go("lines", file, period) }, icon("tag", 17), f.to_tag ? "Tag lines" : "View lines"),
      f.to_tag > 0 && f.auto > 0 && autoTagButton(file, period, redraw),
      saveButton([icon("save", 17), "Save to Excel"], "save_tagged", { period, dataset: file }),
      !f.to_tag && h("button", { onclick: go("testrun", file, period) }, icon("test", 17), "Test run"),
      h("div", { class: "barcode", "aria-hidden": "true" })));
}
