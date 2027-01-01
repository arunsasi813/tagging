import { ruleFileDialog } from "./rules.js";
import { amount, api, busy, count, errorNote, fileName, fill, h, head, icon, lines, loadMeta, meta, month, note, select, sendFile, splitBar, state, table, when } from "../ui.js";

const NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

export async function render(root) {
  const { periods } = await api("periods");
  const existing = (file) => periods.find((p) => p.period === state.uploadPeriod)?.files[file];
  const today = new Date();
  if (!state.uploadPeriod) state.uploadPeriod = today.toISOString().slice(0, 7);
  const cards = Object.keys(meta.datasets).map((file) => new Card(file, existing, (period) => { state.uploadPeriod = period; drawPeriod(); }));
  const picker = h("div", { class: "row" });

  function drawPeriod() {
    const [y, m] = state.uploadPeriod.split("-");
    const years = []; for (let i = Math.min(+y, today.getFullYear() - 5); i <= today.getFullYear() + 1; i++) years.push([String(i), i]);
    const set = (year, mon) => { state.uploadPeriod = `${year}-${mon}`; drawPeriod(); };
    fill(picker, h("strong", {}, "Period"),
      select(NAMES.map((n, i) => [String(i + 1).padStart(2, "0"), n]), m, { "aria-label": "Month", onchange: (e) => set(y, e.target.value) }),
      select(years, y, { "aria-label": "Year", onchange: (e) => set(e.target.value, m) }));
    cards.forEach((c) => c.draw());
  }
  const ruleFiles = h("section", { class: "panel rule-files" });
  const drawRules = async () => { await loadMeta(); fill(ruleFiles, rulesPanel(drawRules)); };
  fill(ruleFiles, rulesPanel(drawRules));
  drawPeriod();
  fill(root, head("Upload files", "Each file is checked before anything is saved, then the auto tagging steps run on it: first Mapping, then Starts.", picker),
    // The rule files come first until they are loaded; after that the month's files matter most.
    Object.values(meta.steps).flat().some((s) => s.role && s.rules)
      ? [h("div", { class: "two" }, cards.map((c) => c.el)), ruleFiles] : [ruleFiles, h("div", { class: "two" }, cards.map((c) => c.el))]);
}

/** The two rule files: what is loaded now, and a button to load a newer one. */
function rulesPanel(redraw) {
  const step = (file, role) => meta.steps[file].find((s) => s.role === role);
  const mapping = step("bs", "mapping"), starts = { bs: step("bs", "starts"), flown: step("flown", "starts") };
  const loaded = (s) => (s?.updated_at ? `last changed ${when(s.updated_at)}` : "nothing loaded yet");
  const newest = [starts.bs, starts.flown].filter((s) => s.updated_at).sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1))[0];
  const row = (title, text, detail, s) => h("div", { class: "rule-file" }, icon("sheet", 22), h("div", { class: "grow" }, h("h3", {}, title), h("p", { class: "small muted" }, text), h("p", { class: "small" }, detail)),
    h("button", { class: detail.startsWith("0 rules") ? "primary" : "", onclick: () => ruleFileDialog(s, redraw) }, detail.startsWith("0 rules") ? "Load file" : "Load a newer file"));
  const none = !mapping.rules && !starts.bs.rules && !starts.flown.rules, total = starts.bs.rules + starts.flown.rules;
  return [h("div", { class: "stack tight" }, h("h2", {}, "Rule files"),
    h("p", { class: none ? "note warn" : "muted small" }, none ? "Load these two before the month's files, so lines are tagged as they come in." : "New rules are used on the next upload. For a month that is already uploaded, open Test run.")),
  row("Mapping", "BS, by Nominal and Sub", `${count(mapping.rules)} rules, ${loaded(mapping)}`, mapping),
  row("Starts", "BS and Flown, by the text in the description", `${count(total)} rules (BS ${count(starts.bs.rules)}, Flown ${count(starts.flown.rules)}), ${loaded(newest)}`, { ...starts.bs, rules: total })];
}

class Card {
  constructor(file, existing, setPeriod) {
    Object.assign(this, { file, existing, setPeriod, name: meta.datasets[file], step: "choose", el: h("section", { class: "panel stack", "data-file": file }) });
  }

  draw() {
    const body = { choose: () => this.choose(), checking: () => h("p", { class: "empty" }, `Checking ${this.filename}…`), checked: () => this.checked(), done: () => this.done() }[this.step]();
    fill(this.el, h("div", { class: "row spread" }, fileName(this.file),
      this.step === "checked" && h("button", { class: "quiet little", onclick: () => this.restart() }, "Choose another file")), body);
  }

  restart() { this.step = "choose"; this.error = null; this.draw(); }

  choose() {
    const input = h("input", { type: "file", accept: ".xlsx,.xlsm", onchange: () => input.files[0] && this.send(input.files[0]) });
    const drop = h("label", { class: "drop",
      ondragover: (e) => { e.preventDefault(); drop.classList.add("over"); }, ondragleave: () => drop.classList.remove("over"),
      ondrop: (e) => { e.preventDefault(); if (e.dataTransfer.files[0]) this.send(e.dataTransfer.files[0]); } },
    input, icon("sheet", 28), h("b", {}, `Choose the ${this.name} file`), h("span", { class: "muted" }, "or drop it here (.xlsx)"));
    const now = this.existing(this.file);
    return [this.error && errorNote(this.error), drop,
      now && h("p", { class: "muted small" }, `${month(state.uploadPeriod)} already has ${lines(now.lines)} from ${now.filename}. A new file will replace it.`)];
  }

  async send(file) {
    this.step = "checking"; this.filename = file.name; this.draw();
    try { this.accept(await api("check_upload", { token: await sendFile(file), dataset: this.file })); }
    catch (e) { this.error = e; this.step = "choose"; }
    this.draw();
  }

  accept(result) {
    this.result = result; this.step = "checked"; this.error = null;
    // A nominal in the Mapping file is a BS nominal, so it is not ticked for Flown.
    this.toAdd = new Set(result.nominals.new.filter((n) => this.file === "bs" || !n.mapped).map((n) => n.nominal));
    this.skipBlank = true;
  }

  checked() {
    const r = this.result, blank = r.blank_nominal, skip = blank.lines > 0 && this.skipBlank;
    const importing = r.line_count - (skip ? blank.lines : 0), now = this.existing(this.file), main = r.months[0];
    const facts = h("dl", { class: "facts" }, [
      ["File", r.filename], ["Sheet", `${r.sheet}, header on row ${r.header_row}`],
      ["Lines", count(importing)], ["Accounted value", amount(r.value - (skip ? blank.value : 0))],
      ["Dated", r.months.map((m) => `${month(m.period)} (${count(m.lines)})`).join(", ") || "No GL dates"],
    ].map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));
    if (r.blockers.length) {
      return [facts, note("bad", h("h3", {}, "This file can't be imported yet"), h("ul", {}, r.blockers.map((b) => h("li", {}, b)))),
        h("div", {}, h("button", { onclick: (e) => busy(e.currentTarget, "Checking…", async () => {
          this.accept(await api("check_upload", { token: r.token, dataset: this.file })); this.draw(); }) }, "Check again"))];
    }
    return [facts,
      main && main.period !== state.uploadPeriod && note("warn", h("p", {}, `Most lines are dated ${month(main.period)}, but the period above is ${month(state.uploadPeriod)}. `),
        h("button", { class: "little", onclick: () => this.setPeriod(main.period) }, `Use ${month(main.period)}`)),
      r.missing.length > 0 && note("warn", `Not in the file, so left blank: ${r.missing.join(", ")}.`),
      r.extra.length > 0 && note("warn", `Not on your column list, so not saved: ${r.extra.join(", ")}. Add them in Settings to keep them.`),
      r.duplicates.length > 0 && note("warn", `More than one column is called ${r.duplicates.join(", ")}. The first one is used.`),
      r.tags_in_file.length > 0 && note("", `The file already has ${r.tags_in_file.join(", ")}. Those tags are kept, and the steps fill in the rest. Test run shows where the rules disagree.`),
      blank.lines > 0 && h("label", { class: "check note warn" },
        h("input", { type: "checkbox", checked: this.skipBlank, onchange: (e) => { this.skipBlank = e.target.checked; this.draw(); } }),
        h("span", {}, `Leave out ${lines(blank.lines)} with no nominal, usually a total row (row ${blank.rows.join(", ")}${blank.lines > blank.rows.length ? "…" : ""}, accounted value ${amount(blank.value)})`)),
      r.nominals.new.length > 0 && this.newNominals(r.nominals.new),
      now && note("warn", `${month(state.uploadPeriod)} already has ${lines(now.lines)} of ${this.name}. Importing replaces them. Tags made by hand stay on lines that are exactly the same.`),
      this.error && errorNote(this.error),
      h("div", {}, h("button", { class: "primary", onclick: (e) => this.save(e.currentTarget, Boolean(now)) },
        `${now ? "Replace with" : "Import"} ${lines(importing)} ${now ? "for" : "into"} ${month(state.uploadPeriod)}`))];
  }

  newNominals(found) {
    const all = found.every((n) => this.toAdd.has(n.nominal)), mapped = found.filter((n) => n.mapped);
    const tick = (n, on) => (on ? this.toAdd.add(n) : this.toAdd.delete(n));
    return h("div", { class: "stack tight" },
      h("h3", {}, `${found.length} new ${found.length === 1 ? "nominal" : "nominals"}`),
      h("p", { class: "small muted" }, `Tick the ones that belong on the ${this.name} list. The others come in this time only, and you will be asked again next time.`),
      mapped.length > 0 && (this.file === "bs" ? h("p", { class: "small" }, mapped.length === found.length ? "All of them are in your Mapping file." : `${count(mapped.length)} of ${count(found.length)} are in your Mapping file.`)
        : note("warn", `In your Mapping file, which is for BS: ${mapped.slice(0, 12).map((n) => n.nominal).join(", ")}${mapped.length > 12 ? "…" : ""}. Check that this really is the Flown file.`)),
      table([
        { name: "", head: h("input", { type: "checkbox", "aria-label": "Tick all", checked: all, onchange: (e) => { found.forEach((n) => tick(n.nominal, e.target.checked)); this.draw(); } }),
          cell: (n) => h("input", { type: "checkbox", "aria-label": `Add ${n.nominal} to the ${this.name} list`, checked: this.toAdd.has(n.nominal), onchange: (e) => { tick(n.nominal, e.target.checked); this.draw(); } }) },
        { name: "Nominal", cell: (n) => n.nominal }, { name: "First description", cell: (n) => n.description || "" },
        { name: "Lines", dtype: "count", cell: (n) => count(n.lines) }, { name: "Accounted value", dtype: "number", cell: (n) => amount(n.value) },
      ], found, { cls: "short" }));
  }

  save(button, replace) {
    const period = state.uploadPeriod;
    return busy(button, "Importing…", async () => {
      const nominals = this.result.nominals.new.map((n) => n.nominal);
      try {
        this.saved = await api("commit_upload", {
          token: this.result.token, dataset: this.file, period, replace, skip_blank_nominal: this.skipBlank,
          add_nominals: nominals.filter((n) => this.toAdd.has(n)), one_off_nominals: nominals.filter((n) => !this.toAdd.has(n)) });
        this.saved.period = period; this.step = "done";
        await loadMeta();
      } catch (e) { this.error = e; }
      this.draw();
    });
  }

  done() {
    const s = this.saved, left = s.to_tag;
    const open = (page) => () => { state.file = this.file; state.period = s.period; location.hash = `#/${page}`; };
    return [note("good", h("h3", {}, `${lines(s.lines)} saved for ${month(s.period)}`)), splitBar(s),
      h("dl", { class: "facts" }, [...s.by.map((b) => [`Tagged by ${b.name}`, count(b.lines)]), ["Still to tag", count(left)],
        ...(s.left_out ? [["Left out, no nominal", count(s.left_out)]] : []),
        ...(s.carried || s.not_carried ? [["Hand-made tags carried over", count(s.carried)], ["Hand-made tags on lines no longer in the file", count(s.not_carried)]] : []),
      ].map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("div", { class: "row" }, h("button", { class: "primary", onclick: open("lines") }, left ? `Tag ${lines(left)}` : "View lines"),
        h("button", { class: "quiet", onclick: () => this.restart() }, "Upload again"))];
  }
}
