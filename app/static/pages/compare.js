// The system against the actual tags, for any months. This page only looks.
import { gauge } from "../art.js";
import { amount, api, busy, count, empty, errorNote, fileChoice, fill, h, head, icon, lines, meta, month, noPeriods, note, pill, saveButton, state, table } from "../ui.js";

const percent = (rate) => (rate == null ? "–" : rate === 100 ? "100%" : `${rate.toFixed(1)}%`);
const signed = (n, text) => (n > 0 ? `+${text}` : text);
const SHOWN = 200;

export async function render(root) {
  const files = fileChoice(() => render(root)), file = state.file;
  const periods = meta.periods.filter((p) => p.dataset === file).map((p) => p.period).sort();
  const top = head("Compare", "The system tags these months again as if nobody had, and the result is held against the actual tags. Nothing is changed.", files);
  if (!periods.length) return fill(root, top, noPeriods());
  const key = `compare_${file}`;
  const chosen = new Set((state[key] || [periods.at(-1)]).filter((p) => periods.includes(p)));
  const months = h("div", { class: "chips" }), result = h("div", { class: "stack" });
  const go = h("button", { class: "primary", onclick: run }, icon("compare", 16), "Compare");
  const picked = () => periods.filter((p) => chosen.has(p));

  function drawMonths() {
    state[key] = picked();
    go.disabled = !chosen.size;
    fill(months, periods.map((p) => h("button", { class: "little", "aria-pressed": String(chosen.has(p)), onclick: () => { chosen.has(p) ? chosen.delete(p) : chosen.add(p); drawMonths(); } }, chosen.has(p) && icon("check", 14), month(p))),
      periods.length > 1 && h("button", { class: "quiet little", onclick: () => { const all = chosen.size === periods.length; periods.forEach((p) => (all ? chosen.delete(p) : chosen.add(p))); drawMonths(); } }, chosen.size === periods.length ? "Clear" : "All months"));
  }

  function run() {
    const wanted = picked();
    return busy(go, "Comparing…", async () => {
      try {
        for (const [i, p] of wanted.entries()) {
          fill(result, h("p", { class: "muted" }, `Comparing ${month(p)}${wanted.length > 1 ? `, ${i + 1} of ${wanted.length}` : ""}…`));
          await api("prepare_compare", { dataset: file, period: p });
        }
        show(result, await api("compare_months", { dataset: file, periods: wanted }), file, wanted);
      } catch (e) { fill(result, errorNote(e)); }
    });
  }
  drawMonths();
  fill(root, top, h("section", { class: "panel row spread" }, h("div", { class: "stack tight grow" }, h("h2", {}, "Which months"), months), go), result);
}

function show(result, r, file, periods) {
  const l = r.lines;
  if (!l.compared) return fill(result, empty(h("p", {}, "These months have no actual tags to compare with. Tag them first, or add past data that is already tagged on Upload files.")));
  const none = h("span", { class: "muted" }, "(blank)");
  const bar = (m) => h("div", { class: "split thin", role: "img", "aria-label": `${count(m.right)} the same, ${count(m.different)} different, ${count(m.blank)} left blank` },
    [["auto", m.right, "the same"], ["person", m.different, "different"], ["open", m.blank, "left blank"]].filter(([, n]) => n).map(([cls, n, name]) => h("i", { class: cls, style: `flex:${n}`, title: `${lines(n)} ${name}` })));
  const rates = [{ name: "Accuracy", dtype: "count", cell: (m) => h("strong", {}, percent(m.rates.accuracy)) }, { name: "Coverage", dtype: "count", cell: (m) => percent(m.rates.coverage) }];
  let column = r.columns[0].name;
  const byTag = h("div", { class: "stack" });
  const drawTags = () => fill(byTag,
    h("div", { class: "row spread" }, h("h2", {}, "Variance by tag"), r.columns.length > 1 && h("div", { class: "switch", role: "group", "aria-label": "Tag column" }, r.columns.map((c) => h("button", { "aria-pressed": String(c.name === column), onclick: () => { column = c.name; drawTags(); } }, c.name)))),
    table([
      { name: "Tag", cell: (t) => (t.tag === "(blank)" ? h("span", { class: "muted" }, "(left blank by the system)") : pill(t.tag)) },
      { name: "Actual lines", dtype: "count", cell: (t) => count(t.actual_lines) }, { name: "System lines", dtype: "count", cell: (t) => count(t.system_lines) },
      { name: "Variance", dtype: "count", cell: (t) => signed(t.system_lines - t.actual_lines, count(t.system_lines - t.actual_lines)) },
      { name: "Actual value", dtype: "number", cell: (t) => amount(t.actual_value) }, { name: "System value", dtype: "number", cell: (t) => amount(t.system_value) },
      { name: "Variance", dtype: "number", cell: (t) => h("strong", {}, signed(Math.round((t.system_value - t.actual_value) * 100), amount(t.system_value - t.actual_value))) },
    ], r.tags.filter((t) => t.column === column)));
  drawTags();

  fill(result,
    h("div", { class: "tiles" },
      h("div", { class: "tile main" }, gauge(r.rates.accuracy || 0), h("b", {}, percent(r.rates.accuracy)), h("div", { class: "name" }, "Accuracy"), h("div", { class: "small muted" }, "of the tags the system gave are the actual ones")),
      h("div", { class: "tile" }, gauge(r.rates.coverage || 0), h("b", {}, percent(r.rates.coverage)), h("div", { class: "name" }, "Coverage"), h("div", { class: "small muted" }, "of the actual tags got an answer from the system")),
      h("div", { class: "tile" }, h("b", {}, count(l.different)), h("div", { class: "name" }, l.different === 1 ? "Line with a different tag" : "Lines with a different tag"), h("div", { class: "small muted" }, `accounted value ${amount(r.value_different)}`)),
      h("div", { class: "tile" }, h("b", {}, count(l.blank)), h("div", { class: "name" }, l.blank === 1 ? "Line left blank" : "Lines left blank"), h("div", { class: "small muted" }, "no rule gives the tag they have"))),
    l.compared < l.all && note("", `${lines(l.all - l.compared)} of ${count(l.all)} have no actual tag, so they are not in these figures.`),
    h("div", { class: "row spread" }, h("h2", {}, "By month"), saveButton([icon("save", 16), "Save to Excel"], "save_compare", { dataset: file, periods })),
    table([
      { name: "Month", cell: (m) => h("strong", {}, month(m.period)) }, { name: "Lines compared", dtype: "count", cell: (m) => count(m.compared) },
      { name: "The same", dtype: "count", cell: (m) => count(m.right) }, { name: "Different", dtype: "count", cell: (m) => count(m.different) }, { name: "Left blank", dtype: "count", cell: (m) => count(m.blank) },
      { name: "", cell: bar }, { name: "Value of different lines", dtype: "number", cell: (m) => amount(m.value_different) }, ...rates,
    ], r.months),
    h("div", { class: "legend" }, [["auto", "The same"], ["person", "Different"], ["open", "Left blank"]].map(([cls, name]) => h("span", {}, h("i", { class: cls }), name))),
    r.columns.length > 1 && [h("h2", {}, "By tag column"), table([
      { name: "Tag column", cell: (c) => h("strong", {}, c.name) }, { name: "Actual tags", dtype: "count", cell: (c) => count(c.actual) }, { name: "System gave", dtype: "count", cell: (c) => count(c.given) },
      { name: "The same", dtype: "count", cell: (c) => count(c.same) }, { name: "Different", dtype: "count", cell: (c) => count(c.different) }, ...rates], r.columns)],
    byTag,
    r.pairs.length > 0 ? [
      h("h2", {}, "What differs, and which rule gave it"),
      table([
        { name: "Column", cell: (p) => p.column }, { name: "Actual", cell: (p) => pill(p.actual) }, { name: "System", cell: (p) => (p.system ? pill(p.system) : none.cloneNode(true)) },
        { name: "System rule", cell: (p) => p.rule || "" }, { name: "Lines", dtype: "count", cell: (p) => count(p.lines) }, { name: "Accounted value", dtype: "number", cell: (p) => amount(p.value) }, { name: "Example", wide: true, cell: (p) => p.example || "" },
      ], r.pairs.slice(0, SHOWN)),
      r.pair_count > SHOWN && h("p", { class: "muted small" }, `The first ${SHOWN} of ${count(r.pair_count)}. The Excel file has them all.`),
      h("h2", {}, r.difference_count > r.first.length ? `First ${count(r.first.length)} of ${count(r.difference_count)} differences, line by line` : "Line by line"),
      table([
        { name: "Month", cell: (d) => month(d.period) }, { name: "Row in file", dtype: "count", cell: (d) => d.row_no }, { name: "Nominal", cell: (d) => d.nominal || "" }, { name: "Description", wide: true, cell: (d) => d.description || "" },
        { name: "Accounted value", dtype: "number", cell: (d) => amount(d.value) }, { name: "Column", cell: (d) => d.column }, { name: "Actual", cell: (d) => pill(d.actual) }, { name: "System", cell: (d) => (d.system ? pill(d.system) : none.cloneNode(true)) }, { name: "System rule", cell: (d) => d.rule || "" },
      ], r.first)] : note("good", "The system gives every actual tag in these months."),
    h("p", { class: "muted small" }, "The actual tag is the one saved on the line now, whoever set it. Lines the system tagged itself and nobody changed count as the same, so tag a month completely before you judge it by these figures."));
}
