"""單圈基準學習與 2D 軌跡異常殘差偵測單元測試。"""

import os
import unittest

import numpy as np
import pandas as pd

from core.csv_loader import read_csv_safe
from core.lap_analyzer import analyze_laps
from core.lap_anomaly_detector import (
    analyze_lap_anomaly,
    build_sliding_windows,
    build_telemetry_features,
    is_torch_available,
    series_decomp_numpy,
)


def _make_synthetic_lap(
    n: int = 200,
    seed: int = 42,
    r1_offset: float = 0.0,
    inject_spike_slice=None,
    spike_channel: str = "R Scale 1",
    spike_delta: float = -30.0,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    angles = np.linspace(0, 2 * np.pi, n)
    speed = 110.0 + 45.0 * np.sin(angles) + 15.0 * np.cos(2 * angles) + rng.normal(0, 0.4, n)
    r1 = 72.0 + r1_offset - 12.0 * np.cos(angles) + 4.0 * np.sin(2 * angles) + rng.normal(0, 0.25, n)
    r2 = 58.0 + 10.0 * np.cos(angles) - 3.0 * np.sin(2 * angles) + rng.normal(0, 0.25, n)

    df = pd.DataFrame(
        {
            "Time": pd.date_range("2026-01-01 10:00:00", periods=n, freq="100ms"),
            "G Speed": speed,
            "R Scale 1": r1,
            "R Scale 2": r2,
            "Longitude": 120.685 + 0.004 * np.cos(angles),
            "Latitude": 24.319 + 0.002 * np.sin(angles),
        }
    )
    if inject_spike_slice is not None:
        df.loc[inject_spike_slice, spike_channel] += spike_delta
    return df


class TestLapAnomalyDetector(unittest.TestCase):
    def test_series_decomp_reconstructs_original_and_preserves_shape(self):
        rng = np.random.default_rng(0)
        x = rng.normal(size=(8, 12, 5))
        seasonal, trend = series_decomp_numpy(x, kernel_size=5)
        self.assertEqual(seasonal.shape, x.shape)
        self.assertEqual(trend.shape, x.shape)
        np.testing.assert_allclose(seasonal + trend, x, atol=1e-12)

    def test_causal_features_and_windows_no_future_leakage(self):
        df = _make_synthetic_lap(n=80, seed=1)
        df_mut = df.copy()
        df_mut.loc[50:, "G Speed"] += 500.0
        df_mut.loc[50:, "R Scale 1"] -= 200.0

        f1, names = build_telemetry_features(df, target_col="R Scale 1")
        f2, _ = build_telemetry_features(df_mut, target_col="R Scale 1")
        self.assertEqual(names[0], "R Scale 1")
        np.testing.assert_allclose(f1[:50], f2[:50], atol=1e-12)

        X1, y1, idx1 = build_sliding_windows(f1, look_back=10, horizon=4)
        X2, y2, _ = build_sliding_windows(f2, look_back=10, horizon=4)
        before_mask = idx1 < 50
        np.testing.assert_allclose(X1[before_mask], X2[before_mask], atol=1e-12)
        np.testing.assert_allclose(y1[before_mask], y2[before_mask], atol=1e-12)

    def test_dlinear_detects_injected_anomaly_spike_at_exact_corner(self):
        base_lap = _make_synthetic_lap(n=200, seed=10)
        target_lap = _make_synthetic_lap(
            n=200,
            seed=11,
            inject_spike_slice=slice(110, 118),
            spike_channel="R Scale 1",
            spike_delta=-28.0,
        )

        result = analyze_lap_anomaly(
            baseline_df=base_lap,
            target_df=target_lap,
            model_type="dlinear",
            target_channel="ALL",
            look_back=12,
            horizon=5,
            use_revin=True,
            threshold_sigma=2.5,
        )

        self.assertEqual(len(result.scores), len(target_lap))
        self.assertGreater(len(result.hotspots), 0)
        top = result.hotspots[0]
        self.assertGreaterEqual(top.index, 105)
        self.assertLessEqual(top.index, 125)
        self.assertEqual(top.dominant_channel, "R Scale 1")
        self.assertGreater(top.score, 4.0)

        # 正常區段中位數應遠低於異常峰值
        normal_median = float(np.median(result.scores[30:95]))
        self.assertLess(normal_median, top.score * 0.35)

    def test_revin_handles_baseline_preload_offset_without_false_alarm(self):
        base_lap = _make_synthetic_lap(n=200, seed=20, r1_offset=0.0)
        shifted_lap = _make_synthetic_lap(n=200, seed=21, r1_offset=25.0)

        result = analyze_lap_anomaly(
            baseline_df=base_lap,
            target_df=shifted_lap,
            model_type="dlinear",
            target_channel="R Scale 1",
            look_back=12,
            horizon=5,
            use_revin=True,
            threshold_sigma=2.5,
        )

        # RevIN 應吸收均勻預載偏移，不應導致整圈誤報為異常
        self.assertLess(result.anomaly_ratio, 15.0)
        self.assertLess(result.target_rmse["R Scale 1"], result.baseline_rmse["R Scale 1"] * 2.5)

    @unittest.skipUnless(is_torch_available(), "PyTorch 未安裝，略過 iTransformer 測試")
    def test_itransformer_backend_detects_injected_anomaly(self):
        base_lap = _make_synthetic_lap(n=180, seed=30)
        target_lap = _make_synthetic_lap(
            n=180,
            seed=31,
            inject_spike_slice=slice(100, 108),
            spike_channel="R Scale 1",
            spike_delta=-25.0,
        )

        result = analyze_lap_anomaly(
            baseline_df=base_lap,
            target_df=target_lap,
            model_type="itransformer",
            target_channel="R Scale 1",
            look_back=12,
            horizon=5,
            use_revin=True,
            threshold_sigma=2.5,
        )

        self.assertTrue(np.isfinite(result.scores).all())
        self.assertGreater(len(result.hotspots), 0)
        top = result.hotspots[0]
        self.assertGreaterEqual(top.index, 95)
        self.assertLessEqual(top.index, 118)
        self.assertGreater(top.score, 2.5)

    def test_real_rims_csv_end_to_end(self):
        csv_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "RIMS_20230915_140845_114.csv",
        )
        if not os.path.exists(csv_path):
            self.skipTest("範例 RIMS CSV 不存在")

        df = read_csv_safe(csv_path)
        laps = analyze_laps([df], start_index=7800)
        valid_laps = [lap for lap in laps if lap.data_count >= 100]
        self.assertGreaterEqual(len(valid_laps), 2)

        base_lap = df.iloc[valid_laps[0].start_index : valid_laps[0].end_index + 1].reset_index(drop=True)
        targ_lap = df.iloc[valid_laps[1].start_index : valid_laps[1].end_index + 1].reset_index(drop=True)

        result = analyze_lap_anomaly(
            baseline_df=base_lap,
            target_df=targ_lap,
            model_type="dlinear",
            target_channel="ALL",
            look_back=12,
            horizon=5,
            use_revin=True,
            threshold_sigma=2.5,
        )
        self.assertEqual(len(result.scores), len(targ_lap))
        self.assertTrue(np.isfinite(result.scores).all())
        self.assertGreater(len(result.hotspots), 0)


if __name__ == "__main__":
    unittest.main()
