// The search window: looks through tagged lines while the main window is used for tagging.
import { amount, api, busy, choice, count, errorNote, fill, h, icon, lines, loadMeta, meta, month, tagPills, tagsOf, toast } from "./ui.js";

const main = document.getElementById("main"), results = h("div", { class: "stack" });
const view = { dataset: "flown", text: "", all: false, page: 1, pinned: true };
let asked = 0, typing;

const input = h("input", { type: "search", placeholder: "Words from the description…", "aria-label": "Search tagged lines",
  oninput: () => { clearTimeout(typing); typing = setTimeout(() => find({ text: input.value }), 250); } });
const top = h("div", { class: "sticky stack tight" });

function drawTop() {
  main.dataset.file = view.dataset;
  const pin = h("button", { class: "little", "aria-pressed": String(view.pinned), title: "Keep this window above the main one", onclick: async () => { view.pinned = !view.pinned; await api("pin_search", { on: view.pinned }); drawTop(); } },
    icon("pin", 15), view.pinned ? "Stays on top" : "Keep on top");
  fill(top, h("div", { class: "row spread" }, choice("File", Object.entries(meta.datasets), view.dataset, (dataset) => find({ dataset }), "files"), pin),
    h("div", { class: "searchbox" }, icon("search", 16), input),
    h("label", { class: "check small" }, h("input", { type: "checkbox", checked: view.all, onchange: (e) => find({ all: e.target.checked }) }), "Also look in nominal, supplier, invoice and the other text columns"));
}

async function find(change) {
  Object.assign(view, { page: 1 }, change);
  const mine = ++asked;
  if ("dataset" in change) drawTop();
  if (input.value !== view.text) input.value = view.text;
  try {
    const r = await api("search_tagged", { dataset: view.dataset, text: view.text, all_columns: view.all, page: view.page });
    if (mine === asked) draw(r);
  } catch (e) { if (mine === asked) fill(results, errorNote(e)); }
}

const use = (tags) => (e) => busy(e.currentTarget, "…", async () => {
  const answer = await api("use_tags", { dataset: view.dataset, tags });
  toast(answer === "filled" ? "Filled in on the main window. Press Tag there to save." : "Ready. Select lines on the Tag lines page to use them.");
});

function draw(r) {
  if (!r.total) return fill(results, h("div", { class: "panel empty" }, view.text ? "No tagged line has any of these words." : "No lines are tagged yet."));
  const pages = Math.ceil(r.total / r.size);
  fill(results,
    r.matched < r.words && h("div", { class: "note warn" }, `No tagged line has every word. These have ${r.matched} of the ${r.words}.`),
    view.text && h("section", { class: "panel stack tight" }, h("h2", {}, "Tags these lines have"), r.tags_used.map((u) => h("div", { class: "row spread" },
      h("div", { class: "row" }, tagPills(view.dataset, u.tags), h("span", { class: "muted small" }, `${lines(u.lines)}, ${Math.round((u.lines / r.total) * 100)}%`)),
      h("button", { class: "little", onclick: use(u.tags) }, "Use")))),
    h("p", { class: "muted small" }, view.text ? `${lines(r.total)} found, newest month first` : "The newest tagged lines"),
    h("ul", { class: "found" }, r.rows.map((l) => {
      const tags = Object.fromEntries(tagsOf(view.dataset).map((t) => [t.key, l[t.key]]).filter(([, v]) => v));
      return h("li", {}, h("div", { class: "row spread nowrap", style: "align-items:flex-start" }, h("div", {}, marked(l.c_description || "(no description)")), h("span", { class: "num" }, amount(l.c_accounted_value_sum))),
        h("div", { class: "row spread" }, h("div", { class: "row" }, tagPills(view.dataset, tags)), h("button", { class: "quiet little", onclick: use(tags) }, "Use")),
        h("div", { class: "muted small" }, `${month(l.period)} · row ${count(l.row_no)} · nominal ${l.c_nominal ?? "–"} · ${l.tagged_by || ""}`));
    })),
    pages > 1 && h("div", { class: "row" }, h("button", { class: "little", disabled: view.page === 1, onclick: () => find({ page: view.page - 1 }) }, "Previous"), `Page ${count(view.page)} of ${count(pages)}`,
      h("button", { class: "little", disabled: view.page === pages, onclick: () => find({ page: view.page + 1 }) }, "Next")));
  if (view.page > 1) scrollTo(0, 0);
}

/** The description with the words searched for highlighted. */
function marked(text) {
  const words = view.text.split(/\s+/).filter(Boolean).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!words.length) return text;
  return text.split(new RegExp(`(${words.join("|")})`, "gi")).map((part, i) => (i % 2 ? h("mark", {}, part) : part));
}

/** Called from Python when the main window asks for another search. */
window.searchFor = ({ dataset, text }) => { find({ dataset, text }); input.focus(); };

try {
  await loadMeta();
  Object.assign(view, JSON.parse(decodeURIComponent(location.hash.slice(1)) || "{}"));
  drawTop();
  fill(main, top, results);
  await find({ dataset: view.dataset });
  input.focus();
} catch (e) { fill(main, errorNote(e)); }
