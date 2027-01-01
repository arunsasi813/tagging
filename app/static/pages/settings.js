import { api, applyTheme, busy, choice, confirm, count, fileName, fill, h, head, iconButton, loadMeta, meta, select, state, table, tagsOf, toast } from "../ui.js";

const TABS = [["nominals", "Nominals"], ["columns", "File columns"], ["tags", "Tag columns"], ["similar", "Grouping and suggestions"], ["folder", "Data folder"], ["look", "Appearance"], ["about", "About"]];
let tab = "nominals";

export async function render(root) {
  const body = h("div", { class: "stack" });
  fill(root, head("Settings"), h("div", {}, choice("Section", TABS, tab, (t) => { tab = t; render(root); })), body);
  await { nominals, columns, tags, similar, folder, look, about }[tab](body);
}

async function nominals(body) {
  const lists = await api("get_nominals");
  const reload = () => nominals(body);
  fill(body, h("p", { class: "muted" }, "Which nominals belong to which file. A nominal can be on one list only, and a file with the other list's nominals is refused."),
    h("div", { class: "two" }, Object.entries(meta.datasets).map(([file, name]) => {
      const box = h("textarea", { "aria-label": `Nominals to add to ${name}`, placeholder: "Type or paste nominals, one per line" }), picked = new Set(), all = lists[file];
      const remove = h("button", { class: "danger", disabled: true, onclick: () => confirm(`Remove ${picked.size} from the ${name} list?`, "Saved lines are not changed. The app will ask about these nominals the next time they are in a file.", "Remove nominals",
        async () => { await api("remove_nominals", { nominals: [...picked] }); reload(); }, true) }, "Remove ticked");
      return h("section", { class: "panel stack", "data-file": file },
        h("div", { class: "row spread" }, h("div", { class: "row" }, fileName(file), `${count(all.length)} ${all.length === 1 ? "nominal" : "nominals"}`), remove),
        table([
          { name: "", cell: (n) => h("input", { type: "checkbox", "aria-label": `Tick ${n.nominal}`, onchange: (e) => { e.target.checked ? picked.add(n.nominal) : picked.delete(n.nominal); remove.disabled = !picked.size; } }) },
          { name: "Nominal", cell: (n) => n.nominal }, { name: "Added", cell: (n) => n.added_at.slice(0, 10) },
        ], all, { cls: "short", empty: "Empty. You will be asked about each new nominal when you upload, or you can paste them below." }),
        box, h("div", {}, h("button", { class: "primary", onclick: (e) => busy(e.currentTarget, "Adding…", async () => {
          const added = await api("add_nominals", { dataset: file, nominals: box.value.split(/[\n,;\t]+/) });
          toast(`${count(added)} added to the ${name} list.`); reload();
        }) }, `Add to ${name}`)));
    })));
}

async function columns(body) {
  const types = Object.entries(meta.dtypes);
  const reload = async () => { await loadMeta(); columns(body); };
  const save = (c, change) => async (e) => {
    try { await api("edit_column", { key: c.key, name: c.name, dtype: c.dtype, required: Boolean(c.required), ...change(e.target) }); toast(`${c.name} saved.`); }
    catch (error) { toast(error.message, true); }
    reload();
  };
  const name = h("input", { placeholder: "Column name as in the file", "aria-label": "New column name" }), dtype = select(types, "text", { "aria-label": "New column data type" });
  fill(body, h("p", { class: "muted" }, "The columns read from both files, and the type each one is saved as. Use Text for codes, so 0012 keeps its zeros. Dates typed as text are read day first. Changing a type also converts the months already saved."),
    table([
      { name: "Column in the file", cell: (c) => h("input", { value: c.name, "aria-label": `Name of ${c.name}`, size: 28, onchange: save(c, (el) => ({ name: el.value })) }) },
      { name: "Data type", cell: (c) => select(types, c.dtype, { "aria-label": `Data type of ${c.name}`, onchange: save(c, (el) => ({ dtype: el.value })) }) },
      { name: "Must be in the file", cell: (c) => h("input", { type: "checkbox", "aria-label": `${c.name} must be in the file`, checked: Boolean(c.required), disabled: meta.core_columns.includes(c.key), onchange: save(c, (el) => ({ required: el.checked })) }) },
      { name: "", actions: true, cell: (c) => !meta.core_columns.includes(c.key) && iconButton("trash", `Remove ${c.name}`, () => confirm(`Remove ${c.name}?`, "The column will no longer be read from the files.", "Remove column",
        async () => { await api("delete_column", { key: c.key }); reload(); }, true), "quiet little square danger") },
    ], meta.columns),
    h("div", { class: "row" }, name, dtype, h("button", { class: "primary", onclick: (e) => busy(e.currentTarget, "Adding…", async () => {
      await api("add_column", { name: name.value, dtype: dtype.value }); toast(`${name.value} added.`); reload(); }) }, "Add column")));
}

async function tags(body) {
  fill(body, h("p", { class: "muted" }, "The columns added to each file. A line counts as tagged once every ticked column is filled in."),
    h("div", { class: "two" }, Object.keys(meta.datasets).map((file) => h("section", { class: "panel stack", "data-file": file }, h("div", {}, fileName(file)),
      tagsOf(file).map((t) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: Boolean(t.required), onchange: async (e) => {
        try { await api("set_tag_required", { key: t.key, required: e.target.checked }); toast(`${t.name} is now ${e.target.checked ? "needed on every line" : "optional"}.`); }
        catch (error) { toast(error.message, true); }
        await loadMeta(); tags(body);
      } }), `${t.name} is needed on every line`))))));
}

async function similar(body) {
  const o = meta.options;
  const save = (name, value) => async () => {
    try { await api("save_options", { changes: { [name]: value() } }); toast("Setting saved."); }
    catch (e) { toast(e.message, true); }
    await loadMeta(); similar(body);
  };
  const percent = (name, min) => { const el = h("input", { type: "number", class: "percent", min, max: 100, value: o[name], onchange: save(name, () => Math.round(+el.value)) }); return h("span", { class: "row nowrap" }, el, "%"); };
  const numbers = h("input", { type: "checkbox", checked: o.ignore_numbers, onchange: save("ignore_numbers", () => numbers.checked) });
  fill(body, h("div", { class: "two" },
    h("section", { class: "panel stack" }, h("h2", {}, "Grouping"),
      h("label", { class: "field" }, "Descriptions share a group when they are at least this alike", percent("group_percent", 50)),
      h("p", { class: "small muted" }, "100% puts only identical wording together. Lower numbers make fewer, larger groups. You can still change it for one run on the Tag lines page."),
      h("label", { class: "check" }, numbers, h("span", {}, "Ignore numbers, so “REFUND 1234” and “REFUND 5678” count as the same"))),
    h("section", { class: "panel stack" }, h("h2", {}, "Suggested tags"),
      h("label", { class: "field" }, "Show a suggestion from", percent("suggest_percent", 1)),
      h("label", { class: "field" }, "“Accept all” starts at", percent("accept_percent", 50)),
      h("p", { class: "small muted" }, "A suggestion's percentage is how alike the closest tagged description is, times how often lines like it got the same tag. For example, 96% alike and 3 of 4 lines agreeing gives 72%. A match under another nominal counts for less."))));
}

async function folder(body) {
  fill(body, h("section", { class: "panel stack" }, h("h2", {}, "Where everything is kept"), h("div", { class: "row" }, h("code", {}, meta.folder.path), !meta.folder.fixed && h("button", { class: "little", onclick: (e) => busy(e.currentTarget, "Opening…", async () => {
      const now = await api("choose_folder");
      if (now) { toast(`Now using ${now.path}`); location.hash = "#/periods"; }
    }) }, "Use another folder")),
    h("dl", { class: "facts" }, [["periods / month", "The lines of each upload with their tags, one Parquet file per upload"], ["periods / month / originals", "Every column and row of each file as it was uploaded, in Parquet"],
      ["generated", "Every report, tagged file and test run you made, in Parquet"], ["tagging.db", "Steps, rules, nominals, report set-ups and settings"]]
      .map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
    h("p", { class: "muted" }, "To make a backup, or to move the data to another place, close the app and copy the whole folder. Then choose the new folder here.")));
}

async function look(body) {
  fill(body, h("section", { class: "panel stack" }, h("h2", {}, "Colours"),
    choice("Colours", [["system", "Same as this computer"], ["light", "Light"], ["dark", "Dark"]], state.theme || "system", (theme) => { state.theme = theme; applyTheme(); look(body); })));
}

async function about(body) {
  fill(body, h("section", { class: "panel stack" }, h("h2", {}, "Month-end tagging"), h("p", {}, `Version ${meta.version}`)));
}
