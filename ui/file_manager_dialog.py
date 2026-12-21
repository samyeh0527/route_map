"""多檔案 CSV 載入與管理彈窗元件。"""

from __future__ import annotations

import os
from typing import List, Tuple

import pandas as pd
from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import (
    QDialog,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)


class FileManagerDialog(QDialog):
    """管理多個已載入 CSV 檔案的確認與刪除視窗。"""

    files_confirmed = pyqtSignal(list)

    def __init__(self, loaded_files: List[Tuple[str, pd.DataFrame]], parent=None) -> None:
        super().__init__(parent)
        self.loaded_files: List[Tuple[str, pd.DataFrame]] = list(loaded_files)

        self.setWindowTitle("管理已載入的 CSV 檔案")
        self.resize(400, 300)

        layout = QVBoxLayout(self)

        self.file_list_widget = QListWidget()
        self.file_list_widget.setSelectionMode(QListWidget.ExtendedSelection)
        for path, _ in self.loaded_files:
            self.file_list_widget.addItem(QListWidgetItem(os.path.basename(path)))
        layout.addWidget(self.file_list_widget)

        self.delete_button = QPushButton("刪除選擇的檔案")
        self.delete_button.clicked.connect(self.delete_selected_files)
        layout.addWidget(self.delete_button)

        self.confirm_button = QPushButton("確認合併並繪製")
        self.confirm_button.clicked.connect(self.confirm_merge)
        layout.addWidget(self.confirm_button)

    def delete_selected_files(self) -> None:
        """從清單中刪除使用者選取的檔案（由後往前移除避免索引位移）。"""
        selected_rows = sorted(
            (self.file_list_widget.row(item) for item in self.file_list_widget.selectedItems()),
            reverse=True,
        )
        for row in selected_rows:
            self.file_list_widget.takeItem(row)
            del self.loaded_files[row]

    def confirm_merge(self) -> None:
        if not self.loaded_files:
            QMessageBox.warning(self, "警告", "沒有檔案可合併")
            return
        self.files_confirmed.emit(list(self.loaded_files))
        self.accept()
