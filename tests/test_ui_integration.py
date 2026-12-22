"""PyQt5 Offscreen 整合測試：驗證雙畫布互動、起點防震、DSP 彈窗與多單圈同步。"""

import os
import sys
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import matplotlib
matplotlib.use("Qt5Agg")

import numpy as np
import pandas as pd
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from ui.dsp_dialog import DspFilterDialog
from ui.file_manager_dialog import FileManagerDialog
from ui.map_viewer import MapViewer


def _make_sample_df(n=61, n_laps=2, offset_x=0.0, speed_base=50.0):
    angles = np.linspace(0, n_laps * 2 * np.pi, n)
    return pd.DataFrame(
        {
            "Time": pd.date_range("2026-01-01 00:00:00", periods=n, freq="1s"),
            "G Speed": speed_base + 10.0 * np.sin(angles),
            "R Scale 1": 100.0 + 5.0 * np.cos(angles) + np.linspace(0, 2, n),
            "R Scale 2": 200.0 + 3.0 * np.sin(2 * angles),
            "Longitude": 121.5 + offset_x + 0.002 * np.cos(angles),
            "Latitude": 25.0 + 0.002 * np.sin(angles),
        }
    )


class TestMapViewerIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self.viewer = MapViewer()
        self.df1 = _make_sample_df(n=61, n_laps=2, offset_x=0.0, speed_base=50.0)
        self.df2 = _make_sample_df(n=81, n_laps=2, offset_x=0.0, speed_base=70.0)

    def tearDown(self):
        self.viewer.close()

    def test_single_timeseries_plot_callback_registration(self):
        bp_callbacks = [
            cb()
            for cb in self.viewer.figure.canvas.callbacks.callbacks.get("button_press_event", {}).values()
            if getattr(cb(), "__self__", None) is self.viewer.timeseries_plot
        ]
        scroll_callbacks = [
            cb()
            for cb in self.viewer.figure.canvas.callbacks.callbacks.get("scroll_event", {}).values()
            if getattr(cb(), "__self__", None) is self.viewer.timeseries_plot
        ]
        self.assertEqual(len(bp_callbacks), 2)
        self.assertEqual(len(scroll_callbacks), 1)

    def test_file_manager_dialog_delete_and_confirm(self):
        df3 = _make_sample_df(n=31)
        dialog = FileManagerDialog([("a.csv", self.df1), ("b.csv", self.df2), ("c.csv", df3)])
        dialog.file_list_widget.item(0).setSelected(True)
        dialog.file_list_widget.item(2).setSelected(True)
        dialog.delete_selected_files()

        self.assertEqual(len(dialog.loaded_files), 1)
        self.assertEqual(dialog.loaded_files[0][0], "b.csv")

        received = []
        dialog.files_confirmed.connect(lambda files: received.extend(files))
        dialog.confirm_merge()
        self.assertEqual(len(received), 1)

    def test_bidirectional_click_sync_normal_and_lap_mode(self):
        self.viewer.confirm_merge_files([("file1.csv", self.df1), ("file2.csv", self.df2)])

        # 1. 主時序圖點擊 -> 標記正確畫在 track_ax 且不被誤刪
        speed_ax = self.viewer.timeseries_plot.axes["speed"]
        click_evt = types.SimpleNamespace(
            inaxes=speed_ax, xdata=15.0, ydata=55.0, canvas=self.viewer.figure.canvas, button=1, name="button_press_event"
        )
        self.viewer.timeseries_plot._on_click(click_evt)

        self.assertEqual(len(self.viewer.track_plot.track_points), 2)
        for pt in self.viewer.track_plot.track_points:
            self.assertIs(pt.axes, self.viewer.track_ax)

        # 2. 起點設定模式（含 500ms 防震盾）
        self.viewer.start_setting_start_point()
        self.assertTrue(self.viewer.timeseries_plot.is_setting_start_point)
        start_evt = types.SimpleNamespace(
            inaxes=speed_ax, xdata=0.0, ydata=50.0, canvas=self.viewer.figure.canvas, button=1, name="button_press_event"
        )
        self.viewer.timeseries_plot._on_click(start_evt)
        self.assertFalse(self.viewer.is_setting_start_point)
        self.assertTrue(self.viewer.timeseries_plot._just_set_start_point)
        self.assertEqual(self.viewer.check_list.count(), 4)  # 2 laps * 2 files

        # 3. 勾選兩個不同檔案的單圈 -> 高亮色塊 + 重製單圈模式
        self.viewer.check_list.item(0).setCheckState(Qt.Checked)
        self.viewer.check_list.item(2).setCheckState(Qt.Checked)
        self.assertEqual(len(self.viewer.timeseries_plot.range_highlights), 2)

        self.viewer.switch_lap()
        self.assertTrue(self.viewer.store.is_lap_mode)
        self.assertEqual(len(self.viewer.store.selected_lap_dfs), 2)

        # 4. 單圈模式下點擊軌跡圖較長單圈 (Run 3, 長度 41) 的第 35 點（超過 Run 1 的長度 31）
        longer_lap = self.viewer.store.selected_lap_dfs[1]
        tx = longer_lap["Longitude"].iloc[35]
        ty = longer_lap["Latitude"].iloc[35]
        track_evt = types.SimpleNamespace(
            inaxes=self.viewer.track_ax, xdata=tx, ydata=ty, canvas=self.viewer.track_canvas, button=1, name="button_press_event"
        )
        self.viewer.track_plot._on_click(track_evt)
        self.assertEqual(len(self.viewer.track_plot.track_points), 1)
        vlines = [art for art in self.viewer.timeseries_plot.crosshair_lines if hasattr(art, "get_xdata")]
        self.assertEqual(len(vlines), 3)
        self.assertTrue(all(np.allclose(vl.get_xdata(), [35, 35]) for vl in vlines))

        # 5. 更新圖表 -> 退出單圈模式並還原原始資料
        self.viewer.update_data_range()
        self.assertFalse(self.viewer.store.is_lap_mode)
        self.assertEqual(self.viewer.check_list.count(), 0)

    def test_dsp_dialog_filter_and_restore(self):
        self.viewer.confirm_merge_files([("file1.csv", self.df1)])

        dialog = DspFilterDialog(current_filter_type="WMA", current_window_size=10)
        dialog.filter_applied.connect(self.viewer.apply_dsp_filter)
        dialog.filter_type_combo.setCurrentIndex(dialog.filter_type_combo.findData("WMA"))
        dialog.window_size_combo.setCurrentText("10")
        dialog._on_confirm()
        self.assertEqual(len(self.viewer.store.active_datasets[0]), 61 - 9)

        # 透過 window=0 還原原始資料
        self.viewer.apply_dsp_filter("WMA", 0)
        pd.testing.assert_frame_equal(self.viewer.store.active_datasets[0], self.df1)

    def test_series_decomp_split_5x1_plot_and_restore(self):
        self.viewer.confirm_merge_files([("file1.csv", self.df1)])

        dialog = DspFilterDialog(current_filter_type="DECOMP_SPLIT", current_window_size=9)
        dialog.filter_applied.connect(self.viewer.apply_dsp_filter)
        dialog._on_confirm()

        # SeriesDecomp 雙分離模式應自動切換為 5×1 子圖且不截斷長度
        self.assertEqual(len(self.viewer.store.active_datasets[0]), len(self.df1))
        self.assertEqual(len(self.viewer.timeseries_plot.axes), 5)
        self.assertIn("r_scale1_trend", self.viewer.timeseries_plot.axes)
        self.assertIn("r_scale1_seasonal", self.viewer.timeseries_plot.axes)

        # 點擊任意子圖應在全部 5 張子圖與 2D 軌跡圖同步高亮
        trend_ax = self.viewer.timeseries_plot.axes["r_scale1_trend"]
        click_evt = types.SimpleNamespace(
            inaxes=trend_ax, xdata=20.0, ydata=100.0, canvas=self.viewer.figure.canvas, button=1, name="button_press_event"
        )
        self.viewer.timeseries_plot._on_click(click_evt)
        vlines = [art for art in self.viewer.timeseries_plot.crosshair_lines if hasattr(art, "get_xdata")]
        self.assertEqual(len(vlines), 5)
        self.assertEqual(len(self.viewer.track_plot.track_points), 1)

        # 透過 window=0 還原原始資料與 3×1 視圖
        self.viewer.apply_dsp_filter("DECOMP_SPLIT", 0)
        self.assertEqual(len(self.viewer.timeseries_plot.axes), 3)
        pd.testing.assert_frame_equal(self.viewer.store.active_datasets[0], self.df1)

    def test_anomaly_heatmap_workflow_and_bidirectional_sync(self):
        # 建立含 2 圈的長資料，並在第二圈注入高度異常
        df = _make_sample_df(n=201, n_laps=2, offset_x=0.0, speed_base=80.0)
        df.loc[145:155, "R Scale 1"] -= 30.0
        self.viewer.confirm_merge_files([("track.csv", df)])

        # 設定起點完成單圈探勘
        self.viewer._on_start_point_picked(0)
        self.assertGreaterEqual(len(self.viewer.store.discovered_laps), 2)

        # 開啟異常熱圖彈窗並執行基準學習
        self.viewer.open_anomaly_dialog()
        self.assertIsNotNone(self.viewer._anomaly_dialog)
        params = self.viewer._anomaly_dialog.get_params()
        params["baseline_run_id"] = 1
        params["target_run_id"] = 2
        params["model_type"] = "dlinear"
        params["target_channel"] = "ALL"

        self.viewer.run_anomaly_analysis(params)

        self.assertTrue(self.viewer.store.is_anomaly_mode)
        self.assertIsNotNone(self.viewer.track_plot.colorbar)
        self.assertGreater(len(self.viewer.track_plot.ax.collections), 0)
        self.assertGreater(self.viewer._anomaly_dialog.hotspot_list.count(), 0)

        # 雙畫布連動：於異常熱圖模式下點擊軌跡點 -> 同步更新主時序圖與 track_ax
        target_df = self.viewer.store.anomaly_result.target_df
        tx = target_df["Longitude"].iloc[50]
        ty = target_df["Latitude"].iloc[50]
        track_evt = types.SimpleNamespace(
            inaxes=self.viewer.track_ax, xdata=tx, ydata=ty, canvas=self.viewer.track_canvas, button=1, name="button_press_event"
        )
        self.viewer.track_plot._on_click(track_evt)
        self.assertEqual(len(self.viewer.track_plot.track_points), 1)
        self.assertIs(self.viewer.track_plot.track_points[0].axes, self.viewer.track_ax)
        self.assertTrue(any("異常:" in txt.get_text() for txt in self.viewer.timeseries_plot.value_texts))

        # 離開異常熱圖模式 -> 清除 colorbar 並恢復一般視圖
        self.viewer.exit_anomaly_view()
        self.assertFalse(self.viewer.store.is_anomaly_mode)
        self.assertIsNone(self.viewer.track_plot.colorbar)


if __name__ == "__main__":
    unittest.main()
