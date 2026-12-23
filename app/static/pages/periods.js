import { amount, api, confirm, count, downloadButton, fill, h, head, lines, loadMeta, meta, month, note, state, toast, when } from "../ui.js";

const go = (page, file, period) => () => { state.file = file; state.period = period; location.hash = `#/${page}`; };

export async function render(root) {
  const { periods, activity } = await api("periods");
  fill(root,
    head("Periods", "Every month that has been uploaded. The full data stays in the data folder, so any month can be downloaded at any time.",
      h("a", { class: "button primary", href: "#/upload" }, "Upload files")),
    periods.length
      ? periods.map(({ period, files }) => h("section", { class: "panel period" }, h("h2", {}, month(period)),
        Object.keys(meta.datasets).map((file) => files[file] ? uploaded(root, period, file, files[file]) : missing(period, file))))
      : h("div", { class: "panel empty stack" }, h("p", {}, "Nothing uploaded yet. Load your rules first if you have them, then upload the month's Flown and BS files."),
        h("p", { class: "row", style: "justify-content:center" }, h("a", { class: "button", href: "#/rules" }, "Set up rules"), h("a", { class: "button primary", href: "#/upload" }, "Upload files"))),
    activity.length > 0 && h("section", { class: "stack tight" }, h("h2", {}, "Recent activity"),
      h("ul", { class: "activity small" }, activity.map((a) => h("li", {}, h("span", { class: "muted" }, when(a.at)), h("span", {}, a.text))))));
}

const missing = (period, file) => h("div", { class: "period-file", "data-file": file },
  h("div", { class: "row" }, h("span", { class: "file-name" }, meta.datasets[file]), h("span", { class: "muted" }, "Not uploaded yet")),
  h("div", {}, h("button", { onclick: () => { state.uploadPeriod = period; location.hash = "#/upload"; } }, `Upload ${meta.datasets[file]}`)));

function uploaded(root, period, file, f) {
  const done = f.lines - f.to_tag;
  return h("div", { class: "period-file", "data-file": file },
    h("div", { class: "row spread" },
      h("div", { class: "row" }, h("span", { class: "file-name" }, meta.datasets[file]), h("strong", {}, lines(f.lines))),
      h("span", { class: "num", title: "Accounted value" }, amount(f.value))),
    h("div", { class: "bar", role: "img", "aria-label": `${count(done)} of ${count(f.lines)} tagged` }, h("i", { style: `width:${(done / f.lines) * 100}%` })),
    h("div", { class: "small" }, f.to_tag ? `${count(f.to_tag)} still to tag` : "All tagged",
      h("span", { class: "muted" }, ` · ${f.filename}, uploaded ${when(f.uploaded_at)}`)),
    f.problem && note("warn", f.problem),
    h("div", { class: "row" },
      h("button", { class: f.to_tag ? "primary" : "", onclick: go("lines", file, period) }, f.to_tag ? "Tag lines" : "View lines"),
      downloadButton("Tagged file", `periods/${period}/${file}/tagged`),
      downloadButton("Original", `periods/${period}/${file}/original`, { class: "link" }),
      h("button", { class: "link danger", onclick: () => confirm(`Remove ${meta.datasets[file]} for ${month(period)}?`,
        `Its ${lines(f.lines)} will no longer count in reports. The original file and the last tagged copy stay in the data folder.`,
        "Remove file", async () => { await api(`periods/${period}/${file}`, { method: "DELETE" }); await loadMeta(); toast("File removed."); render(root); }, true) }, "Remove")));
}
