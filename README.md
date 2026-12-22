# Route Map — Vehicle Telemetry & Lap Analysis Viewer

**Route Map (`路線圖檢視器`)** is a desktop application built with **PyQt5**, **Matplotlib**, **Pandas**, and **NumPy** for visualizing and analyzing vehicle telemetry data — specifically height sensors (`R Scale 1`, `R Scale 2`), GPS speed (`G Speed`), and 2D route trajectories (`Longitude`/`Latitude` or `X`/`Y`). It supports multi-file comparison, automatic lap detection, multi-lap overlay analysis, bidirectional chart interaction, lossless DSP filtering & **SeriesDecomp high/low-frequency separation** (`WMA` / `EMA` / `SeriesDecomp`), and **single-lap baseline learning → 2D anomaly residual heatmaps** (`DLinear` / optional PyTorch `iTransformer` + `RevIN`).

> 這是顯示數據高度（`R Scale 1`）、高度 2（`R Scale 2`）、速度（`G Speed`）與 2D 軌跡圖的遙測視覺化分析應用程式，支援多檔載入、自動單圈探勘、多單圈重疊對比、數位濾波與 **SeriesDecomp 高低頻分離**（車身姿態 Trend vs 路面震動 Seasonal），以及**單圈基準學習 → 2D 軌跡異常殘差熱圖**（自動標出需調校的異常彎道與熱點），用於分析行駛路線並判斷特定區段是否需要調整。

### Screenshots

![Main Overview](https://github.com/user-attachments/assets/82698872-171f-4ce8-ae5c-d3941c48ac04)
<img width="1200" height="840" alt="Route Map Main UI" src="https://github.com/user-attachments/assets/1e18bb7e-710b-4cc1-aae3-8770ddf5b8bd" />
<img width="1191" height="801" alt="Lap Comparison View" src="https://github.com/user-attachments/assets/c7eb6755-2081-42c2-ad54-6fb9c4f06a16" />
<img width="298" height="215" alt="Dialog Preview 1" src="https://github.com/user-attachments/assets/15fd1d4f-c5ce-4576-b420-8cd0d44286c9" />
<img width="299" height="207" alt="Dialog Preview 2" src="https://github.com/user-attachments/assets/8c0bcddd-bd8b-4737-b006-d84c91437ea0" />

---

## Table of Contents

- [File Architecture](#file-architecture)
- [Workflow](#workflow)
- [Data Source & Data Type](#data-source--data-type)
- [How to Use](#how-to-use)
- [How to Build the `.exe` File](#how-to-build-the-exe-file)
- [Running Tests](#running-tests)

---

## File Architecture

The project uses a clean **4-layer unidirectional architecture** (`main.py` → `ui/` → `plot/` → `core/`) with no circular imports. `TelemetryStore` serves as the single source of truth, and the plotting engines communicate back to the main window strictly via PyQt Signals/Slots.

### Directory Tree

```text
route_map_git/
├── main.py                         # Application entry point (logging, Qt5Agg backend, fonts, QApplication)
├── requirements.txt                # Python runtime dependencies
├── main_spec.md                    # Detailed technical specification (Traditional Chinese)
├── 002.ico                         # Application icon (root fallback)
├── icon/
│   └── 002.ico                     # Application icon (primary path for dev & PyInstaller builds)
├── core/                           # Pure data & algorithm layer (no PyQt/Matplotlib dependency)
│   ├── __init__.py
│   ├── csv_loader.py               # Safe CSV reader (utf-8-sig/utf-8/gbk) & coordinate column detection
│   ├── dsp_filter.py               # WMA, EMA & SeriesDecomp (Trend/Seasonal high/low-freq split)
│   ├── lap_analyzer.py             # NumPy vectorized lap detection (LapRange) & multi-file slicing
│   ├── lap_anomaly_detector.py     # Single-lap baseline learner (NumPy DLinear / PyTorch iTransformer + RevIN) & hotspot extractor
│   └── telemetry_store.py          # Single Source of Truth (raw/active datasets, start point, laps, anomaly state)
├── plot/                           # Decoupled Matplotlib visualization engines (emit Qt signals)
│   ├── __init__.py
│   ├── timeseries_plot.py          # 3×1 / 5×1 time-series canvas (normal, SeriesDecomp split, anomaly prediction overlay)
│   └── track_plot.py               # 2D trajectory canvas + residual heatmap (LineCollection + colorbar + hotspots) + click sync
├── ui/                             # PyQt5 GUI layer (window layout, dialogs, signal coordination)
│   ├── __init__.py
│   ├── map_viewer.py               # Main window coordinator (toolbar, time-series plot, lap list, 2D track)
│   ├── file_manager_dialog.py      # Multi-CSV review, delete, and merge confirmation dialog
│   ├── dsp_dialog.py               # DSP filter (WMA/EMA) & SeriesDecomp (Split/Trend/Seasonal) dialog
│   ├── anomaly_dialog.py           # Single-lap baseline learning config & clickable Top-Hotspot diagnostics dialog
│   └── overlay_widget.py           # Semi-transparent mouse-pass-through loading overlay
├── tests/                          # Automated unit & PyQt5 offscreen integration tests (26 tests)
│   ├── __init__.py
│   ├── test_dsp_filter.py
│   ├── test_lap_analyzer.py
│   ├── test_lap_anomaly_detector.py
│   ├── test_telemetry_store.py
│   └── test_ui_integration.py
├── RIMS_20210214_085959_121.csv    # Sample RIMS telemetry log (8,959 rows)
├── RIMS_20210214_102621_122.csv    # Sample RIMS telemetry log (6,118 rows)
├── RIMS_20230915_140845_114.csv    # Sample RIMS telemetry log (16,108 rows)
└── RIMS_20230915_161348_115.csv    # Sample RIMS telemetry log (16,848 rows)
```

### Layer Dependency Diagram

```mermaid
flowchart TD
    Main["main.py (Entry Point)"] --> UI["ui/map_viewer.py (MapViewer Coordinator)"]
    UI --> Dialogs["ui/file_manager_dialog.py, dsp_dialog.py, anomaly_dialog.py, overlay_widget.py"]
    UI --> TSPlot["plot/timeseries_plot.py (3x1 / 5x1 TimeSeriesPlot)"]
    UI --> TrackPlot["plot/track_plot.py (2D TrackPlot & Anomaly Heatmap)"]
    UI --> Store["core/telemetry_store.py (TelemetryStore)"]
    TSPlot -. "Qt Signals: point_clicked, start_point_picked" .-> UI
    TrackPlot -. "Qt Signals: point_clicked, start_point_picked" .-> UI
    TSPlot --> Store
    TrackPlot --> Store
    Store --> DSP["core/dsp_filter.py (WMA / EMA / SeriesDecomp)"]
    Store --> Lap["core/lap_analyzer.py (Vectorized Lap Detection)"]
    Store --> Anom["core/lap_anomaly_detector.py (DLinear / iTransformer + RevIN)"]
    UI --> Loader["core/csv_loader.py (Safe CSV Loader)"]
    Lap --> Loader
    Anom --> Loader
    TrackPlot --> Loader
```

---

## Workflow

The end-to-end data and user interaction pipeline works as follows:

```mermaid
flowchart LR
    A["1. Select CSV Files"] --> B["read_csv_safe()<br/>utf-8-sig / utf-8 / gbk"]
    B --> C["FileManagerDialog<br/>Review / Delete / Confirm"]
    C --> D["TelemetryStore.set_files()<br/>Save raw_datasets & active_datasets"]
    D --> E["Dual-Canvas Render<br/>3x1 TimeSeriesPlot + 2D TrackPlot"]

    E --> F["Optional: DSP & SeriesDecomp<br/>WMA / EMA / Trend+Seasonal (5x1)<br/>(from raw_datasets)"]
    F --> E

    E --> G["Set Start Point<br/>Click either canvas<br/>(500ms anti-shake lock)"]
    G --> H["analyze_laps()<br/>Spatial tol <= 0.00004<br/>Time lock >= 5s"]
    H --> I["Check Laps in List<br/>Highlight spans on TimeSeries"]
    I --> J["Draw / Reset Laps<br/>extract_lap_slices() by file_index<br/>Overlay multi-lap plots"]
    H --> L["Anomaly Heatmap<br/>Train DLinear / iTransformer on Baseline Lap<br/>Calibrate sigma & score Target Lap"]
    L --> M["2D Residual Heatmap + Top Hotspots<br/>3x1 Actual vs Predicted + Click Sync"]
    J --> K["Click Sync / Zoom / Pan<br/>or Reset to Raw (Update Chart)"]
```

### Key Pipeline Stages

1. **Multi-File Ingestion**: `read_csv_safe()` attempts `utf-8-sig`, `utf-8`, and `gbk` encodings in order. `FileManagerDialog` lets you remove unwanted files before merging into `TelemetryStore`.
2. **Immutable Raw State & Zero-Phase SeriesDecomp**: `TelemetryStore` keeps untouched copies in `raw_datasets` alongside `active_datasets`. Any DSP filter (`WMA`, `EMA`, or `SeriesDecomp`) recalculates directly from `raw_datasets` so repeated filtering never degrades data. `SeriesDecomp` uses edge-replicated symmetric moving averages to split `R Scale 1 / 2` into lossless `Trend` (body pitch/attitude) + `Seasonal` (road bumps/vibration) with zero phase lag and zero length truncation.
3. **Bidirectional Interactive Sync**: Clicking any point on the time-series plot or the 2D track plot emits a Qt signal to `MapViewer`, which highlights the matching index and values simultaneously across both canvases.
4. **Vectorized Lap Detection**: After choosing a start point on either canvas, `analyze_laps()` uses NumPy boolean masking (`|x - start_x| <= 0.00004` and `|y - start_y| <= 0.00004`, ~4–5 m in GPS degrees) and a minimum lap duration lock (`>= 5.0` seconds) to segment laps across all loaded CSVs.
5. **Multi-File Lap Slicing & Overlay**: Checked laps are routed back to their exact source `file_index`, sliced, index-reset to `0`, and overlaid in consistent colors across both the time-series charts and 2D track map.
6. **Single-Lap Baseline Learning & 2D Anomaly Residual Heatmap**: `analyze_lap_anomaly()` builds strictly causal physics features (speed, height 1/2, acceleration, height rates, pitch difference, and track curvature), trains a baseline forecaster (`DLinear` in pure NumPy with `SeriesDecomp` + `RevIN` + Huber IRLS, or optional PyTorch `iTransformer`) on a chosen reference lap, calibrates an unbiased residual scale using a purged tail split (`embargo = horizon`), scores the target lap in $\sigma$, renders an `RdYlGn_r` 2D track heatmap with numbered Top Hotspots, and overlays dashed baseline predictions on the 3×1 time-series plot.

---

## Data Source & Data Type

### Where Does the Data Come From?

- **Primary Source — RIMS Telemetry Data Logger**: The included CSV files (`RIMS_YYYYMMDD_HHMMSS_NNN.csv`) come from a **RIMS** vehicle/track telemetry logger recording GPS position, GPS speed, satellite count, and dual height/suspension scale channels at roughly **10 Hz** (~0.1 s per sample).
  - The repository bundles 4 real track session CSVs for immediate testing (`RIMS_20210214_*.csv` and `RIMS_20230915_*.csv`).
- **Custom CSV Support**: You can load **any** CSV file (encoded in `UTF-8-SIG`, `UTF-8`, or `GBK`) that contains the required columns below, using either GPS coordinates (`Longitude`, `Latitude`) or 2D planar coordinates (`X`, `Y`).

### Data Format & Column Schema

| Column Name | Data Type | Required? | Description & Usage in App | Sample Values |
| --- | --- | --- | --- | --- |
| `Time` | `string` (parsed as `Timestamp`) | **Required** (for lap detection) | Sample timestamp (`HH:MM:SS.mmm` or ISO datetime). Used by `analyze_laps()` to enforce the 5-second minimum lap duration and compute lap durations (`HH:MM:SS`). | `14:08:45.856` |
| `G Speed` | `int` / `float` | **Required** (for subplot 1) | GPS vehicle speed (e.g., km/h, sample range `0`–`225`). Plotted on the top time-series subplot. | `0`, `142`, `224` |
| `R Scale 1` | `int` / `float` | **Required** (for subplot 2) | Primary height / scale sensor value (sample range `22`–`100`). Plotted on the middle subplot; smoothed by DSP filters (WMA / EMA). | `78`, `91` |
| `R Scale 2` | `int` / `float` | **Required** (for subplot 3) | Secondary height / scale sensor value (sample range `14`–`100`). Plotted on the bottom subplot; smoothed by DSP filters (WMA / EMA). | `56`, `49` |
| `Longitude` | `float` | **Required*** | WGS84 longitude (degrees). Auto-detected with `Latitude` for the 2D track map and lap spatial matching. | `120.6862869` |
| `Latitude` | `float` | **Required*** | WGS84 latitude (degrees). Auto-detected with `Longitude` for the 2D track map and lap spatial matching. | `24.3187466` |
| `X`, `Y` | `float` | Optional alternative* | Planar 2D coordinates. If both `X` and `Y` exist, `detect_coord_columns()` prioritizes `X`/`Y` over `Longitude`/`Latitude`. | `12.5`, `-3.4` |
| `SV` | `int` | Optional | Number of GPS satellites in view (sample range `0`–`21`). Preserved in CSV, not directly plotted. | `10`, `18` |
| `raw1` – `raw4` | `int` / `float` | Optional | Raw ADC / unscaled sensor channel readings from the RIMS logger. Preserved in CSV, not directly plotted. | `3097070`, `0`, `1288894`, `0` |

> \* **Coordinate Requirement**: Each CSV must provide **either** `(Longitude, Latitude)` **or** `(X, Y)` for 2D trajectory rendering and lap detection.

### Sample CSV Snippet

```csv
Time,R Scale 1,R Scale 2,G Speed,SV,Longitude,Latitude,raw1,raw2,raw3,raw4
14:08:45.856,78,56,0,10,120.6862869,24.3187466,3097070,0,1288894,0
14:08:45.906,78,56,0,10,120.6862869,24.3187466,3093056,0,1288908,0
14:08:46.004,78,56,0,10,120.6862869,24.3187466,3095551,0,1287828,0
```

---

## How to Use

### 1. Environment Setup & Launch

Requires **Python 3.9+** (tested on Python 3.10).

```bash
# Install dependencies
pip install -r requirements.txt

# Launch the application
python main.py
```

Dependencies in [`requirements.txt`](requirements.txt):
- `PyQt5>=5.15.6`
- `matplotlib>=3.8.0`
- `pandas>=2.0.0`
- `numpy>=1.26.0`

### 2. Step-by-Step Operation Guide

1. **Load CSV Files — `載入多個CSV`**
   - Click **`載入多個CSV`** on the top toolbar and select one or more `.csv` files (e.g., `RIMS_20230915_140845_114.csv` and `RIMS_20230915_161348_115.csv`).
   - In the **File Manager (`管理已載入的 CSV 檔案`)** dialog, select any unwanted files and click **`刪除選擇的檔案`** if needed, then click **`確認合併並繪製`** to plot all remaining files.

2. **Explore & Sync Across Both Charts**
   - **3×1 Time-Series Plot (Top/Middle)**:
     - **Left-click**: Highlights that sample index with a red crosshair and value annotations on all 3 subplots and marks the corresponding GPS point on the 2D track map.
     - **Mouse wheel**: Zooms in/out centered at the cursor.
     - **Left-click drag**: Pans the active subplot.
   - **2D Track Map (Bottom-Right)**:
     - **Left-click**: Snaps to the nearest trajectory point and syncs the crosshair on the 3×1 time-series plot.
     - **Side Toolbars**: Left side provides **`Zoom`**, **`Back`**, **`Forward`**; right side provides **`Home`** (resets zoom/aspect) and **`Pan`**.

3. **Apply DSP Filtering & SeriesDecomp High/Low-Frequency Separation — `濾波`**
   - Click **`濾波`** (top-right) to open the **DSP Filter & Decomposition (`數位濾波與高低頻分離 (DSP)`)** dialog.
   - Choose a mode:
     - **Weighted Moving Average (`WMA`)**: Linearly weighted convolution smoothing on `R Scale 1` & `R Scale 2` with automatic tail alignment.
     - **Exponential Moving Average (`EMA`)**: Exponentially weighted smoothing (`ewm(span=N, adjust=False)`) preserving original length.
     - **`SeriesDecomp` High/Low-Frequency Split (`DECOMP_SPLIT`)**: Zero-phase, zero-truncation symmetric decomposition (`Trend + Seasonal == Original`). Automatically expands the time-series canvas to a **5×1 layout** showing `G Speed`, `R Scale 1 [Trend]` (with faint raw overlay), `R Scale 1 [Seasonal]` (with `y = 0` baseline), `R Scale 2 [Trend]`, and `R Scale 2 [Seasonal]`.
     - **`SeriesDecomp` Low-Frequency Trend (`DECOMP_TREND`)**: Replaces `R Scale 1` & `R Scale 2` with smooth body attitude / pitch trend in the standard 3×1 view.
     - **`SeriesDecomp` High-Frequency Vibration (`DECOMP_SEASONAL`)**: Replaces `R Scale 1` & `R Scale 2` with zero-centered road roughness / chatter residuals in the standard 3×1 view.
   - Select **Window Size (`0`–`100`)** and click **`套用濾波`**.
   - To **restore raw unfiltered data** (and return to 3×1 view), set Window Size to **`0`** or **`1`** and apply (or click **`更新圖表`**).

4. **Set Start Point & Detect Laps — `設定起點`**
   - Click **`設定起點`** to enter start-point picking mode.
   - Click the desired start/finish line location on **either** the time-series chart **or** the 2D track map.
   - A green dashed marker is placed on both canvases, and all detected laps across all loaded files appear in the **bottom-left lap list** (`Run1, 時間 HH:MM:SS`, `Run2, ...`).

5. **Highlight & Overlay Laps — `繪製單圈與重製單圈`**
   - Check one or more laps in the bottom-left list to preview colored span highlights on the time-series plot.
   - Click **`繪製單圈與重製單圈`** to slice the checked laps (aligned from index `0`) and overlay their telemetry curves and 2D trajectories side-by-side.

6. **Single-Lap Baseline Learning & 2D Anomaly Residual Heatmap — `異常熱圖`**
   - After detecting laps via **`設定起點`**, click **`異常熱圖`** on the top toolbar.
   - Choose a **Baseline Lap** (defaults to the fastest valid lap) and a **Target Lap** to evaluate.
   - Select the model backend:
     - **`DLinear` (Pure NumPy, default)**: Ultra-fast CPU training/inference with `SeriesDecomp`, `RevIN`, and Huber IRLS — no PyTorch required.
     - **`iTransformer` (PyTorch, optional)**: Cross-variate self-attention model (available automatically if `torch` is installed).
   - Select the target channel (`ALL` combined RMS z-score, or `R Scale 1` / `R Scale 2` / `G Speed`), tune `Look-Back` (default `12`), `Horizon` (default `5`), `Threshold (σ)` (default `2.5`), and `RevIN` (recommended ON to absorb preload/session height offsets), then click **`執行基準學習與繪製熱圖`**.
   - Inspect the color-coded **2D track heatmap** (green = matches baseline, yellow→red = anomalous corners) with `#1`–`#5` hotspot markers, the **3×1 dashed baseline predictions & shaded anomaly spans**, and click any row in the **Top Hotspots** list to jump directly to that corner on both plots.
   - Click **`結束熱圖檢視`** (or **`更新圖表`**) to remove the colorbar and return to the standard view.

7. **Reset to Full Raw View — `更新圖表`**
   - Click **`更新圖表`** at any time to clear start points, lap selections, anomaly heatmaps, and DSP filters, restoring the full unfiltered multi-file view.

---

## How to Build the `.exe` File

You can package the application into a standalone Windows executable (`.exe`) using **PyInstaller**.

### 1. Install PyInstaller

```bash
pip install pyinstaller
```

### 2. Build Single-File Executable (Windows)

Run from the repository root (`d:\route_map_git`):

```powershell
pyinstaller --onefile --windowed --noconsole --icon=icon/002.ico --add-data "icon/002.ico;icon" --exclude-module torch --name route_map main.py
```

- `--onefile`: Bundles everything into a single `dist/route_map.exe`. (Omit `--onefile` for a faster-starting folder build in `dist/route_map/`.)
- `--windowed` / `--noconsole`: Hides the terminal console window when launching the GUI.
- `--icon=icon/002.ico`: Sets the `.exe` file icon.
- `--add-data "icon/002.ico;icon"`: Embeds the window icon into `_MEIPASS/icon/002.ico` so `ui/map_viewer.py` (`_resolve_icon_path()`) loads it properly at runtime.
  - *Note*: On Windows, `--add-data` uses `;` as the separator (`SRC;DEST`). On macOS/Linux, use `:` (`icon/002.ico:icon`).
- `--exclude-module torch`: Recommended if PyTorch is installed in your dev environment — keeps the `.exe` compact (~70 MB instead of 1 GB+). All core features including `SeriesDecomp` and `DLinear` anomaly heatmaps run in pure NumPy without PyTorch.

The compiled executable will be generated at:

```text
dist/route_map.exe
```

*(Note: `build/`, `dist/`, `*.exe`, and `*.exe.spec` are already excluded in `.gitignore`.)*

### 3. Optional: Timestamped Build Script (`build.bat` / PowerShell)

If you want timestamped executables (e.g., `route_map_20261221_213000.exe`):

**PowerShell:**

```powershell
$ts = Get-Date -Format "yyyyMMdd_HHmmss"
pyinstaller --onefile --windowed --noconsole `
  --icon=icon/002.ico `
  --add-data "icon/002.ico;icon" `
  --name "route_map_$ts" `
  main.py
```

**Windows Batch (`build.bat`):**

```bat
@echo off
for /f "tokens=2 delims==" %%I in ('wmic OS Get localdatetime /value ^| find "="') do set datetime=%%I
set datetime=%datetime:~0,8%_%datetime:~8,6%

pyinstaller --onefile --windowed --noconsole --icon=icon/002.ico --add-data "icon/002.ico;icon" --name "route_map_%datetime%" main.py
pause
```

### 4. Common Build Troubleshooting

- **`ModuleNotFoundError: No module named 'pkg_resources'`**: Newer versions of `setuptools` (81+) removed `pkg_resources`, which older versions of `altgraph`/`PyInstaller` import. Fix by upgrading PyInstaller or pinning setuptools:
  ```bash
  pip install --upgrade pyinstaller
  # or:
  pip install "setuptools<81"
  ```
- **Missing Matplotlib Qt5 backend at runtime**: If the `.exe` fails to find `Qt5Agg`, add `--hidden-import=matplotlib.backends.backend_qt5agg`.
- **Antivirus false positive or slow startup**: Single-file (`--onefile`) PyInstaller bundles extract to a temp directory on every launch. Use `--onedir` for faster startup during frequent local use.

---

## Running Tests

Run the full unit and PyQt5 offscreen integration test suite (26 tests):

```bash
python -m unittest discover -s tests -v
```

For deeper design specifications (anti-shake state machine, WMA/EMA equations, and vectorized lap algorithm details), see [`main_spec.md`](main_spec.md).
