"""PyInstaller 的入口脚本：打包后的 teyvat-copilot / tc 都从这里进，逻辑在 teyvat_copilot.desktop。"""

import multiprocessing
import sys

from teyvat_copilot.desktop import main

if __name__ == "__main__":
    multiprocessing.freeze_support()  # 依赖里有用到子进程的库时，冻结后的程序需要它
    sys.exit(main())
