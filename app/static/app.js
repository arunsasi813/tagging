import { applyTheme, errorNote, fill, h, icon, loadMeta, meta, picked, state, tagsOf, toast } from "./ui.js";

const PAGES = [
  ["periods", "Overview", "home"], ["upload", "Upload files", "upload"], ["lines", "Tag lines", "tag"], ["testrun", "Test run", "test"], null,
  ["reports", "Reports", "report"], ["history", "History", "history"], null,
  ["rules", "Auto tagging", "steps"], ["settings", "Settings", "settings"],
];
const nav = document.getElementById("nav"), main = document.getElementById("main");
let visit = 0;

function drawNav(page) {
  const dark = getComputedStyle(document.documentElement).colorScheme === "dark" || (!state.theme || state.theme === "system") && matchMedia("(prefers-color-scheme: dark)").matches;
  fill(nav, h("div", { class: "brand" }, h("i", {}), h("span", {}, "Month-end tagging")),
    PAGES.map((p) => p ? h("a", { href: `#/${p[0]}`, title: p[1], "aria-current": p[0] === page ? "page" : null }, icon(p[2]), h("span", {}, p[1])) : h("div", { class: "gap" })),
    h("div", { class: "rest" }),
    h("button", { class: "theme", title: dark ? "Light mode" : "Dark mode", onclick: () => { state.theme = dark ? "light" : "dark"; applyTheme(); drawNav(page); } },
      icon(dark ? "sun" : "moon"), h("span", {}, dark ? "Light mode" : "Dark mode")));
}

async function open() {
  const page = PAGES.find((p) => p && location.hash === `#/${p[0]}`)?.[0] || "periods";
  const mine = ++visit;
  // Each visit draws into its own element, so a slow page can never draw over the next one.
  const root = h("div", { class: "stack page" });
  window.useTags = keepTags;
  try {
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
