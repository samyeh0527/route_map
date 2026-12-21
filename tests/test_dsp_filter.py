"""DSP 濾波演算法單元測試。"""

import unittest

import numpy as np
import pandas as pd

from core.dsp_filter import apply_ema, apply_wma, filter_dataframe, filter_datasets


class TestDspFilter(unittest.TestCase):
    def test_apply_wma_exact_values(self):
        series = np.array([10.0, 20.0, 30.0, 40.0, 50.0])
        # Window 3, weights [1, 2, 3], sum = 6:
        # idx 0: (10*1 + 20*2 + 30*3) / 6 = 140/6
        # idx 1: (20*1 + 30*2 + 40*3) / 6 = 200/6
        # idx 2: (30*1 + 40*2 + 50*3) / 6 = 260/6
        result = apply_wma(series, window_size=3)
        expected = np.array([140.0 / 6.0, 200.0 / 6.0, 260.0 / 6.0])
        np.testing.assert_allclose(result, expected)

    def test_apply_wma_window_larger_than_length_clamps_cleanly(self):
        series = np.array([1.0, 2.0, 3.0, 4.0])
        result = apply_wma(series, window_size=100)
        # Effective window = 4, weights [1, 2, 3, 4], sum = 10 -> (1+4+9+16)/10 = 3.0
        np.testing.assert_allclose(result, np.array([3.0]))

    def test_apply_ema_matches_pandas_ewm(self):
        s = pd.Series([1.0, 5.0, 2.0, 8.0, 4.0, 9.0])
        result = apply_ema(s, window_size=4)
        expected = s.ewm(span=4, adjust=False).mean().to_numpy()
        np.testing.assert_allclose(result, expected)

    def test_filter_dataframe_does_not_mutate_input_and_restores_on_small_window(self):
        raw_df = pd.DataFrame(
            {
                "G Speed": np.linspace(10, 50, 20),
                "R Scale 1": np.sin(np.linspace(0, 3, 20)) * 10,
                "R Scale 2": np.cos(np.linspace(0, 3, 20)) * 5,
            }
        )
        snapshot = raw_df.copy()

        wma_df = filter_dataframe(raw_df, filter_type="WMA", window_size=5)
        self.assertEqual(len(wma_df), 16)
        self.assertEqual(list(wma_df.index), list(range(16)))
        # G Speed 應與尾端對齊而非重新計算
        np.testing.assert_allclose(wma_df["G Speed"].to_numpy(), raw_df["G Speed"].iloc[4:].to_numpy())
        # 原始資料未被修改
        pd.testing.assert_frame_equal(raw_df, snapshot)

        # window <= 1 完整還原
        restored = filter_dataframe(raw_df, filter_type="WMA", window_size=0)
        pd.testing.assert_frame_equal(restored, snapshot)

    def test_filter_datasets_multiple_and_invalid_type(self):
        df1 = pd.DataFrame({"R Scale 1": np.arange(15, dtype=float), "R Scale 2": np.arange(15, dtype=float)})
        df2 = pd.DataFrame({"R Scale 1": np.arange(25, dtype=float), "R Scale 2": np.arange(25, dtype=float)})

        out_ema = filter_datasets([df1, df2], filter_type="EMA", window_size=5)
        self.assertEqual([len(d) for d in out_ema], [15, 25])

        with self.assertRaises(ValueError):
            filter_datasets([df1], filter_type="UNKNOWN", window_size=5)


if __name__ == "__main__":
    unittest.main()
