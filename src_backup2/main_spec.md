# 系統規格書 (`main_spec.md`) - 路線圖檢視與遙測分析系統

本文件詳述「路線圖檢視器」系統的重構後四層軟體架構、核心演算法模組、單一狀態管理、解耦雙畫布繪圖引擎、DSP 數位濾波（WMA / EMA）以及自動化測試規格。

---

## 1. 系統架構與模組分工

本系統為基於 **PyQt5**、**Matplotlib (`Qt5Agg`)**、**Pandas** 與 **NumPy** 建構的車輛遙測（Telemetry）視覺化分析工具，採用單向依賴的四層分層架構（`ui -> plot -> core`，無循環依賴與全域視窗掃描）。

### 目錄與檔案結構

| 模組路徑 | 系統定位 | 核心職責 |
| --- | --- | --- |
| **`main.py`** | 應用程式進入點 | 初始化標準 `logging`、設定 `Qt5Agg` 後端與中文字體，啟動主視窗 `MapViewer`。 |
| **`core/csv_loader.py`** | 檔案載入工具 | 安全讀取 CSV（`utf-8-sig` → `utf-8` → `gbk` 容錯）與 2D 座標欄位自動偵測（`X/Y` 或 `Longitude/Latitude`）。 |
| **`core/dsp_filter.py`** | DSP 濾波核心 | 純數值 WMA / EMA 濾波演算法，對 `R Scale 1`、`R Scale 2` 進行平滑化與長度對齊，不破壞原始資料。 |
| **`core/lap_analyzer.py`** | 單圈探勘與切片 | NumPy 向量化空間容差單圈切割（`LapRange`）與多檔案範圍切片路由（`extract_lap_slices`）。 |
| **`core/telemetry_store.py`** | 單一狀態來源 | 集中管理原始檔 `raw_datasets`、活躍資料 `active_datasets`、起點索引、探勘單圈與單圈對比狀態。 |
| **`plot/timeseries_plot.py`** | 3×1 主時序圖引擎 | 繪製 `G Speed` / `R Scale 1` / `R Scale 2`、滾輪縮放、左鍵拖曳、500ms `QTimer` 防震盾；透過 PyQt 訊號輸出互動事件。 |
| **`plot/track_plot.py`** | 2D 軌跡圖引擎 | 繪製多檔與多單圈重疊軌跡、起點 1cm 標記、檢視重置（Home）與最近點命中；透過 PyQt 訊號輸出點擊事件。 |
| **`ui/map_viewer.py`** | 主視窗協調器 | 管理三段式佈局、按鈕控制列、單圈複選清單，透過 Signal/Slot 串聯 `TelemetryStore`、雙畫布與彈窗。 |
| **`ui/file_manager_dialog.py`** | 多檔管理彈窗 | 顯示檔名清單、支援多選刪除（`ExtendedSelection`）並於確認合併後自動關閉。 |
| **`ui/dsp_dialog.py`** | DSP 配置彈窗 | 選擇濾波類型（WMA / EMA）與滑動視窗階數（`0~100`，`<= 1` 還原原始資料）。 |
| **`ui/overlay_widget.py`** | 狀態遮罩層 | 掛載於主視窗中央區域的滑鼠穿透半透明遮罩，於讀檔與單圈分析時提供視覺提示。 |
| **`tests/`** | 自動化測試套件 | 涵蓋 DSP 濾波、向量化單圈演算法、`TelemetryStore` 與 PyQt5 Offscreen 雙畫布整合測試。 |

---

## 2. 介面佈局與元件通訊

### 2.1 主視窗佈局 (`ui/map_viewer.py`)

視窗預設尺寸為 `1200 × 800` 像素，分為三大區域：

1. **頂部控制列**：包含「載入多個CSV」、「設定起點」、「更新圖表」、「繪製單圈與重製單圈」，以及靠右對齊的「濾波」按鈕。
2. **中部 3×1 主時序圖區（權重 2）**：由 `TimeSeriesPlot` 管理的緊湊堆疊子圖（`G Speed`、`R Scale 1`、`R Scale 2`）。
3. **底部互動區（權重 1；左右比例 1:2）**：左側為單圈 `QListWidget` 複選清單，右側為 `TrackPlot` 2D 空間軌跡畫布與左右拆分式導航工具列（左：`Zoom` / `Back` / `Forward`；右：`Home` / `Pan`）。

### 2.2 訊號解耦機制（Signal / Slot）

繪圖層完全不參考 `MapViewer`：

- `TimeSeriesPlot` 發射 `point_clicked(int)` 與 `start_point_picked(int)`。
- `TrackPlot` 發射 `point_clicked(int, object)`（帶入來源檔案索引或單圈模式 `None`）與 `start_point_picked(int)`（自動還原為全域絕對索引）。
- `MapViewer` 統一接收訊號後呼叫 `_sync_highlight()` 或 `_on_start_point_picked()`，同步更新雙邊畫布與 `TelemetryStore`。

---

## 3. 多檔案管理與單圈動態路由

### 3.1 安全編碼與單一狀態來源

- `read_csv_safe()` 依序嘗試 `utf-8-sig`、`utf-8` 與 `gbk` 解碼。
- `TelemetryStore.set_files()` 會保存獨立的 `raw_datasets` 與 `active_datasets` 副本，確保濾波操作絕不污染原始數據。

### 3.2 向量化單圈探勘 (`core/lap_analyzer.py`)

當使用者於任一畫布選定基準起點 $(start\_x, start\_y)$ 後，`analyze_laps()` 針對所有檔案執行 NumPy 向量化比對：

- **地理空間容差**：
  $$\Delta x = |x_i - start\_x| \le 0.00004,\quad \Delta y = |y_i - start\_y| \le 0.00004$$
- **時間鎖防禦**：僅針對落入容差內的索引（`np.flatnonzero`）進行狀態轉換；離開起點區後再次進入且滿足 $\Delta t \ge 5\text{ 秒}$ 時，結算為一個 `LapRange`（附帶全域遞增 `range_number` 與原始所屬 `file_index`）。
- **多級切片路由（`extract_lap_slices`）**：優先依項目內建 `file_index` 定位來源檔案，其次反查 `discovered_laps`、`existing_mapping`，最後以餘數兜底並做邊界夾緊與 `.reset_index(drop=True)`。

---

## 4. DSP 數位訊號濾波 (`core/dsp_filter.py`)

系統針對 `R Scale 1` 與 `R Scale 2` 提供兩組無損可還原濾波器，每次套用皆以 `TelemetryStore.raw_datasets` 為基準重新計算（避免多次套用產生疊加截短）：

1. **加權移動平均（WMA）**：視窗階數 $N$ 權重 $W = [1, 2, \dots, N]$，以 `np.convolve(..., mode='valid')` 運算（若 $N > \text{len}$ 則安全夾緊為資料長度），並對齊 DataFrame 尾端與重置索引：
   $$\text{WMA}_t = \frac{\sum_{i=1}^{N} W_i \cdot S_{t - N + i}}{\sum_{i=1}^{N} W_i}$$
2. **指數移動平均（EMA）**：透過 Pandas `ewm(span=N, adjust=False).mean()` 計算，維持原始資料長度。
3. **無損還原**：當 `window_size <= 1` 時，直接自 `raw_datasets` 複製還原原始未濾波資料並同步重繪雙畫布。

---

## 5. 互動防顫與防崩潰設計

1. **左鍵拖曳阻斷（`TimeSeriesPlot._on_drag_event`）**：處於起點設定模式或防震鎖期間直接阻斷拖曳啟動，避免滑鼠狀態沾黏。
2. **焦點釋放與 500ms `QTimer` 防震盾（`TimeSeriesPlot._on_click`）**：在時序圖選定起點時立即呼叫 `event.canvas.release_mouse(event.inaxes)` 並啟用 `_just_set_start_point` 鎖定 500 毫秒，過濾放開滑鼠瞬間的微幅抖動與誤觸。
3. **安全 Artist 移除（`_safe_remove_artist`）**：統一封裝 `(NotImplementedError, ValueError, AttributeError)` 防護，避免 `ax.clear()` 後重複清理舊標記造成主執行緒異常。

---

## 6. 安裝與測試指令

```bash
pip install -r requirements.txt
python main.py
```

執行完整單元與 PyQt5 Offscreen 整合測試：

```bash
python -m unittest discover -s tests -v
```
