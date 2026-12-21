"""耗時運算時的半透明等待遮罩層元件。"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QLabel, QVBoxLayout, QWidget


class OverlayWidget(QWidget):
    """貼合父元件的半透明狀態提示遮罩（滑鼠事件穿透）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet("background-color: rgba(0, 0, 0, 30);")

        layout = QVBoxLayout(self)
        self.label = QLabel("處理中，請稍候...", self)
        self.label.setStyleSheet(
            """
            QLabel {
                color: white;
                background-color: rgba(0, 0, 0, 80);
                padding: 10px;
                border-radius: 5px;
                font-size: 14px;
            }
            """
        )
        self.label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.label, alignment=Qt.AlignCenter)

    def set_message(self, message: str) -> None:
        self.label.setText(message)

    def resizeEvent(self, event) -> None:
        """確保遮罩層尺寸始終與父視窗對齊。"""
        super().resizeEvent(event)
        if self.parent() is not None:
            self.setGeometry(self.parent().rect())
