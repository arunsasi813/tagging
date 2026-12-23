"""Start the app: python -m app"""
import os
import threading
import webbrowser

import uvicorn

from .db import data_dir

port = int(os.environ.get("TAGGING_PORT", "8420"))
url = f"http://localhost:{port}"
print(f"\n  Month-end tagging is running at {url}\n  Data folder: {data_dir()}\n  Close this window to stop it.\n", flush=True)
if not os.environ.get("TAGGING_NO_BROWSER"):
    threading.Timer(1.5, webbrowser.open, [url]).start()
uvicorn.run("app.main:app", host="127.0.0.1", port=port, log_level="warning")
