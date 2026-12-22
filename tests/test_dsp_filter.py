"""DSP 濾波演算法單元測試。"""

import unittest

import numpy as np
import pandas as pd

from core.dsp_filter import (
    SEASONAL_SUFFIX,
    TREND_SUFFIX,
    apply_ema,
    apply_series_decomp,
    apply_wma,
    decompose_dataframe,
    filter_dataframe,
    filter_datasets,
)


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

    def test_apply_series_decomp_exact_reconstruction_and_clamping(self):
        t = np.linspace(0, 4 * np.pi, 120)
        low_freq = 70.0 + 15.0 * np.sin(t)
        high_freq = 3.0 * np.sin(15 * t)
        signal = low_freq + high_freq

        trend, seasonal = apply_series_decomp(signal, window_size=11)
        self.assertEqual(len(trend), len(signal))
        self.assertEqual(len(seasonal), len(signal))
        np.testing.assert_allclose(trend + seasonal, signal, atol=1e-12)

        # 低頻趨勢應貼近真實低頻波，高頻分量均值應接近 0
        corr = float(np.corrcoef(trend, low_freq)[0, 1])
        self.assertGreater(corr, 0.98)
        self.assertLess(abs(float(np.mean(seasonal))), 0.5)

        # 偶數視窗與超大視窗（含偶數長度序列）皆可安全夾緊且無損還原
        short_sig = np.array([1.0, 4.0, 2.0, 5.0, 3.0, 6.0])
        tr_clamped, se_clamped = apply_series_decomp(short_sig, window_size=100)
        self.assertEqual(len(tr_clamped), len(short_sig))
        np.testing.assert_allclose(tr_clamped + se_clamped, short_sig, atol=1e-12)

    def test_filter_dataframe_series_decomp_modes(self):
        raw_df = pd.DataFrame(
            {
                "G Speed": np.linspace(20, 120, 40),
                "R Scale 1": 70.0 + 10.0 * np.sin(np.linspace(0, 2 * np.pi, 40)) + np.tile([2.0, -2.0], 20),
                "R Scale 2": 50.0 + 8.0 * np.cos(np.linspace(0, 2 * np.pi, 40)) + np.tile([-1.5, 1.5], 20),
            }
        )
        snapshot = raw_df.copy()

        # 1. DECOMP_SPLIT: 保留原欄位並附加 Trend + Seasonal，且精確相加還原
        split_df = filter_dataframe(raw_df, filter_type="DECOMP_SPLIT", window_size=9)
        self.assertEqual(len(split_df), len(raw_df))
        for col in ("R Scale 1", "R Scale 2"):
            self.assertIn(f"{col}{TREND_SUFFIX}", split_df.columns)
            self.assertIn(f"{col}{SEASONAL_SUFFIX}", split_df.columns)
            np.testing.assert_allclose(
                split_df[f"{col}{TREND_SUFFIX}"].to_numpy() + split_df[f"{col}{SEASONAL_SUFFIX}"].to_numpy(),
                raw_df[col].to_numpy(),
                atol=1e-12,
            )

        # 2. DECOMP_TREND & DECOMP_SEASONAL: 單獨輸出低頻／高頻且不截斷長度
        trend_df = filter_dataframe(raw_df, filter_type="DECOMP_TREND", window_size=9)
        seasonal_df = filter_dataframe(raw_df, filter_type="DECOMP_SEASONAL", window_size=9)
        self.assertEqual(len(trend_df), len(raw_df))
        self.assertEqual(len(seasonal_df), len(raw_df))
        np.testing.assert_allclose(
            trend_df["R Scale 1"].to_numpy() + seasonal_df["R Scale 1"].to_numpy(),
            raw_df["R Scale 1"].to_numpy(),
            atol=1e-12,
        )

        # 3. 原始資料未受污染，且 decompose_dataframe 與 DECOMP_SPLIT 一致
        pd.testing.assert_frame_equal(raw_df, snapshot)
        pd.testing.assert_frame_equal(split_df, decompose_dataframe(raw_df, window_size=9))

        # 4. window <= 1 還原為純原始欄位（不含附加欄位）
        restored = filter_dataframe(raw_df, filter_type="DECOMP_SPLIT", window_size=0)
        pd.testing.assert_frame_equal(restored, snapshot)


if __name__ == "__main__":
    unittest.main()
