"""CSV 檔案安全載入與遙測座標欄位偵測工具。"""

from __future__ import annotations

import logging
from typing import Optional, Tuple

import pandas as pd

logger = logging.getLogger(__name__)


def read_csv_safe(path: str) -> pd.DataFrame:
    """安全讀取 CSV，依序嘗試 utf-8-sig、utf-8 與 gbk 編碼。"""
    last_error: Optional[Exception] = None
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return pd.read_csv(path, encoding=encoding)
        except UnicodeDecodeError as exc:
            last_error = exc
    assert last_error is not None
    raise last_error


def detect_coord_columns(df: pd.DataFrame) -> Optional[Tuple[str, str]]:
    """偵測 DataFrame 中的 2D 座標欄位，回傳 (x_col, y_col) 或 None。"""
    if df is None or df.empty:
        return None
    if "X" in df.columns and "Y" in df.columns:
        return ("X", "Y")
    if "Longitude" in df.columns and "Latitude" in df.columns:
        return ("Longitude", "Latitude")
    return None


def get_coord_labels(x_col: str, y_col: str) -> Tuple[str, str]:
    """依據座標欄位名稱回傳對應的圖表軸標籤。"""
    if x_col == "Longitude" and y_col == "Latitude":
        return ("經度", "緯度")
    return (x_col, y_col)
