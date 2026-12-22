"""單圈基準學習與 2D 軌跡異常殘差熱圖設定與診斷彈窗。"""

from __future__ import annotations

from typing import List, Optional, Tuple

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from core.lap_anomaly_detector import LapAnomalyResult, is_torch_available


class AnomalyAnalysisDialog(QDialog):
    """設定基準單圈／評估單圈與模型參數，並顯示可點擊跳轉的異常熱點清單。"""

    analysis_requested = pyqtSignal(dict)
    hotspot_selected = pyqtSignal(int)
    exit_requested = pyqtSignal()

    def __init__(
        self,
        lap_choices: List[Tuple[int, str]],
        default_baseline_id: Optional[int] = None,
        default_target_id: Optional[int] = None,
        existing_result: Optional[LapAnomalyResult] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("單圈基準學習與異常殘差熱圖")
        self.resize(460, 520)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        # 1. 基準單圈 / 評估單圈選擇
        self.baseline_combo = QComboBox()
        self.target_combo = QComboBox()
        for run_id, display_text in lap_choices:
            self.baseline_combo.addItem(display_text, run_id)
            self.target_combo.addItem(display_text, run_id)

        if default_baseline_id is not None:
            idx = self.baseline_combo.findData(default_baseline_id)
            if idx >= 0:
                self.baseline_combo.setCurrentIndex(idx)
        if default_target_id is not None:
            idx = self.target_combo.findData(default_target_id)
            if idx >= 0:
                self.target_combo.setCurrentIndex(idx)

        form.addRow("基準單圈 (Baseline):", self.baseline_combo)
        form.addRow("評估單圈 (Target):", self.target_combo)

        # 2. 模型選擇（DLinear 預設；PyTorch 可用時支援 iTransformer）
        self.model_combo = QComboBox()
        self.model_combo.addItem("DLinear（輕量快速 / NumPy）", "dlinear")
        torch_label = (
            "iTransformer（跨通道注意力 / PyTorch）"
            if is_torch_available()
            else "iTransformer（需安裝 PyTorch）"
        )
        self.model_combo.addItem(torch_label, "itransformer")
        form.addRow("基準學習模型:", self.model_combo)

        # 3. 分析目標通道
        self.target_channel_combo = QComboBox()
        self.target_channel_combo.addItem("綜合異常 (G Speed + R Scale 1 & 2)", "ALL")
        self.target_channel_combo.addItem("R Scale 1（高度 1）", "R Scale 1")
        self.target_channel_combo.addItem("R Scale 2（高度 2）", "R Scale 2")
        self.target_channel_combo.addItem("G Speed（速度）", "G Speed")
        form.addRow("分析目標欄位:", self.target_channel_combo)

        # 4. 滑動視窗與門檻參數
        param_row = QHBoxLayout()
        self.look_back_spin = QSpinBox()
        self.look_back_spin.setRange(4, 60)
        self.look_back_spin.setValue(12)
        self.look_back_spin.setToolTip("輸入歷史步數（10Hz 下 12 ≈ 1.2 秒）")

        self.horizon_spin = QSpinBox()
        self.horizon_spin.setRange(1, 20)
        self.horizon_spin.setValue(5)
        self.horizon_spin.setToolTip("向前預測步數（10Hz 下 5 ≈ 0.5 秒）")

        self.threshold_spin = QDoubleSpinBox()
        self.threshold_spin.setRange(1.0, 6.0)
        self.threshold_spin.setSingleStep(0.25)
        self.threshold_spin.setValue(2.5)
        self.threshold_spin.setToolTip("超過此基準誤差倍數 (σ) 視為異常區段")

        param_row.addWidget(QLabel("視窗:"))
        param_row.addWidget(self.look_back_spin)
        param_row.addWidget(QLabel("預測步:"))
        param_row.addWidget(self.horizon_spin)
        param_row.addWidget(QLabel("門檻(σ):"))
        param_row.addWidget(self.threshold_spin)
        form.addRow("進階參數:", param_row)

        # 5. RevIN 核取方塊
        self.revin_checkbox = QCheckBox("啟用 RevIN 實例正規化（抵抗不同場次／預載基準偏移）")
        self.revin_checkbox.setChecked(True)
        form.addRow("", self.revin_checkbox)

        layout.addLayout(form)

        # 6. 執行與退出按鈕
        btn_row = QHBoxLayout()
        self.run_button = QPushButton("執行基準學習與繪製熱圖")
        self.run_button.setStyleSheet(
            """
            QPushButton {
                background-color: #28a745;
                color: white;
                font-weight: bold;
                border: none;
                border-radius: 4px;
                padding: 6px 12px;
                height: 30px;
            }
            QPushButton:hover { background-color: #218838; }
            """
        )
        self.run_button.clicked.connect(self._on_run_clicked)

        self.exit_button = QPushButton("結束熱圖檢視")
        self.exit_button.setStyleSheet(
            """
            QPushButton {
                background-color: #6c757d;
                color: white;
                border: none;
                border-radius: 4px;
                padding: 6px 12px;
                height: 30px;
            }
            QPushButton:hover { background-color: #5a6268; }
            """
        )
        self.exit_button.clicked.connect(self._on_exit_clicked)

        btn_row.addWidget(self.run_button, 2)
        btn_row.addWidget(self.exit_button, 1)
        layout.addLayout(btn_row)

        # 7. 診斷摘要與可點擊熱點清單
        self.summary_label = QLabel("請選擇基準單圈與評估單圈後點擊「執行基準學習與繪製熱圖」。")
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet(
            "QLabel { background-color: #f8f9fa; border: 1px solid #dee2e6; border-radius: 4px; padding: 8px; }"
        )
        layout.addWidget(self.summary_label)

        layout.addWidget(QLabel("Top 異常熱點（點擊可於時序圖與 2D 軌跡圖同步定位）:"))
        self.hotspot_list = QListWidget()
        self.hotspot_list.itemClicked.connect(self._on_hotspot_clicked)
        layout.addWidget(self.hotspot_list)

        if existing_result is not None:
            self._restore_params_from_result(existing_result)
            self.set_result(existing_result)

    def _restore_params_from_result(self, result: LapAnomalyResult) -> None:
        for combo, val in (
            (self.baseline_combo, result.baseline_run_id),
            (self.target_combo, result.target_run_id),
            (self.model_combo, result.model_type),
            (self.target_channel_combo, result.target_channel),
        ):
            idx = combo.findData(val)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        self.look_back_spin.setValue(result.look_back)
        self.horizon_spin.setValue(result.horizon)
        self.threshold_spin.setValue(result.threshold_sigma)
        self.revin_checkbox.setChecked(result.use_revin)

    def get_params(self) -> dict:
        return {
            "baseline_run_id": int(self.baseline_combo.currentData()),
            "target_run_id": int(self.target_combo.currentData()),
            "model_type": str(self.model_combo.currentData()),
            "target_channel": str(self.target_channel_combo.currentData()),
            "look_back": int(self.look_back_spin.value()),
            "horizon": int(self.horizon_spin.value()),
            "use_revin": bool(self.revin_checkbox.isChecked()),
            "threshold_sigma": float(self.threshold_spin.value()),
        }

    def _on_run_clicked(self) -> None:
        self.analysis_requested.emit(self.get_params())

    def _on_exit_clicked(self) -> None:
        self.exit_requested.emit()
        self.close()

    def _on_hotspot_clicked(self, item: QListWidgetItem) -> None:
        idx = item.data(Qt.UserRole)
        if idx is not None:
            self.hotspot_selected.emit(int(idx))

    def set_result(self, result: LapAnomalyResult) -> None:
        """更新分析摘要與異常熱點清單。"""
        rmse_parts = [
            f"{ch}: 基準 {result.baseline_rmse[ch]:.2f} → 評估 {result.target_rmse[ch]:.2f}"
            for ch in result.baseline_rmse
        ]
        summary = (
            f"模型: {result.model_type.upper()} | RevIN: {'開' if result.use_revin else '關'} | "
            f"異常區段比例 (>={result.threshold_sigma:.2f}σ): {result.anomaly_ratio:.1f}%\n"
            + " | ".join(rmse_parts)
        )
        self.summary_label.setText(summary)

        self.hotspot_list.clear()
        if not result.hotspots:
            self.hotspot_list.addItem(QListWidgetItem("未偵測到明顯異常熱點"))
            return

        for hs in result.hotspots:
            flag = " [超標]" if hs.score >= result.threshold_sigma else ""
            text = (
                f"#{hs.rank}{flag}  索引 {hs.index} | {hs.score:.2f}σ | "
                f"主因: {hs.dominant_channel} (Δ={hs.raw_residual:.2f}) | {hs.time_str}"
            )
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, hs.index)
            self.hotspot_list.addItem(item)
