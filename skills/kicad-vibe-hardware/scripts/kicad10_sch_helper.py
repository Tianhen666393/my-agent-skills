"""
KiCad 10 原理图自动化构建与标准后处理基建模块。
将每次画图重复手敲的 2.54 mm 网格器、lr_pins/tb_pins 防自短路坐标排序、KiCad 10 版本头升级、
private 属性安全剥离、LCSC 顶层 (hide yes) 注入及 0°/90°/180°/270° 全角度位号水平外置固化为单一模块。

既可在项目生成脚本中 import 使用，也可直接命令行对既有 .kicad_sch 执行后处理清洗：
  uv run python scripts/kicad10_sch_helper.py <xxx.kicad_sch>
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

sys.stdout.reconfigure(encoding="utf-8")

GRID_MM = 2.54  # 100 mil 标准原理图电气网格


def find_kicad_lock_files(target_path: Path) -> list[Path]:
    """检测目标文件同目录是否存在 KiCad GUI 持锁文件 (~<name>.lck)，防止外写与 GUI 内存保存冲突。"""
    target = target_path.resolve()
    parent = target.parent
    if not parent.exists():
        return []
    candidates = {
        parent / f"~{target.name}.lck",
        parent / f"~{target.stem}.kicad_pro.lck",
        parent / f"~{target.stem}.kicad_sch.lck",
        parent / f"~{target.stem}.kicad_pcb.lck",
    }
    return sorted(p for p in candidates if p.exists())


def assert_not_kicad_locked(target_path: Path, allow_open: bool = False) -> None:
    """外部写盘前的 GUI 持锁护栏：KiCad GUI 打开时会持锁并在退出/保存时覆盖外部修改。"""
    locks = find_kicad_lock_files(target_path)
    if not locks:
        return
    names = ", ".join(p.name for p in locks)
    if not allow_open:
        raise RuntimeError(
            f"TARGET_LOCKED: 检测到 KiCad GUI 锁文件 ({names})。"
            "请先关闭 KiCad 再写入，或显式传 allow_open=True / --allow-open 并在写入后于 KiCad 执行 File > Revert。"
        )
    print(
        f"[WARN-LOCK] 已按 --allow-open 放行写入，但检测到 KiCad 锁文件 ({names})；"
        "完成后请务必在 KiCad 中执行 File > Revert，切勿直接 Ctrl+S 覆盖。"
    )


def ensure_kicad_symbol_env() -> None:
    """自动探测并注入 KICAD_SYMBOL_DIR，防止 kicad-sch-api 找不到 KiCad 10 官方符号库。"""
    if os.environ.get("KICAD_SYMBOL_DIR"):
        return
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "KiCad" / "10.0" / "share" / "kicad" / "symbols",
        Path(r"C:\Program Files\KiCad\10.0\share\kicad\symbols"),
    ]
    for c in candidates:
        if c.exists():
            os.environ["KICAD_SYMBOL_DIR"] = str(c)
            return


def g(n: float) -> float:
    return round(n * GRID_MM, 4)


class SchBuilder:
    """面向 kicad-sch-api 的高可读性网格原理图构建器。"""

    def __init__(self, sch: Any) -> None:
        self.sch = sch

    def add_part(
        self,
        lib_id: str,
        ref: str,
        value: str,
        gx: float,
        gy: float,
        footprint: str = "",
        rotation: float = 0.0,
        lcsc: str = "",
        **extra_props: str,
    ) -> Any:
        props = dict(extra_props)
        if lcsc:
            props["LCSC"] = lcsc
        return self.sch.components.add(
            lib_id,
            ref,
            value,
            position=(g(gx), g(gy)),
            footprint=footprint or None,
            rotation=rotation,
            **props,
        )

    def pin(self, ref: str, pin_num: str) -> tuple[float, float]:
        p = self.sch.get_component_pin_position(ref, pin_num)
        if p is None:
            raise ValueError(f"找不到器件引脚坐标: {ref}.{pin_num}")
        return (round(float(p.x), 4), round(float(p.y), 4))

    def lr_pins(self, ref: str) -> tuple[tuple[float, float], tuple[float, float]]:
        """按真实世界 X 坐标返回 (左脚, 右脚)，彻底杜绝横向 2 脚器件旋转后导线穿体自短路。"""
        p1, p2 = self.pin(ref, "1"), self.pin(ref, "2")
        return (p1, p2) if p1[0] <= p2[0] else (p2, p1)

    def tb_pins(self, ref: str) -> tuple[tuple[float, float], tuple[float, float]]:
        """按真实世界 Y 坐标返回 (上脚, 下脚)，彻底杜绝竖向 2 脚器件旋转后导线穿体自短路。"""
        p1, p2 = self.pin(ref, "1"), self.pin(ref, "2")
        return (p1, p2) if p1[1] <= p2[1] else (p2, p1)

    def wire(self, p1: tuple[float, float], p2: tuple[float, float]) -> None:
        if p1 != p2:
            self.sch.add_wire(p1, p2)

    def wire_ortho(self, p1: tuple[float, float], p2: tuple[float, float], hv: bool = True) -> None:
        """用正交折线连接两点（hv=True 先横后竖，hv=False 先竖后横）。"""
        if p1[0] == p2[0] or p1[1] == p2[1]:
            self.wire(p1, p2)
            return
        corner = (p2[0], p1[1]) if hv else (p1[0], p2[1])
        self.wire(p1, corner)
        self.wire(corner, p2)


def _strip_private_properties(txt: str) -> str:
    """用括号深度匹配剥离 kicad-sch-api 0.5.6 错误序列化的 (property \"private\" ...) 块。"""
    pattern = re.compile(r'\(property\s+"?private"?\b')
    out: list[str] = []
    pos = 0
    while True:
        m = pattern.search(txt, pos)
        if not m:
            out.append(txt[pos:])
            break
        start = m.start()
        out.append(txt[pos:start])
        depth = 0
        in_quote = False
        esc = False
        end = start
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
                    end = i + 1
                    break
        # 顺带吸收紧随其后的单个换行空白，保持缩进整洁
        while end < len(txt) and txt[end] in " \t":
            end += 1
        if end < len(txt) and txt[end] == "\n":
            end += 1
        pos = end
    return "".join(out)


def _reposition_two_pin_texts(full_txt: str) -> str:
    """遍历实例化符号，将中小 2 脚器件的 Reference / Value 统一外移并校准叠加角确保 100% 水平显示。"""
    sym_pat = re.compile(r'\n[ \t]+\(symbol\s*\n[ \t]+\(lib_id\s+"([^"]+)"\)')
    out_parts: list[str] = []
    pos = 0
    for m in sym_pat.finditer(full_txt):
        start = m.start() + 1  # 跳过前导 \n，指向缩进与 (symbol
        open_idx = full_txt.find("(", start)
        depth = 0
        in_quote = False
        esc = False
        end = open_idx + 1
        for i in range(open_idx, len(full_txt)):
            ch = full_txt[i]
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
                    end = i + 1
                    break
        block = full_txt[open_idx:end]
        at_m = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\)", block)
        ref_m = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', block)
        if at_m and ref_m:
            cx, cy, rot = float(at_m.group(1)), float(at_m.group(2)), float(at_m.group(3))
            ref = ref_m.group(1)
            norm_rot = int(round(rot)) % 360
            # KiCad 10 中属性角与符号旋转角叠加：要使世界角度为 0°/180° 水平，90°/270° 符号的属性角须设为 90
            horiz_ang = 90 if norm_rot in (90, 270) else 0
            new_ref_at = new_val_at = None

            if re.match(r"^(R|L|FB|F|C)\d+$", ref):
                if norm_rot in (90, 270):  # 横躺放置：位号在上方，值在下方
                    new_ref_at = f"(at {cx:.2f} {cy - 2.6:.2f} {horiz_ang})"
                    new_val_at = f"(at {cx:.2f} {cy + 2.8:.2f} {horiz_ang})"
                else:  # 竖直放置：位号与值并排移至右侧
                    new_ref_at = f"(at {cx + 2.8:.2f} {cy - 1.1:.2f} {horiz_ang})"
                    new_val_at = f"(at {cx + 2.8:.2f} {cy + 1.1:.2f} {horiz_ang})"
            elif re.match(r"^(D|LED|TVS)\d+$", ref):
                # Device:LED / D 默认 0° 为横躺，90°/270° 为竖放
                if norm_rot in (0, 180):
                    new_ref_at = f"(at {cx:.2f} {cy - 2.6:.2f} {horiz_ang})"
                    new_val_at = f"(at {cx:.2f} {cy + 2.8:.2f} {horiz_ang})"
                else:
                    new_ref_at = f"(at {cx + 3.0:.2f} {cy - 1.1:.2f} {horiz_ang})"
                    new_val_at = f"(at {cx + 3.0:.2f} {cy + 1.1:.2f} {horiz_ang})"

            if new_ref_at and new_val_at:
                block = re.sub(
                    r'(\(property\s+"Reference"\s+"[^"]+"\s*\n\s*)\(at\s+[^\)]+\)',
                    rf"\1{new_ref_at}",
                    block,
                    count=1,
                )
                block = re.sub(
                    r'(\(property\s+"Value"\s+"[^"]+"\s*\n\s*)\(at\s+[^\)]+\)',
                    rf"\1{new_val_at}",
                    block,
                    count=1,
                )
            elif norm_rot in (90, 270):
                # 对旋转 90°/270° 的多脚 IC / 连接器，保留原有位置但校准叠加角至 90°，防止文字变竖排
                for pname in ("Reference", "Value"):
                    block = re.sub(
                        rf'(\(property\s+"{pname}"\s+"[^"]*"\s*\n\s*\(at\s+[-\d.]+\s+[-\d.]+\s+)(?:0|180)(\))',
                        r"\g<1>90\2",
                        block,
                        count=1,
                    )
        out_parts.append(full_txt[pos:open_idx])
        out_parts.append(block)
        pos = end
    out_parts.append(full_txt[pos:])
    return "".join(out_parts)


def postprocess_kicad10_sch(
    sch_path: Path,
    reposition_texts: bool = True,
    init_pro: bool = True,
    allow_open: bool = False,
) -> Path:
    """对保存后的 .kicad_sch 执行幂等 KiCad 10 兼容性与版面洁癖后处理。"""
    assert_not_kicad_locked(sch_path, allow_open=allow_open)
    txt = sch_path.read_text(encoding="utf-8")

    # 1. 升级 KiCad 10 文件头版本
    txt = re.sub(r"\(version\s+20250114\)", "(version 20251024)", txt, count=1)
    txt = re.sub(r'\(generator_version\s+"9\.0"\)', '(generator_version "10.0")', txt, count=1)

    # 2. 安全剥离损坏的 private 属性子块
    txt = _strip_private_properties(txt)

    # 3. 幂等为 LCSC 属性顶层注入 (hide yes)，防止满图飘紫字压导线
    def _hide_lcsc(m: re.Match[str]) -> str:
        seg = m.group(0)
        if "(hide yes)" in seg:
            return seg
        return m.group(1) + "\t\t\t(hide yes)\n"

    txt = re.sub(
        r'(\(property\s+"LCSC"\s+"[^"]*"\s*\n\s*\(at\s+[^\n]+\)\s*\n)(?:\s*\(hide\s+yes\)\s*\n)?',
        _hide_lcsc,
        txt,
    )

    # 4. 外移并水平化中小 2 脚器件的 Reference / Value
    if reposition_texts:
        txt = _reposition_two_pin_texts(txt)

    sch_path.write_text(txt, encoding="utf-8")

    # 5. 若同目录尚无 .kicad_pro，自动初始化最小工程文件
    if init_pro:
        pro_path = sch_path.with_suffix(".kicad_pro")
        if not pro_path.exists():
            uuid_m = re.search(r'\(uuid\s+"?([0-9a-fA-F-]{36})"?\)', txt)
            root_uuid = uuid_m.group(1) if uuid_m else ""
            pro_data = {
                "board": {"design_settings": {"rules": {}}},
                "meta": {"filename": pro_path.name, "version": 1},
                "net_settings": {"classes": [{"name": "Default"}]},
                "schematic": {"drawing": {}, "meta": {"version": 1}},
                "sheets": [[root_uuid, "Root"]] if root_uuid else [],
            }
            pro_path.write_text(json.dumps(pro_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return sch_path


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="KiCad 10 原理图标准后处理清洗工具")
    parser.add_argument("target", type=Path, help="目标 .kicad_sch 文件路径")
    parser.add_argument("--no-reposition", action="store_true", help="跳过 2 脚器件位号/值外移")
    parser.add_argument("--allow-open", action="store_true", help="允许在 KiCad GUI 打开持锁时强制写入（写后须 File > Revert）")
    args = parser.parse_args()
    target = args.target.resolve()
    if not target.exists():
        print(f"文件不存在: {target}")
        raise SystemExit(1)
    try:
        postprocess_kicad10_sch(target, reposition_texts=not args.no_reposition, allow_open=args.allow_open)
    except RuntimeError as exc:
        print(f"[FAIL] {exc}")
        raise SystemExit(6)
    print(f"已完成 KiCad 10 原理图标准后处理: {target}")
