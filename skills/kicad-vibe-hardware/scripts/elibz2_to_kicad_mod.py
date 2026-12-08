"""
将立创 EDA 专业版导出的 .elibz2 器件封装（含 SMD 焊盘与直线/圆弧丝印，如双弧括号 0603 电容）
1:1 无损转换为标准 KiCad 10 .kicad_mod 封装文件。

用法:
  uv run python scripts/elibz2_to_kicad_mod.py <input.elibz2> <output.kicad_mod> [footprint_name]
"""

from __future__ import annotations

import json
import math
import sys
import zipfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

MIL_TO_MM = 0.0254


def arc_mid_point(x1: float, y1: float, x2: float, y2: float, sweep_deg: float) -> tuple[float, float]:
    """根据起终点与圆心角（度）计算 KiCad fp_arc 所需的弧中点坐标。"""
    dx, dy = x2 - x1, y2 - y1
    chord = math.hypot(dx, dy)
    if chord < 1e-6 or abs(sweep_deg) < 1e-3:
        return (x1 + x2) / 2.0, (y1 + y2) / 2.0
    half_rad = math.radians(abs(sweep_deg) / 2.0)
    # 弓形高 sagitta = (chord/2) * tan(half_rad / 2)
    sag = (chord / 2.0) * math.tan(half_rad / 2.0)
    # 单位法向量
    nx, ny = -dy / chord, dx / chord
    if sweep_deg < 0:
        nx, ny = -nx, -ny
    mx = (x1 + x2) / 2.0 + nx * sag
    my = (y1 + y2) / 2.0 + ny * sag
    return mx, my


def convert(elibz2_path: Path, out_mod: Path, fp_name: str) -> None:
    with zipfile.ZipFile(elibz2_path) as zf:
        elibu_names = [n for n in zf.namelist() if n.endswith(".elibu")]
        if not elibu_names:
            raise ValueError("压缩包内未找到 .elibu 文件")
        lines = zf.read(elibu_names[0]).decode("utf-8", errors="ignore").splitlines()

    in_fp = False
    pads: list[dict] = []
    polys: list[dict] = []
    for line in lines:
        if '"docType":"FOOTPRINT"' in line:
            in_fp = True
            continue
        if not in_fp or "||" not in line:
            continue
        head_str, body_part = line.split("||", 1)
        body_str = body_part.rstrip("|").strip()
        if not body_str:
            continue
        head = json.loads(head_str)
        body = json.loads(body_str)
        t = head.get("type")
        if t == "PAD":
            pads.append(body)
        elif t == "POLY" and body.get("layerId") == 3:  # layerId=3 为顶层丝印
            polys.append(body)

    if not pads:
        raise ValueError("未在 .elibu 的 FOOTPRINT 段解析到任何 PAD")

    out_lines = [
        f'(footprint "{fp_name}"',
        "\t(version 20241229)",
        '\t(generator "pcbnew")',
        '\t(generator_version "10.0")',
        '\t(layer "F.Cu")',
        f'\t(descr "1:1 converted from EasyEDA Pro {elibz2_path.name}")',
        '\t(property "Reference" "REF**" (at 0 -1.4 0) (layer "F.SilkS") (effects (font (size 0.8 0.8) (thickness 0.12))))',
        f'\t(property "Value" "{fp_name}" (at 0 1.4 0) (layer "F.Fab") (effects (font (size 0.8 0.8) (thickness 0.12))))',
        "\t(attr smd)",
    ]

    min_x = min_y = 1e9
    max_x = max_y = -1e9

    for p in polys:
        w_mm = round(float(p.get("width", 6.0)) * MIL_TO_MM, 3)
        path = p.get("path", [])
        if len(path) >= 5 and path[2] == "L":
            x1, y1 = path[0] * MIL_TO_MM, -path[1] * MIL_TO_MM
            x2, y2 = path[3] * MIL_TO_MM, -path[4] * MIL_TO_MM
            out_lines.append(
                f'\t(fp_line (start {x1:.3f} {y1:.3f}) (end {x2:.3f} {y2:.3f}) (stroke (width {w_mm:.3f}) (type solid)) (layer "F.SilkS"))'
            )
            min_x, max_x = min(min_x, x1, x2), max(max_x, x1, x2)
            min_y, max_y = min(min_y, y1, y2), max(max_y, y1, y2)
        elif len(path) >= 6 and path[2] == "ARC":
            x1, y1 = path[0] * MIL_TO_MM, -path[1] * MIL_TO_MM
            sweep = float(path[3])
            x2, y2 = path[4] * MIL_TO_MM, -path[5] * MIL_TO_MM
            mx, my = arc_mid_point(x1, y1, x2, y2, sweep)
            out_lines.append(
                f'\t(fp_arc (start {x1:.3f} {y1:.3f}) (mid {mx:.3f} {my:.3f}) (end {x2:.3f} {y2:.3f}) (stroke (width {w_mm:.3f}) (type solid)) (layer "F.SilkS"))'
            )
            min_x, max_x = min(min_x, x1, x2, mx), max(max_x, x1, x2, mx)
            min_y, max_y = min(min_y, y1, y2, my), max(max_y, y1, y2, my)

    for pad in pads:
        num = str(pad.get("num", "1"))
        cx = float(pad.get("centerX", 0)) * MIL_TO_MM
        cy = -float(pad.get("centerY", 0)) * MIL_TO_MM
        dp = pad.get("defaultPad", {})
        pw = float(dp.get("width", 30)) * MIL_TO_MM
        ph = float(dp.get("height", 35)) * MIL_TO_MM
        out_lines.append(
            f'\t(pad "{num}" smd roundrect (at {cx:.3f} {cy:.3f}) (size {pw:.3f} {ph:.3f}) (layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.15))'
        )
        min_x, max_x = min(min_x, cx - pw / 2), max(max_x, cx + pw / 2)
        min_y, max_y = min(min_y, cy - ph / 2), max(max_y, cy + ph / 2)

    out_lines.append(
        f'\t(fp_rect (start {min_x - 0.25:.3f} {min_y - 0.25:.3f}) (end {max_x + 0.25:.3f} {max_y + 0.25:.3f}) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd"))'
    )
    out_lines.append(")")

    out_mod.parent.mkdir(parents=True, exist_ok=True)
    out_mod.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print(f"已转换封装: {out_mod} (焊盘 {len(pads)} 个, 丝印图元 {len(polys)} 条)")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("用法: python elibz2_to_kicad_mod.py <input.elibz2> <output.kicad_mod> [footprint_name]")
        raise SystemExit(1)
    inp = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]).resolve()
    name = sys.argv[3] if len(sys.argv) >= 4 else out.stem
    convert(inp, out, name)
