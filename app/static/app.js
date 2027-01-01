import { mark, setupArt } from "./art.js";
import { api, applyTheme, busy, errorNote, fill, h, icon, loadMeta, meta, picked, state, tagsOf, toast } from "./ui.js";

const PAGES = [
  ["periods", "Overview", "home"], ["upload", "Upload", "upload"], ["lines", "Tag lines", "tag"], ["testrun", "Test run", "test"], null,
  ["compare", "Compare", "compare"], ["reports", "Reports", "report"], ["history", "History", "history"], null,
  ["masters", "Masters", "masters"], ["rules", "Auto tagging", "steps"], ["settings", "Settings", "settings"],
];
const nav = document.getElementById("nav"), main = document.getElementById("main");
let visit = 0, started = false;

function drawNav(page) {
  const dark = getComputedStyle(document.documentElement).colorScheme === "dark" || (!state.theme || state.theme === "system") && matchMedia("(prefers-color-scheme: dark)").matches;
  fill(nav, h("div", { class: "brand" }, mark(), h("span", {}, "Month-end tagging")),
    PAGES.map((p) => p ? h("a", { href: `#/${p[0]}`, "aria-current": p[0] === (page === "past" ? "upload" : page) ? "page" : null }, icon(p[2]), h("span", {}, p[1])) : h("div", { class: "gap" })),
    h("div", { class: "rest" }),
    h("button", { class: "theme", onclick: () => { state.theme = dark ? "light" : "dark"; applyTheme(); drawNav(page); } },
      icon(dark ? "sun" : "moon"), h("span", {}, dark ? "Light" : "Dark")));
}

async function open() {
  // Past data is a tab of Upload files with a page of its own.
  const page = location.hash === "#/past" ? "past" : PAGES.find((p) => p && location.hash === `#/${p[0]}`)?.[0] || "periods";
  const mine = ++visit;
  // Each visit draws into its own element, so a slow page can never draw over the next one.
  const root = h("div", { class: "stack page" });
  window.useTags = keepTags;
  window.linesChanged = () => { if (page === "periods") open(); };
  try {
    if (!started) {
      const s = await api("start");
      applyTheme(s.ui.theme);
      if (!s.ready) return setup(s);
      started = true;
      document.body.className = "app";
      getReady();
    }
    const [module] = await Promise.all([import(`./pages/${page}.js`), loadMeta()]);
    if (mine !== visit) return;
    delete main.dataset.file;
    drawNav(page);
    fill(main, root);
    await module.render(root);
  } catch (e) {
    if (mine === visit) fill(main, errorNote(e));
  }
}

/** Read what was tagged before in the background, so that suggestions are there by the time they are needed. */
async function getReady() {
  const files = ["flown", "bs"];
  if (state.file === "bs") files.reverse();
  for (const dataset of files) {
    await api("prepare_suggestions", { dataset }).catch(() => null);
    await new Promise((done) => setTimeout(done, 5000));  // the other file can wait until this one is shown
  }
}

/** Shown until a data folder is open: on the first start, and when the folder is in use or cannot be reached. */
function setup({ path, problem, fixed }) {
  document.body.className = "setup";
  const message = h("div", {});
  const choose = h("button", { class: problem ? "" : "primary", onclick: (e) => busy(e.currentTarget, "Opening…", async () => {
    try { if (await api("choose_folder")) { fill(main, h("p", { class: "muted" }, "Opening…")); open(); } }
    catch (error) { fill(message, errorNote(error)); }
  }) }, icon("folder", 16), problem ? "Choose another folder" : "Choose the folder");
  fill(main, setupArt(), h("section", { class: "panel stack" }, h("div", { class: "brand" }, mark(40), h("span", {}, "Month-end tagging")),
    h("h1", {}, problem ? "The data folder is not open" : "Where should the data be kept?"),
    problem ? h("p", { class: "muted" }, `The app uses this folder: ${path}`)
      : [h("p", {}, "Choose a folder on your shared drive. Everyone who uses the app chooses the same one, and this PC remembers it."),
        h("p", { class: "muted" }, "If the folder already has the app's data, that is opened. If it has other files in it, the app makes its own folder inside. One person can use the data at a time.")],
    problem && errorNote({ message: problem }), message,
    h("div", { class: "row" }, problem && h("button", { class: "primary", onclick: (e) => busy(e.currentTarget, "Trying…", open) }, "Try again"), !fixed && choose)));
}

/** Called from the search window (Desk.use_tags) when the Tag lines page is not open. */
function keepTags({ dataset, tags }) {
  Object.assign(picked, { file: dataset, tags });
  toast(`Tags ready for ${meta.datasets[dataset]}: ${tagsOf(dataset).map((t) => tags[t.key]).filter(Boolean).join(", ")}. Open Tag lines and select lines.`);
  return "waiting";
}

// A file dropped next to the upload box would otherwise replace the whole window.
for (const type of ["dragover", "drop"]) addEventListener(type, (e) => e.preventDefault());
addEventListener("hashchange", () => { document.querySelectorAll("dialog").forEach((d) => d.remove()); scrollTo(0, 0); open(); });
open();
