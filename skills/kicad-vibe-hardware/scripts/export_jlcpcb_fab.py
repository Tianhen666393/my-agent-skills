"""
一键导出嘉立创（JLCPCB）打板与 SMT 贴片生产文件包：
1. 调用 kicad-cli 导出 2 层 / 4 层 Gerber + Excellon 钻孔（含槽孔与孔表），自动打包为 <工程名>_JLCPCB_Gerber.zip；
2. 导出嘉立创 SMT 标准格式贴片坐标文件 <工程名>_JLCPCB_CPL.csv（Designator, Mid X, Mid Y, Layer, Rotation）；
3. 若提供对应 .kicad_sch，自动解析并按 Value + Footprint + LCSC 合并导出 <工程名>_JLCPCB_BOM.csv。

用法:
  uv run python scripts/export_jlcpcb_fab.py <xxx.kicad_pcb> [--sch <xxx.kicad_sch>] [--out-dir <fab_jlcpcb>]
"""

from __future__ import annotations

import argparse
import csv
import re
import subprocess
import sys
import zipfile
from collections import defaultdict
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

from kicad_gate_check import extract_balanced_blocks, find_kicad_cli


def detect_copper_layers(pcb_path: Path) -> list[str]:
    txt = pcb_path.read_text(encoding="utf-8", errors="replace")
    has_in1 = '"In1.Cu"' in txt
    has_in2 = '"In2.Cu"' in txt
    if has_in1 and has_in2:
        return ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    return ["F.Cu", "B.Cu"]


def export_gerber_and_drill_zip(cli: Path, pcb_path: Path, out_dir: Path) -> Path:
    gerber_dir = out_dir / "gerber_raw"
    gerber_dir.mkdir(parents=True, exist_ok=True)
    cu_layers = detect_copper_layers(pcb_path)
    layers = ",".join(cu_layers + ["F.Paste", "B.Paste", "F.SilkS", "B.SilkS", "F.Mask", "B.Mask", "Edge.Cuts"])

    subprocess.run(
        [
            str(cli),
            "pcb",
            "export",
            "gerbers",
            "--output",
            str(gerber_dir) + "/",
            "--layers",
            layers,
            "--no-x2",
            "--subtract-soldermask",
            str(pcb_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        [
            str(cli),
            "pcb",
            "export",
            "drill",
            "--output",
            str(gerber_dir) + "/",
            "--format",
            "excellon",
            "--drill-origin",
            "absolute",
            "--excellon-zeros-format",
            "decimal",
            "--excellon-units",
            "mm",
            "--excellon-separate-th",
            str(pcb_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    zip_path = out_dir / f"{pcb_path.stem}_JLCPCB_Gerber.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(gerber_dir.iterdir()):
            if f.is_file() and f.suffix.lower() not in (".zip", ".json"):
                zf.write(f, arcname=f.name)
    return zip_path


def export_jlcpcb_cpl(cli: Path, pcb_path: Path, out_dir: Path) -> Path:
    raw_pos = out_dir / f"{pcb_path.stem}_raw_pos.csv"
    subprocess.run(
        [
            str(cli),
            "pcb",
            "export",
            "pos",
            "--format",
            "csv",
            "--units",
            "mm",
            "--side",
            "both",
            "--output",
            str(raw_pos),
            str(pcb_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    cpl_path = out_dir / f"{pcb_path.stem}_JLCPCB_CPL.csv"
    rows_out: list[list[str]] = []
    with raw_pos.open("r", encoding="utf-8", errors="replace", newline="") as fin:
        reader = csv.DictReader(fin)
        for row in reader:
            ref = (row.get("Ref") or "").strip()
            if not ref or ref.startswith(("MH", "TP", "H")):
                continue
            side_raw = (row.get("Side") or "top").strip().lower()
            layer_label = "Bottom" if "bot" in side_raw else "Top"
            px = float(row.get("PosX") or 0.0)
            py = float(row.get("PosY") or 0.0)
            rot = float(row.get("Rot") or 0.0) % 360.0
            rows_out.append([ref, f"{px:.4f}mm", f"{py:.4f}mm", layer_label, f"{rot:.1f}"])

    with cpl_path.open("w", encoding="utf-8-sig", newline="") as fout:
        writer = csv.writer(fout)
        writer.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        writer.writerows(rows_out)

    raw_pos.unlink(missing_ok=True)
    return cpl_path


def export_jlcpcb_bom(sch_path: Path, out_dir: Path) -> Path:
    txt = sch_path.read_text(encoding="utf-8", errors="replace")
    grouped: dict[tuple[str, str, str], list[str]] = defaultdict(list)

    for blk in extract_balanced_blocks(txt, r'\n[ \t]+\(symbol\s*\n[ \t]+\(lib_id\s+"[^"]+"'):
        if "(in_bom no)" in blk:
            continue
        ref_m = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', blk)
        val_m = re.search(r'\(property\s+"Value"\s+"([^"]*)"', blk)
        fp_m = re.search(r'\(property\s+"Footprint"\s+"([^"]*)"', blk)
        lcsc_m = re.search(r'\(property\s+"LCSC"\s+"([^"]*)"', blk)
        if not ref_m:
            continue
        ref = ref_m.group(1).strip()
        if ref.startswith(("#", "MH", "TP")):
            continue
        val = (val_m.group(1) if val_m else "").strip()
        fp_full = (fp_m.group(1) if fp_m else "").strip()
        fp_short = fp_full.split(":", 1)[-1] if ":" in fp_full else fp_full
        lcsc = (lcsc_m.group(1) if lcsc_m else "").strip()
        grouped[(val, fp_short, lcsc)].append(ref)

    def _ref_key(r: str) -> tuple[str, int]:
        m = re.match(r"^([A-Za-z_]+)(\d+)$", r)
        return (m.group(1), int(m.group(2))) if m else (r, 0)

    bom_path = out_dir / f"{sch_path.stem}_JLCPCB_BOM.csv"
    with bom_path.open("w", encoding="utf-8-sig", newline="") as fout:
        writer = csv.writer(fout)
        writer.writerow(["Comment", "Designator", "Footprint", "JLCPCB Part #（optional）"])
        for (val, fp_short, lcsc), refs in sorted(grouped.items(), key=lambda kv: _ref_key(sorted(kv[1], key=_ref_key)[0])):
            sorted_refs = sorted(set(refs), key=_ref_key)
            writer.writerow([val, ",".join(sorted_refs), fp_short, lcsc])
    return bom_path


def main() -> int:
    parser = argparse.ArgumentParser(description="一键导出嘉立创 Gerber + 钻孔 ZIP / CPL / BOM")
    parser.add_argument("pcb", type=Path, help="目标 .kicad_pcb 文件路径")
    parser.add_argument("--sch", type=Path, default=None, help="可选：对应 .kicad_sch（默认自动查找同名文件）")
    parser.add_argument("--out-dir", type=Path, default=None, help="输出目录（默认 <pcb同级>/fab_jlcpcb）")
    args = parser.parse_args()

    pcb_path = args.pcb.resolve()
    if not pcb_path.exists():
        print(f"PCB 文件不存在: {pcb_path}")
        return 1

    sch_path = args.sch.resolve() if args.sch else pcb_path.with_suffix(".kicad_sch")
    out_dir = args.out_dir.resolve() if args.out_dir else (pcb_path.parent / "fab_jlcpcb")
    out_dir.mkdir(parents=True, exist_ok=True)

    cli = find_kicad_cli()
    zip_path = export_gerber_and_drill_zip(cli, pcb_path, out_dir)
    cpl_path = export_jlcpcb_cpl(cli, pcb_path, out_dir)
    print(f"[OK] 嘉立创 Gerber+钻孔包: {zip_path}")
    print(f"[OK] 嘉立创 SMT 坐标 CPL : {cpl_path}")

    if sch_path.exists():
        bom_path = export_jlcpcb_bom(sch_path, out_dir)
        print(f"[OK] 嘉立创 SMT 合并 BOM : {bom_path}")
    else:
        print("[提示] 未找到同名 .kicad_sch，已跳过 BOM 导出（可通过 --sch 指定）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
