"""teyvat-copilot：原神账号养成助手。"""

import sys


def utf8_stdio() -> None:
    """程序入口调用：stdout / stderr 统一按 UTF-8 输出，编不了的字符替换掉。
    Windows 上输出被重定向（管道、文件、CI）时 Python 默认按系统代码页（cp1252、GBK）编码，打印中文会 UnicodeEncodeError。
    打包版另外开了 UTF-8 模式（packaging/teyvat-copilot.spec），这里是兜底，源码运行的 tc 也靠它。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # GUI 模式没有控制台时是 None；被测试或别的代码替换成的对象可能没有
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):  # 已经写过内容的流可能不让改
                pass
