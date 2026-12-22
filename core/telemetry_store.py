"""全域遙測數據單一狀態來源（Single Source of Truth）。"""

from __future__ import annotations

import os
from typing import Dict, List, Optional, Sequence, Tuple

import pandas as pd

from core.dsp_filter import filter_datasets
from core.lap_analyzer import LapRange, analyze_laps, extract_lap_slices
from core.lap_anomaly_detector import LapAnomalyResult, analyze_lap_anomaly


class TelemetryStore:
    """集中管理載入的原始檔案、濾波後資料、起點位置與單圈切割狀態。"""

    def __init__(self) -> None:
        self.loaded_files: List[Tuple[str, pd.DataFrame]] = []
        self.raw_datasets: List[pd.DataFrame] = []
        self.active_datasets: List[pd.DataFrame] = []
        self.file_names: List[str] = []

        self.start_point_index: Optional[int] = None
        self.discovered_laps: List[LapRange] = []

        self.selected_items: List[Dict[str, object]] = []
        self.selected_lap_dfs: List[pd.DataFrame] = []
        self.range_index_mapping: Dict[int, Dict[str, int]] = {}

        self.current_filter_type: str = "WMA"
        self.current_filter_window: int = 0
        self.anomaly_result: Optional[LapAnomalyResult] = None

    @property
    def has_data(self) -> bool:
        return bool(self.active_datasets)

    @property
    def is_lap_mode(self) -> bool:
        return bool(self.selected_lap_dfs)

    @property
    def is_anomaly_mode(self) -> bool:
        return self.anomaly_result is not None

    def set_files(self, loaded_files: Sequence[Tuple[str, pd.DataFrame]]) -> None:
        """設定新載入的 (路徑, DataFrame) 清單並重置所有衍生態。"""
        valid = [(path, df.copy()) for path, df in loaded_files if isinstance(df, pd.DataFrame)]
        self.loaded_files = valid
        self.file_names = [os.path.basename(path) for path, _ in valid]
        self.raw_datasets = [df.copy() for _, df in valid]
        self.active_datasets = [df.copy() for _, df in valid]
        self.current_filter_window = 0
        self.clear_start_point()
        self.exit_lap_mode()
        self.exit_anomaly_mode()

    def reset_to_raw(self) -> None:
        """恢復為原始未濾波資料並清除單圈與起點狀態。"""
        self.active_datasets = [df.copy() for df in self.raw_datasets]
        self.current_filter_window = 0
        self.clear_start_point()
        self.exit_lap_mode()
        self.exit_anomaly_mode()

    def apply_filter(self, filter_type: str, window_size: int) -> List[pd.DataFrame]:
        """以 raw_datasets 為基準套用 DSP 濾波（window_size <= 1 時無損還原）。"""
        self.current_filter_type = filter_type
        self.current_filter_window = int(window_size)
        self.active_datasets = filter_datasets(
            self.raw_datasets,
            filter_type=filter_type,
            window_size=window_size,
        )
        self.exit_lap_mode()
        self.exit_anomaly_mode()
        return self.active_datasets

    def set_start_point(
        self,
        start_index: int,
        tolerance: float = 0.00004,
        min_lap_seconds: float = 5.0,
    ) -> List[LapRange]:
        """設定起點並對所有 active_datasets 執行單圈探勘。"""
        self.start_point_index = int(start_index)
        self.discovered_laps = analyze_laps(
            self.active_datasets,
            start_index=self.start_point_index,
            tolerance=tolerance,
            min_lap_seconds=min_lap_seconds,
        )
        return self.discovered_laps

    def clear_start_point(self) -> None:
        self.start_point_index = None
        self.discovered_laps = []
        self.exit_anomaly_mode()

    def enter_lap_mode(self, checked_items: Sequence[Dict[str, object]]) -> List[pd.DataFrame]:
        """切入單圈對比模式，切片提取所選單圈並建立絕對索引映射。"""
        items_list = list(checked_items)
        dfs, mapping = extract_lap_slices(
            checked_items=items_list,
            datasets=self.active_datasets,
            discovered_laps=self.discovered_laps,
            existing_mapping=self.range_index_mapping,
        )
        if not dfs:
            return []
        self.exit_anomaly_mode()
        self.selected_items = items_list
        self.selected_lap_dfs = dfs
        self.range_index_mapping = mapping
        return dfs

    def exit_lap_mode(self) -> None:
        self.selected_items = []
        self.selected_lap_dfs = []
        self.range_index_mapping = {}

    def exit_anomaly_mode(self) -> None:
        self.anomaly_result = None

    def get_lap_by_id(self, run_id: int) -> Optional[LapRange]:
        for lap in self.discovered_laps:
            if lap.range_number == run_id:
                return lap
        return None

    def get_lap_slice(self, run_id: int) -> Optional[pd.DataFrame]:
        """依據單圈編號自 active_datasets 切片提取該單圈 DataFrame。"""
        lap = self.get_lap_by_id(run_id)
        if lap is None or not (0 <= lap.file_index < len(self.active_datasets)):
            return None
        source_df = self.active_datasets[lap.file_index]
        if source_df is None or source_df.empty:
            return None
        start = max(0, min(lap.start_index, len(source_df) - 1))
        end = max(start, min(lap.end_index, len(source_df) - 1))
        sliced = source_df.iloc[start : end + 1].copy()
        sliced.reset_index(drop=True, inplace=True)
        return sliced

    def suggest_default_lap_pair(self) -> Optional[Tuple[int, int]]:
        """建議預設的 (基準單圈ID, 評估單圈ID)：優先選取最快有效單圈作為基準。"""
        if not self.discovered_laps:
            return None
        valid_laps = [lap for lap in self.discovered_laps if lap.duration >= 15.0]
        pool = valid_laps if valid_laps else list(self.discovered_laps)
        fastest = min(pool, key=lambda lap: lap.duration)
        baseline_id = fastest.range_number
        other = next((lap.range_number for lap in self.discovered_laps if lap.range_number != baseline_id), baseline_id)
        return (baseline_id, other)

    def run_lap_anomaly_analysis(
        self,
        baseline_run_id: int,
        target_run_id: int,
        model_type: str = "dlinear",
        target_channel: str = "ALL",
        look_back: int = 12,
        horizon: int = 5,
        use_revin: bool = True,
        threshold_sigma: float = 2.5,
    ) -> LapAnomalyResult:
        """執行單圈基準學習與殘差異常偵測，並切換至異常熱圖狀態。"""
        baseline_df = self.get_lap_slice(baseline_run_id)
        target_df = self.get_lap_slice(target_run_id)
        if baseline_df is None or target_df is None:
            raise ValueError("無法提取指定的基準單圈或評估單圈資料")

        result = analyze_lap_anomaly(
            baseline_df=baseline_df,
            target_df=target_df,
            baseline_run_id=baseline_run_id,
            baseline_label=self.get_run_label(baseline_run_id),
            target_run_id=target_run_id,
            target_label=self.get_run_label(target_run_id),
            model_type=model_type,
            target_channel=target_channel,
            look_back=look_back,
            horizon=horizon,
            use_revin=use_revin,
            threshold_sigma=threshold_sigma,
        )
        self.exit_lap_mode()
        self.anomaly_result = result
        return result

    def get_file_name(self, file_idx: int) -> str:
        if 0 <= file_idx < len(self.file_names):
            return self.file_names[file_idx]
        return f"數據集 {file_idx + 1}"

    def get_run_label(self, range_id: int, file_idx: Optional[int] = None) -> str:
        """取得單圈圖例與高亮標籤名稱，例如 'Run 1 (test.csv)'。"""
        resolved_idx = file_idx
        if resolved_idx is None and range_id in self.range_index_mapping:
            resolved_idx = self.range_index_mapping[range_id].get("file_index")
        if resolved_idx is None:
            for lap in self.discovered_laps:
                if lap.range_number == range_id:
                    resolved_idx = lap.file_index
                    break
        if resolved_idx is not None and 0 <= resolved_idx < len(self.file_names):
            return f"Run {range_id} ({self.file_names[resolved_idx]})"
        return f"Run {range_id}"
