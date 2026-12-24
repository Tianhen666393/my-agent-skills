"""
KiCad 10 确定性硬门禁检查工具：
- 符号库门禁 (sym): 拦截 ERC 失明的同坐标非堆叠重合引脚 + 非 100 mil 离格引脚 + 过量 unspecified 电气类型审计。
- 原理图门禁 (sch): GUI 持锁提示 + 内嵌符号重合引脚拦截 + ERC + 2 脚器件自短路断言(含 FB/TVS) + LED 极性核验 + 多折点导线穿体 & 0 竖排压字检测 + 可选参考网表(.tel/.net)逐引脚 Diff。
- PCB 门禁 (pcb): GUI 持锁提示 + DRC + Unconnected + 全板跨线段 <120° 锐角/直角硬拦截 + 盘中孔(Via-in-Pad)硬拦截 + 接地 SMD <=1.8 mm 同网就近地孔覆盖率 + EP 热过孔/去耦距辅助审计。
- 跨端等价性门禁 (verify): 原理图 <-> PCB 焊盘级连通等价类比对（0 裂网/并网/漏件/封装漂移/DNP 与 in_bom 标志不一致）+ 本地 fp-lib-table 源封装焊盘漂移快检。

用法:
  uv run python scripts/kicad_gate_check.py sym <xxx.kicad_sym>
  uv run python scripts/kicad_gate_check.py sch <xxx.kicad_sch> [--diff-net <old.tel|old.net>] [--allow-vert-text]
  uv run python scripts/kicad_gate_check.py pcb <xxx.kicad_pcb> [--allow-vip] [--max-gnd-dist 1.8]
  uv run python scripts/kicad_gate_check.py verify <xxx.kicad_sch> <xxx.kicad_pcb> [--strict]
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
KICAD_ESCAPE_MAP = {
    "{slash}": "/",
    "{colon}": ":",
    "{dblquote}": '"',
    "{backslash}": "\\",
    "{lt}": "<",
    "{gt}": ">",
    "{tab}": "\t",
    "{return}": "\r",
    "{newline}": "\n",
    "{brace}": "{",
}


def unescape_kicad_name(name: str) -> str:
    """将 KiCad 磁盘 S-expression 的 {slash}/{colon} 等转义还原为逻辑名，避免字符串比对误报缺失。"""
    out = name
    for token, repl in KICAD_ESCAPE_MAP.items():
        if token in out:
            out = out.replace(token, repl)
    return out


def find_kicad_lock_files(target: Path) -> list[Path]:
    """检测目标工程目录中是否存在 KiCad GUI 持锁文件 (~<name>.lck)。"""
    parent = target.resolve().parent
    if not parent.exists():
        return []
    candidates = {
        parent / f"~{target.name}.lck",
        parent / f"~{target.stem}.kicad_pro.lck",
        parent / f"~{target.stem}.kicad_sch.lck",
        parent / f"~{target.stem}.kicad_pcb.lck",
    }
    return sorted(p for p in candidates if p.exists())


def warn_if_kicad_locked(target: Path) -> None:
    locks = find_kicad_lock_files(target)
    if locks:
        names = ", ".join(p.name for p in locks)
        print(f"[WARN-LOCK] 检测到 KiCad GUI 锁文件 ({names})：当前仅检查磁盘已保存内容，GUI 中未保存改动不会反映在此结果中。\n")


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


def audit_symbol_blocks_text(txt: str, scope_label: str) -> tuple[list[dict], list[dict], list[dict]]:
    """
    审计 .kicad_sym 或 .kicad_sch 的 (lib_symbols ...) 中所有符号定义：
    1. coincident: 同单元内非显式堆叠的同坐标重合引脚（KiCad ERC 完全不报但会导致静默短路）；
    2. off_grid: 非 2.54 mm (100 mil) 标准网格引脚；
    3. unspecified: 多脚非无源符号中 unspecified 电气类型占比过高的条目。
    """
    coincident: list[dict] = []
    off_grid: list[dict] = []
    unspecified: list[dict] = []

    top_syms = extract_balanced_blocks(txt, r'(?:^|\n)[ \t]{1,2}\(symbol\s+"[^"]+"')
    for sblk in top_syms:
        nm_m = re.match(r'\(symbol\s+"([^"]+)"', sblk)
        if not nm_m:
            continue
        sym_name = unescape_kicad_name(nm_m.group(1))
        # 跳过纯电源标志符号（如 power:GND / power:+3V3），电源符号允许内部同名电源堆叠
        if "(power)" in sblk or sym_name.startswith("power:"):
            continue
        # 提取子单元 (symbol "<base>_<unit>_<style>" ...)；若无子单元则直接扫整体
        sub_blocks = extract_balanced_blocks(sblk[1:], r'\(symbol\s+"[^"]+_\d+_\d+"')
        units_to_scan = sub_blocks if sub_blocks else [sblk]

        total_pins = 0
        unspec_pins = 0
        for ublk in units_to_scan:
            um = re.match(r'\(symbol\s+"([^"]+)"', ublk)
            unit_name = unescape_kicad_name(um.group(1)) if um else sym_name
            by_coord: dict[tuple[float, float], list[tuple[str, str, str, bool]]] = defaultdict(list)
            for pblk in extract_balanced_blocks(ublk, r"\(pin\s+[a-z_]+\s+[a-z_]+"):
                head_m = re.match(r"\(pin\s+([a-z_]+)\s+([a-z_]+)", pblk)
                at_m = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)(?:\s+[-\d.]+)?\)", pblk)
                name_m = re.search(r'\(name\s+"([^"]*)"', pblk)
                num_m = re.search(r'\(number\s+"([^"]*)"', pblk)
                if not (head_m and at_m and num_m):
                    continue
                etype = head_m.group(1)
                px, py = round(float(at_m.group(1)), 3), round(float(at_m.group(2)), 3)
                pname = name_m.group(1) if name_m else ""
                pnum = num_m.group(1)
                is_hidden = "(hide yes)" in pblk or re.search(r"\(pin\s+[a-z_]+\s+[a-z_]+\s+hide\b", pblk) is not None
                total_pins += 1
                if etype == "unspecified":
                    unspec_pins += 1
                by_coord[(px, py)].append((pnum, pname, etype, is_hidden))

                # 检查是否落在 1.27 mm (50 mil) 原理图标准细格上（允许 0.02 mm 浮点误差；easyeda2kicad 偶数引脚符号常居中落 50 mil 格）
                rem_x = abs(px / 1.27 - round(px / 1.27)) * 1.27
                rem_y = abs(py / 1.27 - round(py / 1.27)) * 1.27
                if rem_x > 0.02 or rem_y > 0.02:
                    off_grid.append({"symbol": sym_name, "unit": unit_name, "pin": pnum, "name": pname, "at": [px, py]})

            for coord, entries in by_coord.items():
                if len(entries) < 2:
                    continue
                # KiCad KLC 合法堆叠引脚：同名非空，且类型一致或属于电源标准堆叠 ({power_in, passive} / {power_out, passive})
                uniq_names = {e[1].upper() for e in entries}
                uniq_types = {e[2] for e in entries}
                klc_power_stack = (
                    len(uniq_names) == 1
                    and "" not in uniq_names
                    and (
                        len(uniq_types) == 1
                        or uniq_types <= {"power_in", "passive"}
                        or uniq_types <= {"power_out", "passive"}
                    )
                )
                if not klc_power_stack:
                    coincident.append(
                        {
                            "scope": scope_label,
                            "symbol": sym_name,
                            "unit": unit_name,
                            "at": list(coord),
                            "pins": [{"number": e[0], "name": e[1], "type": e[2]} for e in entries],
                        }
                    )

        if total_pins >= 4 and unspec_pins > 0 and (unspec_pins / total_pins) >= 0.5:
            unspecified.append(
                {"symbol": sym_name, "unspecified": unspec_pins, "total": total_pins}
            )
    return coincident, off_grid, unspecified


def check_symbol_library(sym_path: Path) -> int:
    txt = sym_path.read_text(encoding="utf-8", errors="replace")
    coincident, off_grid, unspecified = audit_symbol_blocks_text(txt, sym_path.name)

    print(f"=== 符号库静态门禁: {sym_path.name} ===")
    if coincident:
        print(f"  [FAIL] 发现 {len(coincident)} 处非堆叠同坐标重合引脚（ERC 不会报错，但会导致实板短路！）:")
        for c in coincident[:15]:
            pdesc = ", ".join(f"{p['number']}({p['name']}/{p['type']})" for p in c["pins"])
            print(f"    - {c['symbol']} [{c['unit']}] @ {tuple(c['at'])}: {pdesc}")
    else:
        print("  [PASS] 0 处致命同坐标重合引脚")

    if off_grid:
        print(f"  [WARN] 发现 {len(off_grid)} 个非 50 mil (1.27 mm) 离格引脚（画线易悬空）:")
        for o in off_grid[:12]:
            print(f"    - {o['symbol']}.{o['pin']}({o['name']}) @ {tuple(o['at'])}")
    else:
        print("  [PASS] 0 个离格引脚")

    if unspecified:
        print(f"  [WARN] 发现 {len(unspecified)} 个多脚符号含 >=50% unspecified 引脚（易令 ERC 冲突检查失明）:")
        for u in unspecified[:12]:
            print(f"    - {u['symbol']}: {u['unspecified']}/{u['total']} unspecified")
    else:
        print("  [PASS] 多脚符号引脚电气类型完整")

    return 0 if len(coincident) == 0 else 2


def check_schematic(sch_path: Path, diff_net: Path | None = None, allow_vert_text: bool = False) -> int:
    warn_if_kicad_locked(sch_path)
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

    # 内嵌 lib_symbols 同坐标重合引脚防呆检查（防止 ERC 失明短路）
    lib_blocks = extract_balanced_blocks(sch_txt, r"\(lib_symbols\b")
    coincident_pins: list[dict] = []
    if lib_blocks:
        coincident_pins, _, _ = audit_symbol_blocks_text(lib_blocks[0], f"{sch_path.name}:lib_symbols")
    if coincident_pins:
        print(f"  [FAIL] 内嵌符号库发现 {len(coincident_pins)} 处非堆叠同坐标重合引脚:")
        for c in coincident_pins[:10]:
            pdesc = ", ".join(f"{p['number']}({p['name']}/{p['type']})" for p in c["pins"])
            print(f"    - {c['symbol']} @ {tuple(c['at'])}: {pdesc}")
    else:
        print("  [PASS] 内嵌符号库 0 处同坐标重合引脚")

    if diff_net:
        ref_nets = parse_tel_netlist(diff_net) if diff_net.suffix.lower() == ".tel" else parse_kicad_netlist(diff_net)
        compare_netlists_connectivity(ref_nets, nets)

    vert_ok = allow_vert_text or len(vert_texts) == 0
    return 0 if (len(errs) == 0 and len(shorted) == 0 and len(wire_crossings) == 0 and len(coincident_pins) == 0 and vert_ok) else 2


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

# 附加工程质量审计（非阻塞）：大面积 EP 散热焊盘热过孔数 (<4 提示)
ep_issues = []
for fp in board.GetFootprints():
    ref = fp.GetReference()
    if not re.match(r"^(U|Q)\d+$", ref):
        continue
    for p in fp.Pads():
        if p.GetAttribute() != pcbnew.PAD_ATTRIB_SMD or not p.GetNetname():
            continue
        bb = p.GetBoundingBox()
        w_mm = (bb.GetRight() - bb.GetLeft()) / MM
        h_mm = (bb.GetBottom() - bb.GetTop()) / MM
        if w_mm * h_mm < 4.0:
            continue
        x1, y1, x2, y2 = bb.GetLeft()/MM - 0.3, bb.GetTop()/MM - 0.3, bb.GetRight()/MM + 0.3, bb.GetBottom()/MM + 0.3
        pnet = p.GetNetname()
        cnt = sum(
            1 for v in vias
            if v.GetNetname() == pnet and x1 <= v.GetPosition().x/MM <= x2 and y1 <= v.GetPosition().y/MM <= y2
        )
        if cnt < 4:
            ep_issues.append([f"{ref}.{p.GetNumber()}", pnet, round(w_mm * h_mm, 1), cnt])

print(json.dumps({"angle_issues": angle_issues, "overlaps": overlaps, "total_gnd": total_gnd, "far_gnd": far_gnd, "ep_issues": ep_issues}, ensure_ascii=False))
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
    ep_issues = res.get("ep_issues") or []
    if ep_issues:
        print(f"=== [INFO] 裸露散热焊盘 (>=4 mm²) 热过孔不足 (<4 颗): {len(ep_issues)} 处 ===")
        for e in ep_issues[:8]:
            print(f"  [THERMAL] {e[0]} ({e[1]}, {e[2]} mm²) 仅 {e[3]} 颗同网过孔")
    return len(overlaps), len(far_gnd), angle_issues, True


def check_pcb(pcb_path: Path, allow_vip: bool = False, max_gnd_dist: float = 1.8) -> int:
    warn_if_kicad_locked(pcb_path)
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


def _parse_sch_components_meta(sch_path: Path) -> dict[str, dict]:
    """提取原理图实例化器件的 Reference / Value / Footprint / dnp / in_bom 属性（排除 #PWR/#FLG 伪器件）。"""
    txt = sch_path.read_text(encoding="utf-8", errors="replace")
    comps: dict[str, dict] = {}
    for blk in extract_balanced_blocks(txt, r'\n[ \t]+\(symbol\s*\n[ \t]+\(lib_id\s+"[^"]+"'):
        ref_m = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', blk)
        if not ref_m:
            continue
        ref = ref_m.group(1).strip()
        if ref.startswith("#"):
            continue
        val_m = re.search(r'\(property\s+"Value"\s+"([^"]*)"', blk)
        fp_m = re.search(r'\(property\s+"Footprint"\s+"([^"]*)"', blk)
        comps[ref] = {
            "value": (val_m.group(1) if val_m else "").strip(),
            "footprint": unescape_kicad_name((fp_m.group(1) if fp_m else "").strip()),
            "dnp": "(dnp yes)" in blk,
            "in_bom": "(in_bom no)" not in blk,
        }
    return comps


def _load_pcb_verify_snapshot(pcb_path: Path, cli: Path) -> dict | None:
    """调用 KiCad 内置 python.exe 读取 PCB 全量封装元数据与焊盘级网络映射，避免手写正则失真。"""
    kpy = cli.parent / "python.exe"
    if not kpy.exists():
        print(f"[FAIL] 未找到 KiCad 内置 Python ({kpy})，无法执行原理图↔PCB 跨端核验！")
        return None
    code = r"""
import json, sys
import pcbnew

board = pcbnew.LoadBoard(sys.argv[1])
comps = {}
nets = {}
for fp in board.GetFootprints():
    ref = fp.GetReference().strip()
    if not ref:
        continue
    fpid = fp.GetFPID()
    lib_nick = str(fpid.GetLibNickname())
    fp_name = str(fpid.GetLibItemName())
    full_fp = f"{lib_nick}:{fp_name}" if lib_nick else fp_name
    dnp = bool(fp.IsDNP()) if hasattr(fp, "IsDNP") else False
    excl_bom = bool(fp.IsExcludedFromBOM()) if hasattr(fp, "IsExcludedFromBOM") else False
    board_only = bool(fp.IsBoardOnly()) if hasattr(fp, "IsBoardOnly") else False
    pads = {}
    for p in fp.Pads():
        pnum = str(p.GetNumber()).strip()
        if not pnum:
            continue
        pnet = str(p.GetNetname()).strip()
        pads[pnum] = pnet
        if pnet:
            nets.setdefault(pnet, []).append(f"{ref}.{pnum}")
    comps[ref] = {
        "value": fp.GetValue().strip(),
        "footprint": full_fp,
        "dnp": dnp,
        "in_bom": not excl_bom,
        "board_only": board_only,
        "pads": pads,
    }
print(json.dumps({"comps": comps, "nets": {k: sorted(set(v)) for k, v in nets.items()}}, ensure_ascii=False))
"""
    r = subprocess.run(
        [str(kpy), "-c", code, str(pcb_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if r.returncode != 0:
        print(f"[FAIL] 读取 PCB 跨端核验快照失败 (rc={r.returncode}): {r.stderr.strip()}")
        return None
    lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip().startswith("{")]
    if not lines:
        print(f"[FAIL] PCB 快照未返回 JSON 输出: {r.stdout.strip()}")
        return None
    return json.loads(lines[-1])


def _check_project_fplib_drift(pcb_path: Path, pcb_comps: dict[str, dict]) -> list[str]:
    """若项目目录含 fp-lib-table，快检板内引用本地库封装的焊盘编号集合是否偏离 .kicad_mod 源文件。"""
    tbl_path = pcb_path.parent / "fp-lib-table"
    if not tbl_path.exists():
        return []
    txt = tbl_path.read_text(encoding="utf-8", errors="replace")
    lib_dirs: dict[str, Path] = {}
    for blk in extract_balanced_blocks(txt, r"\(lib\b"):
        nm = re.search(r'\(name\s+"([^"]+)"\)', blk)
        uri = re.search(r'\(uri\s+"([^"]+)"\)', blk)
        if not (nm and uri):
            continue
        raw_uri = uri.group(1).replace("${KIPRJMOD}", str(pcb_path.parent))
        p = Path(raw_uri)
        if not p.is_absolute():
            p = (pcb_path.parent / p).resolve()
        if p.exists() and p.is_dir():
            lib_dirs[nm.group(1)] = p

    warnings: list[str] = []
    cache: dict[tuple[str, str], set[str] | None] = {}
    for ref, info in sorted(pcb_comps.items()):
        fp_full = unescape_kicad_name(info["footprint"])
        if ":" not in fp_full:
            continue
        nick, item = fp_full.split(":", 1)
        if nick not in lib_dirs:
            continue
        key = (nick, item)
        if key not in cache:
            mod_file = lib_dirs[nick] / f"{item}.kicad_mod"
            if not mod_file.exists():
                cache[key] = None
            else:
                mtxt = mod_file.read_text(encoding="utf-8", errors="replace")
                cache[key] = {m.group(1) for m in re.finditer(r'\(pad\s+"([^"]+)"', mtxt) if m.group(1)}
        src_pads = cache[key]
        if src_pads is None:
            warnings.append(f"  [FPLIB_SOURCE_MISSING] {ref} 引用 {fp_full}，但本地库中缺少 {item}.kicad_mod")
            continue
        pcb_pads = set(info["pads"].keys())
        if src_pads != pcb_pads:
            warnings.append(
                f"  [FPLIB_PAD_SET_DRIFT] {ref} ({fp_full}) 板内焊盘 {sorted(pcb_pads)} 与库源 {sorted(src_pads)} 不一致"
            )
    return warnings


def verify_sch_pcb(sch_path: Path, pcb_path: Path, strict: bool = False) -> int:
    """原理图 <-> PCB 跨端等价性校验（焊盘级连通分区 + 封装 + 值 + DNP/BOM 标志 + 本地封装库漂移）。"""
    warn_if_kicad_locked(sch_path)
    warn_if_kicad_locked(pcb_path)
    cli = find_kicad_cli()

    net_file = sch_path.with_suffix(".net")
    subprocess.run(
        [str(cli), "sch", "export", "netlist", "--output", str(net_file), str(sch_path)],
        check=True,
        capture_output=True,
    )
    sch_nets = parse_kicad_netlist(net_file)
    sch_comps = _parse_sch_components_meta(sch_path)
    snap = _load_pcb_verify_snapshot(pcb_path, cli)
    if snap is None:
        return 1
    pcb_comps: dict[str, dict] = snap["comps"]
    pcb_nets_raw: dict[str, list[str]] = snap["nets"]

    errors: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []

    # 1. 器件存在性、封装、阻容值、DNP / BOM 标志比对
    for ref, sc in sorted(sch_comps.items()):
        pc = pcb_comps.get(ref)
        if pc is None:
            errors.append(f"  [SCHPCB_MISSING_ON_PCB] 原理图器件 {ref} ({sc['value']}) 在 PCB 上缺失")
            continue
        sfp = sc["footprint"]
        pfp = unescape_kicad_name(pc["footprint"])
        if sfp and pfp and sfp != pfp:
            # 双向容忍 pcbnew.FootprintLoad 省略库前缀但封装本体名 100% 相同的情况；两侧都带前缀且不同或本体名不同则报错
            same_short = (":" not in sfp and pfp.endswith(f":{sfp}")) or (":" not in pfp and sfp.endswith(f":{pfp}"))
            if not same_short:
                errors.append(f"  [SCHPCB_FOOTPRINT_MISMATCH] {ref}: SCH={sfp} vs PCB={pfp}")
        if sc["value"] != pc["value"]:
            warnings.append(f"  [SCHPCB_VALUE_MISMATCH] {ref}: SCH='{sc['value']}' vs PCB='{pc['value']}'")
        if sc["dnp"] != pc["dnp"]:
            warnings.append(f"  [SCHPCB_DNP_MISMATCH] {ref}: SCH dnp={sc['dnp']} vs PCB dnp={pc['dnp']}")
        if sc["in_bom"] != pc["in_bom"]:
            warnings.append(f"  [SCHPCB_BOM_FLAG_MISMATCH] {ref}: SCH in_bom={sc['in_bom']} vs PCB in_bom={pc['in_bom']}")

    for ref, pc in sorted(pcb_comps.items()):
        if ref in sch_comps:
            continue
        if pc["board_only"] or re.match(r"^(MH|FID|MARK|H)\d*$", ref):
            notes.append(f"  [SCHPCB_EXTRA_ON_PCB/NOTE] {ref} ({pc['footprint']}) 仅在 PCB 存在（板级机械/标注件）")
        else:
            warnings.append(f"  [SCHPCB_EXTRA_ON_PCB] {ref} ({pc['footprint']}) 仅在 PCB 存在，未见于原理图")

    # 2. 焊盘级连通等价类比对（屏蔽自动网名差异，精准定位裂网/并网/缺焊盘）
    sch_pin_to_net: dict[str, str] = {}
    sch_net_sets: dict[str, set[str]] = {}
    for nname, pins in sch_nets.items():
        # 仅保留原理图有效器件（排除只存在于单引脚未连的噪声）
        valid_pins = {p for p in pins if p.split(".", 1)[0] in sch_comps}
        if len(valid_pins) >= 2:
            sch_net_sets[nname] = valid_pins
            for p in valid_pins:
                sch_pin_to_net[p] = nname

    pcb_pin_to_net: dict[str, str] = {}
    pcb_net_sets: dict[str, set[str]] = {}
    for nname, pins in pcb_nets_raw.items():
        valid_pins = {p for p in pins if p.split(".", 1)[0] in sch_comps}
        if len(valid_pins) >= 2:
            pcb_net_sets[nname] = valid_pins
            for p in valid_pins:
                pcb_pin_to_net[p] = nname

    for nname, sp_set in sorted(sch_net_sets.items()):
        mapped_pcb_nets: dict[str, list[str]] = defaultdict(list)
        unnetted: list[str] = []
        missing_pads: list[str] = []
        for pin in sorted(sp_set):
            ref, pnum = pin.split(".", 1)
            pc = pcb_comps.get(ref)
            if pc is None:
                continue
            if pnum not in pc["pads"]:
                missing_pads.append(pin)
                continue
            pnet = pcb_pin_to_net.get(pin)
            if not pnet:
                unnetted.append(pin)
            else:
                mapped_pcb_nets[pnet].append(pin)
        if missing_pads:
            errors.append(f"  [SCHPCB_PAD_MISSING] 网络 {nname} 在 PCB 缺失焊盘: {missing_pads[:8]}")
        if unnetted:
            errors.append(f"  [SCHPCB_NET_SPLIT] 原理图网络 {nname} 有焊盘在 PCB 未赋网/孤立: {unnetted[:8]}")
        if len(mapped_pcb_nets) > 1:
            detail = ", ".join(f"{k}:{v[:3]}" for k, v in sorted(mapped_pcb_nets.items()))
            errors.append(f"  [SCHPCB_NET_SPLIT] 原理图网络 {nname} 在 PCB 裂为 {len(mapped_pcb_nets)} 个网络 ({detail})")

    for pnet, pp_set in sorted(pcb_net_sets.items()):
        mapped_sch_nets: dict[str, list[str]] = defaultdict(list)
        for pin in sorted(pp_set):
            sname = sch_pin_to_net.get(pin)
            if sname:
                mapped_sch_nets[sname].append(pin)
        if len(mapped_sch_nets) > 1:
            detail = ", ".join(f"{k}:{v[:3]}" for k, v in sorted(mapped_sch_nets.items()))
            errors.append(f"  [SCHPCB_NET_MERGE] PCB 网络 {pnet} 合并了多个原理图网络 ({detail})")

    # 3. 本地项目 fp-lib-table 封装漂移快检
    fplib_warns = _check_project_fplib_drift(pcb_path, pcb_comps)
    warnings.extend(fplib_warns)

    print(f"=== 原理图 <-> PCB 跨端等价性核验 ({sch_path.name} <-> {pcb_path.name}) ===")
    print(f"  器件统计: SCH={len(sch_comps)} | PCB={len(pcb_comps)} | 多脚网络: SCH={len(sch_net_sets)} | PCB={len(pcb_net_sets)}")
    print(f"  结果统计: Errors={len(errors)} | Warnings={len(warnings)} | Notes={len(notes)}")
    for line in errors[:25]:
        print(line)
    for line in warnings[:20]:
        print(line)
    for line in notes[:10]:
        print(line)

    passed = len(errors) == 0 and (not strict or len(warnings) == 0)
    if not passed:
        print("\n[VERIFY FAIL] 原理图与 PCB 存在不一致项，请同步修复后再投板。")
        return 2
    print("\n[VERIFY PASS] 原理图与 PCB 器件、封装与焊盘级网络拓扑 100% 等价。")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="KiCad 10 符号库 / 原理图 / PCB / 跨端等价性确定性门禁工具")
    sub = parser.add_subparsers(dest="mode", required=True)

    p_sym = sub.add_parser("sym", help="检查自定义/转换 .kicad_sym 符号库（拦截同坐标重合引脚与离格引脚）")
    p_sym.add_argument("target", type=Path, help="目标 .kicad_sym 文件路径")

    p_sch = sub.add_parser("sch", help="检查 KiCad 10 原理图")
    p_sch.add_argument("target", type=Path, help="目标 .kicad_sch 文件路径")
    p_sch.add_argument("--diff-net", type=Path, default=None, help="可选：用于逐引脚连通比对的旧版 .tel 或 .net 文件")
    p_sch.add_argument("--allow-vert-text", action="store_true", help="豁免竖排属性文字拦截")

    p_pcb = sub.add_parser("pcb", help="检查 KiCad 10 PCB")
    p_pcb.add_argument("target", type=Path, help="目标 .kicad_pcb 文件路径")
    p_pcb.add_argument("--allow-vip", action="store_true", help="允许极高密 BGA 板存在盘中孔 (Via-in-Pad)")
    p_pcb.add_argument("--max-gnd-dist", type=float, default=1.8, help="接地 SMD 焊盘到同网地孔最大推荐距离(mm)，默认 1.8")

    p_ver = sub.add_parser("verify", help="原理图 <-> PCB 跨端焊盘级连通等价性与装配标志核验")
    p_ver.add_argument("sch", type=Path, help="目标 .kicad_sch 文件路径")
    p_ver.add_argument("pcb", type=Path, help="目标 .kicad_pcb 文件路径")
    p_ver.add_argument("--strict", action="store_true", help="严格模式：任意 Warning (值/DNP/BOM/封装库漂移) 也阻断返回非零")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.mode == "verify":
        sch_path = args.sch.resolve()
        pcb_path = args.pcb.resolve()
        if not sch_path.exists() or not pcb_path.exists():
            print(f"文件不存在: sch={sch_path}, pcb={pcb_path}")
            return 1
        return verify_sch_pcb(sch_path, pcb_path, strict=args.strict)

    target: Path = args.target.resolve()
    if not target.exists():
        print(f"文件不存在: {target}")
        return 1
    if args.mode == "sym":
        return check_symbol_library(target)
    if args.mode == "sch":
        diff_net = args.diff_net.resolve() if args.diff_net else None
        if diff_net and not diff_net.exists():
            print(f"参考网表文件不存在: {diff_net}")
            return 1
        return check_schematic(target, diff_net=diff_net, allow_vert_text=args.allow_vert_text)
    return check_pcb(target, allow_vip=args.allow_vip, max_gnd_dist=args.max_gnd_dist)


if __name__ == "__main__":
    raise SystemExit(main())
