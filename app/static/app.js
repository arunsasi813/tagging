import { errorNote, fill, h, loadMeta } from "./ui.js";

const PAGES = [["periods", "Periods"], ["upload", "Upload files"], ["lines", "Tag lines"], ["testrun", "Test run"], ["rules", "Rules"], ["reports", "Reports"], ["settings", "Settings"]];
const nav = document.getElementById("nav"), main = document.getElementById("main");
let visit = 0;

async function open() {
  const page = PAGES.find(([key]) => location.hash === `#/${key}`)?.[0] || "periods";
  const mine = ++visit;
  fill(nav, h("strong", {}, "Month-end tagging"), PAGES.map(([key, name]) =>
    h("a", { href: `#/${key}`, "aria-current": key === page ? "page" : null }, name)));
  document.title = `${PAGES.find(([key]) => key === page)[1]} · Month-end tagging`;
  // Each visit draws into its own element, so a slow page can never draw over the next one.
  const root = h("div", { class: "stack" });
  delete main.dataset.file;
  try {
    const [module] = await Promise.all([import(`./pages/${page}.js`), loadMeta()]);
    if (mine !== visit) return;
    fill(main, root);
    await module.render(root);
  } catch (e) {
    if (mine === visit) fill(main, errorNote(e));
  }
}
// A file dropped next to the upload box would otherwise replace the whole window.
for (const type of ["dragover", "drop"]) addEventListener(type, (e) => e.preventDefault());
addEventListener("hashchange", () => { document.querySelectorAll("dialog").forEach((d) => d.remove()); scrollTo(0, 0); open(); });
open();
