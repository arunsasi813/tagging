import { api, busy, choice, count, confirm, errorNote, fill, h, head, loadMeta, meta, select, table, tagsOf, toast } from "../ui.js";

const TABS = [["nominals", "Nominals"], ["columns", "File columns"], ["tags", "Tag columns"], ["layout", "Rule tables"], ["folder", "Data folder"]];
const KINDS = { mapping: "Mapping", starts_with: "Starts with" };
let tab = "nominals";

export async function render(root) {
  const body = h("div", { class: "stack" });
  fill(root, head("Settings"), h("div", {}, choice("Section", TABS, tab, (t) => { tab = t; render(root); })), body);
  await { nominals, columns, tags, layout, folder }[tab](body);
}

async function nominals(body) {
  const lists = await api("nominals");
  const reload = () => nominals(body);
  fill(body, h("p", { class: "muted" }, "Which nominals belong to which file. A nominal can be on one list only, and a file with the other list's nominals is refused."),
    h("div", { class: "two" }, Object.entries(meta.datasets).map(([file, name]) => {
      const box = h("textarea", { "aria-label": `Nominals to add to ${name}`, placeholder: "Type or paste nominals, one per line" }), picked = new Set(), all = lists[file];
      const remove = h("button", { class: "danger", disabled: true, onclick: () => confirm(`Remove ${picked.size} from the ${name} list?`, "Saved lines are not changed. The app will ask about these nominals the next time they are in a file.", "Remove nominals",
        async () => { await api("nominals/remove", { body: { nominals: [...picked] } }); reload(); }, true) }, "Remove ticked");
      return h("section", { class: "panel stack", "data-file": file },
        h("div", { class: "row spread" }, h("div", { class: "row" }, h("span", { class: "file-name" }, name), `${count(all.length)} ${all.length === 1 ? "nominal" : "nominals"}`), remove),
        table([
          { name: "", cell: (n) => h("input", { type: "checkbox", "aria-label": `Tick ${n.nominal}`, onchange: (e) => { e.target.checked ? picked.add(n.nominal) : picked.delete(n.nominal); remove.disabled = !picked.size; } }) },
          { name: "Nominal", cell: (n) => n.nominal }, { name: "Added", cell: (n) => n.added_at.slice(0, 10) },
        ], all, { cls: "short", empty: "Empty. You will be asked about each new nominal when you upload, or you can paste them below." }),
        box, h("div", {}, h("button", { class: "primary", onclick: (e) => busy(e.currentTarget, "Adding…", async () => {
          const { added } = await api(`nominals/${file}`, { body: { nominals: box.value.split(/[\n,;\t]+/) } });
          toast(`${count(added)} added to the ${name} list.`); reload();
        }) }, `Add to ${name}`)));
    })));
}

async function columns(body) {
  const types = Object.entries(meta.dtypes);
  const reload = async () => { await loadMeta(); columns(body); };
  const save = (c, change) => async (e) => {
    try { await api(`columns/${c.key}`, { method: "PUT", body: { ...c, required: Boolean(c.required), ...change(e.target) } }); toast(`${c.name} saved.`); }
    catch (error) { toast(error.message, true); }
    reload();
  };
  const name = h("input", { placeholder: "Column name as in the file", "aria-label": "New column name" }), dtype = select(types, "text", { "aria-label": "New column data type" });
  fill(body, h("p", { class: "muted" }, "The columns read from both files, and the type each one is saved and downloaded as. Use Text for codes, so 0012 keeps its zeros. Dates typed as text are read day first. Changing a type also converts the months already saved."),
    table([
      { name: "Column in the file", cell: (c) => h("input", { value: c.name, "aria-label": `Name of ${c.name}`, size: 28, onchange: save(c, (el) => ({ name: el.value })) }) },
      { name: "Data type", cell: (c) => select(types, c.dtype, { "aria-label": `Data type of ${c.name}`, onchange: save(c, (el) => ({ dtype: el.value })) }) },
      { name: "Must be in the file", cell: (c) => h("input", { type: "checkbox", "aria-label": `${c.name} must be in the file`, checked: Boolean(c.required), disabled: meta.core_columns.includes(c.key), onchange: save(c, (el) => ({ required: el.checked })) }) },
      { name: "", cell: (c) => !meta.core_columns.includes(c.key) && h("button", { class: "link danger", onclick: () => confirm(`Remove ${c.name}?`, "The column will no longer be read from the files.", "Remove column",
        async () => { await api(`columns/${c.key}`, { method: "DELETE" }); reload(); }, true) }, "Remove") },
    ], meta.columns),
    h("div", { class: "row" }, name, dtype, h("button", { class: "primary", onclick: (e) => busy(e.currentTarget, "Adding…", async () => {
      await api("columns", { body: { name: name.value, dtype: dtype.value } }); toast(`${name.value} added.`); reload(); }) }, "Add column")));
}

async function tags(body) {
  fill(body, h("p", { class: "muted" }, "The columns added to each file. A line counts as tagged once every ticked column is filled in."),
    h("div", { class: "two" }, Object.entries(meta.datasets).map(([file, name]) => h("section", { class: "panel stack", "data-file": file }, h("div", {}, h("span", { class: "file-name" }, name)),
      tagsOf(file).map((t) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: Boolean(t.required), onchange: async (e) => {
        try { await api(`tag-columns/${t.key}`, { method: "PUT", body: { required: e.target.checked } }); toast(`${t.name} is now ${e.target.checked ? "needed on every line" : "optional"}.`); }
        catch (error) { toast(error.message, true); }
        await loadMeta(); tags(body);
      } }), `${t.name} is needed on every line`))))));
}

async function layout(body) {
  const ops = [["equals", "is exactly"], ["starts_with", "starts with"]];
  fill(body, h("p", { class: "muted" }, "Which file columns each rule table compares. The entry form and the Excel template follow this."),
    Object.entries(meta.datasets).map(([file, name]) => h("div", { class: "two", "data-file": file }, Object.entries(KINDS).map(([kind, title]) => {
      let cols = meta.layout[file][kind].map(({ col, op }) => ({ col, op }));
      const rows = h("div", { class: "stack tight" }), message = h("div", {});
      const draw = () => fill(rows, cols.map((c, i) => h("div", { class: "row" },
        select(meta.columns.map((m) => [m.key, m.name]), c.col, { "aria-label": "Column", onchange: (e) => { c.col = e.target.value; } }),
        select(ops, c.op, { "aria-label": "Comparison", onchange: (e) => { c.op = e.target.value; } }),
        h("button", { class: "link danger", onclick: () => { cols = cols.filter((_, j) => j !== i); draw(); } }, "Remove"))));
      draw();
      return h("section", { class: "panel stack" }, h("div", { class: "row" }, h("span", { class: "file-name" }, name), h("h2", {}, title)), rows, message,
        h("div", { class: "row" }, h("button", { onclick: () => { cols.push({ col: meta.columns.find((m) => !cols.some((c) => c.col === m.key)).key, op: "equals" }); draw(); } }, "Add column"),
          h("button", { class: "primary", onclick: (e) => busy(e.currentTarget, "Saving…", async () => {
            try { await api(`layout/${file}/${kind}`, { method: "PUT", body: cols }); await loadMeta(); fill(message); toast(`${name} ${title} table saved.`); }
            catch (error) { fill(message, errorNote(error)); }
          }) }, "Save table")));
    }))));
}

async function folder(body) {
  fill(body, h("section", { class: "panel stack" }, h("h2", {}, "Where everything is kept"), h("p", {}, h("code", {}, meta.data_dir)),
    h("dl", { class: "facts" }, [["tagging.db", "Every line of every month, the tags, the rules, nominals and reports"], ["periods / month", "A tagged Excel copy of each file, rewritten shortly after its tags change"], ["periods / month / originals", "Every file exactly as it was uploaded"]]
      .map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
    h("p", { class: "muted" }, "Copy the whole folder to make a backup. To keep it somewhere else, set TAGGING_DATA_DIR before starting the app; the README shows how.")));
}
