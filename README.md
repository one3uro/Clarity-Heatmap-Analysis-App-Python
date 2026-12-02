# Clarity Heatmap Analysis App Python

The Clarity Heatmap Analysis App is a Windows desktop application and data pipeline for analysing Microsoft Clarity project data. It retrieves the latest page-level friction metrics, stores historical records in CSV files, calculates configurable friction thresholds, and presents the results in interactive charts and tables.

The application is designed for the GeneFirst website workflow, but it can be used with any Microsoft Clarity project that exposes the supported metrics.

## What the Application Does

- Fetches the latest one-day Microsoft Clarity live-insights data.
- Supports URL and device dimensions, plus a third optional dimension.
- Stores raw records and a processed analytics matrix.
- Analyses rage clicks, dead clicks, excessive scroll, and scroll depth.
- Applies configurable thresholds to identify high-friction pages.
- Displays overview KPIs, trends, device comparisons, page rankings, and raw data.
- Automatically exports charts and lets users save chart images.
- Supports manual, automatic-on-startup, and Windows scheduled daily runs.

## Python Source Files

| File | Summary |
| --- | --- |
| [clarity_app.py](./py_files/clarity_app.py) | Main Tkinter desktop application. Provides the dashboard, navigation, charts, settings, data tables, automatic fetching, and Windows Task Scheduler integration. |
| [clarity_pipeline.py](./py_files/clarity_pipeline.py) | Shared data pipeline used by the desktop app and command-line entry point. Handles API requests, response parsing, CSV storage, metric calculations, threshold flags, and chart generation. |
| [run_daily.py](./py_files/run_daily.py) | Standalone headless daily runner for Windows Task Scheduler or other schedulers. It uses saved settings, writes a timestamped log, and does not open the desktop window. |

## Supported Metrics

The pipeline expects these Microsoft Clarity metric names:

| Metric | Analysis |
| --- | --- |
| `RageClickCount` | Session count associated with repeated or rapid clicking. |
| `DeadClickCount` | Session count associated with clicks on elements that do not respond as expected. |
| `ExcessiveScroll` | Session count associated with unusually frequent or extensive scrolling. |
| `ScrollDepth` | Session-weighted average percentage of page depth reached. |

The click and scroll-event metrics are summed by page and device. Scroll depth is calculated as a session-weighted average so pages with more Clarity sessions have an appropriately larger influence.

## Project Structure

```text
Clarity Heatmap Analysis App Python/
|-- README.md
|-- LICENSE
|-- py_files/
|   |-- clarity_app.py
|   |-- clarity_pipeline.py
|   `-- run_daily.py
|-- data_raw.csv             # Created after the first successful fetch
|-- data_processed.csv       # Created during analysis
|-- url_heatmap.png          # Pipeline friction chart
|-- clarity_app_settings.json
|-- token.txt                # Optional local API token
`-- daily_run.log            # Created by the daily headless runner
```

The CSV and image names above are defaults. They can be changed in the application Settings page or through the saved settings JSON.

## Requirements

- Windows 10 or later is recommended.
- Python 3.10 or later.
- A Microsoft Clarity project with API access.
- A valid Clarity API export token.

The application uses these Python packages:

- `pandas`
- `numpy`
- `matplotlib`
- `seaborn`
- `requests`
- `tkinter`, which is included with many standard Windows Python installations

Install the required third-party packages from the project directory:

```powershell
python -m pip install pandas numpy matplotlib seaborn requests
```

If `tkinter` is unavailable, install or repair Python with the Tkinter option enabled.

## Standalone Executable Recommendation

For normal use and distribution, it is recommended to export the desktop application ([clarity_app.py](./py_files/clarity_app.py)) as a Windows executable first. The exported application is the full standalone package and includes the desktop interface, data pipeline, charting, settings, automatic fetches, and Windows daily scheduling.

Use the app executable rather than exporting [clarity_pipeline.py](./py_files/clarity_pipeline.py) or [run_daily.py](./py_files/run_daily.py) separately as the primary installation. The standalone app can run interactively and also use its built-in `--daily` headless mode for scheduled Task Scheduler runs. Keep separate pipeline or runner executables only for specialised command-line or server deployments.

After exporting the app, users do not need to install Python or the Python packages listed in this README to use the executable. Python dependencies must still be available when building the executable.

## API Token Setup

The application resolves the API token in the following order:

1. A token entered in the Settings page for the current run.
2. The `CLARITY_API_TOKEN` environment variable.
3. A `token.txt` file in the application directory.

The token is never written to `clarity_app_settings.json`. If `token.txt` is used, keep the file private and do not commit it to source control.

From PowerShell, set an environment variable for the current session:

```powershell
$env:CLARITY_API_TOKEN = "your-token-here"
```

To set it permanently for the Windows user account:

```powershell
[Environment]::SetEnvironmentVariable("CLARITY_API_TOKEN", "your-token-here", "User")
```

Alternatively, create `py_files\token.txt` containing only the token.

## Installation and First Run

1. Open PowerShell in the project directory.
2. Install the Python packages listed above.
3. Configure a Clarity API token using one of the methods described in API Token Setup.
4. Start the desktop application:

```powershell
python -m py_files.clarity_app
```

On the first run:

1. Open **Settings**.
2. Confirm or change the raw CSV, processed CSV, and PNG paths.
3. Confirm the dimensions. The default is `Url, Device`.
4. Review the friction thresholds.
5. Save the settings.
6. Return to **Overview** or press **Run pipeline**.

The application will fetch live Clarity data, parse it into a raw CSV record set, calculate the processed matrix, and export a chart.

## Desktop Application

### Overview

The Overview page provides a summary of the last 30 days:

- Percentage of pages currently at or above threshold.
- Rage-click session totals.
- Dead-click session totals.
- Excessive-scroll session totals.
- Session-weighted average scroll depth.
- A ranked list of pages with the most friction.
- Timestamped pipeline activity.

### Friction Metrics

The Friction Metrics page includes page, trend, device, and exported pipeline-report views. Page-level records can be filtered by date window and device.

Rage clicks, dead clicks, and excessive scroll can be shown or hidden individually using the metric chips.

### Scroll Depth

The Scroll Depth page shows session-weighted average scroll depth by page, device, and day. A custom shallow-depth threshold can be used to highlight pages that remain below the desired percentage.

### Data

The Data page switches between:

- The processed matrix, including threshold flags and high-friction status.
- The raw records used by the charts.

Data can be searched and sorted. The table is limited to the first 4,000 displayed rows for responsiveness.

### Settings

The Settings page controls:

- Raw CSV location.
- Processed CSV location.
- Exported PNG location.
- Clarity request dimensions.
- Dead-click, rage-click, and excessive-scroll thresholds.
- Automatic fetch on application startup.
- Windows daily scheduling.
- The local API token.

## Running the Pipeline

### Desktop Run

Press **Run pipeline** in the application header. The run executes on a worker thread so the interface remains responsive.

The app offers three run modes:

- **Run pipeline:** Fetches data, then analyses and visualises it.
- **Fetch only:** Retrieves and stores Clarity data without re-analysing.
- **Re-analyse:** Processes existing CSV data without making an API request.

For keyboard navigation, the app supports:

- `Ctrl+R` for Run pipeline.
- `Ctrl+1` through `Ctrl+5` for the five main pages.

### Command-Line Pipeline

Run the pipeline directly:

```powershell
python -m py_files.clarity_pipeline
```

This fetches one day of Clarity data, writes `data_raw.csv`, writes `data_processed.csv`, exports `url_heatmap.png`, and opens a chart window.

### Headless Daily Run

Run the standalone headless process once:

```powershell
python -m py_files.run_daily
```

Or run the same daily mode through the desktop module:

```powershell
python -m py_files.clarity_app --daily
```

The headless run:

- Reads `clarity_app_settings.json`.
- Uses the saved raw CSV, processed CSV, heatmap, dimensions, and thresholds.
- Loads the API token from `CLARITY_API_TOKEN` or `token.txt`.
- Replaces only today's raw records so repeated runs do not double-count them.
- Always attempts analysis, even when no new records are fetched.
- Writes console output and timestamped messages to `daily_run.log`.
- Does not open a Tkinter window or a Matplotlib window.

The standalone runner uses these exit codes:

| Code | Meaning |
| --- | --- |
| `0` | Run completed and new data was fetched. |
| `1` | Run completed, but no new Clarity data was fetched. |
| `2` | No API token was configured. |
| `3` | An unexpected error occurred. |

## Windows Task Scheduler

The application can create a Windows Task Scheduler task for a selected time.

1. Open **Settings**.
2. Enable **Also fetch every day at**.
3. Enter a 24-hour time such as `09:00`.
4. Press **Save settings**.

The task runs the application in daily/headless mode. The computer must be on at the scheduled time. Windows may run it shortly after wake-up when the machine missed the original time.

The task name is generated from the pipeline module name and is maintained through `schtasks.exe`. The task is removed when daily scheduling is disabled in Settings.

If the application is moved to a new location, the Settings page refreshes the registered task path automatically when the app is opened.

## Data Storage

### Raw CSV

The default raw file is `data_raw.csv`. It uses a fixed schema:

```text
date,metric,url,device,value,sessions
```

Each fetch for the current date replaces existing rows for that date before appending the new records. Earlier dates are preserved.

CSV updates are written to a temporary file and atomically replaced, reducing the risk of losing the complete file when an interruption occurs.

### Processed CSV

The default processed file is `data_processed.csv`. It is a URL-by-metric matrix for the most recent 30 days and includes:

- Individual metric totals.
- Threshold flag columns.
- An `is_high_friction` flag.
- A `total_friction` value for click and scroll-event metrics.

Scroll depth is excluded from the friction total and standalone scroll-depth chart.

### Exported Chart

The pipeline exports `url_heatmap.png` by default. The desktop app can display this exported chart and the user can export other in-app chart views as PNG files.

## API Request Behaviour

The Microsoft Clarity live-insights endpoint is called with `numOfDays=1` and up to three dimensions. The default dimensions are:

```text
Url
Device
```

The pipeline:

- Adds HTTP retries for 429 and server error responses.
- Uses a timeout for connections and responses.
- Reads preferred numeric fields for each metric.
- Falls back to the first non-dimension numeric field when a preferred field is missing.
- Skips records that do not match the supported metric names.
- Prints field-selection warnings to help identify unexpected API payload structures.

An app setting or API response should not be modified manually unless its format and purpose are understood.

## Settings File

The desktop app saves settings in `clarity_app_settings.json` in the application directory. The file includes:

```json
{
  "raw_csv": "data_raw.csv",
  "processed_csv": "data_processed.csv",
  "heatmap_png": "url_heatmap.png",
  "dimensions": "Url, Device",
  "thresholds": {
    "deadclick": 10,
    "rageclick": 3,
    "excessivescroll": 15
  },
  "auto_fetch": true,
  "sched": false,
  "sched_time": "09:00"
}
```

Default threshold values are applied if a saved threshold is missing or invalid.

## Troubleshooting

### No API Token

Confirm one of the following:

- The token field contains a value.
- `CLARITY_API_TOKEN` is set in the current PowerShell or Windows environment.
- `py_files\token.txt` exists and contains the token.

### No Data Received

Check that:

- The Clarity API token is valid.
- The project ID associated with the token is correct.
- The network can reach `www.clarity.ms`.
- Clarity has returned data for the requested day and dimensions.
- The API rate limit has not been exceeded.

The pipeline retries server and rate-limit conditions. An HTTP 429 response can still occur after retries.

### No Data or Charts in the App

Open **Data** and confirm that the configured raw CSV exists and contains records. Use **Re-analyse** to regenerate processed data and charts from an existing raw CSV.

### Tkinter or Matplotlib Errors

Verify the Python installation and package installation:

```powershell
python -m pip show pandas numpy matplotlib seaborn requests
python -m pip check
```

If Tkinter is missing, reinstall or repair Python and enable the Tk/Tcl component.

### Daily Run Log

Check `py_files\daily_run.log` for headless-run output and errors. The standalone runner also reports exit codes through Task Scheduler or PowerShell.

## Development Notes

- Relative file names are resolved from `py_files` when the modules run.
- The desktop app does not write directly to raw or processed CSV files; CSV writes are performed by [clarity_pipeline.py](./py_files/clarity_pipeline.py).
- The app reads raw and processed CSV files through `DataStore`, with caching based on file modification time.
- Full, fetch-only, and re-analysis operations run on a background thread.
- Matplotlib is patched to suppress interactive windows while the desktop pipeline is running.
- The daily schedule is registered using Windows `schtasks.exe`.

## License

See [LICENSE](./LICENSE) for license terms.

