// Months that were tagged before the app was there. Their tags are taken as they are.
import { amount, api, busy, count, errorNote, fileName, fill, h, head, icon, lines, loadMeta, meta, month, note, sendFile, state, table } from "../ui.js";
import { newNominals, ticked, uploadTabs } from "./upload.js";

export async function render(root) {
  fill(root, head("Upload files", "Add months you already tagged in Excel. Their tags are taken as they are and nothing is tagged again, so they become the history that suggestions and Compare work with."),
    uploadTabs("past"), h("div", { class: "two" }, Object.keys(meta.datasets).map((file) => new Files(file).el)));
}

/** All the past files chosen for BS or for Flown. One file can hold any number of months. */
class Files {
  constructor(file) {
    this.file = file; this.list = h("div", { class: "stack" });
    const name = meta.datasets[file], tags = meta.tag_columns.filter((t) => t.dataset === file).map((t) => t.name).join(", ");
    const input = h("input", { type: "file", accept: ".xlsx,.xlsm", multiple: true, onchange: () => { this.take([...input.files]); input.value = ""; } });
    const drop = h("label", { class: "drop",
      ondragover: (e) => { e.preventDefault(); drop.classList.add("over"); }, ondragleave: () => drop.classList.remove("over"),
      ondrop: (e) => { e.preventDefault(); drop.classList.remove("over"); this.take([...e.dataTransfer.files]); } },
    input, icon("calendar", 28), h("b", {}, `Choose tagged ${name} files`), h("span", { class: "muted" }, "one or more; each can hold many months"));
    this.el = h("section", { class: "panel stack", "data-file": file }, h("div", {}, fileName(file)),
      h("p", { class: "small muted" }, `The same columns as the monthly file, plus ${tags}. Each line goes to the month of its GL date.`), drop, this.list);
  }

  async take(files) {
    const waiting = files.map((f) => new PastFile(this.file, f));
    waiting.forEach((p) => this.list.append(p.el));
    for (const p of waiting) await p.check();
  }
}

class PastFile {
  constructor(file, chosen) { Object.assign(this, { file, chosen, el: h("div", { class: "past-file stack" }, h("p", { class: "muted" }, `${chosen.name} is waiting…`)) }); }

  async check() {
    fill(this.el, h("p", { class: "muted" }, `Checking ${this.chosen.name}…`));
    try { this.accept(await api("check_past", { token: this.result?.token || await sendFile(this.chosen), dataset: this.file })); }
    catch (e) { fill(this.el, h("strong", {}, this.chosen.name), errorNote(e)); }
  }

  accept(r) {
    this.result = r;
    this.toAdd = ticked(this.file, r.nominals.new);
    this.months = new Set(r.in_months.filter((m) => !m.existing).map((m) => m.period));
    this.draw();
  }

  draw() {
    const r = this.result, chosen = r.in_months.filter((m) => this.months.has(m.period)), replacing = chosen.filter((m) => m.existing).length;
    const title = h("div", { class: "row spread" }, h("strong", {}, r.filename), h("span", { class: "small muted" }, `${r.sheet}, header on row ${r.header_row}`));
    if (r.blockers.length) {
      return fill(this.el, title, note("bad", h("h3", {}, "This file can't be added yet"), h("ul", {}, r.blockers.map((b) => h("li", {}, b)))),
        h("div", {}, h("button", { class: "little", onclick: (e) => busy(e.currentTarget, "Checking…", () => this.check()) }, "Check again")));
    }
    const all = r.in_months.every((m) => this.months.has(m.period));
    fill(this.el, title,
      table([
        { name: "", head: h("input", { type: "checkbox", "aria-label": "Tick all months", checked: all, onchange: (e) => { r.in_months.forEach((m) => (e.target.checked ? this.months.add(m.period) : this.months.delete(m.period))); this.draw(); } }),
          cell: (m) => h("input", { type: "checkbox", "aria-label": `Add ${month(m.period)}`, checked: this.months.has(m.period), onchange: (e) => { e.target.checked ? this.months.add(m.period) : this.months.delete(m.period); this.draw(); } }) },
        { name: "Month", cell: (m) => h("strong", {}, month(m.period)) }, { name: "Lines", dtype: "count", cell: (m) => count(m.lines) }, { name: "With a tag", dtype: "count", cell: (m) => count(m.tagged) },
        { name: "Accounted value", dtype: "number", cell: (m) => amount(m.value) }, { name: "In the app now", cell: (m) => (m.existing ? lines(m.existing.lines) : h("span", { class: "muted" }, "–")) },
      ], r.in_months, { cls: "short" }),
      replacing > 0 && note("warn", `${replacing === 1 ? "1 month is" : `${replacing} months are`} already in the app and will be replaced, with the tags made there. The earlier version stays in History.`),
      r.blank_nominal.lines > 0 && h("p", { class: "small muted" }, `${lines(r.blank_nominal.lines)} without a nominal left out, usually a total row (row ${r.blank_nominal.rows.join(", ")}).`),
      r.missing.length > 0 && h("p", { class: "small muted" }, `Not in the file, so left blank: ${r.missing.join(", ")}.`),
      r.extra.length > 0 && h("p", { class: "small muted" }, `Columns the app does not use: ${r.extra.join(", ")}.`),
      r.nominals.new.length > 0 && newNominals(this.file, r.nominals.new, this.toAdd, () => this.draw()),
      this.error && errorNote(this.error),
      h("div", {}, h("button", { class: "primary", disabled: !chosen.length, onclick: (e) => this.save(e.currentTarget, chosen.map((m) => m.period)) },
        chosen.length ? `Add ${chosen.length === 1 ? month(chosen[0].period) : `${chosen.length} months`} (${lines(chosen.reduce((n, m) => n + m.lines, 0))})` : "Tick a month to add it")));
  }

  save(button, periods) {
    return busy(button, "Adding…", async () => {
      const nominals = this.result.nominals.new.map((n) => n.nominal);
      try {
        const done = await api("commit_past", { token: this.result.token, dataset: this.file, periods,
          add_nominals: nominals.filter((n) => this.toAdd.has(n)), one_off_nominals: nominals.filter((n) => !this.toAdd.has(n)) });
        await loadMeta();
        const go = (page) => () => { state.file = this.file; state.period = periods.at(-1); state[`compare_${this.file}`] = periods; location.hash = `#/${page}`; };
        fill(this.el, note("good", h("div", { class: "row spread" }, h("span", {}, h("strong", {}, this.result.filename), `: ${lines(done.lines)} in ${done.months} ${done.months === 1 ? "month" : "months"} added.`),
          h("div", { class: "row" }, h("button", { class: "little", onclick: go("compare") }, icon("compare", 15), "Compare with the system"), h("button", { class: "quiet little", onclick: go("lines") }, "View lines")))));
      } catch (e) { this.error = e; this.draw(); }
    });
  }
}
