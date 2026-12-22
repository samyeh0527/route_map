"""2D 位置軌跡圖繪製與雙向點擊連動引擎。"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional

import numpy as np
from matplotlib.collections import LineCollection
from matplotlib.colors import Normalize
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
        self.colorbar: Optional[object] = None
        self._base_ax_pos = None

        self.ax.set_title(" ", fontsize=8)
        self.ax.grid(True)
        self.ax.set_aspect("equal", adjustable="datalim")
        self.figure.tight_layout()

        self.canvas.mpl_connect("button_press_event", self._on_click)

    def _remove_colorbar(self) -> None:
        """安全移除熱圖色條並還原主軌跡軸佈局，避免反覆切換造成畫布縮水。"""
        if self.colorbar is not None:
            try:
                self.colorbar.remove()
            except Exception as exc:
                logger.debug("移除熱圖 colorbar 失敗: %s", exc)
            self.colorbar = None
        if self._base_ax_pos is not None:
            try:
                self.ax.set_position(self._base_ax_pos)
            except Exception:
                pass
            self._base_ax_pos = None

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
        self._remove_colorbar()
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

    def render_anomaly_heatmap(self) -> bool:
        """繪製單圈基準學習後的 2D 軌跡異常殘差熱圖（LineCollection + 色條 + Top 熱點標記）。"""
        self._remove_colorbar()
        self.ax.clear()
        self.track_points = []
        self.start_point_marker = None

        result = self.store.anomaly_result
        if result is None:
            self.canvas.draw()
            return False

        df = result.target_df
        coords = detect_coord_columns(df)
        if coords is None:
            self.ax.set_title("無有效座標欄位可繪製異常熱圖", fontsize=9)
            self.canvas.draw()
            return False

        x_col, y_col = coords
        valid_mask = df[x_col].notna() & df[y_col].notna()
        valid_df = df.loc[valid_mask]
        valid_scores = result.scores[valid_mask.to_numpy()]

        if len(valid_df) < 2:
            self.ax.set_title("軌跡點數不足，無法繪製異常熱圖", fontsize=9)
            self.canvas.draw()
            return False

        xs = valid_df[x_col].to_numpy(dtype=float)
        ys = valid_df[y_col].to_numpy(dtype=float)
        points = np.column_stack([xs, ys]).reshape(-1, 1, 2)
        segments = np.concatenate([points[:-1], points[1:]], axis=1)
        seg_scores = 0.5 * (valid_scores[:-1] + valid_scores[1:])

        vmax = max(
            result.threshold_sigma * 1.8,
            float(np.percentile(seg_scores, 98)) if len(seg_scores) else 1.0,
            1.0,
        )

        # 記錄未加色條前的座標軸位置，離開熱圖模式時精準還原
        self._base_ax_pos = self.ax.get_position().frozen()

        # 淡灰底線提升亮黃色段在白底上的辨識度
        self.ax.plot(xs, ys, color="#333333", linewidth=4.2, alpha=0.22, zorder=2)

        norm = Normalize(vmin=0.0, vmax=vmax)
        lc = LineCollection(segments, cmap="RdYlGn_r", norm=norm, linewidth=3.0, zorder=3)
        lc.set_array(seg_scores)
        self.ax.add_collection(lc)

        # 標示單圈起點（綠色圓點）
        self.ax.scatter(
            xs[0],
            ys[0],
            color="#2ca02c",
            edgecolors="white",
            linewidths=1.2,
            marker="o",
            s=60,
            zorder=5,
            label="單圈起點",
        )

        # 標示 Top 異常熱點編號（最多 5 點避免擁擠）
        for hs in result.hotspots[:5]:
            if hs.score <= 0:
                continue
            self.ax.scatter(
                hs.x,
                hs.y,
                facecolors="none",
                edgecolors="#b30000",
                linewidths=1.8,
                s=95,
                zorder=6,
            )
            self.ax.annotate(
                f"#{hs.rank}",
                (hs.x, hs.y),
                textcoords="offset points",
                xytext=(5, 5),
                fontsize=8,
                fontweight="bold",
                color="#8b0000",
                bbox=dict(facecolor="white", edgecolor="#d62728", alpha=0.85, boxstyle="round,pad=0.2"),
                zorder=7,
            )

        x_label, y_label = get_coord_labels(x_col, y_col)
        self.ax.set_xlabel(x_label, fontsize=10)
        self.ax.set_ylabel(y_label, fontsize=10)
        self.ax.set_title(
            f"異常殘差熱圖 ({result.model_type.upper()} / {result.target_channel}) | "
            f"{result.target_label} vs 基準 {result.baseline_label}",
            fontsize=8.5,
            pad=8,
        )
        self.ax.grid(True, alpha=0.35)
        self.ax.autoscale()
        self.ax.set_aspect("equal", adjustable="datalim")

        self.colorbar = self.figure.colorbar(lc, ax=self.ax, fraction=0.045, pad=0.03)
        self.colorbar.set_label("異常分數 (σ)", fontsize=8)
        self.colorbar.ax.tick_params(labelsize=7)
        if result.threshold_sigma <= vmax:
            self.colorbar.ax.axhline(result.threshold_sigma, color="black", linestyle="--", linewidth=1.2)

        self._save_home_limits()
        self.canvas.draw()
        return True

    def render_selected_laps(self) -> None:
        """繪製多個已勾選單圈（Run）的重疊 2D 軌跡。"""
        self._remove_colorbar()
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

    def render_anomaly_heatmap(self) -> bool:
        """繪製單圈基準學習後的 2D 軌跡異常殘差熱圖（LineCollection + 色條 + Top 熱點標記）。"""
        self._remove_colorbar()
        self.ax.clear()
        self.track_points = []
        self.start_point_marker = None

        result = self.store.anomaly_result
        if result is None:
            self.canvas.draw()
            return False

        df = result.target_df
        coords = detect_coord_columns(df)
        if coords is None:
            self.ax.set_title("無有效座標欄位可繪製異常熱圖", fontsize=9)
            self.canvas.draw()
            return False

        x_col, y_col = coords
        valid_mask = df[x_col].notna() & df[y_col].notna()
        valid_df = df.loc[valid_mask]
        valid_scores = result.scores[valid_mask.to_numpy()]

        if len(valid_df) < 2:
            self.ax.set_title("軌跡點數不足，無法繪製異常熱圖", fontsize=9)
            self.canvas.draw()
            return False

        xs = valid_df[x_col].to_numpy(dtype=float)
        ys = valid_df[y_col].to_numpy(dtype=float)
        points = np.column_stack([xs, ys]).reshape(-1, 1, 2)
        segments = np.concatenate([points[:-1], points[1:]], axis=1)
        seg_scores = 0.5 * (valid_scores[:-1] + valid_scores[1:])

        vmax = max(
            result.threshold_sigma * 1.8,
            float(np.percentile(seg_scores, 98)) if len(seg_scores) else 1.0,
            1.0,
        )

        # 記錄未加色條前的座標軸位置，離開熱圖模式時精準還原
        self._base_ax_pos = self.ax.get_position().frozen()

        # 淡灰底線提升亮黃色段在白底上的辨識度
        self.ax.plot(xs, ys, color="#333333", linewidth=4.2, alpha=0.22, zorder=2)

        norm = Normalize(vmin=0.0, vmax=vmax)
        lc = LineCollection(segments, cmap="RdYlGn_r", norm=norm, linewidth=3.0, zorder=3)
        lc.set_array(seg_scores)
        self.ax.add_collection(lc)

        # 標示單圈起點（綠色圓點）
        self.ax.scatter(
            xs[0],
            ys[0],
            color="#2ca02c",
            edgecolors="white",
            linewidths=1.2,
            marker="o",
            s=60,
            zorder=5,
            label="單圈起點",
        )

        # 標示 Top 異常熱點編號（最多 5 點避免擁擠）
        for hs in result.hotspots[:5]:
            if hs.score <= 0:
                continue
            self.ax.scatter(
                hs.x,
                hs.y,
                facecolors="none",
                edgecolors="#b30000",
                linewidths=1.8,
                s=95,
                zorder=6,
            )
            self.ax.annotate(
                f"#{hs.rank}",
                (hs.x, hs.y),
                textcoords="offset points",
                xytext=(5, 5),
                fontsize=8,
                fontweight="bold",
                color="#8b0000",
                bbox=dict(facecolor="white", edgecolor="#d62728", alpha=0.85, boxstyle="round,pad=0.2"),
                zorder=7,
            )

        x_label, y_label = get_coord_labels(x_col, y_col)
        self.ax.set_xlabel(x_label, fontsize=10)
        self.ax.set_ylabel(y_label, fontsize=10)
        self.ax.set_title(
            f"異常殘差熱圖 ({result.model_type.upper()} / {result.target_channel}) | "
            f"{result.target_label} vs 基準 {result.baseline_label}",
            fontsize=8.5,
            pad=8,
        )
        self.ax.grid(True, alpha=0.35)
        self.ax.autoscale()
        self.ax.set_aspect("equal", adjustable="datalim")

        self.colorbar = self.figure.colorbar(lc, ax=self.ax, fraction=0.045, pad=0.03)
        self.colorbar.set_label("異常分數 (σ)", fontsize=8)
        self.colorbar.ax.tick_params(labelsize=7)
        if result.threshold_sigma <= vmax:
            self.colorbar.ax.axhline(result.threshold_sigma, color="black", linestyle="--", linewidth=1.2)

        self._save_home_limits()
        self.canvas.draw()
        return True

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
        """在 2D 軌跡圖上繪製指定索引的高亮標記點（支援多檔、多單圈與異常熱圖模式）。"""
        is_anomaly = self.store.is_anomaly_mode
        is_lap = self.store.is_lap_mode
        if is_anomaly and self.store.anomaly_result is not None:
            source_dfs = [self.store.anomaly_result.target_df]
        elif is_lap:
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

            if is_anomaly:
                pt = self.ax.scatter(
                    x_val,
                    y_val,
                    color="#00e5ff",
                    edgecolors="black",
                    linewidths=2.0,
                    s=130,
                    zorder=8,
                )
            elif len(valid_entries) > 1 and is_lap and i < len(self.store.selected_items):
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
        is_anomaly = self.store.is_anomaly_mode
        is_lap = self.store.is_lap_mode
        if is_anomaly and self.store.anomaly_result is not None:
            source_dfs = [self.store.anomaly_result.target_df]
        elif is_lap:
            source_dfs = self.store.selected_lap_dfs
        else:
            source_dfs = self.store.active_datasets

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
            if is_anomaly and self.store.anomaly_result is not None:
                lap = self.store.get_lap_by_id(self.store.anomaly_result.target_run_id)
                if lap is not None:
                    sync_index = nearest_idx + lap.start_index
            elif is_lap and matched_source_idx < len(self.store.selected_items):
                range_id = int(self.store.selected_items[matched_source_idx]["id"])
                mapping = self.store.range_index_mapping.get(range_id)
                if mapping is not None:
                    sync_index = nearest_idx + mapping["original_start"]
            self.start_point_picked.emit(sync_index)
            return

        dataset_idx = None if (is_lap or is_anomaly) else matched_source_idx
        self.point_clicked.emit(nearest_idx, dataset_idx)
