"""TelemetryStore 單一狀態來源單元測試。"""

import unittest

import numpy as np
import pandas as pd

from core.telemetry_store import TelemetryStore


def _make_df(n=40):
    angles = np.linspace(0, 4 * np.pi, n)
    return pd.DataFrame(
        {
            "Time": pd.date_range("2026-01-01 00:00:00", periods=n, freq="1s"),
            "G Speed": 50.0 + 5.0 * np.sin(angles),
            "R Scale 1": 100.0 + 10.0 * np.cos(angles),
            "R Scale 2": 200.0 + 10.0 * np.sin(angles),
            "Longitude": 121.5 + 0.002 * np.cos(angles),
            "Latitude": 25.0 + 0.002 * np.sin(angles),
        }
    )


class TestTelemetryStore(unittest.TestCase):
    def test_store_filter_and_restore_lifecycle(self):
        store = TelemetryStore()
        df1 = _make_df(40)
        df2 = _make_df(50)
        store.set_files([("C:/tmp/run_a.csv", df1), ("C:/tmp/run_b.csv", df2)])

        self.assertTrue(store.has_data)
        self.assertEqual(store.file_names, ["run_a.csv", "run_b.csv"])

        # WMA(10) -> WMA(15) 不疊加截短
        store.apply_filter("WMA", 10)
        self.assertEqual(len(store.active_datasets[0]), 31)
        store.apply_filter("WMA", 15)
        self.assertEqual(len(store.active_datasets[0]), 26)
        self.assertEqual(len(store.raw_datasets[0]), 40)

        # EMA(5) -> 完整長度
        store.apply_filter("EMA", 5)
        self.assertEqual(len(store.active_datasets[0]), 40)

        # Window <= 1 -> 精確還原
        store.apply_filter("WMA", 0)
        pd.testing.assert_frame_equal(store.active_datasets[0], df1)
        pd.testing.assert_frame_equal(store.active_datasets[1], df2)

    def test_store_lap_mode_and_labels(self):
        store = TelemetryStore()
        df1 = _make_df(41)
        store.set_files([("D:/logs/track_01.csv", df1)])

        laps = store.set_start_point(0)
        self.assertGreaterEqual(len(laps), 1)
        self.assertEqual(store.get_run_label(1), "Run 1 (track_01.csv)")

        items = [lap.to_item_data() for lap in laps]
        dfs = store.enter_lap_mode(items)
        self.assertTrue(store.is_lap_mode)
        self.assertEqual(len(dfs), len(laps))

        store.reset_to_raw()
        self.assertFalse(store.is_lap_mode)
        self.assertIsNone(store.start_point_index)


if __name__ == "__main__":
    unittest.main()
