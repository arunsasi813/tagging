import { amount, api, busy, confirm, count, fileChoice, icon, fill, h, head, lines, meta, month, noPeriods, note, periodChoice, saveButton, state, table, toast } from "../ui.js";

const KINDS = {
  new: ["Newly tagged", "No tag saved now"], changed: ["Tag changes", "The rules now give another tag"],
  removed: ["Tag removed", "No rule fits any more"], kept: ["Rule differs, tag kept", "Tagged by hand or in the file"],
};

export async function render(root) {
  const redraw = () => render(root);
  const files = fileChoice(redraw), periods = periodChoice(redraw);
  const top = head("Test run", "See what today's steps and rules would change in a month, also where the steps already gave a tag. A test run saves nothing.", files, periods);
  if (!periods) return fill(root, top, noPeriods());
  const file = state.file, period = state.period, what = () => ({ period, dataset: file, overwrite: overwrite.checked }), title = `${meta.datasets[file]} for ${month(period)}`;
  const result = h("div", { class: "stack" });
  const overwrite = h("input", { type: "checkbox", onchange: () => result.hasChildNodes() && test(start) });
  const start = h("button", { class: "primary", onclick: (e) => test(e.currentTarget) }, icon("test"), "Start test run");

  const test = (button) => busy(button, "Comparing…", async () => {
    const r = await api("test_run", what());
    const any = r.difference_count > 0, willChange = r.counts.new + r.counts.changed + r.counts.removed;
    const before = (v) => v ?? h("span", { class: "muted" }, "(blank)");
    fill(result,
      any ? h("div", { class: "tiles" }, Object.entries(KINDS).map(([k, [name, text]]) => h("div", { class: `tile ${k === "new" ? "main" : ""}` }, h("b", {}, count(r.counts[k])), h("div", { class: "name" }, name), h("div", { class: "small muted" }, text))))
        : note("good", `No differences. All ${lines(r.lines_checked)} of ${title} match the rules as they are now.`),
      any && h("div", { class: "row spread" }, h("h2", {}, "Differences"), saveButton([icon("save"), "Save all differences to Excel"], "save_test_run", what)),
      any && table([
        { name: "Difference", cell: (g) => KINDS[g.kind][0] }, { name: "Column", cell: (g) => g.column },
        { name: "Saved tag", tag: true, cell: (g) => before(g.old) }, { name: "Rules give", tag: true, cell: (g) => before(g.new) },
        { name: "Rule", cell: (g) => g.rule || "" }, { name: "Lines", dtype: "count", cell: (g) => count(g.lines) }, { name: "Accounted value", dtype: "number", cell: (g) => amount(g.value) },
      ], r.groups.slice(0, 300)),
      any && h("h2", {}, r.difference_count > r.lines.length ? `First ${count(r.lines.length)} of ${count(r.difference_count)} differences, line by line` : "Line by line"),
      any && table([
        { name: "Row in file", dtype: "count", cell: (l) => l.row_no }, { name: "Nominal", cell: (l) => l.nominal || "" }, { name: "Description", wide: true, cell: (l) => l.description || "" },
        { name: "Accounted value", dtype: "number", cell: (l) => amount(l.value) }, { name: "Column", cell: (l) => l.column },
        { name: "Saved tag", tag: true, cell: (l) => before(l.old) }, { name: "Rules give", tag: true, cell: (l) => before(l.new) }, { name: "Rule", cell: (l) => l.rule || "" },
      ], r.lines),
      willChange > 0 && h("section", { class: "panel row spread" },
        h("div", { class: "grow" }, h("h2", {}, "Rerun the period"), h("p", { class: "muted" }, "Differences can't be edited here. To accept them, rerun the whole period with today's rules; to avoid them, change the rules first.")),
        h("button", { class: "primary", onclick: () => confirm(`Rerun ${title}?`,
          `${lines(r.counts.new)} will be newly tagged, ${count(r.counts.changed)} will change and ${count(r.counts.removed)} will lose a tag. ` +
          (overwrite.checked ? "Tags made by hand or uploaded are replaced where a rule fits." : "Tags made by hand or uploaded stay as they are."),
          "Rerun period", async () => {
            const done = await api("rerun", what());
            toast(`Rerun finished. ${lines(done.to_tag)} still to tag.`);
            await test(start);
          }) }, `Rerun ${month(period)}`)));
    result.scrollIntoView({ block: "nearest" });
  });

  fill(root, top, h("div", { class: "panel row spread" },
    h("label", { class: "check grow" }, overwrite, h("span", {}, "Also replace tags made by hand or uploaded, where a rule gives a different one")), start), result);
}
