# Month-end tagging

Upload the monthly **Flown** and **BS** files, let the Mapping and Starts rules tag the lines, tag the rest by hand with suggestions from earlier months, and save the tagged files and reports to Excel.

It is a Python program with its own window. The screens are HTML pages inside the app, and they talk to Python directly, so there is no browser, website or sign-in involved.

## Start it

**Windows:** start `Month-end tagging.exe`. Nothing has to be installed. The newest one is made by the [Windows app](../../actions/workflows/windows.yml) workflow: open its latest run and download *Month-end tagging for Windows*.

- Windows may warn about it the first time, because the file is not signed: choose **More info**, then **Run anyway**. If your company blocks unknown programs, IT has to allow it.
- It uses Microsoft Edge WebView2, which Windows 11 and up-to-date Windows 10 already have. If it is missing, the app says so and tells you what to install.
- If something goes wrong, the details are in `%APPDATA%\Month-end tagging\log.txt`.

**The first start asks where to keep the data.** Choose a folder on your shared drive, for example `\\server\Finance\Tagging`. Everyone who uses the app chooses the same folder, and each PC remembers it. A folder that already has the app's data is opened; in a folder with other files, the app makes its own folder inside.

**One person can use the folder at a time.** Anyone else sees who has it open and since when. If the network drops, nothing is half saved, and the app refuses to save if someone else has opened the folder in the meantime.

<details><summary>Starting it from the source code instead (Windows, Mac or Linux)</summary>

1. Install [Python 3.11 or newer](https://www.python.org/downloads/). On Windows, tick **Add python.exe to PATH**.
2. Download this repository and unzip it.
3. Windows: double-click `start.bat`. Mac or Linux: run `./start.sh`.

The first start needs the internet to install a few packages, so it takes longer than later starts. The data is kept in a `data` folder next to the code until you choose another one in **Settings > Data folder**, or set `TAGGING_DATA_DIR`.

To try it with made-up data, run this once and use the files it puts in `sample`:

```bash
.venv/bin/python scripts/make_sample.py
```

On Windows the command is `.venv\Scripts\python scripts\make_sample.py`.

</details>

## The first time

1. **Masters.** Load the Mapping and Starts files and enter the nominals, by hand or from Excel. They stay in the app and are used for every month, until you change them on this page.
2. **Upload > Past tagged data.** Add the months you already tagged in Excel. One file can hold many months: each line goes to the month of its GL date. Their tags are taken as they are, and nothing is tagged again. Suggestions learn from them, and Compare can measure the system against them.

A past file has the same columns as the monthly file, plus the tag columns: TAG for Flown (it may also be called Primary Tag), and Account, Primary Tag, Secondary Tag, Forward Sales and MD report for BS.

## Each month

| Page | What you do there |
| --- | --- |
| Upload | Pick the month and load the BS and Flown files. Each is checked first; new nominals are listed so you can add them to the master. Uploading does not tag anything yet. |
| **Run auto tag** | Press this button after the upload, or any time later: on the Upload, Overview, Tag lines and Auto tagging pages. Tick the steps to run (Mapping, Starts, your own). They fill in what is still blank; tags that are already there stay as they are. |
| Tag lines | Tag what the system left. Work line by line or in groups, and accept suggestions. The magnifying glass opens the search window: see below. |
| Test run | After changing a master, see what it would change in one month, also on lines the steps tagged before. It is view only. **Rerun** applies it to the whole month. |
| Compare | See how accurate the system is, for one or more months. It never changes anything. |
| Overview, Reports | Save the tagged file (upload columns plus the tag columns) or any report to Excel. |
| History | Every report, comparison and file you generated, and every upload, kept as it was at the time. |

## How it decides

**Finding the data.** The `ReportOutput` sheet is used if its first 10 rows hold the column names. Otherwise every sheet's first 10 rows are searched and the best match is used. Capitals, spaces and underscores in headers do not matter.

**Nominals in a file.** Each nominal is on the Flown list or the BS list, never both. Nominals in the Mapping master are pointed out, since they belong to BS. A file holding the other list's nominals is refused. A new nominal can be added to the list, or let in for this upload only.

**The masters.** Column names are found in the first 10 rows of any sheet, and capitals do not matter.

| File | Columns | Used for |
| --- | --- | --- |
| Mapping | Nominal, Sub, Conc, Account, Primary Tag, Secondary Tag, Forward Sales, MD report | BS only. Matches a line's Nominal and Sub Nominal. Conc is not used, so it may be left out. A blank Sub means any Sub. |
| Starts | Applicable, Text, Primary Tag, Secondary Tag | Applicable says BS or Flown. Matches a line's description with Text, which can hold `%` and `*` (see below). For Flown only the Primary Tag is used, and it goes into the TAG column. |

**Nominals** has two columns in Excel: Nominal, and Applicable (BS or Flown).

- Mapping runs first. Starts then fills in only the tags that are still blank. What is left is tagged by hand.
- If several rules fit a line, the one with the most letters wins (`%` and `*` do not count), an exact text before one with signs, then the one with the most columns filled in, then the higher one.
- Codes match with or without leading zeros, because Excel often turns `00000` into `0`. The data itself keeps its zeros.
- Rows without any tag are left out and listed. If two rows are for the same lines but give different tags, nothing is loaded until one is fixed.

**`%` and `*` in a text.** `%` stands for any text, also none. `*` stands for exactly one character. Capitals and extra spaces do not matter.

| Text | Finds descriptions that |
| --- | --- |
| `REFUND` | are exactly REFUND |
| `REFUND%` | start with REFUND |
| `%REFUND` | end with REFUND |
| `%REFUND%` | have REFUND anywhere |
| `REFUND%UK` | start with REFUND and end with UK |
| `REF*ND` | have any one character in place of the `*` |

**Auto tagging steps.** Mapping and Starts are the first two steps on the **Auto tagging** page. You can add steps of your own, switch a step off, and drag steps into another order. There are two kinds:

- **Conditions.** The step has one or more cases. A case has conditions on any columns, amounts, dates and earlier tags included, of which *all* or *any* have to hold, and the tags to give then. Cases are tried from top to bottom and can be dragged into another order. When more than one case fits a line, a tag given by a higher case stays, and lower ones only fill what is still blank. While you write a case, the app shows how many lines of the month it fits.
- **Table of rules.** Every rule compares the same columns: as a code (*is*), or as a text that can hold `%` and `*`. It can be filled from Excel.
- A step can be limited to certain lines, for example only where Nominal is 40100, or only where an earlier step gave a certain tag.

**Compare.** The system tags the chosen months again from scratch, without looking at any tag they have, and the result is held against the actual tags. The result is only shown, never saved on the lines.

- *Accuracy*: of the tags the system gave, how many are the actual ones.
- *Coverage*: of the actual tags, how many the system had an answer for.
- *Variance by tag*: lines and accounted value per tag, system minus actual.
- The actual tag is the one saved on the line, whoever set it. Lines the system tagged itself and nobody changed count as the same, so finish tagging a month before you judge it. Lines without an actual tag are not counted. Capitals and extra spaces do not matter.

**The search window** finds any line by the words in its description, or in all its text columns. Look in all lines, only what is still to tag, or only what is tagged, in one month or every month. The result is a list or is grouped by how alike the descriptions are. Select lines or groups, also over several searches, and tag them from there; the main window follows. **Use** copies the tags of a line that is already tagged.

**Groups.** Lines share a group when their descriptions are at least a certain percentage alike. The standard percentage is in **Settings > Grouping and suggestions**, and you can change it for one run on the Tag lines page. With *Ignore numbers* on, "REFUND 1234" and "REFUND 5678" count as the same. References like X7K2PQ, with letters and digits through each other, are left out too. Up to 60,000 different descriptions are compared with each other; beyond that the least common ones stand by themselves.

**Suggestions** come from every line that is already fully tagged, in any month. The percentage is how alike the closest tagged description is, times how often lines like it got the same tags: 96% alike with 3 of 4 lines agreeing gives 72%. A match under another nominal counts for less. Each suggestion shows the line it is based on. Nothing is tagged until you accept it.

With a long history the app does not compare a line with everything ever tagged. An index finds the likely matches by their words, and those are compared letter by letter. Held against comparing everything, on a made-up history of 3 million lines, it gave the same tags for more than 99% of lines.

**Run auto tag and Rerun** are not the same. *Run auto tag* only fills in blanks. *Rerun*, on the Test run page, works out the whole month again with today's rules, so a tag that a step gave earlier can change or disappear.

**Tags set by a person** (typed or accepted) are never changed by the steps unless you tick the box on Test run. Tags already in an uploaded file are treated the same way.

**Uploading a month again** replaces it. Tags set by a person are carried over to lines that are exactly the same. The earlier upload stays in History.

## Where the data is

Everything is in the data folder you chose. **To back it up or move it, close the app and copy the whole folder.** After a move, choose the new place in **Settings > Data folder**.

```
Tagging/
  tagging.db                             steps, rules, nominals, report set-ups, settings
  periods/2026-11/
    Flown_20261201-091500-123.parquet    the lines of one upload, with the tags that were in it
    tags/                                the tags as they are now, once any was changed (same row_no)
    originals/                           every column and row of each file as uploaded
  generated/                             every report, tagged file and test run you made
  in_use_by.json                         who has the folder open now
```

The Parquet files can be opened with Power BI, Python or any other tool that reads them. For current tags, use the file in `tags` when there is one and join it on `row_no`. Do not change the files while the app is open.

Data from earlier versions is brought up to date by itself the first time you open it. Data from the first version is moved to Parquet. The old database stays in the folder as `tagging_before_parquet.db`, and the old Excel copies are put in `old Excel copies` next to each month.

## For developers

[pywebview](https://pywebview.flowrl.com) shows the pages in `app/static` in native windows and gives them a bridge to Python. There is no build step.

A page calls `api("tag_lines", {...})`, which goes through `window.pywebview.api.call` to `Bridge.call` in `app/bridge.py`, which runs the function of that name in `app/actions.py`. To add something, write a function there with `@action` and call it by name.

| File | Holds |
| --- | --- |
| `app/__main__.py`, `app/desk.py`, `app/bridge.py`, `app/actions.py` | Starting up, the windows, the bridge, and everything the pages can ask for |
| `app/folder.py` | Choosing, opening and holding the data folder |
| `windows/` | Building the `.exe`, and checking it on Windows with its data on a network share |
| `app/defaults.py` | Columns, tag columns, steps, settings and reports a new data folder starts with |
| `app/store.py`, `app/query.py` | The Parquet files and the columns kept in memory, and SQL over them with DuckDB |
| `app/rules.py`, `app/patterns.py`, `app/tagging.py` | Steps and rules, `%` and `*` in texts, test run, rerun and tagging by hand |
| `app/compare.py` | The system against the actual tags |
| `app/similar.py`, `app/search.py` | Grouping, the index suggestions come from, and the search window's search |
| `app/uploads.py`, `app/workbook.py`, `app/values.py` | Checking and importing files, reading and writing Excel, data types |
| `app/reports.py`, `app/generated.py` | Reports, and the history of what was generated |
| `app/upgrade.py` | Bringing data folders from earlier versions up to date |

```bash
.venv/bin/pip install -r requirements-dev.txt
```

```bash
.venv/bin/python -m pytest
```

The fonts are [Mona Sans](https://github.com/github/mona-sans) and, for figures in tables, [Onest](https://github.com/googlefonts/onest) (both SIL Open Font License), and the icons are from [Lucide](https://lucide.dev) (ISC License).
