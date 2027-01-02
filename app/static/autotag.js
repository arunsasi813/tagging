// "Run auto tag": runs the steps on one month, on what is still blank.
import { api, busy, count, dialog, errorNote, fileName, fill, h, icon, lines, loadMeta, meta, month, select, splitBar, state } from "./ui.js";

const NAMES = { rules: ["rule", "rules"], conditions: ["case", "cases"] };

/** The button. `ondone` runs after the steps did, so the page can show the lines as they are now. */
export const autoTagButton = (file, period, ondone, props = {}) =>
  h("button", { type: "button", ...props, onclick: () => autoTag(file, period, ondone) }, icon("run", 17), "Run auto tag");

/** Ask which steps to run on which month, run them, and say what came of it. */
export async function autoTag(file, period, ondone) {
  await loadMeta();
  const months = meta.periods.filter((p) => p.dataset === file).map((p) => p.period), steps = meta.steps[file];
  let chosen = months.includes(period) ? period : months[0];
  if (!chosen) return dialog("There is no month to tag yet", h("p", {}, `Upload a ${meta.datasets[file]} file first. Then the steps can run on it.`), () => h("a", { class: "button primary", href: "#/upload" }, icon("upload", 17), "Upload files"), "Close");
  const ready = (s) => s.on && s.rules > 0, message = h("div", {});
  const boxes = new Map(steps.map((s) => [s.id, h("input", { type: "checkbox", checked: ready(s), disabled: !ready(s), onchange: sync })]));
  const run = h("button", { class: "primary", onclick: (e) => busy(e.currentTarget, "Tagging…", work) }, icon("run", 17), "Run auto tag");
  function sync() { run.disabled = ![...boxes.values()].some((b) => b.checked); }

  async function work() {
    try {
      const done = await api("auto_tag", { dataset: file, period: chosen, steps: [...boxes].filter(([, b]) => b.checked).map(([id]) => id) });
      el.close();
      await ondone?.();
      tell(file, chosen, done);
    } catch (error) { fill(message, errorNote(error)); }
  }

  const el = dialog("Run auto tag", h("div", { class: "stack" },
    h("div", { class: "row" }, fileName(file), months.length > 1 ? select(months.map((p) => [p, month(p)]), chosen, { "aria-label": "Month to tag", onchange: (e) => { chosen = e.target.value; } }) : h("strong", {}, month(chosen))),
    h("p", {}, "The steps you tick run in this order and fill in what is still blank. Tags that are already there stay as they are, whoever gave them."),
    h("div", { class: "run-steps" }, steps.map((s, at) => h("label", { class: ready(s) ? "" : "off" }, boxes.get(s.id), h("b", { class: "n" }, at + 1), h("span", { class: "grow" }, s.name),
      h("span", { class: "muted small" }, !s.on ? "Switched off" : s.rules ? `${count(s.rules)} ${NAMES[s.kind][+(s.rules !== 1)]}` : `No ${NAMES[s.kind][1]} yet`)))),
    !steps.some(ready) && h("div", { class: "note warn" }, "None of the steps has anything to tag with yet. Fill the Mapping and Starts masters first, or add a step."), message), () => run);
  el.dataset.file = file;
  sync();
}

function tell(file, period, done) {
  const open = (page) => (e) => { e.target.closest("dialog").close(); state.file = file; state.period = period; location.hash = `#/${page}`; };
  const here = location.hash === "#/lines";
  const el = dialog(done.filled ? `${lines(done.filled)} got a tag` : "Nothing new to tag", h("div", { class: "stack" }, splitBar(done),
    h("dl", { class: "facts" }, [...done.steps.map((s) => [s.name, `${lines(s.lines)}`]), ["Still to tag", `${lines(done.to_tag)} of ${count(done.lines)}`]].map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
    !done.filled && h("p", { class: "muted" }, "No rule fits what is still blank. Tag those lines by hand, or add rules for them and run this again.")),
  () => !here && h("button", { class: "primary", onclick: open("lines") }, icon("tag", 17), done.to_tag ? `Tag ${lines(done.to_tag)} by hand` : "View lines"), here ? "Done" : "Close");
  el.dataset.file = file;
}
