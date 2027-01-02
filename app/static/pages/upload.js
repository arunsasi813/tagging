import { autoTagButton } from "../autotag.js";
import { amount, api, busy, choice, count, errorNote, fileName, fill, h, head, icon, iconButton, lines, loadMeta, meta, month, note, select, sendFile, splitBar, state, table } from "../ui.js";

const NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

export async function render(root) {
  const { periods } = await api("periods");
  const existing = (file) => periods.find((p) => p.period === state.uploadPeriod)?.files[file];
  const today = new Date();
  if (!state.uploadPeriod) state.uploadPeriod = today.toISOString().slice(0, 7);
  const cards = Object.keys(meta.datasets).map((file) => new Card(file, existing, (period) => { state.uploadPeriod = period; drawPeriod(); }));
  const picker = h("div", { class: "stepper" });

  function drawPeriod() {
    const [y, m] = state.uploadPeriod.split("-");
    const years = []; for (let i = Math.min(+y, today.getFullYear() - 5); i <= Math.max(+y, today.getFullYear() + 1); i++) years.push([String(i), i]);
    const set = (year, mon) => { state.uploadPeriod = `${year}-${mon}`; drawPeriod(); };
    const step = (by) => { const at = +y * 12 + +m - 1 + by; set(String(Math.floor(at / 12)), String((at % 12) + 1).padStart(2, "0")); };
    fill(picker, iconButton("back", "Month before", () => step(-1), "square"),
      select(NAMES.map((n, i) => [String(i + 1).padStart(2, "0"), n]), m, { "aria-label": "Month", onchange: (e) => set(y, e.target.value) }),
      select(years, y, { "aria-label": "Year", onchange: (e) => set(e.target.value, m) }),
      iconButton("next", "Month after", () => step(1), "square"));
    cards.forEach((c) => c.draw());
  }
  drawPeriod();
  fill(root, head("Upload files", "Each file is checked before anything is saved. Afterwards, Run auto tag fills in the tags with your masters and steps.", uploadTabs("month"), picker),
    h("div", { class: "two" }, cards.map((c) => c.el)), mastersLine());
}

/** This month's files, or months that were tagged before the app was there. */
export const uploadTabs = (now) => choice("What to upload", [["month", "This month's files"], ["past", "Past tagged data"]], now, (t) => { location.hash = t === "past" ? "#/past" : "#/upload"; });

/** The masters stay where they are. This only says what is in them, and warns when they are empty. */
function mastersLine() {
  const rows = (file, role) => meta.steps[file].find((s) => s.role === role)?.rules || 0;
  const mapping = rows("bs", "mapping"), starts = rows("bs", "starts") + rows("flown", "starts"), missing = [!mapping && "Mapping", !starts && "Starts"].filter(Boolean);
  const open = h("button", { class: "little", onclick: () => { state.master = mapping ? "starts" : "mapping"; location.hash = "#/masters"; } }, icon("masters", 15), "Open Masters");
  return missing.length
    ? note("warn", h("div", { class: "row spread" }, h("span", {}, `The ${missing.join(" and ")} ${missing.length > 1 ? "masters are" : "master is"} still empty. Fill ${missing.length > 1 ? "them" : "it"} once first, so that Run auto tag has something to work with.`), open))
    : h("div", { class: "row small muted" }, icon("check", 15), `Run auto tag uses your masters: Mapping (${count(mapping)} rows) and Starts (${count(starts)} rows). You do not need to load them again.`, open);
}

/** New nominals in a file, with a tick for each one that goes on the file's list. */
export function newNominals(file, found, toAdd, redraw) {
  const name = meta.datasets[file], all = found.every((n) => toAdd.has(n.nominal)), mapped = found.filter((n) => n.mapped);
  const tick = (n, on) => (on ? toAdd.add(n) : toAdd.delete(n));
  return h("div", { class: "stack tight" },
    h("h3", {}, `${found.length} new ${found.length === 1 ? "nominal" : "nominals"}`),
    h("p", { class: "small muted" }, `Tick the ones that belong on the ${name} list. The others come in this time only, and you will be asked again next time.`),
    mapped.length > 0 && (file === "bs" ? h("p", { class: "small" }, mapped.length === found.length ? "All of them are in your Mapping master." : `${count(mapped.length)} of ${count(found.length)} are in your Mapping master.`)
      : note("warn", `In your Mapping master, which is for BS: ${mapped.slice(0, 12).map((n) => n.nominal).join(", ")}${mapped.length > 12 ? "…" : ""}. Check that this really is the Flown file.`)),
    table([
      { name: "", head: h("input", { type: "checkbox", "aria-label": "Tick all", checked: all, onchange: (e) => { found.forEach((n) => tick(n.nominal, e.target.checked)); redraw(); } }),
        cell: (n) => h("input", { type: "checkbox", "aria-label": `Add ${n.nominal} to the ${name} list`, checked: toAdd.has(n.nominal), onchange: (e) => { tick(n.nominal, e.target.checked); redraw(); } }) },
      { name: "Nominal", cell: (n) => n.nominal }, { name: "First description", cell: (n) => n.description || "" },
      { name: "Lines", dtype: "count", cell: (n) => count(n.lines) }, { name: "Accounted value", dtype: "number", cell: (n) => amount(n.value) },
    ], found, { cls: "short" }));
}
/** A nominal in the Mapping master is a BS nominal, so it is not ticked for Flown. */
export const ticked = (file, found) => new Set(found.filter((n) => file === "bs" || !n.mapped).map((n) => n.nominal));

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
    input, icon("sheet", 40), h("b", {}, `Choose the ${this.name} file`), h("span", { class: "muted" }, "or drop it here"));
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
    this.toAdd = ticked(this.file, result.nominals.new);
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
      r.tags_in_file.length > 0 && note("", `The file already has ${r.tags_in_file.join(", ")}. Those tags are kept. Run auto tag fills in the rest, and Test run shows where the rules disagree.`),
      blank.lines > 0 && h("label", { class: "check note warn" },
        h("input", { type: "checkbox", checked: this.skipBlank, onchange: (e) => { this.skipBlank = e.target.checked; this.draw(); } }),
        h("span", {}, `Leave out ${lines(blank.lines)} with no nominal, usually a total row (row ${blank.rows.join(", ")}${blank.lines > blank.rows.length ? "…" : ""}, accounted value ${amount(blank.value)})`)),
      r.nominals.new.length > 0 && newNominals(this.file, r.nominals.new, this.toAdd, () => this.draw()),
      now && note("warn", `${month(state.uploadPeriod)} already has ${lines(now.lines)} of ${this.name}. Importing replaces them. Tags made by hand stay on lines that are exactly the same.`),
      this.error && errorNote(this.error),
      h("div", {}, h("button", { class: "primary", onclick: (e) => this.save(e.currentTarget, Boolean(now)) },
        `${now ? "Replace with" : "Import"} ${lines(importing)} ${now ? "for" : "into"} ${month(state.uploadPeriod)}`))];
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
        Object.assign(state, { file: this.file, period });  // the other pages open on what was just uploaded
        await loadMeta();
      } catch (e) { this.error = e; }
      this.draw();
    });
  }

  done() {
    const s = this.saved, left = s.to_tag;
    const open = (page) => () => { state.file = this.file; state.period = s.period; location.hash = `#/${page}`; };
    return [note("good", h("h3", {}, `${lines(s.lines)} saved for ${month(s.period)}`)), splitBar(s),
      h("dl", { class: "facts" }, [["With tags", count(s.auto + s.person)], ["Still to tag", count(left)],
        ...(s.left_out ? [["Left out, no nominal", count(s.left_out)]] : []),
        ...(s.carried || s.not_carried ? [["Hand-made tags carried over", count(s.carried)], ["Hand-made tags on lines no longer in the file", count(s.not_carried)]] : []),
      ].map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("div", { class: "row" }, left > 0 && autoTagButton(this.file, s.period, async () => {
        const now = (await api("periods")).periods.find((p) => p.period === s.period).files[this.file];
        Object.assign(s, now, { ran: true }); this.draw(); }, { class: s.ran ? "" : "primary" }),
        h("button", { class: left > 0 && !s.ran ? "" : "primary", onclick: open("lines") }, left ? "Tag lines" : "View lines"),
        h("button", { class: "quiet", onclick: () => this.restart() }, "Upload again"))];
  }
}
