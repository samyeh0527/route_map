"""2D 位置軌跡圖繪製與雙向點擊連動引擎。"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional

import numpy as np
from PyQt5.QtCore import QObject, pyqtSignal

from core.csv_loader import detect_coord_columns, get_coord_labels
from core.telemetry_store import TelemetryStore
from plot.timeseries_plot import SERIES_COLORS, _safe_remove_artist

logger = logging.getLogger(__name__)


class TrackPlot(QObject):
    """管理底部 2D 空間軌跡圖（多檔案軌跡、單圈重疊軌跡、起點標記與最近點點擊命中）。"""

    point_clicked = pyqtSignal(int, object)  # (index, dataset_idx or None)
    start_point_picked = pyqtSignal(int)     # absolute index in active dataset

    def __init__(self, figure, ax, canvas, store: TelemetryStore, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.figure = figure
        self.ax = ax
        self.canvas = canvas
        self.store = store

        self.is_setting_start_point: bool = False
        self.track_points: List[object] = []
        self.start_point_marker: Optional[object] = None
        self.home_limits: Optional[Dict[str, object]] = None

        self.ax.set_title(" ", fontsize=8)
        self.ax.grid(True)
        self.ax.set_aspect("equal", adjustable="datalim")
        self.figure.tight_layout()

        self.canvas.mpl_connect("button_press_event", self._on_click)

    def set_start_point_mode(self, enabled: bool) -> None:
        self.is_setting_start_point = enabled

    def _save_home_limits(self) -> None:
        self.home_limits = {
            "xlim": self.ax.get_xlim(),
            "ylim": self.ax.get_ylim(),
            "aspect": self.ax.get_aspect(),
        }

    def reset_home(self) -> None:
        """還原軌跡圖至初始檢視範圍。"""
        if not self.home_limits:
            return
        self.ax.set_xlim(self.home_limits["xlim"])
        self.ax.set_ylim(self.home_limits["ylim"])
        self.ax.set_aspect(self.home_limits["aspect"])
        self.canvas.draw()

    def render_datasets(self) -> None:
        """繪製所有活躍遙測檔案的 2D 空間軌跡。"""
        self.ax.clear()
        self.track_points = []
        self.start_point_marker = None

        if not self.store.has_data:
            self.canvas.draw()
            return

        x_label, y_label = "X 軸", "Y 軸"
        has_valid_track = False

        for idx, df in enumerate(self.store.active_datasets):
            coords = detect_coord_columns(df)
            if coords is None:
                logger.warning("第 %d 筆資料缺少必要座標欄位，跳過繪製", idx + 1)
                continue

            x_col, y_col = coords
            valid = df[[x_col, y_col]].dropna()
            if valid.empty:
                continue

            has_valid_track = True
            x_label, y_label = get_coord_labels(x_col, y_col)
            color = SERIES_COLORS[idx % len(SERIES_COLORS)]
            self.ax.plot(
                valid[x_col],
                valid[y_col],
                linestyle="-",
                linewidth=1.5,
                color=color,
                label=self.store.get_file_name(idx),
            )

        if not has_valid_track:
            self.ax.set_title("無有效軌跡資料", fontsize=8)
            self.canvas.draw()
            return

        self.ax.set_xlabel(x_label, fontsize=10)
        self.ax.set_ylabel(y_label, fontsize=10)
        self.ax.set_title("多筆軌跡圖", fontsize=8)
        self.ax.grid(True)
        self.ax.set_aspect("equal", adjustable="datalim")
        self.ax.legend(fontsize=8)

        if self.store.start_point_index is not None:
            self.draw_start_point_marker(self.store.start_point_index, redraw=False)

        self._save_home_limits()
        self.canvas.draw()

    def render_selected_laps(self) -> None:
        """繪製多個已勾選單圈（Run）的重疊 2D 軌跡。"""
        self.ax.clear()
        self.track_points = []
        self.start_point_marker = None

        if not self.store.is_lap_mode:
            self.canvas.draw()
            return

        x_label, y_label = "經度 / X 軸", "緯度 / Y 軸"
        plotted_count = 0

        for idx, range_df in enumerate(self.store.selected_lap_dfs):
            coords = detect_coord_columns(range_df)
            if coords is None:
                continue

            x_col, y_col = coords
            valid = range_df[[x_col, y_col]].dropna()
            if valid.empty:
                continue

            x_label, y_label = get_coord_labels(x_col, y_col)
            item_data = self.store.selected_items[idx]
            range_id = int(item_data["id"])
            track_color = SERIES_COLORS[(range_id - 1) % len(SERIES_COLORS)]
            label_name = self.store.get_run_label(range_id)

            self.ax.plot(
                valid[x_col],
                valid[y_col],
                "-",
                linewidth=2,
                color=track_color,
                label=label_name,
            )
            # 標示單圈起點圓點
            self.ax.scatter(
                valid[x_col].iloc[0],
                valid[y_col].iloc[0],
                color=track_color,
                marker="o",
                s=40,
                zorder=5,
            )
            plotted_count += 1

        self.ax.set_title("選定單圈 - 重疊軌跡對比", fontsize=10, pad=10)
        self.ax.set_xlabel(x_label)
        self.ax.set_ylabel(y_label)
        self.ax.grid(True, alpha=0.4)
        self.ax.set_aspect("equal", adjustable="datalim")
        if plotted_count > 1:
            self.ax.legend(loc="best", fontsize=9)

        self._save_home_limits()
        self.canvas.draw()

    def draw_start_point_marker(self, index: int, redraw: bool = True) -> None:
        """在軌跡圖上繪製約 1cm 高的綠色虛線起點標記。"""
        self.clear_start_point_marker(redraw=False)
        if not self.store.has_data:
            return
        ref_df = self.store.active_datasets[0]
        if not (0 <= index < len(ref_df)):
            return
        coords = detect_coord_columns(ref_df)
        if coords is None:
            return

        x_col, y_col = coords
        x = ref_df[x_col].iloc[index]
        y = ref_df[y_col].iloc[index]

        y_range = self.ax.get_ylim()[1] - self.ax.get_ylim()[0]
        fig_height_inches = max(self.figure.get_size_inches()[1], 0.1)
        one_cm_units = y_range / (fig_height_inches * 2.54)

        self.start_point_marker = self.ax.plot(
            [x, x],
            [y - one_cm_units, y + one_cm_units],
            color="green",
            linestyle="--",
            linewidth=2,
        )[0]

        if redraw:
            self.canvas.draw_idle()

    def clear_start_point_marker(self, redraw: bool = False) -> None:
        _safe_remove_artist(self.start_point_marker)
        self.start_point_marker = None
        if redraw:
            self.canvas.draw_idle()

    def clear_point_highlight(self, redraw: bool = False) -> None:
        for artist in self.track_points:
            _safe_remove_artist(artist)
        self.track_points = []
        if redraw:
            self.canvas.draw_idle()

    def highlight_index(self, index: int, dataset_idx: Optional[int] = None) -> None:
        """在 2D 軌跡圖上繪製指定索引的高亮標記點（支援多檔與多單圈同步）。"""
        is_lap = self.store.is_lap_mode
        if is_lap:
            source_dfs = self.store.selected_lap_dfs
        elif self.store.has_data:
            if dataset_idx is not None and 0 <= dataset_idx < len(self.store.active_datasets):
                source_dfs = [self.store.active_datasets[dataset_idx]]
            else:
                source_dfs = self.store.active_datasets
        else:
            return

        valid_entries = [
            (i, df) for i, df in enumerate(source_dfs)
            if df is not None and not df.empty and 0 <= index < len(df)
        ]
        if not valid_entries:
            return

        self.clear_point_highlight(redraw=False)

        for i, df in valid_entries:
            coords = detect_coord_columns(df)
            if coords is None:
                continue
            x_col, y_col = coords
            x_val = df[x_col].iloc[index]
            y_val = df[y_col].iloc[index]

            if len(valid_entries) > 1 and is_lap and i < len(self.store.selected_items):
                range_id = int(self.store.selected_items[i]["id"])
                face_color = SERIES_COLORS[(range_id - 1) % len(SERIES_COLORS)]
                pt = self.ax.scatter(
                    x_val,
                    y_val,
                    color=face_color,
                    edgecolors="red",
                    linewidths=1.5,
                    s=100,
                    zorder=6,
                )
            else:
                pt = self.ax.scatter(x_val, y_val, color="red", s=100, zorder=5)
            self.track_points.append(pt)

        if self.track_points:
            self.canvas.draw()

    def _on_click(self, event) -> None:
        """處理 2D 軌跡圖點擊事件：計算最近點並發射對應訊號。"""
        if event.inaxes != self.ax or event.xdata is None or event.ydata is None:
            return
        if not self.store.has_data:
            return

        click_x, click_y = float(event.xdata), float(event.ydata)
        is_lap = self.store.is_lap_mode
        source_dfs = self.store.selected_lap_dfs if is_lap else self.store.active_datasets

        nearest_idx: Optional[int] = None
        matched_source_idx: int = 0
        min_dist = float("inf")

        for i, df in enumerate(source_dfs):
            coords = detect_coord_columns(df)
            if coords is None:
                continue
            x_col, y_col = coords
            xs = df[x_col].to_numpy(dtype=float)
            ys = df[y_col].to_numpy(dtype=float)
            dists = np.hypot(xs - click_x, ys - click_y)
            if dists.size == 0 or np.isnan(dists).all():
                continue
            idx = int(np.nanargmin(dists))
            dist_val = float(dists[idx])
            if dist_val < min_dist:
                min_dist = dist_val
                nearest_idx = idx
                matched_source_idx = i

        if nearest_idx is None:
            return

        if self.is_setting_start_point:
            self.is_setting_start_point = False
            sync_index = nearest_idx
            if is_lap and matched_source_idx < len(self.store.selected_items):
                range_id = int(self.store.selected_items[matched_source_idx]["id"])
                mapping = self.store.range_index_mapping.get(range_id)
                if mapping is not None:
                    sync_index = nearest_idx + mapping["original_start"]
            self.start_point_picked.emit(sync_index)
            return

        dataset_idx = None if is_lap else matched_source_idx
        self.point_clicked.emit(nearest_idx, dataset_idx)
