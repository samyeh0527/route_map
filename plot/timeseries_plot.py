"""3×1 遙測時序圖繪製與互動引擎（無主視窗反向耦合）。"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional

from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from core.dsp_filter import SEASONAL_SUFFIX, TREND_SUFFIX
from core.telemetry_store import TelemetryStore

logger = logging.getLogger(__name__)

SERIES_COLORS: List[str] = ["b", "g", "r", "m", "c", "y", "k"]
HIGHLIGHT_SPAN_COLORS: List[str] = ["#FFD700", "#98FB98", "#87CEFA", "#DDA0DD", "#F08080"]
SUBPLOT_SPECS = (
    ("speed", "G Speed"),
    ("r_scale1", "R Scale 1"),
    ("r_scale2", "R Scale 2"),
)
DECOMP_SPLIT_SPECS = (
    ("speed", "G Speed"),
    ("r_scale1_trend", f"R Scale 1{TREND_SUFFIX}"),
    ("r_scale1_seasonal", f"R Scale 1{SEASONAL_SUFFIX}"),
    ("r_scale2_trend", f"R Scale 2{TREND_SUFFIX}"),
    ("r_scale2_seasonal", f"R Scale 2{SEASONAL_SUFFIX}"),
)


def _safe_remove_artist(artist) -> None:
    """安全移除 Matplotlib Artist，防止畫布重繪後拋出 NotImplementedError/ValueError。"""
    if artist is None:
        return
    try:
        artist.remove()
    except (NotImplementedError, ValueError, AttributeError):
        pass


class TimeSeriesPlot(QObject):
    """管理 3×1 主時序圖（G Speed / R Scale 1 / R Scale 2）與滑鼠互動狀態機。"""

    point_clicked = pyqtSignal(int)
    start_point_picked = pyqtSignal(int)

    def __init__(self, figure, store: TelemetryStore, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.figure = figure
        self.store = store
        self.axes: Dict[str, object] = {}
        self._current_specs = SUBPLOT_SPECS

        # 視覺覆蓋層物件追蹤
        self.start_point_lines: List[object] = []
        self.crosshair_lines: List[object] = []
        self.value_texts: List[object] = []
        self.range_highlights: Dict[int, Dict[str, List[object]]] = {}

        # 互動狀態機與防震盾
        self.is_setting_start_point: bool = False
        self._just_set_start_point: bool = False
        self.is_dragging: bool = False
        self._drag_x0: float = 0.0
        self._drag_y0: float = 0.0
        self._drag_xlim0 = (0.0, 1.0)
        self._drag_ylim0 = (0.0, 1.0)

        # 綁定 Matplotlib 畫布事件（僅此單一實例綁定）
        canvas = self.figure.canvas
        canvas.mpl_connect("button_press_event", self._on_click)
        canvas.mpl_connect("scroll_event", self._on_scroll)
        canvas.mpl_connect("button_press_event", self._on_drag_event)
        canvas.mpl_connect("motion_notify_event", self._on_drag_event)
        canvas.mpl_connect("button_release_event", self._on_drag_event)

    def set_start_point_mode(self, enabled: bool) -> None:
        self.is_setting_start_point = enabled
        if enabled:
            self.is_dragging = False

    def _resolve_subplot_specs(self, datasets) -> tuple:
        """依據目前是否處於 SeriesDecomp 雙分離模式決定 5×1 或 3×1 子圖結構。"""
        if (
            self.store.current_filter_type == "DECOMP_SPLIT"
            and self.store.current_filter_window > 1
            and any(
                df is not None and f"R Scale 1{TREND_SUFFIX}" in df.columns
                for df in datasets
            )
        ):
            return DECOMP_SPLIT_SPECS
        return SUBPLOT_SPECS

    def _rebuild_axes(self, specs=None) -> None:
        self.clear_point_highlights()
        self.clear_start_point_line()
        self.range_highlights.clear()
        self.figure.clear()

        active_specs = specs if specs is not None else SUBPLOT_SPECS
        self._current_specs = active_specs
        n_rows = len(active_specs)
        gs = self.figure.add_gridspec(n_rows, 1, height_ratios=[1] * n_rows, hspace=0)
        self.axes = {
            ax_key: self.figure.add_subplot(gs[idx, 0])
            for idx, (ax_key, _) in enumerate(active_specs)
        }

    def _style_subplot(self, ax, title: str, legend_loc: str = "upper right") -> None:
        ax.set_title(
            title,
            fontsize=10,
            fontfamily="sans-serif",
            loc="left",
            pad=10,
            bbox=dict(facecolor="black", edgecolor="none", pad=3.0, alpha=1.0),
            color="white",
        )
        ax.tick_params(axis="both", labelsize=8)
        ax.grid(True, alpha=0.3)
        handles, _ = ax.get_legend_handles_labels()
        if handles:
            ax.legend(fontsize=8, loc=legend_loc)

    def render_datasets(self) -> None:
        """繪製目前全域資料集（支援單檔、多檔合併對比與 SeriesDecomp 5×1 高低頻分離）。"""
        if not self.store.has_data:
            logger.warning("沒有有效資料可繪製主時序圖")
            return

        specs = self._resolve_subplot_specs(self.store.active_datasets)
        self._rebuild_axes(specs)

        for ax_key, col_name in specs:
            ax = self.axes[ax_key]
            is_trend = col_name.endswith(TREND_SUFFIX)
            is_seasonal = col_name.endswith(SEASONAL_SUFFIX)
            raw_col = col_name[: -len(TREND_SUFFIX)] if is_trend else None

            for i, df in enumerate(self.store.active_datasets):
                color = SERIES_COLORS[i % len(SERIES_COLORS)]
                if is_trend and raw_col in df.columns:
                    ax.plot(
                        df.index,
                        df[raw_col],
                        color=color,
                        alpha=0.25,
                        linewidth=0.8,
                    )
                if col_name in df.columns:
                    ax.plot(
                        df.index,
                        df[col_name],
                        color=color,
                        linewidth=1.3 if is_trend else 1.0,
                        label=self.store.get_file_name(i),
                    )
            if is_seasonal:
                ax.axhline(0.0, color="#666666", linestyle=":", linewidth=0.9, alpha=0.7)
            self._style_subplot(ax, col_name, legend_loc="upper right")

        self.figure.tight_layout()

        if self.store.start_point_index is not None:
            self.draw_start_point_line(self.store.start_point_index, redraw=False)

        self.figure.canvas.draw()

    def render_selected_laps(self) -> bool:
        """繪製已勾選的單圈（Run）重疊時序對比圖。"""
        if not self.store.is_lap_mode:
            return False

        specs = self._resolve_subplot_specs(self.store.selected_lap_dfs)
        self._rebuild_axes(specs)

        for ax_key, col_name in specs:
            ax = self.axes[ax_key]
            for idx, range_df in enumerate(self.store.selected_lap_dfs):
                if col_name not in range_df.columns:
                    continue
                item_data = self.store.selected_items[idx]
                range_id = int(item_data["id"])
                line_label = self.store.get_run_label(range_id)
                line_color = SERIES_COLORS[(range_id - 1) % len(SERIES_COLORS)]
                ax.plot(
                    range_df.index,
                    range_df[col_name],
                    "-",
                    linewidth=1,
                    color=line_color,
                    label=line_label,
                )
            if col_name.endswith(SEASONAL_SUFFIX):
                ax.axhline(0.0, color="#666666", linestyle=":", linewidth=0.9, alpha=0.7)
            self._style_subplot(ax, col_name, legend_loc="upper left")

        self.figure.tight_layout()
        self.figure.canvas.draw()
        return True

    def render_anomaly_analysis(self) -> bool:
        """繪製異常殘差分析視圖：實測曲線 + 基準模型預測虛線 + 異常區間紅底標記。"""
        result = self.store.anomaly_result
        if result is None:
            return False

        self._rebuild_axes()
        df = result.target_df

        # 找出連續超過異常門檻的區間，於三張子圖同步以淡紅色塊標記
        above = result.scores >= result.threshold_sigma
        spans: List[tuple] = []
        in_span = False
        span_start = 0
        for idx, flag in enumerate(above):
            if flag and not in_span:
                span_start = idx
                in_span = True
            elif not flag and in_span:
                spans.append((span_start, idx - 1))
                in_span = False
        if in_span:
            spans.append((span_start, len(above) - 1))

        for ax_key, col_name in SUBPLOT_SPECS:
            ax = self.axes[ax_key]
            if col_name in df.columns:
                ax.plot(
                    df.index,
                    df[col_name],
                    "-",
                    linewidth=1.2,
                    color="#1f77b4",
                    label=f"實測 {result.target_label}",
                )
            if col_name in result.predictions:
                ax.plot(
                    df.index,
                    result.predictions[col_name],
                    "--",
                    linewidth=1.1,
                    color="#ff7f0e",
                    alpha=0.85,
                    label=f"基準預測 ({result.model_type.upper()})",
                )
            for s_idx, e_idx in spans:
                ax.axvspan(s_idx, max(e_idx, s_idx + 1), color="#ff4d4f", alpha=0.18, zorder=1)
            self._style_subplot(ax, col_name, legend_loc="upper right")

        self.figure.tight_layout()
        self.figure.canvas.draw()
        return True

    def draw_start_point_line(self, index: int, redraw: bool = True) -> None:
        """在三個時序子圖上繪製綠色虛線起點標記。"""
        self.clear_start_point_line(redraw=False)
        for ax in self.axes.values():
            line = ax.axvline(x=index, color="green", linestyle="--", linewidth=2)
            self.start_point_lines.append(line)
        if redraw:
            self.figure.canvas.draw_idle()

    def clear_start_point_line(self, redraw: bool = False) -> None:
        for line in self.start_point_lines:
            _safe_remove_artist(line)
        self.start_point_lines = []
        if redraw:
            self.figure.canvas.draw_idle()

    def highlight_range(self, start_index: int, end_index: int, range_id: int, label_name: str) -> None:
        """在三個子圖上以半透明色塊與圓角標籤標示指定單圈範圍。"""
        if not self.axes:
            return
        self.remove_range_highlight(range_id, redraw=False)

        color = HIGHLIGHT_SPAN_COLORS[range_id % len(HIGHLIGHT_SPAN_COLORS)]
        highlights: List[object] = []
        labels: List[object] = []

        for ax in self.axes.values():
            span = ax.axvspan(start_index, end_index, alpha=0.2, color=color, zorder=1)
            highlights.append(span)

            text = ax.text(
                end_index,
                0.85,
                label_name,
                horizontalalignment="right",
                verticalalignment="top",
                transform=ax.get_xaxis_transform(),
                bbox=dict(facecolor="white", edgecolor=color, alpha=0.8, boxstyle="round,pad=0.5"),
                fontsize=9,
                zorder=5,
            )
            labels.append(text)

        self.range_highlights[range_id] = {"highlights": highlights, "labels": labels}
        self.figure.canvas.draw_idle()

    def remove_range_highlight(self, range_id: int, redraw: bool = True) -> None:
        entry = self.range_highlights.pop(range_id, None)
        if not entry:
            return
        for artist in entry["highlights"] + entry["labels"]:
            _safe_remove_artist(artist)
        if redraw:
            self.figure.canvas.draw_idle()

    def clear_range_highlights(self, redraw: bool = False) -> None:
        for range_id in list(self.range_highlights.keys()):
            self.remove_range_highlight(range_id, redraw=False)
        if redraw:
            self.figure.canvas.draw_idle()

    def clear_point_highlights(self, redraw: bool = False) -> None:
        for artist in self.crosshair_lines:
            _safe_remove_artist(artist)
        self.crosshair_lines = []

        for text_obj in self.value_texts:
            _safe_remove_artist(text_obj)
        self.value_texts = []

        if redraw:
            self.figure.canvas.draw_idle()

    def highlight_index(self, index: int, dataset_idx: Optional[int] = None) -> None:
        """在三個子圖上同步標示指定索引的垂直虛線、紅點與數值標籤。"""
        if not self.axes:
            return

        if self.store.is_anomaly_mode and self.store.anomaly_result is not None:
            target_dfs = [self.store.anomaly_result.target_df]
        elif self.store.is_lap_mode:
            target_dfs = self.store.selected_lap_dfs
        elif self.store.has_data:
            if dataset_idx is not None and 0 <= dataset_idx < len(self.store.active_datasets):
                target_dfs = [self.store.active_datasets[dataset_idx]]
            else:
                target_dfs = self.store.active_datasets
        else:
            return

        valid_dfs = [df for df in target_dfs if df is not None and not df.empty and 0 <= index < len(df)]
        if not valid_dfs:
            return

        self.clear_point_highlights(redraw=False)

        for ax_key, col_name in self._current_specs:
            ax = self.axes.get(ax_key)
            if ax is None:
                continue

            v_line = ax.axvline(x=index, color="red", linestyle="--", alpha=0.5)
            self.crosshair_lines.append(v_line)

            for df in valid_dfs:
                if col_name not in df.columns:
                    continue
                val = df[col_name].iloc[index]
                point = ax.scatter(index, val, color="red", s=100, zorder=5)
                self.crosshair_lines.append(point)

                value_text = ax.text(
                    index,
                    val,
                    f"{val:.2f}",
                    bbox=dict(facecolor="white", edgecolor="none", alpha=0.8),
                    verticalalignment="bottom",
                    horizontalalignment="right",
                )
                self.value_texts.append(value_text)

            if self.store.is_anomaly_mode and self.store.anomaly_result is not None:
                res = self.store.anomaly_result
                score_val = float(res.scores[index]) if index < len(res.scores) else 0.0
                if col_name in res.raw_residuals and index < len(res.raw_residuals[col_name]):
                    err_val = float(res.raw_residuals[col_name][index])
                    info_str = f"索引: {index} | 異常: {score_val:.2f}σ | 殘差: {err_val:.2f}"
                else:
                    info_str = f"索引: {index} | 異常: {score_val:.2f}σ"
            else:
                info_str = f"索引: {index}"

            index_text = ax.text(
                0.02,
                0.95,
                info_str,
                transform=ax.transAxes,
                bbox=dict(facecolor="white", edgecolor="none", alpha=0.8),
                verticalalignment="top",
                horizontalalignment="left",
            )
            self.value_texts.append(index_text)

        self.figure.canvas.draw_idle()

    def _on_click(self, event) -> None:
        """處理點擊事件：支援起點設定攔截 + QTimer 500ms 防震盾，與常規連動點擊。"""
        if event.inaxes is None or event.xdata is None:
            return

        # 500ms 防震鎖啟用期間拒絕所有殘留事件
        if self._just_set_start_point:
            return

        nearest_idx = int(round(event.xdata))

        if self.is_setting_start_point:
            self._just_set_start_point = True
            self.is_setting_start_point = False
            self.is_dragging = False

            try:
                event.canvas.release_mouse(event.inaxes)
            except Exception as exc:
                logger.debug("呼叫 release_mouse 失敗: %s", exc)

            QTimer.singleShot(500, self._unlock_anti_shake)
            self.start_point_picked.emit(nearest_idx)
            return

        self.point_clicked.emit(nearest_idx)

    def _unlock_anti_shake(self) -> None:
        self._just_set_start_point = False

    def _on_scroll(self, event) -> None:
        """以游標位置為中心進行滾輪縮放。"""
        if event.inaxes is None or event.xdata is None or event.ydata is None:
            return

        ax = event.inaxes
        x_min, x_max = ax.get_xlim()
        y_min, y_max = ax.get_ylim()

        base_scale = 1.1
        scale_factor = (1.0 / base_scale) if event.button == "up" else base_scale

        if (x_max - x_min) * scale_factor < 0.001 or (y_max - y_min) * scale_factor < 0.001:
            return

        x_center, y_center = event.xdata, event.ydata
        ax.set_xlim(
            x_center - (x_center - x_min) * scale_factor,
            x_center + (x_max - x_center) * scale_factor,
        )
        ax.set_ylim(
            y_center - (y_center - y_min) * scale_factor,
            y_center + (y_max - y_center) * scale_factor,
        )
        self.figure.canvas.draw_idle()

    def _on_drag_event(self, event) -> None:
        """左鍵拖曳平移（起點設定模式與防震期硬性阻斷，避免狀態沾黏）。"""
        if event.inaxes is None:
            if event.name == "button_release_event":
                self.is_dragging = False
            return

        ax = event.inaxes

        if event.name == "button_press_event" and event.button == 1:
            if self.is_setting_start_point or self._just_set_start_point:
                return
            if event.xdata is None or event.ydata is None:
                return
            self.is_dragging = True
            self._drag_x0, self._drag_y0 = event.xdata, event.ydata
            self._drag_xlim0, self._drag_ylim0 = ax.get_xlim(), ax.get_ylim()

        elif event.name == "motion_notify_event" and self.is_dragging:
            if self.is_setting_start_point or self._just_set_start_point:
                self.is_dragging = False
                return
            if event.xdata is None or event.ydata is None:
                return
            dx = self._drag_x0 - event.xdata
            dy = self._drag_y0 - event.ydata
            ax.set_xlim(self._drag_xlim0[0] + dx, self._drag_xlim0[1] + dx)
            ax.set_ylim(self._drag_ylim0[0] + dy, self._drag_ylim0[1] + dy)
            self.figure.canvas.draw_idle()

        elif event.name == "button_release_event" and event.button == 1:
            self.is_dragging = False
