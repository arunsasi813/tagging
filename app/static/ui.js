// Shared helpers. Everything on screen is built with h(), which only ever inserts text as text.
import { bandArt } from "./art.js";
import { icon } from "./icons.js";
export { icon };

export function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (["value", "checked", "disabled", "indeterminate"].includes(k)) el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  add(el, kids);
  if (tag === "select" && props?.value != null) el.value = props.value;
  return el;
}
function add(el, kids) {
  for (const kid of kids.flat(Infinity)) if (kid != null && kid !== false) el.append(kid);
}
export function fill(el, ...kids) { el.replaceChildren(); add(el, kids); return el; }

// ---------------------------------------------------------------- the bridge to Python (app/bridge.py)

const ready = new Promise((resolve) => {
  if (window.pywebview?.api?.call) resolve();
  else addEventListener("pywebviewready", () => resolve(), { once: true });
});

/** Run one of the actions in app/actions.py and return its result. */
export async function api(action, args = {}) {
  await ready;
  const answer = await window.pywebview.api.call(action, args);
  if (answer.error) throw Object.assign(new Error(answer.error), { details: answer.details });
  return answer.result;
}

/** Hand a chosen or dropped file to Python piece by piece. Returns the token it is kept under. */
export async function sendFile(file) {
  const PIECE = 3 * 1024 * 1024;
  let token = null;
  for (let at = 0; at === 0 || at < file.size; at += PIECE) {
    const url = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(new Error(`${file.name} could not be read. Close it in Excel and try again.`));
      reader.readAsDataURL(file.slice(at, at + PIECE));
    });
    token = await api("receive", { name: file.name, data: url.slice(url.indexOf(",") + 1), token });
  }
  return token;
}

/** Run something slow from a button: shows `label` meanwhile and reports a failure. */
export async function busy(button, label, work) {
  const before = [...button.childNodes];
  button.disabled = true;
  button.replaceChildren(label);
  try { return await work(); }
  catch (e) { toast([e.message, ...(e.details || [])].join(" "), true); }
  finally { button.disabled = false; button.replaceChildren(...before); }
}

/** A button that makes a file and asks where to keep it. `args` may be a function, read when clicked. */
export function saveButton(text, action, args, props = {}) {
  return h("button", {
    type: "button", ...props, onclick: (e) => busy(e.currentTarget, "Saving…", async () => {
      const path = await api(action, typeof args === "function" ? args() : args);
      if (path) toast(`Saved to ${path}`);
    }),
  }, text);
}

// ---------------------------------------------------------------- shared state

export const meta = {};
/** What was last on screen (file, period, columns). Python keeps it, so it is there the next time the app opens. */
const stored = {};
let saving, remembered;
export const state = new Proxy(stored, {
  set(target, key, value) {
    if (target[key] === value) return true;
    target[key] = value;
    clearTimeout(saving);
    saving = setTimeout(() => api("save_ui", { state: { ...target } }), 300);
    return true;
  },
});
export async function loadMeta() {
  Object.assign(meta, await api("meta"));
  if (!remembered) { remembered = true; Object.assign(stored, meta.ui); applyTheme(); }
}
/** Light, dark, or whatever the computer is set to. */
export function applyTheme(theme = state.theme) {
  if (theme && theme !== "system") document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
}

export const tagsOf = (file) => meta.tag_columns.filter((t) => t.dataset === file);
export const fieldsOf = (file) => [
  { key: "period", name: "Period", dtype: "text" }, { key: "status", name: "Tag status", dtype: "text" },
  { key: "tagged_by", name: "Tagged by", dtype: "text" }, { key: "row_no", name: "Row in file", dtype: "integer" },
  ...tagsOf(file).map((t) => ({ ...t, dtype: "text", tag: true })), ...meta.columns,
];
export const isNumber = (dtype) => dtype === "number" || dtype === "integer" || dtype === "count";

// ---------------------------------------------------------------- showing values

const format = (d) => new Intl.NumberFormat("en-GB", { minimumFractionDigits: d, maximumFractionDigits: d });
const money = { 0: format(0), 2: format(2) };
// A value as it is in the file: two decimals, or more when it has more (an exchange rate, for example).
const exact = new Intl.NumberFormat("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 6 });
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const count = (n) => money[0].format(n || 0);
export const amount = (n, decimals = 2) => money[decimals].format(n || 0);
export const lines = (n) => `${count(n)} ${n === 1 ? "line" : "lines"}`;
export const month = (p) => `${MONTHS[+p.slice(5, 7) - 1]} ${p.slice(0, 4)}`;
export const when = (iso) => `${+iso.slice(8, 10)} ${MONTHS[+iso.slice(5, 7) - 1]} ${iso.slice(0, 4)}` + (iso.length > 10 ? ` ${iso.slice(11, 16)}` : "");
export function show(value, dtype, decimals) {
  if (value == null) return "";
  if (typeof value === "number") return dtype === "number" ? (decimals == null ? exact.format(value) : amount(value, decimals)) : dtype === "count" ? count(value) : String(value);
  return dtype === "date" && /^\d{4}-\d\d-\d\d/.test(value) ? when(value) : value;
}

// ---------------------------------------------------------------- pieces of page

export function toast(text, bad = false) {
  const el = h("div", { class: bad ? "toast bad" : "toast" }, text);
  const list = document.getElementById("toasts");
  list.append(el);
  if (list.children.length > 2) list.firstChild.remove();
  setTimeout(() => el.remove(), bad ? 9000 : 4500);
}

export const note = (kind, ...kids) => h("div", { class: `note ${kind}`, role: kind === "bad" ? "alert" : null }, ...kids);
export const errorNote = (e) => note("bad", h("p", {}, e.message), e.details?.length ? h("ul", {}, e.details.map((d) => h("li", {}, d))) : null);
/** The band across the top of a page. It takes the colour of the file the page is about. */
export const head = (title, text, ...controls) => band("", title, text, ...controls);
export const band = (look, title, text, ...controls) => h("header", { class: `band ${look}` }, bandArt(look === "yellow" ? "tag" : "plane"),
  h("div", { class: "title" }, h("h1", {}, title), text && h("p", {}, text)), controls.some(Boolean) && h("div", { class: "row" }, ...controls));
export const empty = (...kids) => h("div", { class: "panel empty stack" }, ...kids);

/** An icon-only button. The label is its name for screen readers and its tooltip. */
export const iconButton = (name, label, onclick, cls = "quiet square") => h("button", { type: "button", class: cls, title: label, "aria-label": label, onclick }, icon(name));

export function choice(label, options, value, onpick, cls = "") {
  return h("div", { class: `switch ${cls}`, role: "group", "aria-label": label }, options.map(([key, text]) =>
    h("button", { type: "button", "aria-pressed": String(key === value), onclick: () => key !== value && onpick(key) }, text)));
}
export function fileChoice(onpick) {
  state.file ??= "flown";
  document.getElementById("main").dataset.file = state.file;
  return choice("File", Object.entries(meta.datasets), state.file, (file) => { state.file = file; onpick(); }, "files");
}
export const fileName = (file) => h("span", { class: "file-name", "data-file": file }, meta.datasets[file]);
export const pill = (text) => h("span", { class: "pill", title: text }, text);

/** Tags as pills, in column order. With several columns each pill's tooltip names its column. */
export const tagPills = (file, tags) => tagsOf(file).filter((t) => tags[t.key]).map((t) => h("span", { class: "pill", title: `${t.name}: ${tags[t.key]}` }, tags[t.key]));
export const percentBadge = (percent, title) => h("span", { class: `percent-badge ${percent >= 90 ? "" : "some"}`, title }, h("i", { style: `--p:${percent}%` }), `${percent}%`);

/** How one uploaded file was tagged: by the steps, by a person, and what is left. */
export function splitBar(f, thin = false) {
  const parts = [["auto", f.auto], ["person", f.person], ["open", f.to_tag]].filter(([, n]) => n > 0);
  const names = { auto: "tagged automatically", person: "tagged by hand", open: "still to tag" };
  return h("div", { class: `split ${thin ? "thin" : ""}`, role: "img", "aria-label": parts.map(([k, n]) => `${count(n)} ${names[k]}`).join(", ") },
    parts.map(([k, n]) => h("i", { class: k, style: `flex:${n}`, title: `${count(n)} ${names[k]}` })));
}

/** Pick one of the months uploaded for the current file. Returns null when there are none. */
export function periodChoice(onpick) {
  const periods = meta.periods.filter((p) => p.dataset === state.file).map((p) => p.period);
  if (!periods.length) return null;
  if (!periods.includes(state.period)) state.period = periods[0];
  return h("select", { "aria-label": "Period", value: state.period, onchange: (e) => { state.period = e.target.value; onpick(); } },
    periods.map((p) => h("option", { value: p }, month(p))));
}
export const noPeriods = () => empty(h("p", {}, `No ${meta.datasets[state.file] || ""} file has been uploaded yet.`),
  h("div", { class: "row" }, h("a", { class: "button primary", href: "#/upload" }, icon("upload"), "Upload files")));

export function select(options, value, props = {}) {
  return h("select", { value, ...props }, options.map(([v, text]) => h("option", { value: v }, text)));
}

/** columns: [{name, dtype, tag, wide, cell(row)}] */
export function table(columns, rows, { total, decimals, cls = "", empty: nothing = "Nothing to show.", onrow } = {}) {
  if (!rows.length) return empty(h("p", {}, nothing));
  const kind = (c) => [isNumber(c.dtype) && "num", c.tag && "tag", c.wide && "wide", c.actions && "actions"].filter(Boolean).join(" ") || null;
  return h("div", { class: `scroll ${cls}`, tabindex: "0" }, h("table", {},
    h("thead", {}, h("tr", {}, columns.map((c) => h("th", { class: kind(c), scope: "col" }, c.head || c.name)))),
    h("tbody", {}, rows.map((r) => {
      const tr = h("tr", {}, columns.map((c) => h("td", { class: kind(c) }, c.tag && typeof c.cell(r) === "string" ? c.cell(r) && pill(c.cell(r)) : c.cell(r))));
      onrow?.(tr, r);
      return tr;
    })),
    total && h("tfoot", {}, h("tr", {}, total.map((v, i) => h("td", { class: kind(columns[i]) }, show(v, columns[i].dtype, decimals)))))));
}

/** A finished report: {headers, types, rows, total} from Python. Months are written out, gaps show a dash. */
export function resultTable(r, { dataset, decimals, summary = false }) {
  const tags = new Set(tagsOf(dataset).map((t) => t.name)), isMonth = (v) => /^\d{4}-\d\d$/.test(v);
  const columns = r.headers.map((name, i) => ({ name: isMonth(name) ? month(name) : name, dtype: r.types[i], tag: tags.has(name),
    cell: (row) => (summary && isNumber(r.types[i]) && row[i] == null ? "–" : isMonth(row[i]) ? month(row[i]) : show(row[i], r.types[i], decimals)) }));
  return table(columns, r.rows, { total: r.total, decimals, empty: "No lines for these months and filters." });
}

export function dialog(title, body, actions, cancel = "Cancel") {
  const el = h("dialog", { class: "stack", "aria-label": title, onclose: () => el.remove() });
  if (document.getElementById("main").dataset.file) el.dataset.file = document.getElementById("main").dataset.file;
  const close = () => el.close();
  add(el, [h("h2", {}, title), body, h("div", { class: "row end" }, h("button", { type: "button", onclick: close }, cancel), actions(close))]);
  document.body.append(el);
  el.showModal();
  return el;
}
/** Ask before doing something that is hard to undo. `work` runs while the dialog stays open. */
export function confirm(title, text, button, work, danger = false) {
  dialog(title, h("p", {}, text), (close) => h("button", {
    type: "button", class: `primary ${danger ? "danger" : ""}`,
    onclick: (e) => busy(e.currentTarget, "Working…", async () => { await work(); close(); }),
  }, button));
}

/** Let people drag the children of `list` into another order. Only what has data-id takes part; `ondrop` gets the ids. */
export function sortable(list, ondrop, across = false) {
  let moving = null;
  const items = () => [...list.children].filter((el) => el.dataset.id);
  for (const el of items()) {
    el.draggable = true;
    el.addEventListener("dragstart", (e) => { moving = el; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", ""); requestAnimationFrame(() => el.classList.add("moving")); });
    el.addEventListener("dragend", () => { el.classList.remove("moving"); moving = null; });
    el.addEventListener("dragover", (e) => {
      if (!moving || moving === el) return;
      e.preventDefault();
      const box = el.getBoundingClientRect(), late = across ? e.clientX > box.x + box.width / 2 : e.clientY > box.y + box.height / 2;
      el[late ? "after" : "before"](moving);
    });
  }
  let before = "";
  list.addEventListener("dragstart", () => { before = items().map((el) => el.dataset.id).join(); });
  list.addEventListener("dragend", () => { const now = items().map((el) => el.dataset.id); if (now.join() !== before) ondrop(now.map(Number)); });
}

// ---------------------------------------------------------------- filters, used for lines and for reports

const OPS = [["equals", "is"], ["not_equals", "is not"], ["one_of", "is one of (a, b, c)"], ["starts_with", "starts with"], ["ends_with", "ends with"], ["contains", "contains"],
  ["not_contains", "does not contain"], ["matches", "matches, with % and *"], ["greater", "is more than / after"], ["at_least", "is at least / from"], ["less", "is less than / before"],
  ["at_most", "is at most / up to"], ["blank", "is blank"], ["not_blank", "is not blank"]];
const opName = Object.fromEntries(OPS);
/** The comparisons that make sense for a type of column, in words that fit it. */
export function opsFor(dtype) {
  const [more, from, less, upTo] = dtype === "date" ? ["is after", "is on or after", "is before", "is on or before"] : ["is more than", "is at least", "is less than", "is at most"];
  const sizes = [["greater", more], ["at_least", from], ["less", less], ["at_most", upTo]];
  const blanks = [["blank", "is blank"], ["not_blank", "is not blank"]], same = [["equals", "is"], ["not_equals", "is not"], ["one_of", "is one of (a, b, c)"]];
  const words = [["starts_with", "starts with"], ["ends_with", "ends with"], ["contains", "contains"], ["not_contains", "does not contain"], ["matches", "matches, with % and *"]];
  return dtype === "number" || dtype === "integer" ? [...same, ...sizes, ...blanks] : dtype === "date" ? [...same.slice(0, 2), ...sizes, ...blanks] : [...same, ...words, ...blanks];
}
const fixed = (file) => ({ status: ["Untagged", "Part tagged", "Tagged"], tagged_by: [...meta.steps[file].map((s) => s.name), "Manual", "Suggestion", "Uploaded file"] });

export const describeFilter = (file, f) => {
  const field = fieldsOf(file).find((x) => x.key === f.col);
  return `${field?.name || f.col} ${Object.fromEntries(opsFor(field?.dtype))[f.op] || opName[f.op]} ${f.value ?? ""}`.trim();
};

export function filterEditor(file, filters, onchange, fields = fieldsOf(file)) {
  const name = Object.fromEntries(fields.map((f) => [f.key, f.name]));
  const col = select(fields.map((f) => [f.key, f.name]), "c_nominal", { "aria-label": "Column to filter" });
  const op = select(OPS, "equals", { "aria-label": "Condition" });
  const list = h("datalist", { id: "filter-values" });
  const value = h("input", { "aria-label": "Value", placeholder: "Value", list: "filter-values" });
  const sync = () => {
    value.hidden = op.value.endsWith("blank");
    fill(list, (fixed(file)[col.value] || []).map((v) => h("option", { value: v })));
    value.placeholder = fields.find((f) => f.key === col.value).dtype === "date" ? "2026-11-30" : "Value";
  };
  col.onchange = op.onchange = sync;
  sync();
  return h("form", {
    class: "chips", onsubmit: (e) => {
      e.preventDefault();
      if (!value.hidden && !value.value.trim()) return value.focus();
      onchange([...filters, { col: col.value, op: op.value, value: value.hidden ? null : value.value.trim() }]);
    },
  }, filters.map((f, i) => h("span", { class: "chip" }, describeFilter(file, f),
    h("button", { type: "button", "aria-label": `Remove filter on ${name[f.col]}`, onclick: () => onchange(filters.filter((_, j) => j !== i)) }, icon("close", 14)))),
  col, op, value, list, h("button", {}, "Add filter"));
}

/** Tag inputs with the tags already in use as suggestions. Returns {el, values()}. */
export function tagInputs(file, current, suggestions) {
  const inputs = tagsOf(file).map((t) => [t, h("input", { value: current[t.key] || "", list: `list-${t.key}`, autocomplete: "off" })]);
  return {
    first: inputs[0][1],
    el: inputs.map(([t, input]) => h("label", { class: "field" }, t.name, input,
      h("datalist", { id: `list-${t.key}` }, (suggestions[t.key] || []).map((v) => h("option", { value: v }))))),
    values: () => Object.fromEntries(inputs.map(([t, input]) => [t.key, input.value.trim() || null])),
    fill: (tags) => inputs.forEach(([t, input]) => { if (tags[t.key]) input.value = tags[t.key]; }),
  };
}

/** Tags picked in the search window, waiting for lines to be selected on the Tag lines page. */
export const picked = { file: null, tags: null };
