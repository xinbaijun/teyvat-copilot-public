"""生成程序图标：icon.svg（源）、icon.png（1024，托盘和 Linux 用）、icon.ico（Windows）、icon.icns（macOS）。

图形是自己画的：圆角方块底 + 四角星（罗盘）+ 一个小圆点，不用任何游戏素材。
SVG 和位图用同一组几何参数生成；PNG 用 Pillow 在 4 倍尺寸上画再缩小（抗锯齿），不依赖 SVG 渲染器。
改了图形就重新运行，生成的文件一起提交：uv run python packaging/make_icons.py（Pillow 在 dev 依赖里）
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).parent
SIZE = 1024
BG, STAR, DOT = "#24575C", "#F4F1E8", "#E8B04A"
RADIUS = 224  # 圆角
CENTER, OUTER, INNER = (512, 540), 330, 96  # 四角星：中心、尖角到中心的距离、腰部到中心的距离
DOT_C, DOT_R = (760, 268), 64


def star_points(scale: float = 1) -> list[tuple[float, float]]:
    """四角星的 8 个顶点：上、右上腰、右、右下腰……顺时针。"""
    cx, cy = CENTER
    w = INNER * 0.7071
    pts = [(cx, cy - OUTER), (cx + w, cy - w), (cx + OUTER, cy), (cx + w, cy + w),
           (cx, cy + OUTER), (cx - w, cy + w), (cx - OUTER, cy), (cx - w, cy - w)]
    return [(x * scale, y * scale) for x, y in pts]


def svg() -> str:
    pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in star_points())
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{SIZE}" height="{SIZE}" viewBox="0 0 {SIZE} {SIZE}">\n'
            f'  <rect width="{SIZE}" height="{SIZE}" rx="{RADIUS}" fill="{BG}"/>\n'
            f'  <polygon points="{pts}" fill="{STAR}"/>\n'
            f'  <circle cx="{DOT_C[0]}" cy="{DOT_C[1]}" r="{DOT_R}" fill="{DOT}"/>\n'
            "</svg>\n")


def png() -> Image.Image:
    k = 4
    im = Image.new("RGBA", (SIZE * k, SIZE * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, SIZE * k - 1, SIZE * k - 1), RADIUS * k, fill=BG)
    d.polygon(star_points(k), fill=STAR)
    x, y = DOT_C
    d.ellipse(((x - DOT_R) * k, (y - DOT_R) * k, (x + DOT_R) * k, (y + DOT_R) * k), fill=DOT)
    return im.resize((SIZE, SIZE), Image.LANCZOS)


def main() -> None:
    (HERE / "icon.svg").write_text(svg(), encoding="utf-8")
    im = png()
    im.save(HERE / "icon.png")
    im.save(HERE / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    im.save(HERE / "icon.icns")
    print("生成了 icon.svg / icon.png / icon.ico / icon.icns")


if __name__ == "__main__":
    main()
