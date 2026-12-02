"""
Unified Clarity Analytics Pipeline: Fetch, Clean, Store & Plot
Features:
- Automated rate limit retries
- Dynamic key parsing for actual numeric counts.
- Enforced CSV schema to prevent column drift.
- Multi-metric threshold flagging.
- Exports PNG and opens an interactive window on execution.
"""

import csv
from datetime import date
import os
import matplotlib.pyplot as plt
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
import seaborn as sns
from urllib3.util.retry import Retry

# Target metrics to capture
METRICS_FOR_ANALYSIS = [
    "RageClickCount",
    "DeadClickCount",
    "ExcessiveScroll",
    "ScrollDepth",
]

# Standardized storage schema to prevent CSV column drifting
# "sessions" is how many sessions the value is based on; scroll depth is weighted by it.
# Rows stored before this column existed simply have it blank.
CSV_SCHEMA = ["date", "metric", "url", "device", "value", "sessions"]

DEFAULT_THRESHOLDS = {
    "deadclick": 10,
    "rageclick": 3,
    "excessivescroll": 15
}


def _normalize(name: str) -> str:
    """
    Normalize metric names for fuzzy string matching.
    """
    return "".join(ch for ch in str(name).lower() if ch.isalnum())


_NORMALIZED_TARGETS = {_normalize(m) for m in METRICS_FOR_ANALYSIS}

# The field to read from each API entry for each metric (matched case-insensitively).
# Without this the first non-dimension field was used, which can be a total that is
# shared by every metric. Each run prints which field was actually used, so a wrong
# name here is easy to spot; if the field is missing, the first non-dimension field is
# used as before.
PREFERRED_VALUE_FIELDS = {
    "rageclickcount": "subTotal",
    "deadclickcount": "subTotal",
    "excessivescroll": "subTotal",
    "scrolldepth": "averageScrollDepth",
}

# Scroll depth is a percentage, so it is averaged (session-weighted). The click and scroll-event
# metrics are the number of sessions affected, and are summed.
_SCROLL_DEPTH = "scrolldepth"


def _entry_key(entry: dict):
    """(url, device) of an API entry, as stored in the CSV."""
    return (entry.get("Url", entry.get("url", "unknown")),
            entry.get("Device", entry.get("device", "all")))


def _entry_sessions(entry: dict):
    """The entry's session count (Clarity's 'sessionsCount'), or blank if it has none."""
    for key, val in entry.items():
        if key.lower() == "sessionscount":
            return val
    return ""


def load_clarity_token(env_var="CLARITY_API_TOKEN", file_path="token.txt") -> str:
    """
    Loads API token safely without interactive halts.
    """
    env_value = os.getenv(env_var)
    if env_value:
        return env_value
    if os.path.exists(file_path):
        with open(file_path, "r", encoding="utf-8") as f:
            return f.read().strip()
    raise ValueError(
        f"Missing API Token. Set {env_var} environment variable or populate {file_path}"
    )


def fetch_clarity_data(api_token: str, dimensions: list[str]) -> list[dict]:
    """
    Fetches raw live insight records with rate-limit retries
    """
    url = "https://www.clarity.ms/export-data/api/v1/project-live-insights"
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    params: dict[str, str | int] = {"numOfDays": 1}
    for i, dim in enumerate(dimensions[:3], start=1):
        params[f"dimension{i}"] = str(dim)

    # Mount session with automatic retries on api limit errors.
    session = requests.Session()
    retries = Retry(
        total=4,
        backoff_factor=3,  # Wait 3s, 6s, 12s, 24s between retries
        status_forcelist=[429, 500, 502, 503, 504],
        raise_on_status=False
    )
    session.mount("https://", HTTPAdapter(max_retries=retries))

    try:
        response = session.get(url, headers=headers, params=params, timeout=(5, 30))
        if response.status_code == 429:
            print(
                "[ERROR] Rate limit exceeded despite retries. " \
                "Please wait atleast 15 minutes before running again."
            )
            return []
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as e:
        print(f"[ERROR] API Request failed: {e}")
        return []


def parse_clarity_payload(raw_data: list, dimensions: list[str]) -> list[dict]:
    """
    Normalizes nested API responses into flat rows, dynamically extracting numeric counts.
    """
    today_str = date.today().isoformat()
    parsed_rows = []
    dim_lower = [d.lower() for d in dimensions]

    # ScrollDepth entries carry no session count of their own, so the sessions for each
    # page + device are taken from the other metric blocks (used to weight scroll depth).
    page_sessions = {}
    for block in raw_data:
        name = block.get("metricName")
        if _normalize(name) in _NORMALIZED_TARGETS and _normalize(name) != _SCROLL_DEPTH:
            for entry in block.get("information", []):
                count = _entry_sessions(entry)
                if count != "":
                    page_sessions.setdefault(_entry_key(entry), count)

    for metric_block in raw_data:
        metric_name = metric_block.get("metricName")
        if _normalize(metric_name) not in _NORMALIZED_TARGETS:
            continue

        preferred = PREFERRED_VALUE_FIELDS.get(_normalize(metric_name), "")
        reported = False

        for entry in metric_block.get("information", []):
            # Dynamically grab the numerical value by filtering out dimension keys
            value_fields = {k: v for k, v in entry.items() if k.lower() not in dim_lower}
            # Prefer the metric's own field; fall back to the first non-dimension field
            chosen = next((k for k in value_fields if k.lower() == preferred.lower()), None)
            matched = chosen is not None
            if chosen is None and value_fields:
                chosen = next(iter(value_fields))
            actual_value = value_fields[chosen] if chosen is not None else 0

            if not reported:
                reported = True
                if matched:
                    print(f"[INFO] {metric_name}: reading '{chosen}'")
                else:
                    print(
                        f"[WARNING] {metric_name}: field '{preferred}' not found "
                        f"(entry has: {', '.join(entry.keys())}); using '{chosen}'"
                    )

            row = {
                "date": today_str,
                "metric": metric_name,
                "url": entry.get("Url", entry.get("url", "unknown")),
                "device": entry.get("Device", entry.get("device", "all")),
                "value": actual_value,
                "sessions": _entry_sessions(entry) if _entry_sessions(entry) != ""
                            else page_sessions.get(_entry_key(entry), ""),
            }
            parsed_rows.append(row)

    return parsed_rows


def append_to_csv(store_path: str, rows: list[dict]):
    """
    Saves records using a strictly enforced schema. Rows already stored for today
    are replaced, so running the pipeline several times a day does not store (and
    later add up) the same activity twice. Earlier days are kept as they are.
    """
    if not rows:
        return

    today_str = date.today().isoformat()
    kept = []
    if os.path.exists(store_path):
        with open(store_path, "r", newline="", encoding="utf-8") as f:
            kept = [r for r in csv.DictReader(f) if r.get("date") != today_str]

    # Write to a temporary file first so a crash can never leave a half-written store
    tmp_path = store_path + ".tmp"
    with open(tmp_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_SCHEMA, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(kept + rows)
    os.replace(tmp_path, store_path)


def process_and_generate_heatmap(
        raw_store_path: str,
        processed_store_path: str,
        output_image: str,
        thresholds: dict | None = None):
    """
    Reads CSV, evaluates thresholds, exports matrix, saves PNG, and open interactive plot."
    """
    if thresholds is None:
        thresholds = DEFAULT_THRESHOLDS
    if not os.path.exists(raw_store_path):
        print(f"[WARNING] File {raw_store_path} not found. Skipping analysis.")
        return

    data = pd.read_csv(raw_store_path)
    if data.empty:
        print("[WARNING] CSV file is empty. Skipping analysis.")
        return

    # 1. Standardize column names and values
    data.columns = [c.lower() for c in data.columns]
    data["value"] = pd.to_numeric(data["value"], errors="coerce").fillna(0)

    # 2. Date filtering (last 30 days)
    if "date" in data.columns:
        data["date"] = pd.to_datetime(data["date"], errors="coerce")
        thirty_days_ago = pd.Timestamp.now() - pd.Timedelta(days=30)
        data = data[data["date"] >= thirty_days_ago]

    # 3. Pivot metrics by URL (counts are summed; scroll depth is a percentage, so averaged)
    is_scroll = data["metric"].map(_normalize) == _SCROLL_DEPTH
    counts = data[~is_scroll].pivot_table(
        index="url",
        columns="metric",
        values="value",
        aggfunc="sum"
    )
    # Scroll depth is averaged per URL, weighted by the sessions behind each value (as Clarity
    # does), so a page with 1 session no longer counts the same as one with 6. Rows with no
    # session count get a weight of 1, which keeps older stored data working.
    scroll_rows = data[is_scroll].copy()
    if scroll_rows.empty:
        scroll = pd.DataFrame()
    else:
        sessions = pd.to_numeric(scroll_rows["sessions"], errors="coerce") \
            if "sessions" in scroll_rows.columns else pd.Series(0, index=scroll_rows.index)
        scroll_rows["weight"] = sessions.where(sessions > 0, 1).fillna(1)
        scroll_rows["weighted"] = scroll_rows["value"] * scroll_rows["weight"]
        grouped = scroll_rows.groupby(["url", "metric"])
        scroll = (grouped["weighted"].sum() / grouped["weight"].sum()).unstack("metric")
    matrix = counts.join(scroll, how="outer").fillna(0)

    if matrix.empty:
        print("[WARNING] Pivoted matrix produced no data. Skipping plot.")
        return

    # 4. Multi-Metric Threshold Flagging
    flag_columns = []
    for metric_key, limit in thresholds.items():
        matching_col = next((c for c in matrix.columns if metric_key in c.lower()), None)
        if matching_col:
            flag_col_name = f"flag_{metric_key}"
            matrix[flag_col_name] = matrix[matching_col] >= limit
            flag_columns.append(flag_col_name)

    if flag_columns:
        matrix["is_high_friction"] = matrix[flag_columns].any(axis=1)
    else:
        matrix["is_high_friction"] = False

    # Save analytical matrix
    matrix.to_csv(processed_store_path)
    print(f"[SUCCESS] Saved processed analytics to {processed_store_path}")

    # 5. Multi-Metric Visualization
    metric_cols = [
        c for c in matrix.columns if not c.startswith("flag_") and c != "is_high_friction"
    ]
    # Scroll depth is a percentage, not an event count, so it is left out of the
    # friction total and this chart (the app shows it on its own scroll depth tab)
    friction_cols = [c for c in metric_cols if _normalize(c) != _SCROLL_DEPTH]
    if not friction_cols:
        print("[WARNING] No click or scroll-event metrics found. Skipping plot.")
        return
    matrix["total_friction"] = matrix[friction_cols].sum(axis=1)
    top_pages = matrix.sort_values(by="total_friction", ascending=False).head(12)

    # Prepare long-format data for grouped Seaborn bar plot
    plot_df = top_pages.reset_index().melt(
        id_vars=["url", "is_high_friction"],
        value_vars=friction_cols,
        var_name="Metric",
        value_name="Count"
    )

    plt.figure(figsize=(12, 7))
    sns.barplot(
        data=plot_df,
        y="url",
        x="Count",
        hue="Metric",
        palette="viridis"
    )

    plt.title("Top Friction Pages Across All Metrics (Flagged Pages Included)")
    plt.xlabel("Total Sessions Affected")
    plt.ylabel("URL Path")
    plt.legend(title="Metric Name", loc="lower right")
    plt.tight_layout()
    # Save PNG file
    plt.savefig(output_image, dpi=150)
    print(f"[SUCCESS] Multi-metric visualization saved to {output_image}")
    # Open interactive figure window on screen
    plt.show()
    # Clear figure memory after window is closed
    plt.close()


def main():
    """
    Function calling section
    """
    raw_csv = "data_raw.csv"
    processed_csv = "data_processed.csv"
    heatmap_png = "url_heatmap.png"
    dimensions = ["Url", "Device"]

    #Extraction
    print("[1/2] Starting API Data Extraction...")
    token = load_clarity_token()
    raw_json = fetch_clarity_data(api_token=token, dimensions=dimensions)
    if raw_json:
        parsed_rows = parse_clarity_payload(raw_json, dimensions)
        if parsed_rows:
            append_to_csv(raw_csv, parsed_rows)
            print(f"[SUCCESS] Ingested {len(parsed_rows)} rows into {raw_csv}")
        else:
            print("[INFO] Request succeeded, but no target metrics were found in payload.")

    #Cleaning & Plotting
    print("[2/2] Starting Data Analysis & Visualization...")
    process_and_generate_heatmap(
        raw_store_path=raw_csv,
        processed_store_path=processed_csv,
        output_image=heatmap_png
    )


if __name__ == "__main__":
    main()