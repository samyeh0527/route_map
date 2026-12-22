# -*- coding: utf-8 -*-
"""路線圖檢視器主視窗控制器。"""

from __future__ import annotations

import logging
import os
import sys
from typing import List, Optional, Tuple

import pandas as pd
from matplotlib import rcParams
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qt5agg import NavigationToolbar2QT as NavigationToolbar
from matplotlib.figure import Figure
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from core.csv_loader import read_csv_safe
from core.lap_analyzer import LapRange, parse_range_description
from core.telemetry_store import TelemetryStore
from plot.timeseries_plot import TimeSeriesPlot
from plot.track_plot import TrackPlot
from ui.anomaly_dialog import AnomalyAnalysisDialog
from ui.dsp_dialog import DspFilterDialog
from ui.file_manager_dialog import FileManagerDialog
from ui.overlay_widget import OverlayWidget

logger = logging.getLogger(__name__)

PRIMARY_BUTTON_STYLE = """
    QPushButton {
        background-color: #007bff;
        color: white;
        border: none;
        border-radius: 4px;
        padding: 5px 10px;
        min-width: 80px;
        height: 28px;
    }
    QPushButton:hover {
        background-color: #0056b3;
    }
    QPushButton:pressed {
        background-color: #004085;
    }
"""


def _resolve_icon_path() -> str:
    """安全解析開發環境與 PyInstaller 打包環境下的圖示路徑。"""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.getcwd())
        candidates = (
            os.path.join(base, "icon", "002.ico"),
            os.path.join(base, "src", "icon", "002.ico"),
        )
    else:
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        candidates = (
            os.path.join(project_root, "icon", "002.ico"),
            os.path.join(project_root, "002.ico"),
        )
    for path in candidates:
        if os.path.exists(path):
            return path
    return candidates[0]


class MapViewer(QMainWindow):
    """主視窗：協調 TelemetryStore、雙 Matplotlib 畫布與互動彈窗。"""

    def __init__(self) -> None:
        super().__init__()
        font = self.font()
        font.setFamily("Microsoft YaHei")
        self.setFont(font)

        self.setWindowTitle("路線圖檢視器")
        self.setWindowIcon(QIcon(_resolve_icon_path()))
        self.setGeometry(100, 100, 1200, 800)

        # 單一資料狀態來源
        self.store = TelemetryStore()
        self.is_setting_start_point: bool = False
        self._file_dialog: Optional[FileManagerDialog] = None
        self._dsp_dialog: Optional[DspFilterDialog] = None
        self._anomaly_dialog: Optional[AnomalyAnalysisDialog] = None

        # 建立 UI 元件與畫布
        self._init_ui()

        # 建立解耦的雙繪圖引擎並連接訊號
        self.timeseries_plot = TimeSeriesPlot(self.figure, self.store, parent=self)
        self.track_plot = TrackPlot(self.track_figure, self.track_ax, self.track_canvas, self.store, parent=self)

        self.timeseries_plot.point_clicked.connect(self._on_timeseries_point_clicked)
        self.timeseries_plot.start_point_picked.connect(self._on_start_point_picked)
        self.track_plot.point_clicked.connect(self._on_track_point_clicked)
        self.track_plot.start_point_picked.connect(self._on_start_point_picked)

        # 連接工具列按鈕
        self.load_multiple_button.clicked.connect(self.load_multiple_csv)
        self.set_start_button.clicked.connect(self.start_setting_start_point)
        self.update_button.clicked.connect(self.update_data_range)
        self.switch_lap_button.clicked.connect(self.switch_lap)
        self.anomaly_button.clicked.connect(self.open_anomaly_dialog)
        self.dsp_filter_button.clicked.connect(self.open_dsp_dialog)

        # 掛載等待遮罩層（預設隱藏）
        self.overlay = OverlayWidget(self.central_widget)
        self.overlay.hide()

        logger.info("MapViewer 初始化完成")

    def _init_ui(self) -> None:
        """建構主視窗三段式佈局（頂部按鈕列 / 3×1 主時序圖 / 底部單圈清單與 2D 軌跡圖）。"""
        self.central_widget = QWidget()
        self.setCentralWidget(self.central_widget)

        main_layout = QVBoxLayout(self.central_widget)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(10)

        # 1. 頂部控制列
        top_button_layout = QHBoxLayout()
        self.load_multiple_button = QPushButton("載入多個CSV")
        self.set_start_button = QPushButton("設定起點")
        self.update_button = QPushButton("更新圖表")
        self.switch_lap_button = QPushButton("繪製單圈與重製單圈")
        self.anomaly_button = QPushButton("異常熱圖")
        self.dsp_filter_button = QPushButton("濾波")

        for btn in (
            self.load_multiple_button,
            self.set_start_button,
            self.update_button,
            self.switch_lap_button,
            self.anomaly_button,
        ):
            btn.setStyleSheet(PRIMARY_BUTTON_STYLE)
            top_button_layout.addWidget(btn)

        top_button_layout.addStretch()
        self.dsp_filter_button.setStyleSheet(PRIMARY_BUTTON_STYLE)
        top_button_layout.addWidget(self.dsp_filter_button, alignment=Qt.AlignRight)
        main_layout.addLayout(top_button_layout)

        # 2. 中部 3×1 主時序圖區
        plot_container = QWidget()
        plot_container.setStyleSheet(
            "QWidget { background-color: white; border: 1px solid #dee2e6; border-radius: 4px; }"
        )
        plot_layout = QVBoxLayout(plot_container)
        plot_layout.setContentsMargins(10, 10, 10, 10)

        rcParams["font.family"] = ["Microsoft JhengHei", "Microsoft YaHei", "Noto Sans TC", "sans-serif"]
        rcParams["axes.unicode_minus"] = False
        rcParams["axes.titley"] = 1.0
        rcParams["axes.titlepad"] = -14

        self.figure = Figure(figsize=(10, 6))
        for ax in self.figure.subplots(3, 1):
            ax.set_title("")
        self.canvas = FigureCanvas(self.figure)
        plot_layout.addWidget(self.canvas)
        main_layout.addWidget(plot_container)

        # 3. 底部互動區（左：單圈清單，右：2D 軌跡圖，寬度比 1:2）
        bottom_layout = QHBoxLayout()

        self.check_list = QListWidget()
        self.check_list.setSelectionMode(QListWidget.NoSelection)
        self.check_list.setFocusPolicy(Qt.NoFocus)
        self.check_list.setStyleSheet(
            """
            QListWidget {
                border: 1px solid #dee2e6;
                border-radius: 4px;
                background-color: white;
            }
            QListWidget::item {
                padding: 5px;
                border-bottom: 1px solid #eee;
                background: transparent;
            }
            QListWidget::item:selected {
                background: transparent;
                color: black;
            }
            QListWidget::item:hover {
                background: transparent;
            }
            """
        )
        self.check_list.itemChanged.connect(self.on_item_changed)

        track_plot_container = QWidget()
        track_plot_container.setStyleSheet(
            "QWidget { background-color: white; border: 1px solid #dee2e6; border-radius: 4px; }"
        )
        track_plot_layout = QVBoxLayout(track_plot_container)
        track_plot_layout.setContentsMargins(15, 15, 15, 15)
        track_plot_layout.setSpacing(8)

        self.track_figure = Figure(figsize=(8, 4))
        self.track_ax = self.track_figure.add_subplot(111)
        self.track_canvas = FigureCanvas(self.track_figure)

        track_content_layout = QHBoxLayout()
        self.track_toolbar = NavigationToolbar(self.track_canvas, self, coordinates=False)
        self.track_toolbar.hide()

        left_toolbar = QToolBar()
        right_toolbar = QToolBar()
        left_toolbar.setOrientation(Qt.Vertical)
        right_toolbar.setOrientation(Qt.Vertical)
        left_toolbar.setStyleSheet("QToolBar { border: none; }")
        right_toolbar.setStyleSheet("QToolBar { border: none; }")

        left_actions = {"Zoom", "Back", "Forward"}
        right_actions = {"Home", "Pan"}

        for action in list(self.track_toolbar.actions()):
            action_text = action.text()
            if action_text in left_actions:
                left_toolbar.addAction(action)
            elif action_text in right_actions:
                right_toolbar.addAction(action)
            self.track_toolbar.removeAction(action)

            if action_text == "Home":
                try:
                    action.triggered.disconnect()
                except TypeError:
                    pass
                action.triggered.connect(self._on_track_home)

        track_content_layout.addWidget(left_toolbar)
        track_content_layout.addWidget(self.track_canvas)
        track_content_layout.addWidget(right_toolbar)
        track_plot_layout.addLayout(track_content_layout)

        bottom_layout.addWidget(self.check_list, 1)
        bottom_layout.addWidget(track_plot_container, 2)

        bottom_widget = QWidget()
        bottom_widget.setLayout(bottom_layout)
        main_layout.addWidget(bottom_widget)
        main_layout.setStretch(1, 2)
        main_layout.setStretch(2, 1)

    def _show_overlay(self, message: str) -> None:
        self.overlay.set_message(message)
        self.overlay.setGeometry(self.central_widget.rect())
        self.overlay.raise_()
        self.overlay.show()
        QApplication.processEvents()

    def _hide_overlay(self) -> None:
        self.overlay.hide()
        QApplication.processEvents()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "overlay"):
            self.overlay.setGeometry(self.central_widget.rect())

    # ------------------------------------------------------------------
    # 多檔案載入與圖表更新
    # ------------------------------------------------------------------

    def load_multiple_csv(self) -> None:
        """選擇並載入多個 CSV 檔案，開啟管理彈窗供使用者篩選與確認。"""
        try:
            file_paths, _ = QFileDialog.getOpenFileNames(
                self,
                "選擇多個 CSV 文件",
                "",
                "CSV 文件 (*.csv);;所有文件 (*.*)",
            )
            if not file_paths:
                return

            self._show_overlay("載入 CSV 檔案中，請稍候...")
            loaded_files: List[Tuple[str, pd.DataFrame]] = []
            try:
                for path in file_paths:
                    loaded_files.append((path, read_csv_safe(path)))
            finally:
                self._hide_overlay()

            self._file_dialog = FileManagerDialog(loaded_files, parent=self)
            self._file_dialog.files_confirmed.connect(self.confirm_merge_files)
            self._file_dialog.show()

        except Exception as exc:
            self._hide_overlay()
            logger.exception("載入多檔 CSV 時出錯")
            QMessageBox.critical(self, "錯誤", f"無法載入文件：{exc}")

    def confirm_merge_files(self, loaded_files: List[Tuple[str, pd.DataFrame]]) -> None:
        """確認合併剩餘檔案並渲染主時序圖與 2D 軌跡圖。"""
        if not loaded_files:
            QMessageBox.warning(self, "警告", "沒有檔案可合併")
            return

        self.store.set_files(loaded_files)
        self.check_list.clear()
        self._set_start_point_mode(False)
        self.timeseries_plot.render_datasets()
        self.track_plot.render_datasets()
        logger.info("已載入並渲染 %d 筆遙測檔案: %s", len(loaded_files), ", ".join(self.store.file_names))

    def update_data_range(self) -> None:
        """重置為原始未濾波全域視圖並清除所有起點與單圈高亮。"""
        if not self.store.has_data:
            QMessageBox.warning(self, "警告", "請先載入數據")
            return

        try:
            self.store.reset_to_raw()
            self.check_list.clear()
            self._set_start_point_mode(False)
            self.timeseries_plot.clear_range_highlights(redraw=False)
            self.timeseries_plot.render_datasets()
            self.track_plot.render_datasets()
        except Exception as exc:
            logger.exception("更新圖表時出錯")
            QMessageBox.critical(self, "錯誤", f"更新圖表時出錯：{exc}")

    # ------------------------------------------------------------------
    # 起點設定與單圈探勘
    # ------------------------------------------------------------------

    def _set_start_point_mode(self, enabled: bool) -> None:
        self.is_setting_start_point = enabled
        self.timeseries_plot.set_start_point_mode(enabled)
        self.track_plot.set_start_point_mode(enabled)
        self.set_start_button.setText(
            "請點選任意時序圖表或軌跡圖以設定起點" if enabled else "設定起點"
        )

    def start_setting_start_point(self) -> None:
        """進入起點設定模式（支援在主時序圖或 2D 軌跡圖任一處點擊選定）。"""
        if not self.store.has_data:
            QMessageBox.warning(self, "警告", "請先載入數據")
            return

        if self.store.start_point_index is not None:
            reply = QMessageBox.warning(
                self,
                "警告",
                "確定要重新設定起點位置嗎？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply == QMessageBox.No:
                return

            self.store.clear_start_point()
            self.timeseries_plot.clear_start_point_line(redraw=True)
            self.track_plot.clear_start_point_marker(redraw=True)
            self.check_list.clear()

        self._set_start_point_mode(True)

    def _on_start_point_picked(self, index: int) -> None:
        """接收任一畫布選定起點後的回調：繪製起點標記並執行向量化單圈探勘。"""
        self._set_start_point_mode(False)
        if not self.store.has_data:
            return

        ref_len = len(self.store.active_datasets[0])
        if not (0 <= index < ref_len):
            logger.warning("選定的起點索引 %d 超出資料範圍 (0..%d)", index, ref_len - 1)
            return

        self._show_overlay("多檔案單圈同步分析中...")
        try:
            laps = self.store.set_start_point(index)
            self.timeseries_plot.draw_start_point_line(index)
            self.track_plot.draw_start_point_marker(index)
            self._sync_highlight(index, dataset_idx=0)
            self.update_range_list(laps)
            logger.info("起點設於索引 %d，共探勘出 %d 個單圈", index, len(laps))
        except Exception as exc:
            logger.exception("設定起點與單圈探勘失敗")
            QMessageBox.critical(self, "錯誤", f"設定起點時出錯：{exc}")
        finally:
            self._hide_overlay()

    def update_range_list(self, laps: List[LapRange]) -> None:
        """刷新底部左側單圈複選清單。"""
        self.check_list.blockSignals(True)
        try:
            self.check_list.clear()
            for lap in laps:
                item = QListWidgetItem(f"Run{lap.range_number}, 時間 {lap.duration_str}")
                item.setData(Qt.UserRole, lap.to_item_data())
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked)
                self.check_list.addItem(item)
        finally:
            self.check_list.blockSignals(False)

    def on_item_changed(self, item: QListWidgetItem) -> None:
        """單圈複選框勾選/取消時，同步於主時序圖上繪製或移除區間高亮色塊。"""
        try:
            item_data = item.data(Qt.UserRole)
            if not item_data:
                return

            range_id = int(item_data["id"])
            file_idx = item_data.get("file_index")
            start_index, end_index = parse_range_description(str(item_data["description"]))

            if item.checkState() == Qt.Checked:
                label = self.store.get_run_label(range_id, file_idx=file_idx)
                self.timeseries_plot.highlight_range(start_index, end_index, range_id, label)
            else:
                self.timeseries_plot.remove_range_highlight(range_id)
        except Exception:
            logger.exception("處理單圈勾選變化時出錯")

    def switch_lap(self) -> None:
        """根據勾選的單圈執行切片重製與多單圈疊圖對比。"""
        try:
            checked_items = []
            for i in range(self.check_list.count()):
                item = self.check_list.item(i)
                if item.checkState() == Qt.Checked:
                    item_data = item.data(Qt.UserRole)
                    if item_data:
                        checked_items.append(item_data)

            if not checked_items:
                QMessageBox.warning(self, "警告", "請先勾選要顯示的範圍")
                return

            extracted = self.store.enter_lap_mode(checked_items)
            if not extracted:
                QMessageBox.warning(self, "警告", "提取單圈數據為空，無法繪製圖表")
                return

            self.timeseries_plot.render_selected_laps()
            self.track_plot.render_selected_laps()
        except Exception as exc:
            logger.exception("切換單圈時出錯")
            QMessageBox.critical(self, "錯誤", f"切換單圈時出錯：{exc}")

    # ------------------------------------------------------------------
    # 單圈基準學習與 2D 異常殘差熱圖
    # ------------------------------------------------------------------

    def open_anomaly_dialog(self) -> None:
        """開啟單圈基準學習與異常殘差熱圖設定／診斷視窗。"""
        if not self.store.has_data:
            QMessageBox.warning(self, "警告", "請先載入數據")
            return
        if not self.store.discovered_laps:
            QMessageBox.warning(
                self,
                "提示",
                "請先點選「設定起點」完成單圈探勘，再執行單圈基準學習與異常熱圖分析。",
            )
            return

        lap_choices = [
            (
                lap.range_number,
                f"{self.store.get_run_label(lap.range_number, file_idx=lap.file_index)} - "
                f"{lap.duration_str} ({lap.data_count} 筆)",
            )
            for lap in self.store.discovered_laps
        ]
        default_pair = self.store.suggest_default_lap_pair()
        default_base = default_pair[0] if default_pair else lap_choices[0][0]
        default_target = default_pair[1] if default_pair else lap_choices[0][0]

        if self._anomaly_dialog is not None:
            self._anomaly_dialog.close()

        self._anomaly_dialog = AnomalyAnalysisDialog(
            lap_choices=lap_choices,
            default_baseline_id=default_base,
            default_target_id=default_target,
            existing_result=self.store.anomaly_result,
            parent=self,
        )
        self._anomaly_dialog.analysis_requested.connect(self.run_anomaly_analysis)
        self._anomaly_dialog.hotspot_selected.connect(self._on_anomaly_hotspot_selected)
        self._anomaly_dialog.exit_requested.connect(self.exit_anomaly_view)
        self._anomaly_dialog.show()

    def run_anomaly_analysis(self, params: dict) -> None:
        """執行單圈基準模型訓練並同步渲染 3×1 預測對比圖與 2D 異常殘差熱圖。"""
        if not self.store.discovered_laps:
            QMessageBox.warning(self, "警告", "目前沒有已探勘的單圈資料")
            return

        self._show_overlay("單圈基準學習與 2D 異常熱圖計算中，請稍候...")
        try:
            result = self.store.run_lap_anomaly_analysis(**params)
            self.timeseries_plot.render_anomaly_analysis()
            self.track_plot.render_anomaly_heatmap()
            if self._anomaly_dialog is not None:
                self._anomaly_dialog.set_result(result)
            if result.hotspots:
                self._sync_highlight(result.hotspots[0].index, dataset_idx=None)
        except Exception as exc:
            logger.exception("執行單圈異常熱圖分析時出錯")
            QMessageBox.critical(self, "分析錯誤", f"無法完成單圈基準學習與熱圖分析：\n{exc}")
        finally:
            self._hide_overlay()

    def _on_anomaly_hotspot_selected(self, index: int) -> None:
        if self.store.is_anomaly_mode:
            self._sync_highlight(index, dataset_idx=None)

    def exit_anomaly_view(self) -> None:
        """離開異常熱圖模式並還原目前活躍資料的全域視圖。"""
        if not self.store.has_data:
            return
        self.store.exit_anomaly_mode()
        self.timeseries_plot.render_datasets()
        self.track_plot.render_datasets()

    # ------------------------------------------------------------------
    # DSP 濾波
    # ------------------------------------------------------------------

    def open_dsp_dialog(self) -> None:
        """開啟 DSP 濾波配置對話框。"""
        default_window = self.store.current_filter_window if self.store.current_filter_window > 0 else 10
        self._dsp_dialog = DspFilterDialog(
            current_filter_type=self.store.current_filter_type,
            current_window_size=default_window,
            parent=self,
        )
        self._dsp_dialog.filter_applied.connect(self.apply_dsp_filter)
        self._dsp_dialog.show()

    def apply_dsp_filter(self, filter_type: str, window_size: int) -> None:
        """對原始資料套用指定 DSP 濾波（或還原原始資料）並重繪雙畫布。"""
        if not self.store.has_data:
            QMessageBox.warning(self, "警告", "目前沒有已載入的數據，無法進行 DSP 濾波運算。")
            return

        try:
            self.store.apply_filter(filter_type=filter_type, window_size=window_size)
            self.timeseries_plot.render_datasets()
            self.track_plot.render_datasets()
            logger.info("DSP 濾波完成：類型=%s, 階數=%d", filter_type, window_size)
        except Exception as exc:
            logger.exception("套用數位濾波時發生錯誤")
            QMessageBox.critical(self, "濾波錯誤", f"套用數位濾波時發生錯誤：\n{exc}")

    # ------------------------------------------------------------------
    # 雙畫布點擊連動與軌跡導航
    # ------------------------------------------------------------------

    def _on_timeseries_point_clicked(self, index: int) -> None:
        self._sync_highlight(index, dataset_idx=None)

    def _on_track_point_clicked(self, index: int, dataset_idx: Optional[int]) -> None:
        self._sync_highlight(index, dataset_idx=dataset_idx)

    def _sync_highlight(self, index: int, dataset_idx: Optional[int]) -> None:
        """同步高亮 2D 軌跡圖與 3×1 主時序圖的指定數據索引。"""
        self.track_plot.highlight_index(index, dataset_idx=dataset_idx)
        self.timeseries_plot.highlight_index(index, dataset_idx=dataset_idx)

    def _on_track_home(self) -> None:
        self.track_plot.reset_home()
