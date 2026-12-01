"""将 Markdown 中本地相对路径引用的图片无损压缩并内嵌为单文件 Base64 格式。

设计约束：
- 严禁由大模型通过对话 Token 直接拼写 Base64 字符串，统一由本地脚本读写文件字节流。
- 针对数据手册黑白电路图/曲线图自动启用 16 阶灰度调色板量化以大幅缩减体积；彩色图保留色彩并启用 PNG 优化。
"""

from __future__ import annotations

import argparse
import base64
import io
import os
import re
import sys
from pathlib import Path
from PIL import Image, ImageChops, ImageStat


def _is_nearly_grayscale(img: Image.Image, threshold: float = 4.0) -> bool:
    """检测图像是否为黑白/灰阶线稿，避免误把彩色波形图压成灰度。"""
    rgb = img.convert("RGB")
    r, g, b = rgb.split()
    diff_rg = ImageStat.Stat(ImageChops.difference(r, g)).mean[0]
    diff_rb = ImageStat.Stat(ImageChops.difference(r, b)).mean[0]
    return max(diff_rg, diff_rb) < threshold


def _encode_image_optimized(img_path: Path) -> tuple[str, int, int]:
    """读取本地图片并执行视觉无损体积优化后返回 data URI 及前后字节数。"""
    orig_size = img_path.stat().st_size
    with Image.open(img_path) as im:
        buf = io.BytesIO()
        # 透明背景图先铺白底再判断是否灰阶，防止透明通道导致阅读器深色模式下黑线消失
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            white_bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            composited = Image.alpha_composite(white_bg, rgba).convert("RGB")
        else:
            composited = im.convert("RGB")

        if _is_nearly_grayscale(composited):
            quantized = composited.convert("L").quantize(colors=16, method=Image.Quantize.MEDIANCUT)
        else:
            quantized = composited.quantize(colors=256, method=Image.Quantize.MEDIANCUT)

        quantized.save(buf, format="PNG", optimize=True)
        raw = buf.getvalue()

    # 若原图本身已经是极小的压缩 JPG/PNG 且重编码反而变大，则直接沿用原字节流
    if len(raw) >= orig_size:
        raw = img_path.read_bytes()
        ext = img_path.suffix.lower().lstrip(".")
        mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext or 'png'}"
    else:
        mime = "image/png"

    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{b64}", orig_size, len(raw)


def embed_markdown_images(input_md: Path, output_md: Path) -> int:
    text = input_md.read_text(encoding="utf-8")
    base_dir = input_md.parent
    count = 0

    def _replace_html_src(match: re.Match[str]) -> str:
        nonlocal count
        src_val = match.group(1)
        if src_val.startswith(("http://", "https://", "data:")):
            return match.group(0)
        target = (base_dir / src_val).resolve()
        if not target.is_file():
            raise FileNotFoundError(f"找不到引用的本地配图文件: {target}")
        uri, old_sz, new_sz = _encode_image_optimized(target)
        count += 1
        print(f"[内嵌 {count}] {src_val}: {old_sz // 1024} KB -> {new_sz // 1024} KB")
        return f'src="{uri}"'

    def _replace_md_img(match: re.Match[str]) -> str:
        nonlocal count
        alt_txt, src_val = match.group(1), match.group(2)
        if src_val.startswith(("http://", "https://", "data:")):
            return match.group(0)
        target = (base_dir / src_val).resolve()
        if not target.is_file():
            raise FileNotFoundError(f"找不到引用的本地配图文件: {target}")
        uri, old_sz, new_sz = _encode_image_optimized(target)
        count += 1
        print(f"[内嵌 {count}] {src_val}: {old_sz // 1024} KB -> {new_sz // 1024} KB")
        return f"![{alt_txt}]({uri})"

    new_text = re.sub(r'src="([^"]+)"', _replace_html_src, text)
    new_text = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", _replace_md_img, new_text)
    output_md.write_text(new_text, encoding="utf-8")
    print(f"已生成单文件 Markdown: {output_md} (总大小 {output_md.stat().st_size // 1024} KB，共内嵌 {count} 张图)")
    return count


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="将 Markdown 本地外挂配图无损压缩并内嵌为单文件 Base64")
    parser.add_argument("input", type=Path, help="输入的 Markdown 文件路径")
    parser.add_argument("-o", "--output", type=Path, default=None, help="输出文件路径（默认追加 _单文件内嵌版.md）")
    parser.add_argument("--in-place", action="store_true", help="直接原地覆写输入文件")
    args = parser.parse_args()

    in_path = args.input.resolve()
    if not in_path.is_file():
        raise SystemExit(f"输入文件不存在: {in_path}")

    if args.in_place:
        out_path = in_path
    elif args.output is not None:
        out_path = args.output.resolve()
    else:
        out_path = in_path.with_name(f"{in_path.stem}_单文件内嵌版{in_path.suffix}")

    embed_markdown_images(in_path, out_path)


if __name__ == "__main__":
    main()
