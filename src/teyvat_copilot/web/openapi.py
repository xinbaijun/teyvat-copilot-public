"""导出 OpenAPI 文档给前端生成 TS 类型：

    uv run --extra web python -m teyvat_copilot.web.openapi            # 写到 frontend/src/api/openapi.json
    uv run --extra web python -m teyvat_copilot.web.openapi <路径>

不用起服务（运行中的 /api/openapi.json 要登录后才能访问）。前端再用 openapi-typescript 从这个文件生成 schema.d.ts。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[3] / "frontend" / "src" / "api" / "openapi.json"


def schema() -> dict:
    from .app import create_app

    return create_app().openapi()


def dump() -> str:
    return json.dumps(schema(), ensure_ascii=False, indent=2) + "\n"


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(dump(), encoding="utf-8")
    print(f"已写入 {out}")


if __name__ == "__main__":
    main()
