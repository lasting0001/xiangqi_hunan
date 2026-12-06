"""PyInstaller 入口：与 `python -m xq.uci_engine` 等价。

双击或由 GUI 直接加载 dist/HunanSampler.exe 即可，无需安装 Python。
"""
import sys

from xq.uci_engine import main

if __name__ == "__main__":
    main()
    sys.exit(0)
