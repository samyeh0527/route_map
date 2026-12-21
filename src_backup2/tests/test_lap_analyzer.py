"""單圈探勘演算法、範圍切片路由與安全 CSV 讀檔單元測試。"""

import os
import tempfile
import time
import unittest

import numpy as np
import pandas as pd

from core.csv_loader import detect_coord_columns, read_csv_safe
from core.lap_analyzer import analyze_laps, extract_lap_slices


def _make_circuit_df(n_laps=3, points_per_lap=30, start_time="2026-01-01 00:00:00", offset_x=0.0):
    """建立包含多圈重複經過起點座標的測試軌跡資料。"""
    total = n_laps * points_per_lap + 1
    angles = np.linspace(0, n_laps * 2 * np.pi, total)
    times = pd.date_range(start_time, periods=total, freq="1s")
    return pd.DataFrame(
        {
            "Time": times,
            "G Speed": 60.0 + 5.0 * np.sin(angles),
            "R Scale 1": 10.0 + np.cos(angles),
            "R Scale 2": 20.0 + np.sin(angles),
            "Longitude": 121.5 + offset_x + 0.002 * np.cos(angles),
            "Latitude": 25.0 + 0.002 * np.sin(angles),
        }
    )


def _reference_naive_analyze(datasets, start_index, tolerance=0.00004, min_lap_seconds=5.0):
    """對照組：與舊版逐筆迴圈語意一致的參考實作，用於驗證向量化結果完全一致。"""
    ref = datasets[0]
    sx, sy = ref["Longitude"].iloc[start_index], ref["Latitude"].iloc[start_index]
    results = []
    run_id = 1
    for fidx, df in enumerate(datasets):
        times = pd.to_datetime(df["Time"])
        last_match = None
        in_range = False
        for i in range(len(df)):
            if abs(df["Longitude"].iloc[i] - sx) <= tolerance and abs(df["Latitude"].iloc[i] - sy) <= tolerance:
                if not in_range and last_match is not None:
                    dt = (times.iloc[i] - times.iloc[last_match]).total_seconds()
                    if dt >= min_lap_seconds:
                        results.append((run_id, fidx, last_match, i))
                        run_id += 1
                        in_range = True
                last_match = i
            else:
                if in_range:
                    in_range = False
    return results


class TestLapAnalyzer(unittest.TestCase):
    def test_vectorized_analyze_matches_reference_multi_file(self):
        df1 = _make_circuit_df(n_laps=3, points_per_lap=20)
        df2 = _make_circuit_df(n_laps=2, points_per_lap=25, start_time="2026-01-01 01:00:00")

        laps = analyze_laps([df1, df2], start_index=0)
        ref = _reference_naive_analyze([df1, df2], start_index=0)

        got = [(lap.range_number, lap.file_index, lap.start_index, lap.end_index) for lap in laps]
        self.assertEqual(got, ref)
        self.assertEqual(len(laps), 5)  # 3 laps in file 0 + 2 laps in file 1
        self.assertEqual([lap.file_index for lap in laps], [0, 0, 0, 1, 1])

    def test_time_lock_prevents_duplicate_counts_within_5_seconds(self):
        # 連續 4 秒都在起點容差內，然後第 10 秒才繞完一圈回來
        times = pd.date_range("2026-01-01 00:00:00", periods=15, freq="1s")
        lons = [121.5, 121.5, 121.5, 121.5, 121.51, 121.52, 121.53, 121.52, 121.51, 121.5, 121.5, 121.51, 121.52, 121.51, 121.5]
        lats = [25.0] * 15
        df = pd.DataFrame({"Time": times, "Longitude": lons, "Latitude": lats})

        laps = analyze_laps([df], start_index=0)
        # 第一次通過結束於 index=3 (00:00:03)，第二次回到起點於 index=9 (00:00:09, dt=6s >= 5s) -> 計 1 圈
        # 第三次回來於 index=14 (00:00:14) 與 index=10 (00:00:10) 差 4s < 5s -> 不計
        self.assertEqual(len(laps), 1)
        self.assertEqual((laps[0].start_index, laps[0].end_index), (3, 9))
        self.assertEqual(laps[0].duration_str, "00:00:06")

    def test_vectorized_performance_large_dataset(self):
        big_df = _make_circuit_df(n_laps=50, points_per_lap=1000)  # 50,001 rows
        t0 = time.perf_counter()
        laps = analyze_laps([big_df], start_index=0)
        elapsed = time.perf_counter() - t0
        self.assertEqual(len(laps), 50)
        self.assertLess(elapsed, 1.0, f"Vectorized lap analysis took too long: {elapsed:.3f}s")

    def test_extract_lap_slices_routing_and_clamping(self):
        df1 = _make_circuit_df(n_laps=2, points_per_lap=15)
        df2 = _make_circuit_df(n_laps=2, points_per_lap=20)
        checked = [
            {"id": 1, "file_index": 0, "description": "start_index:2,end_index:10"},
            {"id": 2, "file_index": 1, "description": "start_index:5,end_index:999"},
        ]
        dfs, mapping = extract_lap_slices(checked, [df1, df2])
        self.assertEqual(len(dfs), 2)
        self.assertEqual(len(dfs[0]), 9)
        self.assertEqual(mapping[1], {"original_start": 2, "original_end": 10, "file_index": 0})
        self.assertEqual(mapping[2]["original_end"], len(df2) - 1)
        self.assertEqual(mapping[2]["file_index"], 1)

    def test_read_csv_safe_utf8_and_gbk_and_coord_detection(self):
        sample = pd.DataFrame({"欄位": ["測試"], "X": [1.0], "Y": [2.0]})
        with tempfile.TemporaryDirectory() as tmpdir:
            utf8_path = os.path.join(tmpdir, "utf8.csv")
            gbk_path = os.path.join(tmpdir, "gbk.csv")
            sample.to_csv(utf8_path, index=False, encoding="utf-8-sig")
            sample.to_csv(gbk_path, index=False, encoding="gbk")

            loaded_utf8 = read_csv_safe(utf8_path)
            loaded_gbk = read_csv_safe(gbk_path)
            self.assertEqual(detect_coord_columns(loaded_utf8), ("X", "Y"))
            self.assertEqual(loaded_gbk["欄位"].iloc[0], "測試")


if __name__ == "__main__":
    unittest.main()
