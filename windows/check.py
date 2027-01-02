"""Uses the finished .exe the way a person does, with its data on a network share.

python windows/check.py "dist/Month-end tagging.exe" \\\\localhost\\tagging shots
"""
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

EXE, SHARE, SHOTS = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
SAMPLE = Path(__file__).resolve().parent.parent / "sample"
SHOTS.mkdir(exist_ok=True)
shot_no = 0


def powershell(command):
    return subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True, timeout=60).stdout.strip()


def desktop(name):
    """A picture of the whole screen, for the windows that belong to Windows itself."""
    powershell(
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; $s=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
        "$b=New-Object System.Drawing.Bitmap $s.Width,$s.Height; $g=[System.Drawing.Graphics]::FromImage($b); "
        f"$g.CopyFromScreen($s.Location,[System.Drawing.Point]::Empty,$s.Size); $b.Save('{(SHOTS / name).resolve()}.png')")


def keys(title, *presses):
    """Type into the window with this title."""
    done = powershell(
        f"$w=New-Object -ComObject wscript.shell; foreach($i in 1..40){{ if($w.AppActivate('{title}')){{break}}; Start-Sleep -Milliseconds 250 }}; "
        "Start-Sleep -Milliseconds 500; " + "; ".join(f"$w.SendKeys('{p}'); Start-Sleep -Milliseconds 300" for p in presses) + "; 'typed'")
    assert done.endswith("typed"), done


def answer(title, text=None, box=None):
    """Press the main button of a window of Windows itself, after filling in its text box number `box`."""
    user = ctypes.windll.user32
    user.FindWindowW.restype = user.SendMessageW.restype = ctypes.c_void_p
    user.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_wchar_p]
    end = time.time() + 20
    while not (window := user.FindWindowW("#32770", title)):
        assert time.time() < end, f"the {title} window did not open"
        time.sleep(0.2)
    time.sleep(1)
    parts = {}

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def look(handle, _):
        name = ctypes.create_unicode_buffer(100)
        user.GetClassNameW(ctypes.c_void_p(handle), name, 100)
        parts[name.value, user.GetDlgCtrlID(ctypes.c_void_p(handle))] = handle
        return True
    user.EnumChildWindows(ctypes.c_void_p(window), look, None)
    if text:
        assert ("Edit", box) in parts, sorted(parts)
        user.SendMessageW(parts["Edit", box], 0x000C, None, text)  # set the text
        time.sleep(0.5)
    user.SendMessageW(parts["Button", 1], 0x00F5, None, None)  # press the button


class Pc:
    """One PC with the app: its own settings, its own debugging port."""

    def __init__(self, play, name, port):
        self.play, self.name, self.port = play, name, port
        self.settings = Path(tempfile.mkdtemp(prefix=name))

    def start(self):
        env = os.environ | {"TAGGING_SETTINGS_DIR": str(self.settings), "TAGGING_DEBUG_PORT": str(self.port)}
        began = time.time()
        self.process = subprocess.Popen([EXE], env=env)
        while True:
            try:
                self.browser = self.play.chromium.connect_over_cdp(f"http://127.0.0.1:{self.port}", timeout=2000)
                self.page = self.find("index.html")
                break
            except Exception:
                assert time.time() - began < 90 and self.process.poll() is None, f"{self.name}: no window.\n{self.log()}"
                time.sleep(0.3)
        self.page.wait_for_selector("h1", timeout=60_000)
        print(f"{self.name}: window ready after {time.time() - began:.1f} s. Started {time.strftime('%H:%M:%S', time.localtime(began))}; its log says:\n{self.log()}", flush=True)

    def find(self, part):
        return next(p for c in self.browser.contexts for p in c.pages if part in p.url)

    def log(self):
        path = self.settings / "Month-end tagging" / "log.txt"
        return path.read_text("utf-8") if path.exists() else "(no log)"

    def shot(self, name, page=None):
        global shot_no
        shot_no += 1
        (page or self.page).screenshot(path=SHOTS / f"{shot_no:02}-{name}.png")

    def close(self):
        """Press the X of the main window and wait until the app has really ended."""
        began = time.time()
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def look(handle, _):
            title = ctypes.create_unicode_buffer(200)
            ctypes.windll.user32.GetWindowTextW(handle, title, 200)
            if title.value == "Month-end tagging" and ctypes.windll.user32.IsWindowVisible(handle):
                found.append(handle)
            return True
        ctypes.windll.user32.EnumWindows(look, None)
        for handle in found:
            ctypes.windll.user32.PostMessageW(handle, 0x0010, 0, 0)
        self.process.wait(30)
        print(f"{self.name}: closed after {time.time() - began:.1f} s", flush=True)


def load_master(page, tab, name):
    page.get_by_role("button", name=tab, exact=True).click()
    page.get_by_role("button", name="Load Excel").click()
    page.locator("dialog input[type=file]").set_input_files(SAMPLE / name)
    page.locator("dialog").get_by_role("button", name="Load file").click()
    page.locator("dialog").wait_for(state="detached")
    page.wait_for_timeout(500)


def nav(page, name):
    page.locator("nav a", has_text=name).click()
    page.wait_for_timeout(500)


def main(play):
    ana = Pc(play, "Ana", 9333)
    ana.start()
    page = ana.page
    assert "Where should the data be kept?" in page.inner_text("h1")
    ana.shot("first-start")

    # Choose the folder in Windows' own window, by typing the network path.
    page.get_by_role("button", name="Choose the folder").click(no_wait_after=True)
    time.sleep(3)
    desktop("choose-folder")
    answer("Select Folder", str(SHARE), 1152)
    page.wait_for_selector("nav a", state="visible", timeout=60_000)
    remembered = json.loads((ana.settings / "Month-end tagging" / "settings.json").read_text())["folder"]
    print("folder chosen in the window:", remembered, flush=True)
    assert Path(remembered) == SHARE and (SHARE / "tagging.db").exists()

    nav(page, "Masters")
    load_master(page, "Mapping", "Mapping.xlsx")
    load_master(page, "Starts", "Starts.xlsx")
    ana.shot("starts-master")
    page.get_by_role("button", name="Nominals", exact=True).click()
    page.get_by_label("Nominal to add").fill("40900")
    page.locator("form").get_by_role("button", name="Flown", exact=True).click()
    page.locator("form").get_by_role("button", name="Add", exact=True).click()
    page.get_by_text("added to the Flown list").first.wait_for()
    load_master(page, "Nominals", "Nominals.xlsx")
    ana.shot("nominals-master")

    nav(page, "Upload")
    page.get_by_role("button", name="Past tagged data").click()
    page.get_by_text("Choose tagged Flown files").wait_for()
    for n, file in enumerate(("Flown", "BS")):
        began = time.time()
        page.locator(".drop input").nth(n).set_input_files(next(SAMPLE.glob(f"Past {file}*.xlsx")))
        page.get_by_role("button", name="Add 3 months").click()
        page.locator(".past-file .note.good").nth(n).wait_for()
        print(f"past {file}: three months checked and added in {time.time() - began:.1f} s", flush=True)
    ana.shot("past-data")
    page.get_by_role("button", name="Compare with the system").first.click()
    page.get_by_role("button", name="Compare", exact=True).click()
    page.locator(".tile").first.wait_for()
    print("compare:", " | ".join(" ".join(t.split()) for t in page.locator(".tile").all_inner_texts()), flush=True)
    ana.shot("compare")

    nav(page, "Upload")
    page.get_by_text("Choose the Flown file").wait_for()
    page.get_by_label("Year", exact=True).select_option("2026")
    page.get_by_label("Month", exact=True).select_option("10")
    for n, file in enumerate(("Flown", "BS")):
        began = time.time()
        page.locator(".drop input").first.set_input_files(SAMPLE / f"{file} 2026-10.xlsx")
        page.get_by_role("button", name="Import").click()
        page.get_by_text("lines saved for Oct 2026").nth(n).wait_for()
        print(f"{file}: checked and imported on the share in {time.time() - began:.1f} s", flush=True)
        card = page.locator(f"section[data-file={file.lower()}]")
        card.get_by_role("button", name="Run auto tag").click()
        began = time.time()
        page.locator("dialog").get_by_role("button", name="Run auto tag").click()
        page.get_by_text("got a tag").first.wait_for()
        print(f"{file}: steps run on the share in {time.time() - began:.1f} s:", " | ".join(page.locator("dialog .facts").inner_text().split("\n")), flush=True)
        if n == 0:
            ana.shot("auto-tagged")
        page.locator("dialog").get_by_role("button", name="Close").click()
    ana.shot("uploaded")

    nav(page, "Tag lines")
    page.get_by_role("button", name="Flown", exact=True).click()
    page.get_by_role("button", name="Groups", exact=True).click()
    page.get_by_label("Select the group").first.check()
    page.locator(".tagbar input").first.fill("Interline")
    began = time.time()
    page.locator(".tagbar button.primary").click()
    page.get_by_text("lines tagged.").first.wait_for()
    print(f"tagging a group on the share took {time.time() - began:.1f} s", flush=True)
    page.wait_for_timeout(800)
    page.get_by_role("button", name="Lines", exact=True).click()
    page.wait_for_selector(".clickable tbody tr")
    ana.shot("tag-lines")

    page.get_by_role("button", name="Search lines").first.click()
    time.sleep(3)
    # It is a window of its own, out of reach from here, so use the keyboard: search, then press the first "Use".
    keys("Search lines", "interline")
    time.sleep(1.5)
    desktop("two-windows")
    keys("Search lines", "{TAB}", "{TAB}", "{TAB}", "{TAB}", "{ENTER}")  # past All columns, Lines and Groups
    page.get_by_text("Tags ready").first.wait_for()
    page.locator(".clickable tbody tr input").first.check()
    print("tag handed over by the search window:", page.locator(".tagbar input").first.input_value(), flush=True)
    assert page.locator(".tagbar input").first.input_value() == "Interline"

    nav(page, "Auto tagging")
    page.get_by_role("button", name="Add a step").click()
    page.get_by_label("Name", exact=True).fill("Small fees")
    page.get_by_role("button", name="Save step").click()
    page.locator(".condition input").first.fill("fee")
    page.get_by_role("button", name="Add a condition").click()
    page.locator(".condition select").nth(2).select_option("c_accounted_value_sum")
    page.locator(".condition select").nth(3).select_option("less")
    page.locator(".condition input").nth(1).fill("1000")
    page.locator("dialog label.field input").last.fill("Small fee")
    page.locator(".fits b").wait_for()
    print("case fits:", page.locator(".fits").inner_text(), flush=True)
    page.get_by_role("button", name="Save case").click()
    page.locator(".case").first.wait_for()
    ana.shot("conditions")

    nav(page, "Overview")
    page.get_by_role("button", name="Save to Excel").first.click(no_wait_after=True)
    time.sleep(2)
    desktop("save-as")
    answer("Save As")
    toast = page.get_by_text("Saved to").first
    toast.wait_for(timeout=30_000)
    saved = Path(toast.inner_text().removeprefix("Saved to "))
    print("saved with Save as:", saved, f"{saved.stat().st_size / 1e6:.1f} MB", flush=True)
    assert saved.stat().st_size > 50_000
    ana.shot("overview")

    # A colleague on another PC, while Ana still has it open.
    ben = Pc(play, "Ben", 9334)
    (ben.settings / "Month-end tagging").mkdir()
    (ben.settings / "Month-end tagging" / "settings.json").write_text(json.dumps({"folder": str(SHARE)}))
    ben.start()
    ben.page.get_by_text("already open by").first.wait_for()
    ben.shot("in-use")
    print("Ben sees:", ben.page.locator(".note.bad").inner_text(), flush=True)

    ben.process.kill()  # the same window title as Ana's, so end this one the hard way
    subprocess.run(["taskkill", "/f", "/t", "/pid", str(ben.process.pid)], capture_output=True)
    ana.close()
    assert not (SHARE / "in_use_by.json").exists()

    ana.start()
    ana.page.wait_for_selector(".left-to-do")
    print("after starting again:", ana.page.locator(".left-to-do").all_inner_texts(), flush=True)
    nav(ana.page, "Settings")
    ana.page.get_by_role("button", name="Data folder", exact=True).click()
    ana.shot("settings")
    ana.close()
    print("log:\n" + ana.log())
    assert "Traceback" not in ana.log()


with sync_playwright() as play:
    try:
        main(play)
    except BaseException:
        desktop("failed")
        raise
