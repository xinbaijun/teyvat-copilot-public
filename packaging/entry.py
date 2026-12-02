"""PyInstaller 的入口脚本：打包后的 teyvat-copilot / tc 都从这里进，逻辑在 teyvat_copilot.desktop。"""

import multiprocessing
import sys

from teyvat_copilot import utf8_stdio
from teyvat_copilot.desktop import main

if __name__ == "__main__":
    multiprocessing.freeze_support()  # 依赖里有用到子进程的库时，冻结后的程序需要它
    utf8_stdio()  # 打包版开了 UTF-8 模式（spec 的 options），这里兜底
    sys.exit(main())
