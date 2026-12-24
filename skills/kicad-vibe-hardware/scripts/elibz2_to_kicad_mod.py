"""
将嘉立创 EDA 专业版导出的 .elibz2 器件封装 1:1 转换为标准 KiCad 10 .kicad_mod 封装文件。
已兼容立创 Pro 真实图元结构：
- 动态解析 LAYER 表识别顶层/底层 SMD、多层 PTH 通孔(layerId=11/12)、顶/底丝印、文档层与机械边框层；
- 支持圆形通孔、椭圆槽孔(SLOT)、椭圆/矩形/圆角矩形焊盘、焊盘旋转角以及星月孔等封装内置缝合过孔(VIA)、非金属化孔(HOLE)；
- 支持 POLY 的连续多段折线("L")、圆弧("ARC")混合状态机遍历，以及 "R" 矩形简写与 STRING 丝印文本。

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

DEFAULT_LAYER_ROLES: dict[int, str] = {
    1: "TOP",
    2: "BOTTOM",
    3: "TOP_SILK",
    4: "BOTTOM_SILK",
    11: "BOARD_OUTLINE",
    12: "MULTI",
    13: "DOCUMENT",
    14: "MECHANICAL",
}


def arc_mid_point(x1: float, y1: float, x2: float, y2: float, sweep_deg: float) -> tuple[float, float]:
    """根据起终点（已转换至 KiCad Y 向下坐标）与立创圆心角计算 KiCad fp_arc 所需的弧中点。"""
    dx, dy = x2 - x1, y2 - y1
    chord = math.hypot(dx, dy)
    if chord < 1e-6 or abs(sweep_deg) < 1e-3:
        return (x1 + x2) / 2.0, (y1 + y2) / 2.0
    half_rad = math.radians(abs(sweep_deg) / 2.0)
    sag = (chord / 2.0) * math.tan(half_rad / 2.0)
    nx, ny = -dy / chord, dx / chord
    if sweep_deg < 0:
        nx, ny = -nx, -ny
    return (x1 + x2) / 2.0 + nx * sag, (y1 + y2) / 2.0 + ny * sag


def map_graphic_layer(role: str) -> str | None:
    role_u = role.upper()
    if "TOP_SILK" in role_u or role_u == "SILK_TOP":
        return "F.SilkS"
    if "BOTTOM_SILK" in role_u or role_u == "SILK_BOTTOM":
        return "B.SilkS"
    if "DOC" in role_u or "MECH" in role_u or "OUTLINE" in role_u:
        # 封装内板边参考线放 F.Fab，避免直接落入 Edge.Cuts 导致板级 DRC 报轮廓重叠
        return "F.Fab"
    return None


def emit_poly_path(
    path: list,
    kicad_layer: str,
    w_mm: float,
    out_lines: list[str],
    bounds: list[float],
) -> int:
    """解析立创 POLY path：支持 ['R', x, y, w, h, ...] 矩形简写及 [x0, y0, 'L', x1, y1, ..., 'ARC', sweep, xk, yk] 多段路径。"""
    if not path:
        return 0

    def touch(px: float, py: float) -> None:
        bounds[0] = min(bounds[0], px)
        bounds[1] = min(bounds[1], py)
        bounds[2] = max(bounds[2], px)
        bounds[3] = max(bounds[3], py)

    count = 0
    if path[0] == "R" and len(path) >= 5:
        # 立创 +Y 向上坐标系中，['R', x, y, w, h] 从左上 (x, y) 向右延伸 +w、向下延伸 -h
        x0 = float(path[1]) * MIL_TO_MM
        y0 = -float(path[2]) * MIL_TO_MM
        w = float(path[3]) * MIL_TO_MM
        h = float(path[4]) * MIL_TO_MM
        corners = [(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)]
        for (ax, ay), (bx, by) in zip(corners, corners[1:] + corners[:1]):
            out_lines.append(
                f'\t(fp_line (start {ax:.3f} {ay:.3f}) (end {bx:.3f} {by:.3f}) '
                f'(stroke (width {w_mm:.3f}) (type solid)) (layer "{kicad_layer}"))'
            )
            touch(ax, ay)
            count += 1
        return count

    if len(path) < 5 or isinstance(path[0], str) or isinstance(path[1], str):
        return 0

    cx = float(path[0]) * MIL_TO_MM
    cy = -float(path[1]) * MIL_TO_MM
    touch(cx, cy)
    mode = "L"
    i = 2
    while i < len(path):
        tok = path[i]
        if isinstance(tok, str):
            mode = tok.upper()
            i += 1
            continue
        if mode == "L" and i + 1 < len(path) and not isinstance(path[i + 1], str):
            nx = float(path[i]) * MIL_TO_MM
            ny = -float(path[i + 1]) * MIL_TO_MM
            if math.hypot(nx - cx, ny - cy) > 1e-5:
                out_lines.append(
                    f'\t(fp_line (start {cx:.3f} {cy:.3f}) (end {nx:.3f} {ny:.3f}) '
                    f'(stroke (width {w_mm:.3f}) (type solid)) (layer "{kicad_layer}"))'
                )
                touch(nx, ny)
                count += 1
            cx, cy = nx, ny
            i += 2
        elif mode == "ARC" and i + 2 < len(path) and not isinstance(path[i + 1], str) and not isinstance(path[i + 2], str):
            sweep = float(path[i])
            nx = float(path[i + 1]) * MIL_TO_MM
            ny = -float(path[i + 2]) * MIL_TO_MM
            mx, my = arc_mid_point(cx, cy, nx, ny, sweep)
            out_lines.append(
                f'\t(fp_arc (start {cx:.3f} {cy:.3f}) (mid {mx:.3f} {my:.3f}) (end {nx:.3f} {ny:.3f}) '
                f'(stroke (width {w_mm:.3f}) (type solid)) (layer "{kicad_layer}"))'
            )
            touch(nx, ny)
            touch(mx, my)
            cx, cy = nx, ny
            count += 1
            i += 3
        else:
            i += 1
    return count


def convert(elibz2_path: Path, out_mod: Path, fp_name: str) -> None:
    with zipfile.ZipFile(elibz2_path) as zf:
        elibu_names = [n for n in zf.namelist() if n.endswith(".elibu")]
        if not elibu_names:
            raise ValueError(f"压缩包 {elibz2_path} 内未找到 .elibu 文件")
        lines = zf.read(elibu_names[0]).decode("utf-8", errors="replace").splitlines()

    in_fp = False
    layer_roles = dict(DEFAULT_LAYER_ROLES)
    pads: list[dict] = []
    vias: list[dict] = []
    holes: list[dict] = []
    polys: list[dict] = []
    circles: list[dict] = []
    strings: list[dict] = []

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
        if t == "LAYER":
            lid = body.get("layerId")
            ltype = body.get("layerType") or body.get("layerName")
            if isinstance(lid, int) and ltype:
                layer_roles[lid] = str(ltype)
        elif t == "PAD":
            pads.append(body)
        elif t == "VIA":
            vias.append(body)
        elif t in ("HOLE", "NPTH"):
            holes.append(body)
        elif t == "POLY":
            polys.append(body)
        elif t == "CIRCLE":
            circles.append(body)
        elif t == "STRING":
            strings.append(body)

    if not pads and not holes:
        raise ValueError("未在 .elibu 的 FOOTPRINT 段解析到任何 PAD 或 HOLE")

    has_pth = any(
        bool(p.get("hole")) or "MULTI" in layer_roles.get(int(p.get("layerId", 1)), "").upper()
        for p in pads
    )
    attr_type = "through_hole" if has_pth else "smd"

    out_lines = [
        f'(footprint "{fp_name}"',
        "\t(version 20241229)",
        '\t(generator "pcbnew")',
        '\t(generator_version "10.0")',
        '\t(layer "F.Cu")',
        f'\t(descr "1:1 converted from EasyEDA Pro {elibz2_path.name}")',
        '\t(property "Reference" "REF**" (at 0 -1.6 0) (layer "F.SilkS") (effects (font (size 1.0 1.0) (thickness 0.15))))',
        f'\t(property "Value" "{fp_name}" (at 0 1.6 0) (layer "F.Fab") (effects (font (size 1.0 1.0) (thickness 0.15))))',
        f"\t(attr {attr_type})",
    ]

    bounds = [1e9, 1e9, -1e9, -1e9]
    graphic_count = 0

    for p in polys:
        k_layer = map_graphic_layer(layer_roles.get(int(p.get("layerId", 0)), ""))
        if not k_layer:
            continue
        w_mm = max(0.08, round(float(p.get("width", 6.0)) * MIL_TO_MM, 3))
        graphic_count += emit_poly_path(p.get("path", []), k_layer, w_mm, out_lines, bounds)

    for c in circles:
        k_layer = map_graphic_layer(layer_roles.get(int(c.get("layerId", 0)), ""))
        if not k_layer:
            continue
        cx = float(c.get("cx", c.get("centerX", 0))) * MIL_TO_MM
        cy = -float(c.get("cy", c.get("centerY", 0))) * MIL_TO_MM
        r = float(c.get("r", c.get("radius", 10))) * MIL_TO_MM
        w_mm = max(0.08, round(float(c.get("width", 6.0)) * MIL_TO_MM, 3))
        out_lines.append(
            f'\t(fp_circle (center {cx:.3f} {cy:.3f}) (end {cx + r:.3f} {cy:.3f}) '
            f'(stroke (width {w_mm:.3f}) (type solid)) (fill none) (layer "{k_layer}"))'
        )
        bounds[0], bounds[1] = min(bounds[0], cx - r), min(bounds[1], cy - r)
        bounds[2], bounds[3] = max(bounds[2], cx + r), max(bounds[3], cy + r)
        graphic_count += 1

    for s in strings:
        k_layer = map_graphic_layer(layer_roles.get(int(s.get("layerId", 0)), ""))
        txt = str(s.get("text", "")).strip()
        if not k_layer or not txt:
            continue
        sx = float(s.get("x", 0)) * MIL_TO_MM
        sy = -float(s.get("y", 0)) * MIL_TO_MM
        fsize = max(0.6, round(float(s.get("fontSize", 45)) * MIL_TO_MM, 3))
        thick = max(0.10, round(float(s.get("strokeWidth", 6)) * MIL_TO_MM, 3))
        ang = float(s.get("angle", 0))
        safe_txt = txt.replace('"', '\\"')
        out_lines.append(
            f'\t(fp_text user "{safe_txt}" (at {sx:.3f} {sy:.3f} {ang:.1f}) (layer "{k_layer}") '
            f"(effects (font (size {fsize:.3f} {fsize:.3f}) (thickness {thick:.3f}))))"
        )
        graphic_count += 1

    primary_pad_num = str(pads[0].get("num", "1")) if pads else "1"

    for pad in pads:
        num = str(pad.get("num", "1"))
        cx = float(pad.get("centerX", 0)) * MIL_TO_MM
        cy = -float(pad.get("centerY", 0)) * MIL_TO_MM
        ang = float(pad.get("padAngle", pad.get("rotation", 0)) or 0.0)
        at_str = f"{cx:.3f} {cy:.3f}" if abs(ang) < 1e-3 else f"{cx:.3f} {cy:.3f} {ang:.1f}"

        dp = pad.get("defaultPad") or {}
        pw = max(0.05, float(dp.get("width", 30)) * MIL_TO_MM)
        ph = max(0.05, float(dp.get("height", 35)) * MIL_TO_MM)
        raw_shape = str(dp.get("padType", "RECT")).upper()

        role = layer_roles.get(int(pad.get("layerId", 1)), "TOP").upper()
        hole = pad.get("hole")

        if hole or "MULTI" in role:
            pad_kind = "thru_hole"
            layers_str = '"*.Cu" "*.Mask"'
            hw = float((hole or {}).get("width", min(pw, ph) * 0.5 / MIL_TO_MM)) * MIL_TO_MM
            hh = float((hole or {}).get("height", hw / MIL_TO_MM)) * MIL_TO_MM
            htype = str((hole or {}).get("holeType", "ROUND")).upper()
            if htype == "SLOT" or abs(hw - hh) > 0.02:
                drill_str = f" (drill oval {hw:.3f} {hh:.3f})"
            else:
                drill_str = f" (drill {hw:.3f})"
        else:
            pad_kind = "smd"
            drill_str = ""
            layers_str = '"B.Cu" "B.Mask" "B.Paste"' if "BOTTOM" in role else '"F.Cu" "F.Mask" "F.Paste"'

        if raw_shape in ("ELLIPSE", "OVAL", "CIRCLE"):
            shape = "circle" if abs(pw - ph) < 0.01 else "oval"
            extra = ""
        elif raw_shape == "RECT" and pad_kind == "thru_hole":
            shape = "rect"
            extra = ""
        else:
            shape = "roundrect"
            extra = " (roundrect_rratio 0.15)"

        out_lines.append(
            f'\t(pad "{num}" {pad_kind} {shape} (at {at_str}) (size {pw:.3f} {ph:.3f}){drill_str} '
            f"(layers {layers_str}){extra})"
        )
        bounds[0], bounds[1] = min(bounds[0], cx - pw / 2), min(bounds[1], cy - ph / 2)
        bounds[2], bounds[3] = max(bounds[2], cx + pw / 2), max(bounds[3], cy + ph / 2)

    # 封装内自带的屏蔽缝合过孔（如星月定位孔周围 8 颗卫星孔）转为同焊盘编号的通孔焊盘，天然共网 0 DRC 报错
    for v in vias:
        vx = float(v.get("centerX", 0)) * MIL_TO_MM
        vy = -float(v.get("centerY", 0)) * MIL_TO_MM
        vdia = float(v.get("viaDiameter", 39.37)) * MIL_TO_MM
        vdrill = float(v.get("holeDiameter", 23.62)) * MIL_TO_MM
        out_lines.append(
            f'\t(pad "{primary_pad_num}" thru_hole circle (at {vx:.3f} {vy:.3f}) '
            f'(size {vdia:.3f} {vdia:.3f}) (drill {vdrill:.3f}) (layers "*.Cu" "*.Mask"))'
        )
        bounds[0], bounds[1] = min(bounds[0], vx - vdia / 2), min(bounds[1], vy - vdia / 2)
        bounds[2], bounds[3] = max(bounds[2], vx + vdia / 2), max(bounds[3], vy + vdia / 2)

    for h in holes:
        hx = float(h.get("centerX", h.get("x", 0))) * MIL_TO_MM
        hy = -float(h.get("centerY", h.get("y", 0))) * MIL_TO_MM
        hd = float(h.get("diameter", float(h.get("radius", 20)) * 2.0)) * MIL_TO_MM
        out_lines.append(
            f'\t(pad "" np_thru_hole circle (at {hx:.3f} {hy:.3f}) '
            f'(size {hd:.3f} {hd:.3f}) (drill {hd:.3f}) (layers "*.Cu" "*.Mask"))'
        )
        bounds[0], bounds[1] = min(bounds[0], hx - hd / 2), min(bounds[1], hy - hd / 2)
        bounds[2], bounds[3] = max(bounds[2], hx + hd / 2), max(bounds[3], hy + hd / 2)

    out_lines.append(
        f"\t(fp_rect (start {bounds[0] - 0.25:.3f} {bounds[1] - 0.25:.3f}) "
        f"(end {bounds[2] + 0.25:.3f} {bounds[3] + 0.25:.3f}) "
        '(stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd"))'
    )
    out_lines.append(")")

    out_mod.parent.mkdir(parents=True, exist_ok=True)
    out_mod.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print(
        f"已转换封装: {out_mod} (焊盘 {len(pads)} 个, 缝合孔 {len(vias)} 个, "
        f"非金属化孔 {len(holes)} 个, 图形/文字 {graphic_count} 条)"
    )


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("用法: python elibz2_to_kicad_mod.py <input.elibz2> <output.kicad_mod> [footprint_name]")
        raise SystemExit(1)
    inp = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]).resolve()
    name = sys.argv[3] if len(sys.argv) >= 4 else out.stem
    convert(inp, out, name)
