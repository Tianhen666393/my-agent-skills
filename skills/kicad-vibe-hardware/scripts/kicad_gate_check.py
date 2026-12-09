"""
KiCad 10 确定性门禁检查工具 (ERC + 2脚自短路断言 + LED极性核验 + PCB DRC 统计)。
支持 uv run python scripts/kicad_gate_check.py sch <xxx.kicad_sch>
或   uv run python scripts/kicad_gate_check.py pcb <xxx.kicad_pcb>
"""

from __future__ import annotations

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


def parse_kicad_netlist(net_path: Path) -> dict[str, set[str]]:
    txt = net_path.read_text(encoding="utf-8")
    nets: dict[str, set[str]] = {}
    for m in re.finditer(r"\(net\s+\(code\s+", txt):
        idx = m.start()
        depth = 0
        end = idx
        for i in range(idx, len(txt)):
            if txt[i] == "(":
                depth += 1
            elif txt[i] == ")":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        blk = txt[idx:end]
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


def check_schematic(sch_path: Path) -> int:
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

    # 2 脚无源/LED 自短路断言（防止脚本旋转错误导致导线穿体短接）
    shorted = []
    pin_map: dict[str, str] = {}
    for nname, pins in nets.items():
        by_ref: dict[str, set[str]] = defaultdict(set)
        for p in pins:
            pin_map[p] = nname
            r, pn = p.split(".", 1)
            by_ref[r].add(pn)
        for r, pns in by_ref.items():
            if re.match(r"^(R|C|L|LED|D|F)\d+$", r) and len(pns) >= 2:
                shorted.append((r, nname, sorted(pns)))

    print("\n=== 2. 2 脚器件自短路断言 ===")
    if shorted:
        for r, nname, pns in shorted:
            print(f"  [FAIL] {r} 两端短接在同一网络 {nname}: {pns}")
    else:
        print("  [PASS] 0 自短路")

    # LED 极性检查 (Device:LED 1=K 阴极, 2=A 阳极)
    leds = sorted({p.split(".")[0] for p in pin_map if re.match(r"^LED\d+$", p.split(".")[0])})
    if leds:
        print("\n=== 3. LED 极性核验 (1=K阴极, 2=A阳极) ===")
        for led in leds:
            print(f"  {led}: K(1)={pin_map.get(f'{led}.1', '<NC>'):22s} | A(2)={pin_map.get(f'{led}.2', '<NC>')}")

    # 4. 原理图视觉与几何穿体静态巡检（竖排压字检测 + 2脚器件导线穿体检测）
    sch_txt = sch_path.read_text(encoding="utf-8", errors="ignore")
    vert_texts: list[tuple[str, str, float, float]] = []
    two_pin_bodies: list[tuple[str, float, float, float]] = []
    for m in re.finditer(r'\n[ \t]+\(symbol\s*\n[ \t]+\(lib_id "([^"]+)"\)', sch_txt):
        start = m.start()
        depth = 0
        end = start + 1
        for i in range(start + 1, len(sch_txt)):
            if sch_txt[i] == "(":
                depth += 1
            elif sch_txt[i] == ")":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        blk = sch_txt[start:end]
        at_m = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\)", blk)
        ref_m = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', blk)
        if not (at_m and ref_m):
            continue
        cx, cy, rot = float(at_m.group(1)), float(at_m.group(2)), float(at_m.group(3))
        ref = ref_m.group(1)
        if ref.startswith("#"):
            continue
        if re.match(r"^(R|C|L|FB|F|D|LED)\d+$", ref):
            two_pin_bodies.append((ref, cx, cy, rot))
        for pname in ("Reference", "Value"):
            pm = re.search(
                rf'\(property\s+"{pname}"\s+"[^"]*"\s*\n\s*\(at\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\)',
                blk,
            )
            if pm:
                pang = float(pm.group(3))
                # KiCad 10 中属性角与符号旋转角叠加；(rot + pang) % 180 != 0 时文字在画布上呈竖排
                world_ang = round((rot + pang) % 180.0, 1)
                if world_ang not in (0.0, 180.0):
                    vert_texts.append((ref, pname, rot, pang))

    wire_crossings: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
    wires = [
        (float(wm.group(1)), float(wm.group(2)), float(wm.group(3)), float(wm.group(4)))
        for wm in re.finditer(
            r"\(wire\s*\n?\s*\(pts\s*\n?\s*\(xy\s+([-\d.]+)\s+([-\d.]+)\)\s*\(xy\s+([-\d.]+)\s+([-\d.]+)\)",
            sch_txt,
        )
    ]
    for ref, cx, cy, rot in two_pin_bodies:
        for x1, y1, x2, y2 in wires:
            if abs(y1 - y2) < 0.05 and abs(y1 - cy) < 0.5:
                if min(x1, x2) < cx - 0.8 and max(x1, x2) > cx + 0.8:
                    wire_crossings.append((ref, (x1, y1), (x2, y2)))
            elif abs(x1 - x2) < 0.05 and abs(x1 - cx) < 0.5:
                if min(y1, y2) < cy - 0.8 and max(y1, y2) > cy + 0.8:
                    wire_crossings.append((ref, (x1, y1), (x2, y2)))

    print("\n=== 4. 原理图视觉与几何穿体静态巡检 ===")
    if vert_texts:
        print(f"  [WARN] 发现 {len(vert_texts)} 处竖排文字（可能压本体，建议水平化）:")
        for ref, pname, rot, pang in vert_texts[:12]:
            print(f"    - {ref}.{pname} (symbol_rot={rot:.0f}°, prop_angle={pang:.0f}°)")
    else:
        print("  [PASS] 0 处竖排文字")
    if wire_crossings:
        print(f"  [FAIL] 发现 {len(wire_crossings)} 处导线穿体经过 2 脚器件中心:")
        for ref, p1, p2 in wire_crossings[:12]:
            print(f"    - {ref} 被导线 {p1} -> {p2} 穿体")
    else:
        print("  [PASS] 0 处导线穿体")

    return 0 if (len(errs) == 0 and len(shorted) == 0 and len(wire_crossings) == 0) else 2


def scan_pcb_trace_angles(pcb_path: Path) -> list[tuple[str, str, float, float, float]]:
    """全局扫描同层同网络共端点线段夹角：捕获跨 add_poly 拼接出的 90° 直角及任意 <85° 锐角尖刺。"""
    txt = pcb_path.read_text(encoding="utf-8", errors="ignore")
    net_names = {
        int(m.group(1)): m.group(2)
        for m in re.finditer(r'\(net\s+(\d+)\s+"([^"]*)"\)', txt)
    }
    # KiCad 10 中每个 (segment ...) 均为独立块，且 (net ...) 可能为字符串 "NET_NAME" 或数字 ID
    start_re = re.compile(r'\(start\s+([-\d.]+)\s+([-\d.]+)\)')
    end_re = re.compile(r'\(end\s+([-\d.]+)\s+([-\d.]+)\)')
    layer_re = re.compile(r'\(layer\s+"([^"]+)"\)')
    net_re = re.compile(r'\(net\s+(?:"([^"]*)"|(\d+))\)')
    # node_dirs[(layer, net_label, rx, ry)] = list of outgoing unit vectors (dx, dy)
    node_dirs: dict[tuple[str, str, float, float], list[tuple[float, float]]] = defaultdict(list)
    for blk in txt.split("(segment")[1:]:
        head = blk[:240]
        ms, me, ml, mn = start_re.search(head), end_re.search(head), layer_re.search(head), net_re.search(head)
        if not (ms and me and ml and mn):
            continue
        x1, y1 = float(ms.group(1)), float(ms.group(2))
        x2, y2 = float(me.group(1)), float(me.group(2))
        layer = ml.group(1)
        net_label = mn.group(1) if mn.group(1) is not None else net_names.get(int(mn.group(2)), mn.group(2))
        L = math.hypot(x2 - x1, y2 - y1)
        if L < 1e-4:
            continue
        ux, uy = (x2 - x1) / L, (y2 - y1) / L
        k1 = (layer, net_label, round(x1, 3), round(y1, 3))
        k2 = (layer, net_label, round(x2, 3), round(y2, 3))
        node_dirs[k1].append((ux, uy))
        node_dirs[k2].append((-ux, -uy))

    issues: list[tuple[str, str, float, float, float]] = []
    for (layer, net_label, rx, ry), vecs in node_dirs.items():
        if len(vecs) < 2:
            continue
        # 2 线拐点：夹角 < 120° 视为直角/锐角；>=3 线分叉（如正交 T 节点）：仅夹角 < 85° 视为锐角尖刺
        thresh = 120.0 if len(vecs) == 2 else 85.0
        min_ang = 180.0
        for i in range(len(vecs)):
            for j in range(i + 1, len(vecs)):
                dot = max(-1.0, min(1.0, vecs[i][0] * vecs[j][0] + vecs[i][1] * vecs[j][1]))
                ang = math.degrees(math.acos(dot))
                if ang < min_ang:
                    min_ang = ang
        if min_ang < thresh - 0.5:
            issues.append((layer, net_label, rx, ry, round(min_ang, 1)))
    return issues


def run_pcbnew_audit(pcb_path: Path, cli: Path) -> None:
    """调用 KiCad 自带 python.exe 巡检盘中孔（Via-in-Pad）与全板 GND 贴片焊盘就近地孔覆盖率。"""
    kpy = cli.parent / "python.exe"
    if not kpy.exists():
        return
    audit_code = r"""
import math, sys, pcbnew
board = pcbnew.LoadBoard(sys.argv[1])
MM = 1e6
vias = [t for t in board.GetTracks() if t.GetClass() == 'PCB_VIA']
gnd_vias = [v for v in vias if v.GetNetname() == 'GND']
gnd_pth = [p for fp in board.GetFootprints() for p in fp.Pads() if p.GetNetname() == 'GND' and p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH]
overlaps = []
for fp in board.GetFootprints():
    for p in fp.Pads():
        if p.GetAttribute() != pcbnew.PAD_ATTRIB_SMD: continue
        bb = p.GetBoundingBox()
        x1, y1, x2, y2 = bb.GetLeft()/MM, bb.GetTop()/MM, bb.GetRight()/MM, bb.GetBottom()/MM
        for v in vias:
            vx, vy = v.GetPosition().x/MM, v.GetPosition().y/MM
            vr = v.GetWidth(pcbnew.F_Cu)/2/MM
            dist = math.hypot(max(x1-vx, 0, vx-x2), max(y1-vy, 0, vy-y2))
            if dist < vr - 0.02:
                overlaps.append((f"{fp.GetReference()}.{p.GetNumber()}", p.GetNetname(), round(vx,2), round(vy,2)))
print(f"=== 盘中孔 (Via-in-Pad) 扫描: {len(overlaps)} 处 ===")
for o in overlaps[:10]:
    print("  [VIP]", o)
far_gnd = []
total_gnd = 0
for fp in board.GetFootprints():
    for p in fp.Pads():
        if p.GetNetname() != 'GND' or p.GetAttribute() != pcbnew.PAD_ATTRIB_SMD: continue
        total_gnd += 1
        px, py = p.GetPosition().x/MM, p.GetPosition().y/MM
        cands = [math.hypot(v.GetPosition().x/MM - px, v.GetPosition().y/MM - py) for v in gnd_vias] + \
                [math.hypot(gp.GetPosition().x/MM - px, gp.GetPosition().y/MM - py) for gp in gnd_pth]
        d = min(cands) if cands else 999.0
        if d > 2.5:
            far_gnd.append((round(d, 2), f"{fp.GetReference()}.{p.GetNumber()}"))
far_gnd.sort(reverse=True)
print(f"=== GND 贴片焊盘就近地孔扫描: 总计 {total_gnd} 个 | >2.5mm: {len(far_gnd)} 个 ===")
if far_gnd:
    print("  最远列表:", far_gnd[:8])
"""
    r = subprocess.run([str(kpy), "-c", audit_code, str(pcb_path)], capture_output=True, text=True)
    if r.stdout.strip():
        print(r.stdout.strip())


def check_pcb(pcb_path: Path) -> int:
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

    angle_issues = scan_pcb_trace_angles(pcb_path)
    print(f"=== 全板跨线段锐角/直角 (<120°) 扫描: {len(angle_issues)} 处 ===")
    for layer, net, rx, ry, ang in angle_issues[:10]:
        print(f"  [ANGLE] {layer} | {net} @ ({rx}, {ry}) -> {ang}°")

    run_pcbnew_audit(pcb_path, cli)

    return 0 if (len(errs) == 0 and len(uc) == 0) else 2


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("sch", "pcb"):
        print("用法: python kicad_gate_check.py <sch|pcb> <文件路径>")
        return 1
    target = Path(sys.argv[2]).resolve()
    if not target.exists():
        print(f"文件不存在: {target}")
        return 1
    return check_schematic(target) if sys.argv[1] == "sch" else check_pcb(target)


if __name__ == "__main__":
    raise SystemExit(main())
