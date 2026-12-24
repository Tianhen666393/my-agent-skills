"""
一键导出嘉立创（JLCPCB）打板与 SMT 贴片生产文件包，并内置 Gerber 包完整性与防旧版校核：
1. 调用 kicad-cli 导出 2 层 / 4 层 Gerber + Excellon 钻孔（含槽孔与孔表），自动打包为 <工程名>_JLCPCB_Gerber.zip；
2. 确定性核验 Gerber 包必备层齐全、铜层数匹配、Edge.Cuts Outline 尺寸与 .kicad_pcb 实测偏差 <= 1.0 mm（防导出旧版）以及钻孔落在板框内；
3. 导出嘉立创 SMT 标准格式贴片坐标文件 <工程名>_JLCPCB_CPL.csv（Designator, Mid X, Mid Y, Layer, Rotation）；
4. 若提供对应 .kicad_sch，自动解析并按 Value + Footprint + LCSC 合并导出 <工程名>_JLCPCB_BOM.csv（自动排除 in_bom no 与 dnp yes）。

用法:
  uv run python scripts/export_jlcpcb_fab.py <xxx.kicad_pcb> [--sch <xxx.kicad_sch>] [--out-dir <fab_jlcpcb>]
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
import zipfile
from collections import defaultdict
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

from kicad_gate_check import extract_balanced_blocks, find_kicad_cli, warn_if_kicad_locked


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
    verify_gerber_package(cli, pcb_path, gerber_dir, cu_layers)
    return zip_path


def _parse_gerber_bbox_mm(gbr_path: Path) -> tuple[float, float, float, float] | None:
    """解析 RS-274X Gerber 的格式声明与坐标极值，返回 (min_x, min_y, max_x, max_y) (mm)。"""
    txt = gbr_path.read_text(encoding="utf-8", errors="replace")
    fs_m = re.search(r"%FS[LT][AI]X(\d)(\d)Y(\d)(\d)\*%", txt)
    x_dec = int(fs_m.group(2)) if fs_m else 6
    y_dec = int(fs_m.group(4)) if fs_m else 6
    scale_unit = 25.4 if "%MOIN*%" in txt else 1.0
    x_scale = scale_unit / (10 ** x_dec)
    y_scale = scale_unit / (10 ** y_dec)

    cur_x: float | None = None
    cur_y: float | None = None
    xs: list[float] = []
    ys: list[float] = []
    for cmd in txt.split("*"):
        s = cmd.strip()
        if not s or s.startswith(("%", "G04")):
            continue
        if not re.search(r"D0[123]$", s):
            continue
        xm = re.search(r"X([+-]?\d+)", s)
        ym = re.search(r"Y([+-]?\d+)", s)
        if xm:
            cur_x = int(xm.group(1)) * x_scale
        if ym:
            cur_y = int(ym.group(1)) * y_scale
        if cur_x is not None and cur_y is not None:
            xs.append(cur_x)
            ys.append(cur_y)
    if not xs or not ys:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _parse_excellon_bbox_mm(drl_paths: list[Path]) -> tuple[float, float, float, float] | None:
    """解析十进制 mm 格式 Excellon 钻孔文件的全部孔位极值（仅处理显式小数点坐标，拒绝盲猜隐含小数）。"""
    xs: list[float] = []
    ys: list[float] = []
    for p in drl_paths:
        txt = p.read_text(encoding="utf-8", errors="replace")
        unit_scale = 25.4 if "INCH" in txt and "METRIC" not in txt else 1.0
        for line in txt.splitlines():
            s = line.strip()
            if not s or s.startswith((";", "T", "M", "G", "FMAT", "%")):
                continue
            m = re.match(r"^X([+-]?\d+\.\d+)Y([+-]?\d+\.\d+)", s)
            if m:
                xs.append(float(m.group(1)) * unit_scale)
                ys.append(float(m.group(2)) * unit_scale)
    if not xs or not ys:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _get_pcb_edge_size_mm(cli: Path, pcb_path: Path) -> tuple[float, float] | None:
    """使用 KiCad 内置 python.exe 读取 .kicad_pcb 的精确 Edge.Cuts 宽高 (mm)。"""
    kpy = cli.parent / "python.exe"
    if not kpy.exists():
        return None
    code = (
        "import json, sys, pcbnew; b = pcbnew.LoadBoard(sys.argv[1]); "
        "bb = b.GetBoardEdgesBoundingBox(); "
        "print(json.dumps([round(pcbnew.ToMM(bb.GetWidth()), 3), round(pcbnew.ToMM(bb.GetHeight()), 3)]))"
    )
    r = subprocess.run([str(kpy), "-c", code, str(pcb_path)], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip().startswith("[")]
    if not lines:
        return None
    w, h = json.loads(lines[-1])
    return (float(w), float(h))


def verify_gerber_package(cli: Path, pcb_path: Path, gerber_dir: Path, cu_layers: list[str]) -> None:
    """核对导出 Gerber 必备层完整性、Outline 外框防旧版偏差 (<=1.0 mm) 与钻孔不越出板框。"""
    files = [f for f in gerber_dir.iterdir() if f.is_file() and f.stat().st_size > 0]
    names = [f.name for f in files]

    required_tokens = [layer.replace(".", "_") for layer in cu_layers] + ["F_Mask", "B_Mask", "Edge_Cuts"]
    missing = [tok for tok in required_tokens if not any(tok in n for n in names)]
    drl_files = [f for f in files if f.suffix.lower() == ".drl"]
    if not drl_files:
        missing.append("Excellon(.drl)")
    if missing:
        raise RuntimeError(f"Gerber 生产包校验失败，缺少必需层/钻孔文件: {missing}")

    edge_files = [f for f in files if "Edge_Cuts" in f.name]
    gbr_bbox = _parse_gerber_bbox_mm(edge_files[0])
    if gbr_bbox is None:
        raise RuntimeError(f"Gerber 生产包校验失败：无法从 {edge_files[0].name} 解析板框坐标")

    gbr_w = gbr_bbox[2] - gbr_bbox[0]
    gbr_h = gbr_bbox[3] - gbr_bbox[1]
    pcb_wh = _get_pcb_edge_size_mm(cli, pcb_path)
    if pcb_wh is not None:
        dw, dh = abs(gbr_w - pcb_wh[0]), abs(gbr_h - pcb_wh[1])
        if dw > 1.0 or dh > 1.0:
            raise RuntimeError(
                f"Gerber 生产包校验失败（疑似旧版/单位错乱）：Edge_Cuts Gerber={gbr_w:.2f}×{gbr_h:.2f} mm "
                f"vs PCB={pcb_wh[0]:.2f}×{pcb_wh[1]:.2f} mm (偏差 {dw:.2f}/{dh:.2f} mm > 1.0 mm)"
            )
        print(f"[PASS] Gerber 包自检通过: {len(cu_layers)} 铜层齐全 | 板框 {gbr_w:.2f}×{gbr_h:.2f} mm (误差 {max(dw, dh):.3f} mm)")
    else:
        print(f"[PASS] Gerber 包自检通过: {len(cu_layers)} 铜层齐全 | 板框 {gbr_w:.2f}×{gbr_h:.2f} mm")

    drl_bbox = _parse_excellon_bbox_mm(drl_files)
    if drl_bbox is not None:
        tol = 0.5
        if (
            drl_bbox[0] < gbr_bbox[0] - tol
            or drl_bbox[2] > gbr_bbox[2] + tol
            or drl_bbox[1] < gbr_bbox[1] - tol
            or drl_bbox[3] > gbr_bbox[3] + tol
        ):
            raise RuntimeError(
                f"Gerber 钻孔越界校验失败：钻孔包围盒 {drl_bbox} 超出板框 {gbr_bbox}（请核对钻孔原点与板框原点）"
            )
        print(f"[PASS] Excellon 钻孔配准通过: {len(drl_files)} 个钻孔文件全部落在板框范围内")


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
    skipped_dnp: list[str] = []

    for blk in extract_balanced_blocks(txt, r'\n[ \t]+\(symbol\s*\n[ \t]+\(lib_id\s+"[^"]+"'):
        ref_m = re.search(r'\(property\s+"Reference"\s+"([^"]+)"', blk)
        if "(dnp yes)" in blk:
            if ref_m:
                skipped_dnp.append(ref_m.group(1).strip())
            continue
        if "(in_bom no)" in blk:
            continue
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

    if skipped_dnp:
        print(f"[INFO] BOM 已自动排除 DNP 不焊器件 ({len(skipped_dnp)} 颗): {', '.join(sorted(skipped_dnp))}")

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
    warn_if_kicad_locked(pcb_path)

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
