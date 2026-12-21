"""數位訊號處理（DSP）濾波設定彈窗。"""

from __future__ import annotations

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import (
    QComboBox,
    QDialog,
    QLabel,
    QPushButton,
    QVBoxLayout,
)


class DspFilterDialog(QDialog):
    """選擇濾波器類型（WMA / EMA）與滑動視窗階數的配置對話框。"""

    filter_applied = pyqtSignal(str, int)

    def __init__(
        self,
        current_filter_type: str = "WMA",
        current_window_size: int = 10,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("數位濾波配置 (DSP)")
        self.resize(300, 180)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        layout.addWidget(QLabel("選擇濾波器類型:"))
        self.filter_type_combo = QComboBox()
        self.filter_type_combo.addItem("加權移動平均 (WMA)", "WMA")
        self.filter_type_combo.addItem("指數移動平均 (EMA)", "EMA")

        idx = self.filter_type_combo.findData(current_filter_type)
        if idx >= 0:
            self.filter_type_combo.setCurrentIndex(idx)
        layout.addWidget(self.filter_type_combo)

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

    def _on_confirm(self) -> None:
        filter_type = str(self.filter_type_combo.currentData())
        window_size = int(self.window_size_combo.currentText())
        self.filter_applied.emit(filter_type, window_size)
        self.accept()
