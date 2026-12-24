"""
KiCad 10 原生 pcbnew 工程级几何布局布线构件库（须由 KiCad 自带 python.exe 导入运行）。
固化以下个人硬件规范为确定性代码：
- 板框左下角原点 (0, 0) + R = 0.5 mm 微圆角生成 (add_edge_cuts)
- 强制 >=120° 角度熔断器的精确折线布线 (add_poly / route_45)
- 自动识别中英文切换 KaiTi / Times New Roman 丝印 (add_silk_text，默认同位号 45x6 mil)
- 排针引脚一格一字居中 + 相邻同电气网络合并共框直接写入封装实例 (annotate_header_box_silk)
- 全板接地 SMD 焊盘 <=1.8 mm 自动安全补孔 + 四边 1.0 mm 对称围栏地孔生成 (stitch_gnd_and_edge_fence)
- .kicad_pro 嘉立创 4 层 / 2 层制版工艺规则同步更新 (sync_kicad_pro_rules)
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Sequence

import pcbnew

DEFAULT_VIA_DIA = 0.61
DEFAULT_VIA_DRILL = 0.305
DEFAULT_SILK_H = 1.143  # 45 mil
DEFAULT_SILK_W = 0.152  # 6 mil
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
GND_NET_RE = re.compile(r"^(GND|AGND|DGND|PGND|GNDA|GNDD|EARTH)$", re.IGNORECASE)


def find_kicad_lock_files(target_path: Path) -> list[Path]:
    """检测目标文件同目录是否存在 KiCad GUI 持锁文件 (~<name>.lck)，防止外写被 GUI 保存覆盖。"""
    target = target_path.resolve()
    parent = target.parent
    if not parent.exists():
        return []
    candidates = {
        parent / f"~{target.name}.lck",
        parent / f"~{target.stem}.kicad_pro.lck",
        parent / f"~{target.stem}.kicad_pcb.lck",
        parent / f"~{target.stem}.kicad_sch.lck",
    }
    return sorted(p for p in candidates if p.exists())


def assert_not_kicad_locked(target_path: Path, allow_open: bool = False) -> None:
    """PCB/工程写盘前检查 KiCad GUI 持锁状态，默认阻断写竞争。"""
    locks = find_kicad_lock_files(target_path)
    if not locks:
        return
    names = ", ".join(p.name for p in locks)
    if not allow_open:
        raise RuntimeError(
            f"TARGET_LOCKED: 检测到 KiCad GUI 锁文件 ({names})。"
            "请先关闭 KiCad 再生成/写回，或显式传 allow_open=True 并在完成后执行 File > Revert。"
        )
    print(
        f"[WARN-LOCK] 已按 allow_open=True 放行写入，但检测到 KiCad 锁文件 ({names})；"
        "完成后请在 KiCad 中执行 File > Revert。"
    )


def mm(val: float) -> int:
    return pcbnew.FromMM(val)


def pt(x: float, y: float) -> pcbnew.VECTOR2I:
    return pcbnew.VECTOR2I(mm(x), mm(y))


def add_edge_cuts(board: pcbnew.BOARD, width_mm: float, height_mm: float, r: float = 0.5) -> None:
    """以左下角 (0, 0) 为原点（KiCad Y 向下即 X: 0..W, Y: -H..0）绘制带 R=0.5mm 微圆角的板框。"""
    bx0, by0 = 0.0, -abs(height_mm)
    bx1, by1 = abs(width_mm), 0.0

    ds = board.GetDesignSettings()
    ds.SetAuxOrigin(pt(0.0, 0.0))
    ds.SetGridOrigin(pt(0.0, 0.0))

    if r <= 1e-3:
        corners = [(bx0, by0), (bx1, by0), (bx1, by1), (bx0, by1)]
        for p1, p2 in zip(corners, corners[1:] + corners[:1]):
            seg = pcbnew.PCB_SHAPE(board)
            seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
            seg.SetLayer(pcbnew.Edge_Cuts)
            seg.SetStart(pt(*p1))
            seg.SetEnd(pt(*p2))
            seg.SetWidth(mm(0.15))
            board.Add(seg)
        return

    edges = [
        ((bx0 + r, by0), (bx1 - r, by0)),
        ((bx1, by0 + r), (bx1, by1 - r)),
        ((bx1 - r, by1), (bx0 + r, by1)),
        ((bx0, by1 - r), (bx0, by0 + r)),
    ]
    for (x1, y1), (x2, y2) in edges:
        seg = pcbnew.PCB_SHAPE(board)
        seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
        seg.SetLayer(pcbnew.Edge_Cuts)
        seg.SetStart(pt(x1, y1))
        seg.SetEnd(pt(x2, y2))
        seg.SetWidth(mm(0.15))
        board.Add(seg)

    d = r * (1.0 - math.sqrt(0.5))
    arcs = [
        ((bx0, by0 + r), (bx0 + d, by0 + d), (bx0 + r, by0)),
        ((bx1 - r, by0), (bx1 - d, by0 + d), (bx1, by0 + r)),
        ((bx1, by1 - r), (bx1 - d, by1 - d), (bx1 - r, by1)),
        ((bx0 + r, by1), (bx0 + d, by1 - d), (bx0, by1 - r)),
    ]
    for (sx, sy), (mx, my), (ex, ey) in arcs:
        arc = pcbnew.PCB_SHAPE(board)
        arc.SetShape(pcbnew.SHAPE_T_ARC)
        arc.SetLayer(pcbnew.Edge_Cuts)
        arc.SetArcGeometry(pt(sx, sy), pt(mx, my), pt(ex, ey))
        arc.SetWidth(mm(0.15))
        board.Add(arc)


def add_poly(
    board: pcbnew.BOARD,
    pts: Sequence[tuple[float, float]],
    layer: int,
    width: float,
    net: pcbnew.NETINFO_ITEM,
) -> None:
    """绘制多段折线，内置 >=120° 代码级角度熔断器（任何直角或锐角立即抛错拦截）。"""
    clean: list[tuple[float, float]] = []
    for p in pts:
        if not clean or math.hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) > 1e-3:
            clean.append(p)
    for i in range(1, len(clean) - 1):
        ax, ay = clean[i - 1][0] - clean[i][0], clean[i - 1][1] - clean[i][1]
        bx, by = clean[i + 1][0] - clean[i][0], clean[i + 1][1] - clean[i][1]
        la, lb = math.hypot(ax, ay), math.hypot(bx, by)
        if la > 1e-3 and lb > 1e-3:
            cos_v = max(-1.0, min(1.0, (ax * bx + ay * by) / (la * lb)))
            angle_deg = math.degrees(math.acos(cos_v))
            if angle_deg < 120.0 - 0.1:
                raise ValueError(
                    f"走线角度熔断 ({net.GetNetname()}): 拐点 {clean[i]} 夹角 {angle_deg:.1f}° < 120°"
                )
    for i in range(len(clean) - 1):
        trk = pcbnew.PCB_TRACK(board)
        trk.SetStart(pt(clean[i][0], clean[i][1]))
        trk.SetEnd(pt(clean[i + 1][0], clean[i + 1][1]))
        trk.SetWidth(mm(width))
        trk.SetLayer(layer)
        trk.SetNet(net)
        board.Add(trk)


def route_45(
    board: pcbnew.BOARD,
    p1: tuple[float, float],
    p2: tuple[float, float],
    layer: int,
    width: float,
    net: pcbnew.NETINFO_ITEM,
    diag_first: bool = True,
) -> None:
    """两点间自动按标准 135° (45° 倒角) 生成平滑连接线。"""
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    if abs(dx) < 1e-3 or abs(dy) < 1e-3 or abs(abs(dx) - abs(dy)) < 1e-3:
        add_poly(board, [p1, p2], layer, width, net)
        return
    d = min(abs(dx), abs(dy))
    sx = 1.0 if dx > 0 else -1.0
    sy = 1.0 if dy > 0 else -1.0
    if diag_first:
        mid = (p1[0] + sx * d, p1[1] + sy * d)
    else:
        mid = (p2[0] - sx * d, p1[1]) if abs(dx) > abs(dy) else (p1[0], p2[1] - sy * d)
    add_poly(board, [p1, mid, p2], layer, width, net)


def add_via(
    board: pcbnew.BOARD,
    x: float,
    y: float,
    net: pcbnew.NETINFO_ITEM,
    dia: float = DEFAULT_VIA_DIA,
    drill: float = DEFAULT_VIA_DRILL,
) -> pcbnew.PCB_VIA:
    v = pcbnew.PCB_VIA(board)
    v.SetPosition(pt(x, y))
    v.SetWidth(mm(dia))
    v.SetDrill(mm(drill))
    v.SetViaType(pcbnew.VIATYPE_THROUGH)
    v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
    v.SetNet(net)
    board.Add(v)
    return v


def add_zone(
    board: pcbnew.BOARD,
    net: pcbnew.NETINFO_ITEM,
    layer: int,
    poly_pts: Sequence[tuple[float, float]],
    clearance: float = 0.30,
    priority: int = 0,
    full_connect: bool = False,
) -> pcbnew.ZONE:
    """创建铜皮区域，默认开启 ISLAND_REMOVAL_MODE_ALWAYS 自动清除孤立死铜。"""
    z = pcbnew.ZONE(board)
    z.SetNet(net)
    z.SetLayer(layer)
    z.SetAssignedPriority(priority)
    z.SetLocalClearance(mm(clearance))
    z.SetMinThickness(mm(0.15))
    z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    if full_connect:
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL)
    else:
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
        z.SetThermalReliefGap(mm(0.18))
        z.SetThermalReliefSpokeWidth(mm(0.25))
    ol = z.Outline()
    ol.NewOutline()
    for x, y in poly_pts:
        ol.Append(mm(x), mm(y))
    board.Add(z)
    return z


def _apply_font(text_item: pcbnew.EDA_TEXT, text: str, font_name: str | None) -> None:
    chosen = font_name or ("KaiTi" if CJK_RE.search(text) else "Times New Roman")
    if hasattr(pcbnew, "EDA_FONT"):
        f = pcbnew.EDA_FONT()
        f.SetName(chosen)
        text_item.SetFont(f)


def add_silk_text(
    board: pcbnew.BOARD,
    text: str,
    x: float,
    y: float,
    size: float = DEFAULT_SILK_H,
    thickness: float = DEFAULT_SILK_W,
    font_name: str | None = None,
    angle: float = 0.0,
    layer: int = pcbnew.F_SilkS,
) -> pcbnew.PCB_TEXT:
    """添加板面丝印（未显式指定时：含中文自动用 KaiTi 楷体，纯英文用 Times New Roman，默认 45x6 mil）。"""
    t = pcbnew.PCB_TEXT(board)
    t.SetText(text)
    t.SetPosition(pt(x, y))
    t.SetLayer(layer)
    t.SetTextSize(pcbnew.VECTOR2I(mm(size), mm(size)))
    t.SetTextThickness(mm(thickness))
    t.SetTextAngleDegrees(angle)
    t.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_CENTER)
    t.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_CENTER)
    _apply_font(t, text, font_name)
    board.Add(t)
    return t


def annotate_header_box_silk(
    fp: pcbnew.FOOTPRINT,
    pin_labels: Sequence[tuple[str, str]],
    offset_dx: float = 0.0,
    offset_dy: float = 0.0,
    pitch: float = 2.54,
    box_height: float = 2.54,
    stroke_width: float | None = None,
    text_size: float = DEFAULT_SILK_H,
    text_thickness: float = DEFAULT_SILK_W,
) -> None:
    """
    将排针/接口带框丝印直接写入板内 FOOTPRINT 实例（移动器件时丝印框与字跟随移动不散乱）：
    - 自动探测原封装丝印外框线宽，保持等宽；
    - 一格一字严格水平垂直居中；
    - 相邻引脚若电气网络(net_key)相同（如连续 GND / VCC），自动合并共用一个外框！

    pin_labels: 按排针焊盘顺序传入 [(显示文本, 合并判定网络名), ...]，对应焊盘 1..N。
    offset_dx / offset_dy: 丝印框中心相对于对应焊盘中心的世界坐标偏移(mm)。
    """
    if stroke_width is None:
        widths = [
            pcbnew.ToMM(g.GetWidth())
            for g in fp.GraphicalItems()
            if g.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS) and g.GetWidth() > 0
        ]
        stroke_width = widths[0] if widths else 0.152

    pad_by_num = {p.GetNumber(): p for p in fp.Pads()}
    ordered_pads = [pad_by_num[str(i + 1)] for i in range(len(pin_labels)) if str(i + 1) in pad_by_num]
    if len(ordered_pads) != len(pin_labels):
        raise ValueError(f"{fp.GetReference()} 焊盘数量与 pin_labels 长度({len(pin_labels)})不匹配")

    # 判断排针主排列方向（横向排列 vs 纵向排列）
    p0 = ordered_pads[0].GetPosition()
    pn = ordered_pads[-1].GetPosition()
    horiz = abs(pn.x - p0.x) >= abs(pn.y - p0.y)

    # 按相邻相同 net_key 合并分组
    groups: list[tuple[int, int, str, str]] = []
    start = 0
    for idx in range(1, len(pin_labels) + 1):
        if idx == len(pin_labels) or pin_labels[idx][1] != pin_labels[start][1] or not pin_labels[start][1]:
            groups.append((start, idx - 1, pin_labels[start][0], pin_labels[start][1]))
            start = idx

    for i0, i1, label, _ in groups:
        c0 = ordered_pads[i0].GetPosition()
        c1 = ordered_pads[i1].GetPosition()
        cx = (pcbnew.ToMM(c0.x) + pcbnew.ToMM(c1.x)) / 2.0 + offset_dx
        cy = (pcbnew.ToMM(c0.y) + pcbnew.ToMM(c1.y)) / 2.0 + offset_dy
        span = (i1 - i0 + 1) * pitch
        half_w = (span / 2.0) if horiz else (box_height / 2.0)
        half_h = (box_height / 2.0) if horiz else (span / 2.0)

        rect = pcbnew.PCB_SHAPE(fp)
        rect.SetShape(pcbnew.SHAPE_T_RECT)
        rect.SetLayer(pcbnew.F_SilkS)
        rect.SetStart(pt(cx - half_w, cy - half_h))
        rect.SetEnd(pt(cx + half_w, cy + half_h))
        rect.SetWidth(mm(stroke_width))
        rect.SetFilled(False)
        fp.Add(rect)

        txt = pcbnew.PCB_TEXT(fp)
        txt.SetText(label)
        txt.SetPosition(pt(cx, cy))
        txt.SetLayer(pcbnew.F_SilkS)
        txt.SetTextSize(pcbnew.VECTOR2I(mm(text_size), mm(text_size)))
        txt.SetTextThickness(mm(text_thickness))
        txt.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_CENTER)
        txt.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_CENTER)
        _apply_font(txt, label, None)
        fp.Add(txt)


def stitch_gnd_and_edge_fence(
    board: pcbnew.BOARD,
    width_mm: float,
    height_mm: float,
    gnd_net: pcbnew.NETINFO_ITEM,
    keepout_holes: Sequence[tuple[float, float, float]] = (),
    keepout_rects: Sequence[tuple[float, float, float, float]] = (),
    fence_step: float = 2.8,
    max_gnd_pad_dist: float = 1.8,
    via_dia: float = DEFAULT_VIA_DIA,
    via_drill: float = DEFAULT_VIA_DRILL,
) -> tuple[int, int]:
    """
    信号线走完后一键执行：
    1. 检查全板所有同网接地 SMD 焊盘，对 > max_gnd_pad_dist (默认 1.8 mm) 的焊盘自动在安全空位补打就近地孔；
    2. 沿四边距板边 1.0 mm 对称生成围栏缝合地孔（自动避让圆角、螺丝头禁布圈、板边连接器、焊盘与走线）。
    返回 (新增焊盘就近地孔数, 新增边框围栏地孔数)。
    """
    bx0, by0 = 0.0, -abs(height_mm)
    bx1, by1 = abs(width_mm), 0.0
    target_net_name = gnd_net.GetNetname()

    existing_vias: list[tuple[float, float, str]] = [
        (pcbnew.ToMM(t.GetPosition().x), pcbnew.ToMM(t.GetPosition().y), t.GetNetname())
        for t in board.GetTracks()
        if isinstance(t, pcbnew.PCB_VIA)
    ]
    all_pads: list[tuple[float, float, float, float, str, int]] = []
    for fp in board.GetFootprints():
        for p in fp.Pads():
            bb = p.GetBoundingBox()
            px = (pcbnew.ToMM(bb.GetLeft()) + pcbnew.ToMM(bb.GetRight())) / 2.0
            py = (pcbnew.ToMM(bb.GetTop()) + pcbnew.ToMM(bb.GetBottom())) / 2.0
            hx = (pcbnew.ToMM(bb.GetRight()) - pcbnew.ToMM(bb.GetLeft())) / 2.0
            hy = (pcbnew.ToMM(bb.GetBottom()) - pcbnew.ToMM(bb.GetTop())) / 2.0
            all_pads.append((px, py, hx, hy, p.GetNetname(), p.GetAttribute()))

    tracks_segs = [
        (
            pcbnew.ToMM(t.GetStart().x),
            pcbnew.ToMM(t.GetStart().y),
            pcbnew.ToMM(t.GetEnd().x),
            pcbnew.ToMM(t.GetEnd().y),
            pcbnew.ToMM(t.GetWidth()) / 2.0,
            t.GetNetname(),
        )
        for t in board.GetTracks()
        if not isinstance(t, pcbnew.PCB_VIA)
    ]

    def _seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
        vx, vy = x2 - x1, y2 - y1
        l2 = vx * vx + vy * vy
        if l2 < 1e-9:
            return math.hypot(px - x1, py - y1)
        u = max(0.0, min(1.0, ((px - x1) * vx + (py - y1) * vy) / l2))
        return math.hypot(px - (x1 + u * vx), py - (y1 + u * vy))

    def via_safe(vx: float, vy: float) -> bool:
        if not (bx0 + 0.9 <= vx <= bx1 - 0.9 and by0 + 0.9 <= vy <= by1 - 0.9):
            return False
        # 避开四角 R=0.5mm 圆角区
        for cx, cy in ((bx0, by0), (bx1, by0), (bx1, by1), (bx0, by1)):
            if math.hypot(vx - cx, vy - cy) < 1.35:
                return False
        for hx, hy, hr in keepout_holes:
            if math.hypot(vx - hx, vy - hy) < hr:
                return False
        for rx0, ry0, rx1, ry1 in keepout_rects:
            if rx0 <= vx <= rx1 and ry0 <= vy <= ry1:
                return False
        for ex, ey, _ in existing_vias:
            if math.hypot(vx - ex, vy - ey) < max(1.0, via_dia + 0.30):
                return False
        vr = via_dia / 2.0
        for px, py, hx, hy, _, _ in all_pads:
            # 留足 >= 0.20 mm 阻焊桥净空，绝对杜绝盘中孔
            if abs(vx - px) < hx + vr + 0.20 and abs(vy - py) < hy + vr + 0.20:
                return False
        for x1, y1, x2, y2, hw, netn in tracks_segs:
            if netn != target_net_name and _seg_dist(vx, vy, x1, y1, x2, y2) < hw + vr + 0.22:
                return False
        return True

    pad_vias_added = 0
    gnd_pth_pts = [(px, py) for px, py, _, _, nn, attr in all_pads if nn == target_net_name and attr == pcbnew.PAD_ATTRIB_PTH]
    for fp in board.GetFootprints():
        for p in fp.Pads():
            if p.GetNetname() != target_net_name or p.GetAttribute() != pcbnew.PAD_ATTRIB_SMD:
                continue
            px, py = pcbnew.ToMM(p.GetPosition().x), pcbnew.ToMM(p.GetPosition().y)
            near_via = any(
                nn == target_net_name and math.hypot(px - ex, py - ey) <= max_gnd_pad_dist - 0.03
                for ex, ey, nn in existing_vias
            )
            near_pth = any(math.hypot(px - gx, py - gy) <= max_gnd_pad_dist - 0.03 for gx, gy in gnd_pth_pts)
            if near_via or near_pth:
                continue
            placed = False
            for r_off in (0.95, 1.20, 1.45, 1.72):
                for ang in range(0, 360, 30):
                    cx = round(px + r_off * math.cos(math.radians(ang)), 3)
                    cy = round(py + r_off * math.sin(math.radians(ang)), 3)
                    if via_safe(cx, cy):
                        add_via(board, cx, cy, gnd_net, dia=via_dia, drill=via_drill)
                        existing_vias.append((cx, cy, target_net_name))
                        pad_vias_added += 1
                        placed = True
                        break
                if placed:
                    break

    # 沿四边距边 1.0 mm 关于中心轴对称排布围栏地孔
    step = max(1.0, fence_step)
    mid_x = (bx0 + bx1) / 2.0
    mid_y = (by0 + by1) / 2.0
    fence_candidates: list[tuple[float, float]] = []

    kx = int((width_mm / 2.0 - 1.5) // step)
    for k in range(0, kx + 1):
        dx = k * step
        for sx in (-1.0, 1.0) if k > 0 else (0.0,):
            fx = round(mid_x + sx * dx, 3)
            fence_candidates.append((fx, round(by0 + 1.0, 3)))
            fence_candidates.append((fx, round(by1 - 1.0, 3)))

    ky = int((height_mm / 2.0 - 1.5) // step)
    for k in range(0, ky + 1):
        dy = k * step
        for sy in (-1.0, 1.0) if k > 0 else (0.0,):
            fy = round(mid_y + sy * dy, 3)
            fence_candidates.append((round(bx0 + 1.0, 3), fy))
            fence_candidates.append((round(bx1 - 1.0, 3), fy))

    fence_added = 0
    for fx, fy in fence_candidates:
        if via_safe(fx, fy):
            add_via(board, fx, fy, gnd_net, dia=via_dia, drill=via_drill)
            existing_vias.append((fx, fy, target_net_name))
            fence_added += 1

    return pad_vias_added, fence_added


def sync_kicad_pro_rules(pro_path: Path, allow_open: bool = False) -> None:
    """将嘉立创 4 层免费板工程规则同步写入 .kicad_pro，避免默认 0.20 mm 最小线宽引起假 DRC 报错。"""
    assert_not_kicad_locked(pro_path, allow_open=allow_open)
    data = json.loads(pro_path.read_text(encoding="utf-8")) if pro_path.exists() else {}
    board_cfg = data.setdefault("board", {})
    ds = board_cfg.setdefault("design_settings", {})
    rules = ds.setdefault("rules", {})
    rules.update(
        {
            "min_clearance": 0.127,
            "min_copper_edge_clearance": 0.30,
            "min_hole_clearance": 0.20,
            "min_hole_to_hole": 0.25,
            "min_microvia_diameter": 0.30,
            "min_microvia_drill": 0.15,
            "min_resolved_spokes": 2,
            "min_silk_clearance": 0.0,
            "min_text_height": 0.60,
            "min_text_thickness": 0.10,
            "min_through_hole_diameter": 0.30,
            "min_track_width": 0.12,
            "min_via_annular_width": 0.13,
            "min_via_diameter": 0.45,
            "solder_mask_clearance": 0.035,
            "solder_mask_min_width": 0.05,
        }
    )
    pro_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
