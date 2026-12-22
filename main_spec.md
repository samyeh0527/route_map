# 系統規格書 (`main_spec.md`) - 路線圖檢視與遙測分析系統

本文件詳述「路線圖檢視器」系統的四層軟體架構、核心演算法模組、單一狀態管理、解耦雙畫布繪圖引擎、DSP 數位濾波與 **SeriesDecomp 高低頻分離**、**單圈基準學習與 2D 軌跡異常殘差熱圖**，以及自動化測試規格。

---

## 1. 系統架構與模組分工

本系統為基於 **PyQt5**、**Matplotlib (`Qt5Agg`)**、**Pandas** 與 **NumPy**（另可選配 **PyTorch**）建構的車輛遙測（Telemetry）視覺化分析工具，採用單向依賴的四層分層架構（`main.py -> ui -> plot -> core`，無循環依賴與全域視窗掃描）。

### 1.1 四層架構相依圖

```mermaid
flowchart TD
    Main["main.py (應用程式進入點)"] --> UI["ui/map_viewer.py (主視窗協調器)"]
    UI --> Dialogs["ui/file_manager_dialog.py, dsp_dialog.py, anomaly_dialog.py, overlay_widget.py"]
    UI --> TSPlot["plot/timeseries_plot.py (3x1 / 5x1 主時序圖引擎)"]
    UI --> TrackPlot["plot/track_plot.py (2D 軌跡圖與異常熱圖引擎)"]
    UI --> Store["core/telemetry_store.py (單一狀態來源 TelemetryStore)"]
    TSPlot -. "Qt 訊號: point_clicked, start_point_picked" .-> UI
    TrackPlot -. "Qt 訊號: point_clicked, start_point_picked" .-> UI
    TSPlot --> Store
    TrackPlot --> Store
    Store --> DSP["core/dsp_filter.py (WMA / EMA / SeriesDecomp)"]
    Store --> Lap["core/lap_analyzer.py (向量化單圈探勘與切片)"]
    Store --> Anom["core/lap_anomaly_detector.py (DLinear / iTransformer + RevIN)"]
    UI --> Loader["core/csv_loader.py (安全 CSV 載入與座標偵測)"]
    Lap --> Loader
    Anom --> Loader
    TrackPlot --> Loader
```

### 1.2 系統運作流程圖

```mermaid
flowchart LR
    A["1. 載入多個 CSV"] --> B["read_csv_safe()<br/>utf-8-sig / utf-8 / gbk"]
    B --> C["FileManagerDialog<br/>篩選刪除與確認合併"]
    C --> D["TelemetryStore.set_files()<br/>保存 raw_datasets 與 active_datasets"]
    D --> E["雙畫布同步渲染<br/>3x1 主時序圖 + 2D 軌跡圖"]

    E --> F["選用: DSP 與 SeriesDecomp<br/>WMA / EMA / 高低頻分離 (5x1)<br/>一律由 raw_datasets 重算"]
    F --> E

    E --> G["設定起點<br/>任一畫布點擊<br/>(500ms 防震鎖)"]
    G --> H["analyze_laps()<br/>空間容差 <= 0.00004<br/>時間鎖 >= 5 秒"]
    H --> I["勾選單圈清單<br/>主時序圖色塊高亮"]
    I --> J["繪製與重製單圈<br/>依 file_index 切片對齊疊圖"]
    H --> L["異常熱圖<br/>基準單圈訓練 DLinear / iTransformer<br/>Purged 校正尺度並評估目標單圈"]
    L --> M["2D 殘差熱圖 + Top 熱點標註<br/>3x1 基準預測虛線 + 點擊同步跳轉"]
    J --> K["雙畫布點擊連動 / 縮放平移<br/>或點擊更新圖表還原原始資料"]
```

### 1.3 目錄與檔案結構

| 模組路徑 | 系統定位 | 核心職責 |
| --- | --- | --- |
| **`main.py`** | 應用程式進入點 | 初始化標準 `logging`、設定 `Qt5Agg` 後端與中文字體，啟動主視窗 `MapViewer`。 |
| **`core/csv_loader.py`** | 檔案載入工具 | 安全讀取 CSV（`utf-8-sig` → `utf-8` → `gbk` 容錯）與 2D 座標欄位自動偵測（`X/Y` 或 `Longitude/Latitude`）。 |
| **`core/dsp_filter.py`** | DSP 與高低頻分離核心 | 純數值 `WMA`、`EMA` 及 `SeriesDecomp`（`DECOMP_SPLIT` / `DECOMP_TREND` / `DECOMP_SEASONAL`），不破壞原始資料。 |
| **`core/lap_analyzer.py`** | 單圈探勘與切片 | NumPy 向量化空間容差單圈切割（`LapRange`）與多檔案範圍切片路由（`extract_lap_slices`）。 |
| **`core/lap_anomaly_detector.py`** | 單圈基準學習與異常偵測 | 因果物理特徵工程、純 NumPy `DLinear`（`RevIN` + `SeriesDecomp` + Huber IRLS）與選用 PyTorch `iTransformer`、Purged 誤差尺度校正與 Top 熱點萃取。 |
| **`core/telemetry_store.py`** | 單一狀態來源 | 集中管理 `raw_datasets`、`active_datasets`、起點索引、探勘單圈、單圈對比狀態與 `anomaly_result` 異常熱圖狀態。 |
| **`plot/timeseries_plot.py`** | 3×1 / 5×1 主時序圖引擎 | 繪製標準 3×1、SeriesDecomp 5×1 高低頻分離圖、單圈疊圖與異常分析預測虛線／紅底區間；內建縮放、拖曳與 500ms 防震盾。 |
| **`plot/track_plot.py`** | 2D 軌跡與異常熱圖引擎 | 繪製多檔軌跡、多單圈重疊軌跡、起點 1cm 標記、`RdYlGn_r` 異常殘差熱圖（`LineCollection` + 色條 + `#1`～`#5` 熱點）與最近點點擊同步。 |
| **`ui/map_viewer.py`** | 主視窗協調器 | 管理三段式佈局、按鈕控制列、單圈複選清單，透過 Signal/Slot 串聯 `TelemetryStore`、雙畫布與各對話框。 |
| **`ui/file_manager_dialog.py`** | 多檔管理彈窗 | 顯示檔名清單、支援多選刪除（`ExtendedSelection`）並於確認合併後自動關閉。 |
| **`ui/dsp_dialog.py`** | DSP 與高低頻分離彈窗 | 選擇 `WMA`、`EMA` 或三種 `SeriesDecomp` 模式與視窗階數（`0~100`，`<= 1` 還原原始資料），含模式說明提示。 |
| **`ui/anomaly_dialog.py`** | 異常熱圖設定與診斷彈窗 | 選擇基準單圈／評估單圈、模型（`DLinear` / `iTransformer`）、分析目標、視窗／門檻與 `RevIN`，並列出可點擊跳轉的 Top 異常熱點清單。 |
| **`ui/overlay_widget.py`** | 狀態遮罩層 | 掛載於主視窗中央區域的滑鼠穿透半透明遮罩，於讀檔、單圈分析與模型訓練時提供視覺提示。 |
| **`tests/`** | 自動化測試套件 | 共 26 項測試，涵蓋 DSP、`SeriesDecomp`、向量化單圈演算法、異常殘差偵測（含真實 RIMS CSV）、`TelemetryStore` 與 PyQt5 Offscreen 整合測試。 |

---

## 2. 介面佈局與元件通訊

### 2.1 主視窗佈局 (`ui/map_viewer.py`)

視窗預設尺寸為 `1200 × 800` 像素，分為三大區域：

1. **頂部控制列**：左側依序包含「載入多個CSV」、「設定起點」、「更新圖表」、「繪製單圈與重製單圈」、「異常熱圖」，以及靠右對齊的「濾波」按鈕。
2. **中部主時序圖區（權重 2）**：由 `TimeSeriesPlot` 管理的緊湊堆疊子圖：
   - 標準／單圈／異常模式：3×1（`G Speed`、`R Scale 1`、`R Scale 2`）。
   - `SeriesDecomp` 雙分離模式（`DECOMP_SPLIT`）：自動切換為 5×1（`G Speed`、`R Scale 1 [Trend]`、`R Scale 1 [Seasonal]`、`R Scale 2 [Trend]`、`R Scale 2 [Seasonal]`）。
3. **底部互動區（權重 1；左右比例 1:2）**：左側為單圈 `QListWidget` 複選清單，右側為 `TrackPlot` 2D 空間軌跡／異常熱圖畫布與左右拆分式導航工具列（左：`Zoom` / `Back` / `Forward`；右：`Home` / `Pan`）。

### 2.2 訊號解耦機制（Signal / Slot）

繪圖層與對話框完全不反向耦合 `MapViewer`：

- `TimeSeriesPlot` 發射 `point_clicked(int)` 與 `start_point_picked(int)`。
- `TrackPlot` 發射 `point_clicked(int, object)`（帶入來源檔案索引或單圈／熱圖模式 `None`）與 `start_point_picked(int)`（自動還原為全域絕對索引）。
- `AnomalyAnalysisDialog` 發射 `analysis_requested(dict)`、`hotspot_selected(int)` 與 `exit_requested()`。
- `MapViewer` 統一接收訊號後呼叫 `_sync_highlight()`、`_on_start_point_picked()` 或 `run_anomaly_analysis()`，同步更新雙邊畫布與 `TelemetryStore`。

---

## 3. 多檔案管理與單圈動態路由

### 3.1 安全編碼與單一狀態來源

- `read_csv_safe()` 依序嘗試 `utf-8-sig`、`utf-8` 與 `gbk` 解碼。
- `TelemetryStore.set_files()` 會保存獨立的 `raw_datasets` 與 `active_datasets` 副本，確保濾波與高低頻分離操作絕不污染原始數據；切換濾波、重載或進入單圈／異常模式時自動互斥清理殘留狀態。

### 3.2 向量化單圈探勘 (`core/lap_analyzer.py`)

當使用者於任一畫布選定基準起點 $(start\_x, start\_y)$ 後，`analyze_laps()` 針對所有檔案執行 NumPy 向量化比對：

- **地理空間容差**：
  $$\Delta x = |x_i - start\_x| \le 0.00004,\quad \Delta y = |y_i - start\_y| \le 0.00004$$
- **時間鎖防禦**：僅針對落入容差內的索引（`np.flatnonzero`）進行狀態轉換；離開起點區後再次進入且滿足 $\Delta t \ge 5\text{ 秒}$ 時，結算為一個 `LapRange`（附帶全域遞增 `range_number` 與原始所屬 `file_index`）。
- **多級切片路由（`extract_lap_slices`）**：優先依項目內建 `file_index` 定位來源檔案，其次反查 `discovered_laps`、`existing_mapping`，最後以餘數兜底並做邊界夾緊與 `.reset_index(drop=True)`。

---

## 4. DSP 數位濾波與 SeriesDecomp 高低頻分離 (`core/dsp_filter.py`)

系統針對 `R Scale 1` 與 `R Scale 2` 提供無損可還原濾波與高低頻分離，每次套用皆以 `TelemetryStore.raw_datasets` 為基準重新計算（避免多次套用產生疊加截短）：

1. **加權移動平均（`WMA`）**：視窗階數 $N$ 權重 $W = [1, 2, \dots, N]$，以 `np.convolve(..., mode='valid')` 運算（若 $N > \text{len}$ 則安全夾緊為資料長度），並對齊 DataFrame 尾端與重置索引：
   $$\text{WMA}_t = \frac{\sum_{i=1}^{N} W_i \cdot S_{t - N + i}}{\sum_{i=1}^{N} W_i}$$
2. **指數移動平均（`EMA`）**：透過 Pandas `ewm(span=N, adjust=False).mean()` 計算，維持原始資料長度。
3. **SeriesDecomp 高低頻分離（AAAI 2023，零相位延遲、零長度截斷）**：
   將階數 $N$ 轉為對稱奇數核 $k$（夾緊至 $\le \text{len}$ 之最大奇數），對輸入序列進行兩端邊界值複製補齊（`mode="edge"`，補齊半徑 $p = (k - 1)/2$），再以 $O(T)$ 前綴和計算對稱移動平均：
   $$S_{\text{trend}}[t] = \frac{1}{k}\sum_{j=-p}^{p} \tilde{S}[t + j], \qquad S_{\text{seasonal}}[t] = S[t] - S_{\text{trend}}[t]$$
   嚴格滿足 $S_{\text{trend}} + S_{\text{seasonal}} = S$，提供三種檢視模式：
   - **`DECOMP_SPLIT`**：保留原始欄位並附加 `[Trend]` 與 `[Seasonal]` 欄位，主時序圖自動切換為 5×1 視圖（`[Trend]` 疊加淡色原始波形、`[Seasonal]` 顯示 $y = 0$ 基準虛線）。
   - **`DECOMP_TREND`**：以低頻趨勢（車身重心／俯仰姿態）直接取代目標欄位。
   - **`DECOMP_SEASONAL`**：以高頻震動殘差（路面顛簸／懸吊高頻彈跳）直接取代目標欄位。
4. **無損還原**：當 `window_size <= 1` 時，直接自 `raw_datasets` 複製還原原始未濾波資料並同步回復為 3×1 視圖。

---

## 5. 單圈基準學習與 2D 軌跡異常殘差熱圖 (`core/lap_anomaly_detector.py`)

本模組借鏡現代時間序列神經網路設計，在**無需人工標註**的前提下以自監督基準學習自動定位目標單圈中的異常彎道與調校熱點。

### 5.1 嚴格因果遙測物理特徵工程

對每個分析目標欄位（固定置於特徵通道索引 `0`），建構嚴格因果特徵矩陣 $F \in \mathbb{R}^{T \times C}$（時間點 $t$ 僅依賴 $\le t$ 資訊）：

- 遙測主通道：`G Speed`、`R Scale 1`、`R Scale 2`
- 縱向加減速近似：$\Delta v_t = v_t - v_{t-1}$
- 高度壓縮／回彈速度近似：$\Delta R_{1,t}$、$\Delta R_{2,t}$
- 前後高度差（俯仰姿態 Pitch 近似）：$R_{1,t} - R_{2,t}$
- 彎道航向變化率（曲率近似）：由相鄰 2D 座標計算包裹角差 $\Delta\theta_t = \text{atan2}(\sin(\theta_t - \theta_{t-1}), \cos(\theta_t - \theta_{t-1}))$，並於靜止／低位移時自動歸零過濾 GPS 雜訊。

滑動視窗嚴格定義為以過去 $L$ 步預測向前 $H$ 步（預設 $L=12, H=5$，10Hz 下約以過去 1.2 秒預測 0.5 秒後）：
$$X_t = F[t - H - L + 1 : t - H + 1] \in \mathbb{R}^{L \times C}, \qquad y_t = F[t, 0]$$

### 5.2 雙基準學習模型後端

1. **`DLinear`（純 NumPy 輕量預設，`NumpyDLinearForecaster`）**：
   - 可選啟用 **RevIN**（實例正規化：逐視窗減均值除標準差並於目標輸出端精確逆變換，吸收跨場次／懸吊預載偏移）。
   - 使用 **SeriesDecomp** 將每個視窗拆分為季節項與趨勢項並展平拼接，以 **Huber IRLS（$\delta = 1.345$）＋ L2 Ridge 正則化**求解全域最佳權重，抵抗路緣石尖峰離群值。
   - 零 PyTorch 依賴，純 CPU 毫秒級完成，適合直接打包為輕量 `.exe`。
2. **`iTransformer`（PyTorch 跨通道注意力選用，`TorchITransformerForecaster`）**：
   - 將每個物理特徵的整段歷史序列編碼為單一 Token（`Linear(L -> d_model)`），於特徵維度執行 Pre-Norm Multi-Head Self-Attention 捕捉速度、曲率與雙高度感測器之間的非線性物理關聯。
   - 以 `HuberLoss`、`AdamW`、L2 梯度裁剪與時間序驗證早停訓練；僅於選用時動態匯入 `torch`。

### 5.3 Purged 無偏殘差尺度校正與熱點萃取

- 為避免基準圈過擬合導致異常分數被誇大，先於基準圈前段訓練、扣除隔離帶 `embargo = H` 後於尾端驗證段計算誤差 $|y - \hat{y}|$，以穩健尺度（MAD 與 RMSE 取最大並設安全下限）建立單位無關的異常分數：
  $$s_t^{(c)} = \frac{|y_t^{(c)} - \hat{y}_t^{(c)}|}{\sigma_{\text{baseline}}^{(c)}}$$
- 綜合模式（`ALL`）下以多通道均方根彙整 $s_t = \sqrt{\frac{1}{K}\sum_c (s_t^{(c)})^2}$，並萃取彼此間隔 $\ge 15$ 筆的 Top-K 異常熱點（`AnomalyHotspot`），記錄主因通道、原始殘差、座標與時間戳。
- 2D 軌跡畫布以 `LineCollection`（`RdYlGn_r` 色階：綠＝貼近基準，黃→紅＝異常高殘差）搭配色條門檻線與 `#1`～`#5` 熱點標註呈現；主時序圖同步繪製基準預測虛線與超標淡紅色塊。

---

## 6. 互動防顫與防崩潰設計

1. **左鍵拖曳阻斷（`TimeSeriesPlot._on_drag_event`）**：處於起點設定模式或防震鎖期間直接阻斷拖曳啟動，避免滑鼠狀態沾黏。
2. **焦點釋放與 500ms `QTimer` 防震盾（`TimeSeriesPlot._on_click`）**：在時序圖選定起點時立即呼叫 `event.canvas.release_mouse(event.inaxes)` 並啟用 `_just_set_start_point` 鎖定 500 毫秒，過濾放開滑鼠瞬間的微幅抖動與誤觸。
3. **安全 Artist 移除（`_safe_remove_artist`）**：統一封裝 `(NotImplementedError, ValueError, AttributeError)` 防護，避免 `ax.clear()` 後重複清理舊標記造成主執行緒異常。
4. **熱圖色條安全回收（`TrackPlot._remove_colorbar`）**：進入異常熱圖前凍結保存原始 `self.ax` 座標軸幾何位置，離開熱圖模式時移除 `colorbar` 並精準還原，確保 `track_ax` 實例不變且畫布絕不因反覆切換而縮水。

---

## 7. 安裝、打包與測試指令

```bash
# 安裝依賴並啟動程式
pip install -r requirements.txt
python main.py
```

執行完整單元與 PyQt5 Offscreen 整合測試（共 26 項測試）：

```bash
python -m unittest discover -s tests -v
```

打包 Windows 單檔執行檔（若開發環境裝有 PyTorch，建議加上 `--exclude-module torch` 維持精簡體積，所有預設功能含 `SeriesDecomp` 與 `DLinear` 異常熱圖皆為純 NumPy 執行）：

```powershell
pyinstaller --onefile --windowed --noconsole --icon=icon/002.ico --add-data "icon/002.ico;icon" --exclude-module torch --name route_map main.py
```
