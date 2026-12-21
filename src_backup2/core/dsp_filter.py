"""數位訊號處理（DSP）濾波演算法模組。

純數值計算實作，不依賴 PyQt5 或 Matplotlib，便於擴充與單元測試。
"""

from __future__ import annotations

from typing import Iterable, List, Sequence

import numpy as np
import pandas as pd

TARGET_COLUMNS: Sequence[str] = ("R Scale 1", "R Scale 2")
SUPPORTED_FILTERS: Sequence[str] = ("WMA", "EMA")


def apply_wma(series: np.ndarray, window_size: int) -> np.ndarray:
    """加權移動平均（Weighted Moving Average, WMA）離散摺積運算。"""
    values = np.asarray(series, dtype=float)
    if len(values) == 0 or window_size <= 1:
        return values.copy()
    effective_window = min(int(window_size), len(values))
    if effective_window <= 1:
        return values.copy()
    weights = np.arange(1, effective_window + 1, dtype=float)
    return np.convolve(values, weights[::-1], mode="valid") / weights.sum()


def apply_ema(series: pd.Series, window_size: int) -> np.ndarray:
    """指數移動平均（Exponential Moving Average, EMA）運算。"""
    if len(series) == 0 or window_size <= 1:
        return series.to_numpy(dtype=float, copy=True)
    return series.ewm(span=int(window_size), adjust=False).mean().to_numpy()


def filter_dataframe(
    df: pd.DataFrame,
    filter_type: str = "WMA",
    window_size: int = 10,
    target_columns: Iterable[str] = TARGET_COLUMNS,
) -> pd.DataFrame:
    """對單一遙測 DataFrame 套用指定 DSP 濾波並進行長度對齊與索引重設。

    不會修改輸入的原始 DataFrame；當 window_size <= 1 時直接回傳原始副本。
    """
    if df is None or df.empty:
        return df.copy() if isinstance(df, pd.DataFrame) else df

    filter_key = filter_type.upper()
    if filter_key not in SUPPORTED_FILTERS:
        raise ValueError(f"不支援的濾波器類型: {filter_type}（支援: {', '.join(SUPPORTED_FILTERS)}）")

    if window_size <= 1:
        return df.copy()

    min_offset = 0
    filtered_series = {}

    for col in target_columns:
        if col not in df.columns:
            continue
        if filter_key == "WMA":
            raw_values = df[col].to_numpy()
            if len(raw_values) <= 1:
                continue
            smoothed = apply_wma(raw_values, window_size)
            offset = len(df) - len(smoothed)
            min_offset = max(min_offset, offset)
            filtered_series[col] = smoothed
        elif filter_key == "EMA":
            filtered_series[col] = apply_ema(df[col], window_size)

    if not filtered_series:
        return df.copy()

    aligned_df = df.iloc[min_offset:].copy()
    for col, values in filtered_series.items():
        if len(values) == len(df):
            aligned_df[col] = values[min_offset:]
        else:
            aligned_df[col] = values

    aligned_df.reset_index(drop=True, inplace=True)
    return aligned_df


def filter_datasets(
    raw_dfs: Sequence[pd.DataFrame],
    filter_type: str = "WMA",
    window_size: int = 10,
    target_columns: Iterable[str] = TARGET_COLUMNS,
) -> List[pd.DataFrame]:
    """對多個遙測 DataFrame 統一套用 DSP 濾波，保留原始資料不變。"""
    return [
        filter_dataframe(df, filter_type=filter_type, window_size=window_size, target_columns=target_columns)
        for df in raw_dfs
    ]
