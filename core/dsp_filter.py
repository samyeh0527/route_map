"""數位訊號處理（DSP）濾波與 SeriesDecomp 高低頻分離演算法模組。

純數值計算實作，不依賴 PyQt5 或 Matplotlib，便於擴充與單元測試。
支援：
- WMA：加權移動平均（Weighted Moving Average）
- EMA：指數移動平均（Exponential Moving Average）
- SeriesDecomp（AAAI 2023 / 邊界複製對稱移動平均，零相位延遲且不截斷長度）：
  - DECOMP_SPLIT：同時輸出低頻趨勢 [Trend] 與高頻震動 [Seasonal]
  - DECOMP_TREND：以低頻趨勢（車身姿態）取代目標欄位
  - DECOMP_SEASONAL：以高頻震動（路面顛簸／彈跳殘差）取代目標欄位
"""

from __future__ import annotations

from typing import Iterable, List, Sequence, Tuple

import numpy as np
import pandas as pd

TARGET_COLUMNS: Sequence[str] = ("R Scale 1", "R Scale 2")
TREND_SUFFIX: str = " [Trend]"
SEASONAL_SUFFIX: str = " [Seasonal]"
SUPPORTED_FILTERS: Sequence[str] = (
    "WMA",
    "EMA",
    "DECOMP_SPLIT",
    "DECOMP_TREND",
    "DECOMP_SEASONAL",
)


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


def apply_series_decomp(series: np.ndarray, window_size: int) -> Tuple[np.ndarray, np.ndarray]:
    """SeriesDecomp 高低頻分離（邊界值複製補齊之對稱移動平均，保留原始長度）。

    將訊號無損分解為：
    - trend（低頻趨勢：車身重心轉移、長週期姿態變化）
    - seasonal（高頻震動：原訊號減去趨勢，對應路面顛簸與懸吊高頻震盪）

    嚴格滿足 `trend + seasonal == original` 且不截斷資料點數。
    """
    values = np.asarray(series, dtype=float)
    n = len(values)
    if n == 0 or window_size <= 1:
        return values.copy(), np.zeros_like(values)

    # 強制使用奇數對稱視窗核，並夾緊至 <= n 的最大奇數以維持精確對稱與原長
    kernel = int(window_size)
    if kernel % 2 == 0:
        kernel += 1
    max_odd = n if n % 2 == 1 else max(1, n - 1)
    kernel = min(kernel, max_odd)
    if kernel <= 1:
        return values.copy(), np.zeros_like(values)

    pad = (kernel - 1) // 2
    padded = np.pad(values, (pad, pad), mode="edge")
    csum = np.concatenate(([0.0], np.cumsum(padded)))
    trend = (csum[kernel:] - csum[:-kernel]) / float(kernel)
    seasonal = values - trend
    return trend, seasonal


def decompose_dataframe(
    df: pd.DataFrame,
    window_size: int = 11,
    target_columns: Iterable[str] = TARGET_COLUMNS,
) -> pd.DataFrame:
    """對 DataFrame 目標欄位執行 SeriesDecomp，附加 `[Trend]` 與 `[Seasonal]` 欄位。"""
    if df is None or df.empty:
        return df.copy() if isinstance(df, pd.DataFrame) else df

    out = df.copy()
    for col in target_columns:
        if col not in out.columns:
            continue
        trend, seasonal = apply_series_decomp(out[col].to_numpy(dtype=float), window_size)
        out[f"{col}{TREND_SUFFIX}"] = trend
        out[f"{col}{SEASONAL_SUFFIX}"] = seasonal
    return out


def filter_dataframe(
    df: pd.DataFrame,
    filter_type: str = "WMA",
    window_size: int = 10,
    target_columns: Iterable[str] = TARGET_COLUMNS,
) -> pd.DataFrame:
    """對單一遙測 DataFrame 套用指定 DSP 濾波或 SeriesDecomp 高低頻分離。

    不會修改輸入的原始 DataFrame；當 window_size <= 1 時直接回傳原始副本。
    """
    if df is None or df.empty:
        return df.copy() if isinstance(df, pd.DataFrame) else df

    filter_key = filter_type.upper()
    if filter_key not in SUPPORTED_FILTERS:
        raise ValueError(f"不支援的濾波器類型: {filter_type}（支援: {', '.join(SUPPORTED_FILTERS)}）")

    if window_size <= 1:
        return df.copy()

    if filter_key == "DECOMP_SPLIT":
        return decompose_dataframe(df, window_size=window_size, target_columns=target_columns)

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
        elif filter_key == "DECOMP_TREND":
            trend, _ = apply_series_decomp(df[col].to_numpy(dtype=float), window_size)
            filtered_series[col] = trend
        elif filter_key == "DECOMP_SEASONAL":
            _, seasonal = apply_series_decomp(df[col].to_numpy(dtype=float), window_size)
            filtered_series[col] = seasonal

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
    """對多個遙測 DataFrame 統一套用 DSP 濾波或高低頻分離，保留原始資料不變。"""
    return [
        filter_dataframe(df, filter_type=filter_type, window_size=window_size, target_columns=target_columns)
        for df in raw_dfs
    ]
