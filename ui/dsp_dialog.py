"""數位訊號處理（DSP）濾波與 SeriesDecomp 高低頻分離設定彈窗。"""

from __future__ import annotations

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

FILTER_HINTS = {
    "WMA": "線性加權移動平均，會對齊尾端並截短前 (N-1) 筆資料。",
    "EMA": "指數加權移動平均，保留原始長度但具些微因果相位延遲。",
    "DECOMP_SPLIT": "零相位對稱移動平均分解，不截斷長度，於 5×1 圖表同時檢視低頻姿態 (Trend) 與高頻震動 (Seasonal)。",
    "DECOMP_TREND": "僅保留低頻趨勢 (Trend，車身重心／俯仰姿態)，不截斷長度且無相位延遲。",
    "DECOMP_SEASONAL": "僅保留高頻震動殘差 (Seasonal = 原訊號 - Trend)，凸顯路面顛簸與高頻彈跳。",
}


class DspFilterDialog(QDialog):
    """選擇濾波器／SeriesDecomp 類型與滑動視窗階數的配置對話框。"""

    filter_applied = pyqtSignal(str, int)

    def __init__(
        self,
        current_filter_type: str = "WMA",
        current_window_size: int = 10,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("數位濾波與高低頻分離 (DSP)")
        self.resize(360, 230)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        layout.addWidget(QLabel("選擇濾波／訊號分解類型:"))
        self.filter_type_combo = QComboBox()
        self.filter_type_combo.addItem("加權移動平均 (WMA)", "WMA")
        self.filter_type_combo.addItem("指數移動平均 (EMA)", "EMA")
        self.filter_type_combo.addItem("SeriesDecomp 高低頻分離 (Trend + Seasonal)", "DECOMP_SPLIT")
        self.filter_type_combo.addItem("SeriesDecomp 低頻趨勢 (Trend / 車身姿態)", "DECOMP_TREND")
        self.filter_type_combo.addItem("SeriesDecomp 高頻震動 (Seasonal / 路面顛簸)", "DECOMP_SEASONAL")

        idx = self.filter_type_combo.findData(current_filter_type)
        if idx >= 0:
            self.filter_type_combo.setCurrentIndex(idx)
        layout.addWidget(self.filter_type_combo)

        self.hint_label = QLabel("")
        self.hint_label.setWordWrap(True)
        self.hint_label.setStyleSheet("QLabel { color: #555555; font-size: 11px; }")
        layout.addWidget(self.hint_label)
        self.filter_type_combo.currentIndexChanged.connect(self._update_hint)
        self._update_hint()

        layout.addWidget(QLabel("選擇濾波階數 (Window Size，0 或 1 為還原原始資料):"))
        self.window_size_combo = QComboBox()
        self.window_size_combo.addItems([str(i) for i in range(0, 101)])
        default_size = str(max(0, min(100, int(current_window_size))))
        self.window_size_combo.setCurrentText(default_size)
        layout.addWidget(self.window_size_combo)

        self.confirm_button = QPushButton("套用濾波")
        self.confirm_button.setStyleSheet(
            """
            QPushButton {
                background-color: #28a745;
                color: white;
                font-weight: bold;
                height: 30px;
            }
            QPushButton:hover { background-color: #218838; }
            """
        )
        self.confirm_button.clicked.connect(self._on_confirm)
        layout.addWidget(self.confirm_button)

    def _update_hint(self) -> None:
        key = str(self.filter_type_combo.currentData())
        self.hint_label.setText(FILTER_HINTS.get(key, ""))

    def _on_confirm(self) -> None:
        filter_type = str(self.filter_type_combo.currentData())
        window_size = int(self.window_size_combo.currentText())
        self.filter_applied.emit(filter_type, window_size)
        self.accept()
