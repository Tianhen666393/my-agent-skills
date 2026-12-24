"""
KiCad 10 确定性硬门禁检查工具：
- 原理图门禁 (sch): ERC + 2脚器件自短路断言(含FB/TVS) + LED极性核验 + 多折点导线穿体 & 0竖排压字检测 + 可选参考网表(.tel/.net)逐引脚 Diff。
- PCB 门禁 (pcb): DRC + Unconnected + 全板跨线段 <120° 锐角/直角硬拦截 + 盘中孔(Via-in-Pad)硬拦截 + 全板接地 SMD 焊盘 <=1.8mm 同网就近地孔覆盖率审计。

用法:
  uv run python scripts/kicad_gate_check.py sch <xxx.kicad_sch> [--diff-net <old.tel|old.net>] [--allow-vert-text]
  uv run python scripts/kicad_gate_check.py pcb <xxx.kicad_pcb> [--allow-vip] [--max-gnd-dist 1.8]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

# 统一覆盖电阻、电容、电感、磁珠、保险丝、二极管、LED、TVS 等常见 2 脚无源/极性器件，避免自短路与穿体正则口径不一
TWO_PIN_REF_RE = re.compile(r"^(R|C|L|FB|F|D|LED|TVS)\d+$")
GND_NET_RE = re.compile(r"^(GND|AGND|DGND|PGND|GNDA|GNDD|EARTH)$", re.IGNORECASE)


def find_kicad_cli() -> Path:
    env_cli = os.environ.get("KICAD_CLI_PATH")
    if env_cli and Path(env_cli).exists():
        return Path(env_cli)
    in_path = shutil.which("kicad-cli")
    if in_path:
        return Path(in_path)
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "KiCad" / "10.0" / "bin" / "kicad-cli.exe",
        Path(r"C:\Program Files\KiCad\10.0\bin\kicad-cli.exe"),
        Path(r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe"),
    ]
    for c in candidates:
        if c.exists():
            return c
    raise FileNotFoundError("未找到 kicad-cli.exe，请设置环境变量 KICAD_CLI_PATH 或安装 KiCad 10 官方原版。")


def extract_balanced_blocks(txt: str, head_pattern: str) -> list[str]:
    """用括号深度匹配安全截取 S-expression 块，防止嵌套括号被普通正则提前截断。"""
    blocks: list[str] = []
    for m in re.finditer(head_pattern, txt):
        start = txt.find("(", m.start())
        if start < 0:
            continue
        depth = 0
        in_quote = False
        esc = False
        for i in range(start, len(txt)):
            ch = txt[i]
            if esc:
                esc = False
                continue
            if ch == "\\":
                esc = True
                continue
            if ch == '"':
                in_quote = not in_quote
                continue
            if in_quote:
                continue
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    blocks.append(txt[start : i + 1])
                    break
    return blocks


def parse_kicad_netlist(net_path: Path) -> dict[str, set[str]]:
    txt = net_path.read_text(encoding="utf-8", errors="replace")
    nets: dict[str, set[str]] = {}
    for blk in extract_balanced_blocks(txt, r"\(net\s+\(code\s+"):
        nm = re.search(r'\(name\s+"([^"]+)"\)', blk)
        if not nm:
            continue
        pins = {
            f"{pm.group(1)}.{pm.group(2)}"
            for pm in re.finditer(r'\(node\s+\(ref\s+"([^"]+)"\)\s+\(pin\s+"([^"]+)"\)', blk)
            if not pm.group(1).startswith("#")
        }
        if pins:
            nets[nm.group(1)] = pins
    return nets


def parse_tel_netlist(tel_path: Path) -> dict[str, set[str]]:
    """解析立创导出的 .tel 网表，支持与新 KiCad 原理图做跨工具连接等价性比对。"""
    txt = tel_path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"\$NETS\s*(.*?)\s*\$SCHEDULE", txt, re.S)
    if not m:
        raise ValueError(f"无法在 {tel_path} 中定位 $NETS .. $SCHEDULE 网表段")
    lines: list[str] = []
    buf = ""
    for raw in m.group(1).splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.endswith(","):
            buf += " " + s[:-1]
        else:
            lines.append((buf + " " + s).strip())
            buf = ""
    nets: dict[str, set[str]] = {}
    for line in lines:
        if ";" not in line:
            continue
        name, pins_str = line.split(";", 1)
        clean_name = name.strip().strip("'")
        pins = set(pins_str.strip().split())
        if pins:
            nets[clean_name] = pins
    return nets


def compare_netlists_connectivity(ref_nets: dict[str, set[str]], new_nets: dict[str, set[str]]) -> int:
    """按引脚连通等价类比对两份网表（屏蔽局部自动网络命名差异，精准定位漏连/错连引脚）。"""
    ref_peer: dict[str, set[str]] = {}
    new_peer: dict[str, set[str]] = {}
    for pins in ref_nets.values():
        for p in pins:
            ref_peer[p] = pins - {p}
    for pins in new_nets.values():
        for p in pins:
            new_peer[p] = pins - {p}

    all_pins = sorted(set(ref_peer) | set(new_peer))
    diffs: list[str] = []
    for p in all_pins:
        if p not in ref_peer:
            diffs.append(f"  [+新增连接] {p} -> {sorted(new_peer[p])[:6]}")
        elif p not in new_peer:
            diffs.append(f"  [-丢失连接] {p} (原连: {sorted(ref_peer[p])[:6]})")
        elif ref_peer[p] != new_peer[p]:
            added = sorted(new_peer[p] - ref_peer[p])
            removed = sorted(ref_peer[p] - new_peer[p])
            diffs.append(f"  [!拓扑变更] {p} | +{added[:4]} | -{removed[:4]}")

    print(f"\n=== 5. 参考网表逐引脚连通性 Diff (基准网络 {len(ref_nets)} vs 当前 {len(new_nets)}) ===")
    if not diffs:
        print("  [PASS] 100% 连通等价，0 引脚差异")
    else:
        print(f"  [DIFF] 共检出 {len(diffs)} 个引脚连通变化（请确认是否全部属于预期设计改动）:")
        for line in diffs[:25]:
            print(line)
    return len(diffs)


def check_schematic(sch_path: Path, diff_net: Path | None = None, allow_vert_text: bool = False) -> int:
    cli = find_kicad_cli()
    erc_json = sch_path.with_suffix(".erc.json")
    net_file = sch_path.with_suffix(".net")

    r_erc = subprocess.run(
        [str(cli), "sch", "erc", "--format", "json", "--output", str(erc_json), str(sch_path)],
        capture_output=True,
        text=True,
    )
    if r_erc.returncode != 0 or not erc_json.exists():
        print(f"[FAIL] KiCad ERC 执行失败 (rc={r_erc.returncode}): {r_erc.stderr.strip()}")
        return 1

    data = json.loads(erc_json.read_text(encoding="utf-8"))
    vs = [v for s in data.get("sheets", []) for v in s.get("violations", [])]
    errs = [v for v in vs if v.get("severity") == "error"]
    warns = [v for v in vs if v.get("severity") == "warning"]
    print(f"=== 1. KiCad ERC ===\n  Errors: {len(errs)} | Warnings: {len(warns)}")
    for v in errs[:20]:
        print(f"  [ERR] {v['type']}: {v['description']}")
    for v in warns[:10]:
        print(f"  [WRN] {v['type']}: {v['description']}")

    subprocess.run(
        [str(cli), "sch", "export", "netlist", "--output", str(net_file), str(sch_path)],
        check=True,
        capture_output=True,
    )
    nets = parse_kicad_netlist(net_file)

    # 2 脚器件自短路断言（防止符号旋转方向误判导致导线穿体把两端短接在同一网络）
    shorted = []
    pin_map: dict[str, str] = {}
    for nname, pins in nets.items():
        by_ref: dict[str, set[str]] = defaultdict(set)
        for p in pins:
            pin_map[p] = nname
            r, pn = p.split(".", 1)
            by_ref[r].add(pn)
        for r, pns in by_ref.items():
            if TWO_PIN_REF_RE.match(r) and len(pns) >= 2:
                shorted.append((r, nname, sorted(pns)))

    print("\n=== 2. 2 脚器件自短路断言 ===")
    if shorted:
        for r, nname, pns in shorted:
            print(f"  [FAIL] {r} 两端短接在同一网络 {nname}: {pns}")
    else:
        print("  [PASS] 0 自短路")

    leds = sorted({p.split(".")[0] for p in pin_map if re.match(r"^LED\d+$", p.split(".")[0])})
    if leds:
        print("\n=== 3. LED 极性核验 (Device:LED 1=K阴极, 2=A阳极) ===")
        for led in leds:
            print(f"  {led}: K(1)={pin_map.get(f'{led}.1', '<NC>'):22s} | A(2)={pin_map.get(f'{led}.2', '<NC>')}")

    # 4. 原理图视觉与几何穿体静态巡检（竖排文字硬拦截 + 多折点导线穿体检测）
    sch_txt = sch_path.read_text(encoding="utf-8", errors="replace")
    vert_texts: list[tuple[str, str, float, float]] = []
    two_pin_bodies: list[tuple[str, float, float, float]] = []

    for blk in extract_balanced_blocks(sch_txt, r'\n[ \t]+\(symbol\s*\n[ \t]+\(lib_id\s+"[^"]+"'):
        at_m = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\)", blk)
        ref_m = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', blk)
        if not (at_m and ref_m):
            continue
        cx, cy, rot = float(at_m.group(1)), float(at_m.group(2)), float(at_m.group(3))
        ref = ref_m.group(1)
        if ref.startswith("#"):
            continue
        if TWO_PIN_REF_RE.match(ref):
            two_pin_bodies.append((ref, cx, cy, rot))
        for pname in ("Reference", "Value"):
            pm = re.search(
                rf'\(property\s+"{pname}"\s+"[^"]*"\s*\n\s*\(at\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\)',
                blk,
            )
            if pm:
                pang = float(pm.group(3))
                # KiCad 10 中实例化属性角与符号旋转角叠加；(rot + pang) % 180 != 0 时画布呈竖排
                world_ang = round((rot + pang) % 180.0, 1)
                if world_ang not in (0.0, 180.0):
                    vert_texts.append((ref, pname, rot, pang))

    # 解析每条 (wire ...) 内全部连续 (xy x y) 折点，杜绝 3 点及以上折线漏检穿体
    wire_segments: list[tuple[float, float, float, float]] = []
    for wblk in extract_balanced_blocks(sch_txt, r"\(wire\b"):
        pts_m = re.search(r"\(pts\b(.*?)\)", wblk, re.S)
        target_str = pts_m.group(0) if pts_m else wblk
        pts = [(float(x), float(y)) for x, y in re.findall(r"\(xy\s+([-\d.]+)\s+([-\d.]+)\)", target_str)]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            wire_segments.append((x1, y1, x2, y2))

    wire_crossings: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
    for ref, cx, cy, _ in two_pin_bodies:
        for x1, y1, x2, y2 in wire_segments:
            if abs(y1 - y2) < 0.05 and abs(y1 - cy) < 0.5:
                if min(x1, x2) < cx - 0.8 and max(x1, x2) > cx + 0.8:
                    wire_crossings.append((ref, (x1, y1), (x2, y2)))
            elif abs(x1 - x2) < 0.05 and abs(x1 - cx) < 0.5:
                if min(y1, y2) < cy - 0.8 and max(y1, y2) > cy + 0.8:
                    wire_crossings.append((ref, (x1, y1), (x2, y2)))

    print("\n=== 4. 原理图视觉与几何穿体静态巡检 ===")
    if vert_texts:
        tag = "[WARN-豁免]" if allow_vert_text else "[FAIL]"
        print(f"  {tag} 发现 {len(vert_texts)} 处竖排文字（易压符号本体，须设叠加角使水平显示）:")
        for ref, pname, rot, pang in vert_texts[:12]:
            print(f"    - {ref}.{pname} (symbol_rot={rot:.0f}°, prop_angle={pang:.0f}°)")
    else:
        print("  [PASS] 0 处竖排文字")

    if wire_crossings:
        print(f"  [FAIL] 发现 {len(wire_crossings)} 处导线穿体经过 2 脚器件中心:")
        for ref, p1, p2 in wire_crossings[:12]:
            print(f"    - {ref} 被线段 {p1} -> {p2} 穿体")
    else:
        print("  [PASS] 0 处导线穿体")

    if diff_net:
        ref_nets = parse_tel_netlist(diff_net) if diff_net.suffix.lower() == ".tel" else parse_kicad_netlist(diff_net)
        compare_netlists_connectivity(ref_nets, nets)

    vert_ok = allow_vert_text or len(vert_texts) == 0
    return 0 if (len(errs) == 0 and len(shorted) == 0 and len(wire_crossings) == 0 and vert_ok) else 2


def run_pcbnew_audit(
    pcb_path: Path,
    cli: Path,
    max_gnd_dist: float,
) -> tuple[int, int, list[list], bool]:
    """调用 KiCad 自带 python.exe 巡检盘中孔、走线折角（自动排除焊盘铜皮内部进出线交点）与接地 SMD 就近地孔覆盖率。"""
    kpy = cli.parent / "python.exe"
    if not kpy.exists():
        print(f"[FAIL] 未找到 KiCad 内置 Python ({kpy})，无法执行盘中孔与几何审计！")
        return 0, 0, [], False

    audit_code = r"""
import json, math, re, sys
from collections import defaultdict
import pcbnew

board = pcbnew.LoadBoard(sys.argv[1])
max_dist = float(sys.argv[2])
MM = 1e6
gnd_re = re.compile(r"^(GND|AGND|DGND|PGND|GNDA|GNDD|EARTH)$", re.IGNORECASE)

vias = [t for t in board.GetTracks() if t.GetClass() == "PCB_VIA"]
segs = [t for t in board.GetTracks() if t.GetClass() != "PCB_VIA"]

gnd_vias_by_net = {}
for v in vias:
    nn = v.GetNetname()
    if gnd_re.match(nn):
        gnd_vias_by_net.setdefault(nn, []).append(v)

gnd_pth_by_net = {}
pad_boxes = []  # (layer_set, netname, x1, y1, x2, y2)
for fp in board.GetFootprints():
    for p in fp.Pads():
        nn = p.GetNetname()
        bb = p.GetBoundingBox()
        x1, y1, x2, y2 = bb.GetLeft()/MM, bb.GetTop()/MM, bb.GetRight()/MM, bb.GetBottom()/MM
        pad_boxes.append((p.GetLayerSet(), nn, x1 - 0.02, y1 - 0.02, x2 + 0.02, y2 + 0.02))
        if gnd_re.match(nn) and p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH:
            gnd_pth_by_net.setdefault(nn, []).append(p)

def inside_same_net_pad(layer_id, netname, px, py):
    for lset, pnet, x1, y1, x2, y2 in pad_boxes:
        if pnet == netname and x1 <= px <= x2 and y1 <= py <= y2 and lset.Contains(layer_id):
            return True
    return False

node_dirs = defaultdict(list)
for s in segs:
    x1, y1 = s.GetStart().x/MM, s.GetStart().y/MM
    x2, y2 = s.GetEnd().x/MM, s.GetEnd().y/MM
    L = math.hypot(x2 - x1, y2 - y1)
    if L < 1e-4:
        continue
    lid = s.GetLayer()
    lname = board.GetLayerName(lid)
    nn = s.GetNetname()
    ux, uy = (x2 - x1)/L, (y2 - y1)/L
    node_dirs[(lid, lname, nn, round(x1, 3), round(y1, 3))].append((ux, uy))
    node_dirs[(lid, lname, nn, round(x2, 3), round(y2, 3))].append((-ux, -uy))

angle_issues = []
for (lid, lname, nn, rx, ry), vecs in node_dirs.items():
    if len(vecs) < 2:
        continue
    # 焊盘铜皮覆盖区内部的进出线（如去耦电容焊盘中心一进一出）不形成裸露走线折角，免除误报
    if inside_same_net_pad(lid, nn, rx, ry):
        continue
    # 去重完全共线同向的重复微段
    uniq = []
    for vx, vy in vecs:
        if not any(math.hypot(vx - ux, vy - uy) < 1e-2 for ux, uy in uniq):
            uniq.append((vx, vy))
    if len(uniq) < 2:
        continue
    thresh = 120.0 if len(uniq) == 2 else 85.0
    min_ang = 180.0
    for i in range(len(uniq)):
        for j in range(i + 1, len(uniq)):
            dot = max(-1.0, min(1.0, uniq[i][0]*uniq[j][0] + uniq[i][1]*uniq[j][1]))
            ang = math.degrees(math.acos(dot))
            if ang < min_ang:
                min_ang = ang
    if min_ang < thresh - 0.5:
        angle_issues.append([lname, nn, rx, ry, round(min_ang, 1)])

overlaps = []
for fp in board.GetFootprints():
    for p in fp.Pads():
        if p.GetAttribute() != pcbnew.PAD_ATTRIB_SMD:
            continue
        bb = p.GetBoundingBox()
        x1, y1, x2, y2 = bb.GetLeft()/MM, bb.GetTop()/MM, bb.GetRight()/MM, bb.GetBottom()/MM
        pad_layers = p.GetLayerSet()
        for v in vias:
            if not (
                (pad_layers.Contains(pcbnew.F_Cu) and v.IsOnLayer(pcbnew.F_Cu))
                or (pad_layers.Contains(pcbnew.B_Cu) and v.IsOnLayer(pcbnew.B_Cu))
            ):
                continue
            vx, vy = v.GetPosition().x/MM, v.GetPosition().y/MM
            vr = v.GetWidth(pcbnew.F_Cu)/2/MM
            dist = math.hypot(max(x1 - vx, 0.0, vx - x2), max(y1 - vy, 0.0, vy - y2))
            if dist < vr - 0.02:
                overlaps.append([f"{fp.GetReference()}.{p.GetNumber()}", p.GetNetname(), round(vx, 2), round(vy, 2)])

far_gnd = []
total_gnd = 0
for fp in board.GetFootprints():
    for p in fp.Pads():
        nn = p.GetNetname()
        if not gnd_re.match(nn) or p.GetAttribute() != pcbnew.PAD_ATTRIB_SMD:
            continue
        total_gnd += 1
        px, py = p.GetPosition().x/MM, p.GetPosition().y/MM
        same_vias = gnd_vias_by_net.get(nn, [])
        same_pths = gnd_pth_by_net.get(nn, [])
        cands = [math.hypot(v.GetPosition().x/MM - px, v.GetPosition().y/MM - py) for v in same_vias] + \
                [math.hypot(gp.GetPosition().x/MM - px, gp.GetPosition().y/MM - py) for gp in same_pths]
        d = min(cands) if cands else 999.0
        if d > max_dist:
            far_gnd.append([round(d, 2), f"{fp.GetReference()}.{p.GetNumber()}", nn])

far_gnd.sort(reverse=True)
print(json.dumps({"angle_issues": angle_issues, "overlaps": overlaps, "total_gnd": total_gnd, "far_gnd": far_gnd}, ensure_ascii=False))
"""
    r = subprocess.run(
        [str(kpy), "-c", audit_code, str(pcb_path), str(max_gnd_dist)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if r.returncode != 0:
        print(f"[FAIL] pcbnew 审计子进程执行异常 (rc={r.returncode}):\n  {r.stderr.strip()}")
        return 0, 0, [], False

    lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip().startswith("{")]
    if not lines:
        print(f"[FAIL] pcbnew 审计未返回有效 JSON 输出: {r.stdout.strip()}")
        return 0, 0, [], False

    res = json.loads(lines[-1])
    angle_issues = res["angle_issues"]
    overlaps = res["overlaps"]
    far_gnd = res["far_gnd"]
    total_gnd = res["total_gnd"]

    print(f"=== 全板跨线段裸露折角 (<120°) 扫描: {len(angle_issues)} 处 ===")
    for layer, net, rx, ry, ang in angle_issues[:10]:
        print(f"  [ANGLE] {layer} | {net} @ ({rx}, {ry}) -> {ang}°")

    print(f"=== 盘中孔 (Via-in-Pad) 扫描: {len(overlaps)} 处 ===")
    for o in overlaps[:10]:
        print(f"  [VIP] {o[0]} ({o[1]}) @ ({o[2]}, {o[3]})")

    print(f"=== 接地 SMD 焊盘就近地孔扫描 (阈值 <={max_gnd_dist:.2f} mm): 总计 {total_gnd} 个 | 超距: {len(far_gnd)} 个 ===")
    if far_gnd:
        print("  超距列表:", far_gnd[:10])
    return len(overlaps), len(far_gnd), angle_issues, True


def check_pcb(pcb_path: Path, allow_vip: bool = False, max_gnd_dist: float = 1.8) -> int:
    cli = find_kicad_cli()
    drc_json = pcb_path.with_suffix(".drc.json")
    r_drc = subprocess.run(
        [str(cli), "pcb", "drc", "--format", "json", "--output", str(drc_json), str(pcb_path)],
        capture_output=True,
        text=True,
    )
    if r_drc.returncode != 0 or not drc_json.exists():
        print(f"[FAIL] KiCad DRC 执行失败 (rc={r_drc.returncode}): {r_drc.stderr.strip()}")
        return 1

    data = json.loads(drc_json.read_text(encoding="utf-8"))
    vs = data.get("violations", [])
    uc = data.get("unconnected_items", [])
    errs = [v for v in vs if v.get("severity") == "error"]
    warns = [v for v in vs if v.get("severity") == "warning"]

    print(f"=== KiCad PCB DRC ===\n  Errors: {len(errs)} | Warnings: {len(warns)} | Unconnected: {len(uc)}")
    if errs:
        print("  Error 分布:", dict(Counter(v["type"] for v in errs)))
    if warns:
        print("  Warning 分布:", dict(Counter(v["type"] for v in warns)))
    for u in uc[:10]:
        print("  [UNCONN]", u.get("description"), [i.get("description") for i in u.get("items", [])])

    vip_count, _, angle_issues, audit_ok = run_pcbnew_audit(pcb_path, cli, max_gnd_dist=max_gnd_dist)

    vip_ok = allow_vip or (vip_count == 0)
    passed = (len(errs) == 0) and (len(uc) == 0) and (len(angle_issues) == 0) and audit_ok and vip_ok
    if not passed:
        reasons = []
        if errs:
            reasons.append(f"DRC Errors={len(errs)}")
        if uc:
            reasons.append(f"Unconnected={len(uc)}")
        if angle_issues:
            reasons.append(f"锐角/直角={len(angle_issues)}")
        if not vip_ok:
            reasons.append(f"未授权盘中孔={vip_count}")
        if not audit_ok:
            reasons.append("pcbnew审计失败")
        print(f"\n[GATE FAIL] PCB 未通过硬门禁: {', '.join(reasons)}")
        return 2

    print("\n[GATE PASS] PCB 硬门禁全部通过 (0 DRC Error / 0 Unconnected / 0 锐角直角 / 0 违规盘中孔)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="KiCad 10 原理图与 PCB 确定性门禁工具")
    sub = parser.add_subparsers(dest="mode", required=True)

    p_sch = sub.add_parser("sch", help="检查 KiCad 10 原理图")
    p_sch.add_argument("target", type=Path, help="目标 .kicad_sch 文件路径")
    p_sch.add_argument("--diff-net", type=Path, default=None, help="可选：用于逐引脚连通比对的旧版 .tel 或 .net 文件")
    p_sch.add_argument("--allow-vert-text", action="store_true", help="豁免竖排属性文字拦截")

    p_pcb = sub.add_parser("pcb", help="检查 KiCad 10 PCB")
    p_pcb.add_argument("target", type=Path, help="目标 .kicad_pcb 文件路径")
    p_pcb.add_argument("--allow-vip", action="store_true", help="允许极高密 BGA 板存在盘中孔 (Via-in-Pad)")
    p_pcb.add_argument("--max-gnd-dist", type=float, default=1.8, help="接地 SMD 焊盘到同网地孔最大推荐距离(mm)，默认 1.8")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    target: Path = args.target.resolve()
    if not target.exists():
        print(f"文件不存在: {target}")
        return 1
    if args.mode == "sch":
        diff_net = args.diff_net.resolve() if args.diff_net else None
        if diff_net and not diff_net.exists():
            print(f"参考网表文件不存在: {diff_net}")
            return 1
        return check_schematic(target, diff_net=diff_net, allow_vert_text=args.allow_vert_text)
    return check_pcb(target, allow_vip=args.allow_vip, max_gnd_dist=args.max_gnd_dist)


if __name__ == "__main__":
    raise SystemExit(main())
