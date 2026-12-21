"""路線圖檢視與遙測分析系統主程式進入點。"""

import logging
import sys
import warnings

import matplotlib
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import QApplication


def setup_logging() -> None:
    """初始化標準日誌輸出格式。"""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def setup_matplotlib() -> None:
    """設置 Matplotlib 後端、中文字體與 DPI。"""
    warnings.filterwarnings("ignore", category=UserWarning, module="matplotlib")
    matplotlib.use("Qt5Agg")
    matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Arial Unicode MS"]
    matplotlib.rcParams["axes.unicode_minus"] = False
    matplotlib.rcParams["figure.dpi"] = 100


def main() -> None:
    setup_logging()
    setup_matplotlib()

    # 延遲匯入 MapViewer，確保 Matplotlib Qt5Agg 後端先完成初始化
    from ui.map_viewer import MapViewer

    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei", 9))

    viewer = MapViewer()
    viewer.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
