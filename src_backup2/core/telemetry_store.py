"""全域遙測數據單一狀態來源（Single Source of Truth）。"""

from __future__ import annotations

import os
from typing import Dict, List, Optional, Sequence, Tuple

import pandas as pd

from core.dsp_filter import filter_datasets
from core.lap_analyzer import LapRange, analyze_laps, extract_lap_slices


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

    @property
    def has_data(self) -> bool:
        return bool(self.active_datasets)

    @property
    def is_lap_mode(self) -> bool:
        return bool(self.selected_lap_dfs)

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

    def reset_to_raw(self) -> None:
        """恢復為原始未濾波資料並清除單圈與起點狀態。"""
        self.active_datasets = [df.copy() for df in self.raw_datasets]
        self.current_filter_window = 0
        self.clear_start_point()
        self.exit_lap_mode()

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
        self.selected_items = items_list
        self.selected_lap_dfs = dfs
        self.range_index_mapping = mapping
        return dfs

    def exit_lap_mode(self) -> None:
        self.selected_items = []
        self.selected_lap_dfs = []
        self.range_index_mapping = {}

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
