// Shared helpers. Everything on screen is built with h(), which only ever inserts text as text.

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

// ---------------------------------------------------------------- talking to the server

export async function api(path, { method, body, form } = {}) {
  const options = { method: method || (body || form ? "POST" : "GET") };
  if (body) { options.body = JSON.stringify(body); options.headers = { "Content-Type": "application/json" }; }
  if (form) { options.body = new FormData(); for (const [k, v] of Object.entries(form)) options.body.append(k, v); }
  let response;
  try { response = await fetch("/api/" + path, options); }
  catch { throw new Error("The app is not answering. Check that its window is still open, then try again."); }
  if (!response.ok) throw await problem(response);
  return response.json();
}
async function problem(response) {
  const data = await response.json().catch(() => ({}));
  const error = new Error(data.error || "Something went wrong in the app. Its window shows the details.");
  error.details = data.details || [];
  return error;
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

export function downloadButton(text, url, props = {}) {
  return h("button", {
    type: "button", ...props, onclick: (e) => busy(e.currentTarget, "Preparing…", async () => {
      const response = await fetch("/api/" + (typeof url === "function" ? url() : url));
      if (!response.ok) throw await problem(response);
      const header = response.headers.get("Content-Disposition") || "";
      const name = /filename\*=utf-8''([^;]+)/i.exec(header)?.[1] || /filename="([^"]+)"/.exec(header)?.[1] || "download.xlsx";
      const link = h("a", { href: URL.createObjectURL(await response.blob()), download: decodeURIComponent(name) });
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
    }),
  }, text);
}

// ---------------------------------------------------------------- shared state

export const meta = {};
export async function loadMeta() { Object.assign(meta, await api("meta")); }

const saved = JSON.parse(localStorage.getItem("tagging") || "{}");
export const state = new Proxy(saved, {
  set(target, key, value) { target[key] = value; localStorage.setItem("tagging", JSON.stringify(target)); return true; },
});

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
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const count = (n) => money[0].format(n || 0);
export const amount = (n, decimals = 2) => money[decimals].format(n || 0);
export const lines = (n) => `${count(n)} ${n === 1 ? "line" : "lines"}`;
export const month = (p) => `${MONTHS[+p.slice(5, 7) - 1]} ${p.slice(0, 4)}`;
export const when = (iso) => `${+iso.slice(8, 10)} ${MONTHS[+iso.slice(5, 7) - 1]} ${iso.slice(0, 4)}` + (iso.length > 10 ? ` ${iso.slice(11, 16)}` : "");
export function show(value, dtype, decimals = 2) {
  if (value == null) return "";
  if (typeof value === "number") return dtype === "number" ? amount(value, decimals) : dtype === "count" ? count(value) : String(value);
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
export const head = (title, text, ...controls) => h("header", { class: "head" },
  h("div", {}, h("h1", {}, title), text && h("p", { class: "muted" }, text)), h("div", { class: "row" }, ...controls));

export function choice(label, options, value, onpick) {
  return h("div", { class: "switch", role: "group", "aria-label": label }, options.map(([key, text]) =>
    h("button", { type: "button", "aria-pressed": String(key === value), onclick: () => key !== value && onpick(key) }, text)));
}
export function fileChoice(onpick) {
  state.file ??= "flown";
  document.getElementById("main").dataset.file = state.file;
  return choice("File", Object.entries(meta.datasets), state.file, (file) => { state.file = file; onpick(); });
}
/** Pick one of the months uploaded for the current file. Returns null when there are none. */
export function periodChoice(onpick) {
  const periods = meta.periods.filter((p) => p.dataset === state.file).map((p) => p.period);
  if (!periods.length) return null;
  if (!periods.includes(state.period)) state.period = periods[0];
  return h("select", { "aria-label": "Period", value: state.period, onchange: (e) => { state.period = e.target.value; onpick(); } },
    periods.map((p) => h("option", { value: p }, month(p))));
}
export const noPeriods = () => h("div", { class: "panel empty stack" },
  h("p", {}, `No ${meta.datasets[state.file]} file has been uploaded yet.`),
  h("p", {}, h("a", { class: "button primary", href: "#/upload" }, "Upload files")));

export function select(options, value, props = {}) {
  return h("select", { value, ...props }, options.map(([v, text]) => h("option", { value: v }, text)));
}

/** columns: [{name, dtype, tag, wide, cell(row)}] */
export function table(columns, rows, { total, decimals, cls = "", empty = "Nothing to show.", onrow } = {}) {
  if (!rows.length) return h("div", { class: "panel empty" }, empty);
  const kind = (c) => [isNumber(c.dtype) && "num", c.tag && "tag", c.wide && "wide"].filter(Boolean).join(" ") || null;
  return h("div", { class: `scroll ${cls}`, tabindex: "0" }, h("table", {},
    h("thead", {}, h("tr", {}, columns.map((c) => h("th", { class: kind(c), scope: "col" }, c.head || c.name)))),
    h("tbody", {}, rows.map((r) => {
      const tr = h("tr", {}, columns.map((c) => h("td", { class: kind(c) }, c.cell(r))));
      onrow?.(tr, r);
      return tr;
    })),
    total && h("tfoot", {}, h("tr", {}, total.map((v, i) => h("td", { class: kind(columns[i]) }, show(v, columns[i].dtype, decimals)))))));
}

export function dialog(title, body, actions) {
  const el = h("dialog", { class: "stack", "aria-label": title, onclose: () => el.remove() });
  if (document.getElementById("main").dataset.file) el.dataset.file = document.getElementById("main").dataset.file;
  const close = () => el.close();
  add(el, [h("h2", {}, title), body, h("div", { class: "row end" }, h("button", { type: "button", onclick: close }, "Cancel"), actions(close))]);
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

// ---------------------------------------------------------------- filters, used for lines and for reports

const OPS = [["equals", "is"], ["not_equals", "is not"], ["starts_with", "starts with"], ["contains", "contains"], ["one_of", "is one of (a, b, c)"],
  ["greater", "is more than / after"], ["less", "is less than / before"], ["blank", "is blank"], ["not_blank", "is not blank"]];
const opName = Object.fromEntries(OPS);
const FIXED = { status: ["Untagged", "Part tagged", "Tagged"], tagged_by: ["Mapping", "Starts with", "Mapping + Starts with", "Manual", "Uploaded file"] };

export function filterEditor(file, filters, onchange) {
  const fields = fieldsOf(file), name = Object.fromEntries(fields.map((f) => [f.key, f.name]));
  const col = select(fields.map((f) => [f.key, f.name]), "c_nominal", { "aria-label": "Column to filter" });
  const op = select(OPS, "equals", { "aria-label": "Condition" });
  const list = h("datalist", { id: "filter-values" });
  const value = h("input", { "aria-label": "Value", placeholder: "Value", list: "filter-values" });
  const sync = () => {
    value.hidden = op.value.endsWith("blank");
    fill(list, (FIXED[col.value] || []).map((v) => h("option", { value: v })));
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
  }, filters.map((f, i) => h("span", { class: "chip" }, `${name[f.col] || f.col} ${opName[f.op]} ${f.value ?? ""}`,
    h("button", { type: "button", "aria-label": `Remove filter on ${name[f.col]}`, onclick: () => onchange(filters.filter((_, j) => j !== i)) }, "×"))),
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
  };
}
