"""單圈自動化探勘與多檔案範圍切片路由演算法。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from core.csv_loader import detect_coord_columns


@dataclass(frozen=True)
class LapRange:
    """代表單一探勘出的單圈（Run）區間資訊。"""

    range_number: int
    start_index: int
    end_index: int
    start_time: pd.Timestamp
    end_time: pd.Timestamp
    duration: float
    duration_str: str
    data_count: int
    file_index: int

    def to_item_data(self) -> Dict[str, object]:
        """轉換為 UI 清單項目綁定的元數據字典。"""
        return {
            "id": self.range_number,
            "file_index": self.file_index,
            "description": f"start_index:{self.start_index},end_index:{self.end_index}",
        }


def format_duration(seconds: float) -> str:
    """將秒數格式化為 HH:MM:SS。"""
    total = max(0, int(seconds))
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def parse_range_description(description: str) -> Tuple[int, int]:
    """解析 'start_index:X,end_index:Y' 格式字串。"""
    indices: Dict[str, int] = {}
    for pair in description.split(","):
        key, value = pair.split(":")
        indices[key.strip()] = int(value.strip())
    return indices["start_index"], indices["end_index"]


def analyze_laps(
    datasets: Sequence[pd.DataFrame],
    start_index: int,
    tolerance: float = 0.00004,
    min_lap_seconds: float = 5.0,
) -> List[LapRange]:
    """以 NumPy 向量化空間容差與時間鎖對所有檔案執行單圈探勘。

    Args:
        datasets: 一個或多個遙測 DataFrame（基準起點座標取自 datasets[0]）。
        start_index: 基準起點在 datasets[0] 中的列索引。
        tolerance: 空間座標容差（經緯度預設 0.00004，約 4~5 公尺）。
        min_lap_seconds: 兩次通過起點的最小時間差（秒），防止重複計圈。
    """
    if not datasets:
        return []

    ref_df = datasets[0]
    if ref_df is None or ref_df.empty or not (0 <= start_index < len(ref_df)):
        return []

    ref_coords = detect_coord_columns(ref_df)
    if ref_coords is None:
        return []

    x_col_ref, y_col_ref = ref_coords
    start_x = float(ref_df[x_col_ref].iloc[start_index])
    start_y = float(ref_df[y_col_ref].iloc[start_index])

    laps: List[LapRange] = []
    global_run_counter = 1

    for file_idx, df in enumerate(datasets):
        if df is None or df.empty or "Time" not in df.columns:
            continue

        coords = detect_coord_columns(df)
        if coords is None:
            continue

        x_col, y_col = coords
        xs = df[x_col].to_numpy(dtype=float)
        ys = df[y_col].to_numpy(dtype=float)
        times = pd.to_datetime(df["Time"])
        time_ns = times.to_numpy(dtype="datetime64[ns]")

        # 向量化空間容差篩選：只迭代真正落於起點容差內的索引，效能遠優於逐筆 iloc
        in_tol = (np.abs(xs - start_x) <= tolerance) & (np.abs(ys - start_y) <= tolerance)
        match_indices = np.flatnonzero(in_tol)

        last_match_index: Optional[int] = None
        in_range = False

        for idx_val in match_indices:
            i = int(idx_val)
            # 若與上一次命中之間存在非容差點，表示已離開起點區，重置 in_range 狀態
            if last_match_index is not None and i > last_match_index + 1:
                in_range = False

            if not in_range and last_match_index is not None:
                time_diff = float((time_ns[i] - time_ns[last_match_index]) / np.timedelta64(1, "s"))
                if time_diff >= min_lap_seconds:
                    laps.append(
                        LapRange(
                            range_number=global_run_counter,
                            start_index=last_match_index,
                            end_index=i,
                            start_time=times.iloc[last_match_index],
                            end_time=times.iloc[i],
                            duration=time_diff,
                            duration_str=format_duration(time_diff),
                            data_count=i - last_match_index + 1,
                            file_index=file_idx,
                        )
                    )
                    global_run_counter += 1
                    in_range = True

            last_match_index = i

    return laps


def extract_lap_slices(
    checked_items: Sequence[Dict[str, object]],
    datasets: Sequence[pd.DataFrame],
    discovered_laps: Optional[Sequence[LapRange]] = None,
    existing_mapping: Optional[Dict[int, Dict[str, int]]] = None,
) -> Tuple[List[pd.DataFrame], Dict[int, Dict[str, int]]]:
    """依據勾選的單圈清單，從對應來源檔案切片並重置索引。

    Returns:
        (extracted_dfs, range_index_mapping)
    """
    if not checked_items or not datasets:
        return [], {}

    discovered_by_id = {lap.range_number: lap for lap in (discovered_laps or [])}
    extracted_dfs: List[pd.DataFrame] = []
    mapping: Dict[int, Dict[str, int]] = {}

    for item_data in checked_items:
        range_id = int(item_data["id"])
        start_idx, end_idx = parse_range_description(str(item_data["description"]))

        # 多級精確動態路由：item_data -> discovered_laps -> existing_mapping -> 餘數兜底
        if "file_index" in item_data and item_data["file_index"] is not None:
            file_idx = int(item_data["file_index"])
        elif range_id in discovered_by_id:
            file_idx = discovered_by_id[range_id].file_index
        elif existing_mapping and range_id in existing_mapping:
            file_idx = existing_mapping[range_id].get("file_index", 0)
        else:
            file_idx = (range_id - 1) % len(datasets)

        file_idx = max(0, min(file_idx, len(datasets) - 1))
        source_df = datasets[file_idx]
        if source_df is None or source_df.empty:
            continue

        clamped_start = max(0, min(start_idx, len(source_df) - 1))
        clamped_end = max(clamped_start, min(end_idx, len(source_df) - 1))

        range_df = source_df.iloc[clamped_start : clamped_end + 1].copy()
        range_df.reset_index(drop=True, inplace=True)

        mapping[range_id] = {
            "original_start": clamped_start,
            "original_end": clamped_end,
            "file_index": file_idx,
        }
        extracted_dfs.append(range_df)

    return extracted_dfs, mapping
