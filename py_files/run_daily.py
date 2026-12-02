"""
Headless daily run: fetch today's Clarity data, store it and analyse it, with no window.

Built for Windows Task Scheduler (or cron). It uses the same pipeline functions and the
same saved settings as the app, so the app simply opens on up-to-date data.

    python run_daily.py

Everything it prints is also written to daily_run.log next to this file.
Exit codes: 0 = finished, 1 = nothing was fetched from Clarity, 2 = no API token,
3 = an unexpected error.
"""

import os

# Must be set before matplotlib loads: the pipeline ends by opening a chart window,
# which would wait for someone to close it. This makes it save the PNG and carry on.
os.environ["MPLBACKEND"] = "Agg"

import importlib  # noqa: E402
import importlib.util  # noqa: E402
import json  # noqa: E402
import sys  # noqa: E402
import traceback  # noqa: E402
from datetime import datetime  # noqa: E402

APP_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(APP_DIR)  # the pipeline uses relative paths (token.txt, data_raw.csv ...)
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

LOG_FILE = os.path.join(APP_DIR, "daily_run.log")
# Works for either naming of the project; the first one found is used.
PIPELINE_MODULES = ("genefirst_pipeline", "clarity_pipeline")
SETTINGS_FILES = ("genefirst_app_settings.json", "clarity_app_settings.json")


class Tee:
    """Writes to the console (when there is one) and to the log file."""

    def __init__(self, stream):
        self.stream = stream
        self.file = open(LOG_FILE, "a", encoding="utf-8")
        self.buf = ""

    def write(self, text):
        if self.stream:
            self.stream.write(text)
        self.buf += text
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self.file.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {line}\n")
        self.file.flush()
        return len(text)

    def flush(self):
        if self.stream:
            self.stream.flush()


def load_settings():
    for name in SETTINGS_FILES:
        path = os.path.join(APP_DIR, name)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
    return {}


def find_pipeline():
    for name in PIPELINE_MODULES:
        if importlib.util.find_spec(name) is not None:
            return importlib.import_module(name)
    raise ImportError(f"Could not find {' or '.join(m + '.py' for m in PIPELINE_MODULES)} next to run_daily.py")


def main():
    saved = load_settings()
    backend = find_pipeline()

    raw_csv = saved.get("raw_csv", "data_raw.csv")
    processed_csv = saved.get("processed_csv", "data_processed.csv")
    heatmap_png = saved.get("heatmap_png", "url_heatmap.png")
    dims = [d.strip() for d in saved.get("dimensions", "Url, Device").split(",") if d.strip()] or ["Url", "Device"]
    thresholds = dict(backend.DEFAULT_THRESHOLDS)
    thresholds.update({k: v for k, v in saved.get("thresholds", {}).items() if k in thresholds})

    print("[RUN] Daily run started")
    print("[1/2] Starting API Data Extraction...")
    try:
        token = backend.load_clarity_token()
    except ValueError as exc:
        print(f"[ERROR] {exc}")
        return 2

    fetched = False
    raw_json = backend.fetch_clarity_data(api_token=token, dimensions=dims)
    if raw_json:
        parsed_rows = backend.parse_clarity_payload(raw_json, dims)
        if parsed_rows:
            backend.append_to_csv(raw_csv, parsed_rows)
            fetched = True
            print(f"[SUCCESS] Ingested {len(parsed_rows)} rows into {raw_csv}")
        else:
            print("[INFO] Request succeeded, but no target metrics were found in payload.")

    print("[2/2] Starting Data Analysis & Visualization...")
    backend.process_and_generate_heatmap(
        raw_store_path=raw_csv,
        processed_store_path=processed_csv,
        output_image=heatmap_png,
        thresholds=thresholds,
    )
    print("[RUN] Daily run finished" + ("" if fetched else " (no new data fetched)"))
    return 0 if fetched else 1


if __name__ == "__main__":
    sys.stdout = Tee(sys.__stdout__)
    sys.stderr = sys.stdout
    try:
        code = main()
    except Exception:
        traceback.print_exc()
        code = 3
    sys.exit(code)
