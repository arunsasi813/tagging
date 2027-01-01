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

  fill(root,
    head(latest ? month(latest.period) : "Overview", latest ? "The latest month, and what is left to do." : null,
      h("a", { class: "button primary", href: "#/upload" }, icon("upload"), "Upload files")),
    !latest && empty(h("h2", {}, "Three steps to get going"),
      h("ol", { class: "start" },
        h("li", {}, h("b", {}, "Fill your masters once."), " Mapping, Starts and Nominals stay in the app and are used for every month."),
        h("li", {}, h("b", {}, "Add past data you already tagged."), " The app learns suggestions from it, and you can compare the system with it."),
        h("li", {}, h("b", {}, "Upload the month's BS and Flown files."), " The app tags what it can and leaves you the rest.")),
      h("div", { class: "row" }, h("a", { class: "button primary", href: "#/masters" }, icon("masters"), "Open Masters"), h("a", { class: "button", href: "#/past" }, icon("calendar"), "Add past data"), h("a", { class: "button", href: "#/upload" }, icon("upload"), "Upload files"))),
    latest && h("div", { class: "month" }, files.map((file) => latest.files[file]
      ? card(latest.period, file, latest.files[file], remove(latest.period, file, latest.files[file]))
      : h("section", { class: "panel month-file", "data-file": file }, h("div", {}, fileName(file)),
        h("p", { class: "muted" }, `The ${meta.datasets[file]} file for ${month(latest.period)} has not been uploaded yet.`),
        h("div", {}, h("button", { class: "primary", onclick: upload(latest.period) }, icon("upload"), `Upload ${meta.datasets[file]}`))))),
    earlier.length > 0 && [h("h2", {}, "Earlier months"), table([
      { name: "Month", cell: (r) => h("strong", {}, month(r.period)) }, { name: "File", cell: (r) => fileName(r.file) },
      { name: "Lines", dtype: "count", cell: (r) => (r.f ? count(r.f.lines) : "") }, { name: "Accounted value", dtype: "number", cell: (r) => (r.f ? amount(r.f.value) : "") },
      { name: "Progress", cell: (r) => r.f && h("div", { "data-file": r.file }, splitBar(r.f, true)) },
      { name: "Still to tag", dtype: "count", cell: (r) => (r.f ? count(r.f.to_tag) : "") },
      { name: "", actions: true, cell: (r) => r.f ? h("div", { class: "row-actions", "data-file": r.file },
        h("button", { class: "quiet little", onclick: go("lines", r.file, r.period) }, r.f.to_tag ? "Tag lines" : "View lines"),
        saveButton("Save to Excel", "save_tagged", { period: r.period, dataset: r.file }, { class: "quiet little" }),
        iconButton("trash", `Remove ${meta.datasets[r.file]} for ${month(r.period)}`, remove(r.period, r.file, r.f), "quiet little square danger"))
        : h("div", { class: "row-actions", "data-file": r.file }, h("button", { class: "quiet little", onclick: upload(r.period) }, "Upload")) },
    ], earlier.flatMap((p) => files.map((file) => ({ period: p.period, file, f: p.files[file] }))))],
    activity.length > 0 && h("section", { class: "panel stack" }, h("h2", {}, "Recent activity"),
      h("ul", { class: "activity small" }, activity.map((a) => h("li", {}, h("span", { class: "muted" }, when(a.at)), h("span", {}, a.text))))));
}

function card(period, file, f, remove) {
  return h("section", { class: "panel month-file", "data-file": file },
    h("div", { class: "row spread" }, fileName(file), iconButton("trash", `Remove ${meta.datasets[file]} for ${month(period)}`, remove, "quiet little square danger")),
    h("p", { class: "left-to-do" }, f.to_tag ? count(f.to_tag) : "Done", h("small", {}, f.to_tag ? `of ${lines(f.lines)} still to tag` : `all ${lines(f.lines)} are tagged`)),
    splitBar(f),
    h("div", { class: "legend" }, [["auto", "Automatic", f.auto], ["person", "By hand", f.person], ["open", "Still to tag", f.to_tag]].map(([k, name, n]) =>
      h("span", {}, h("i", { class: k }), name, h("b", {}, count(n))))),
    h("dl", { class: "facts small" }, [["Accounted value", amount(f.value)], ["File", `${f.filename}, uploaded ${when(f.uploaded_at)}`]].map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
    h("div", { class: "row" },
      h("button", { class: "primary", onclick: go("lines", file, period) }, icon("tag"), f.to_tag ? "Tag lines" : "View lines"),
      h("button", { onclick: go("testrun", file, period) }, icon("test"), "Test run"),
      saveButton([icon("save"), "Save to Excel"], "save_tagged", { period, dataset: file })));
}
