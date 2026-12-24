# Month-end tagging

Upload the monthly **Flown** and **BS** files, let two rule tables tag the lines, tag the rest by hand, and save the tagged files and reports to Excel for any month.

It is a Python program with its own window. The screens are HTML pages inside the app, and they talk to Python directly, so there is no browser, website or sign-in involved.

## Start it

1. Install [Python 3.11 or newer](https://www.python.org/downloads/). On Windows, tick **Add python.exe to PATH**.
2. Download this repository and unzip it.
3. Windows: double-click `start.bat`. Mac or Linux: run `./start.sh`.

The first start needs the internet to install a few packages, so it takes a little longer. A small black start-up window stays open behind the app; it closes by itself when you close the app.

On Windows the window uses Microsoft Edge WebView2, which Windows 11 and up-to-date Windows 10 already have. If it is missing, the app says so and tells you what to install.

To try it with made-up data, run this once and use the files it puts in `sample`:

```bash
.venv/bin/python scripts/make_sample.py
```

On Windows the command is `.venv\Scripts\python scripts\make_sample.py`.

## Each month

| Step | Page | What happens |
| --- | --- | --- |
| 1 | Upload files | Pick the period and both files. Each is checked first; new nominals are listed so you can add them to the list. |
| 2 | Tag lines | The rules have run. Select what is left and tag it. A line can also be turned into a rule. |
| 3 | Test run | After changing rules, see what they would change in a month. It is view only. **Rerun** applies the rules to the whole period. |
| 4 | Periods, Reports | Save the tagged file (upload columns plus the tag columns) or any report. |

## How it decides

**Finding the data.** The `ReportOutput` sheet is used if its first 10 rows hold the column names. Otherwise every sheet's first 10 rows are searched and the best match is used. Capitals, spaces and underscores in headers do not matter.

**Nominals.** Each nominal is on the Flown list or the BS list, never both. A file holding the other list's nominals is refused. A new nominal can be added to the list, or let in for this upload only.

**Rules.**

- Mapping compares columns exactly. Starts with compares the beginning of the text. Capitals and extra spaces do not matter.
- Each file has its own Mapping and Starts with table. A blank box in a rule means "anything".
- Mapping runs first; Starts with fills in only what Mapping left blank.
- If several Mapping lines fit, the one with the most columns filled in wins. For Starts with, the longest text wins. A tie goes to the higher line.
- Which columns each table compares is set in **Settings > Rule tables**. The form and the Excel template follow it.

**Tags made by hand** are never changed by the rules unless you tick the box on Test run. Tags already in an uploaded file are treated the same way.

**Uploading a month again** replaces it. Tags made by hand are carried over to lines that are exactly the same.

## Where the data is

Everything is in the `data` folder, which is not part of the repository. **To back it up, close the app and copy the whole folder.**

```
data/
  tagging.db                         every line, tag, rule, nominal and report
  periods/2026-11/
    Flown_2026-11_tagged.xlsx        rewritten shortly after its tags change
    BS_2026-11_tagged.xlsx
    originals/                       every file exactly as it was uploaded
  ui.json                            what was last on screen
```

To keep it somewhere else, set `TAGGING_DATA_DIR` before starting. On Windows, add a line like this near the top of `start.bat`:

```bat
set TAGGING_DATA_DIR=D:\Finance\Tagging data
```

The app opens once per data folder. If it says it is already open, close the other window first.

## For developers

[pywebview](https://pywebview.flowrl.com) shows the pages in `app/static` in a native window and gives them a bridge to Python. There is no build step.

A page calls `api("tag_lines", {...})`, which goes through `window.pywebview.api.call` to `Bridge.call` in `app/bridge.py`, which runs the function of that name in `app/actions.py`. To add something, write a function there with `@action` and call it by name.

| File | Holds |
| --- | --- |
| `app/__main__.py`, `app/bridge.py`, `app/actions.py` | The window, the bridge, and everything the pages can ask for |
| `app/defaults.py` | Columns, tag columns, rule tables and reports a new data folder starts with |
| `app/rules.py`, `app/tagging.py` | Matching, test run, rerun and tagging by hand |
| `app/uploads.py`, `app/workbook.py`, `app/values.py` | Checking and importing files, reading and writing Excel, data types |
| `app/reports.py`, `app/query.py` | Reports and filters |
| `app/saver.py` | The tagged copies in the data folder |
| `app/static/` | The pages |

```bash
.venv/bin/pip install -r requirements-dev.txt
```

```bash
.venv/bin/python -m pytest
```
