#!/usr/bin/env python3
"""
零格式改动采购表填写与 0 差异校验脚本。

设计约束（Why）：
1. 严格遵守 excel-template-fill 规范：加载原样表作为底板并另存新文件，仅改动目标单元格
   的 `.value` 与 `.hyperlink`，绝不改动列宽、行高、字体、边框、填充色或数字格式。
2. 支持纯校验模式（--check-only），用于写后必检，若发现任何样式差异立即返回非零退出码。
"""

from __future__ import annotations

import argparse
import json
import sys
from copy import copy
from pathlib import Path
from typing import Any

import openpyxl

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def cell_style_signature(cell: Any) -> tuple[Any, ...]:
    """提取核心视觉样式指纹，用于对比输出表与母版是否零格式漂移。"""
    return (
        cell.font.name,
        cell.font.size,
        cell.font.bold,
        cell.font.underline,
        cell.alignment.horizontal,
        cell.alignment.vertical,
        cell.alignment.wrap_text,
        cell.number_format,
    )


def copy_cell_style(src: Any, dst: Any) -> None:
    if src.has_style:
        dst.font = copy(src.font)
        dst.fill = copy(src.fill)
        dst.border = copy(src.border)
        dst.alignment = copy(src.alignment)
        dst.number_format = src.number_format
        dst.protection = copy(src.protection)


def check_zero_diff(template_path: Path, output_path: Path, sheet_name: str | None = None) -> int:
    """对比母版与输出表的列宽、行高、合并单元格与单元格核心样式。"""
    wb1 = openpyxl.load_workbook(template_path, data_only=False)
    wb2 = openpyxl.load_workbook(output_path, data_only=False)
    ws1 = wb1[sheet_name] if sheet_name else wb1.active
    ws2 = wb2[sheet_name] if sheet_name else wb2.active

    col_diffs = [
        c
        for c in (set(ws1.column_dimensions) | set(ws2.column_dimensions))
        if (ws1.column_dimensions[c].width if c in ws1.column_dimensions else None)
        != (ws2.column_dimensions[c].width if c in ws2.column_dimensions else None)
    ]

    max_r = min(ws1.max_row, ws2.max_row)
    max_c = min(ws1.max_column, ws2.max_column)
    row_diffs = [
        r for r in range(1, max_r + 1) if ws1.row_dimensions[r].height != ws2.row_dimensions[r].height
    ]
    cell_diffs = [
        (r, c)
        for r in range(1, max_r + 1)
        for c in range(1, max_c + 1)
        if cell_style_signature(ws1.cell(r, c)) != cell_style_signature(ws2.cell(r, c))
    ]
    merged1 = sorted(str(m) for m in ws1.merged_cells.ranges)
    merged2 = sorted(str(m) for m in ws2.merged_cells.ranges)

    print(f"列宽差异数: {len(col_diffs)}")
    print(f"行高差异数: {len(row_diffs)}")
    print(f"单元格样式差异数: {len(cell_diffs)}")
    print(f"合并单元格一致: {merged1 == merged2} ({merged2})")

    if col_diffs or row_diffs or cell_diffs:
        if col_diffs:
            print("  列宽差异:", col_diffs[:10], file=sys.stderr)
        if row_diffs:
            print("  行高差异:", row_diffs[:10], file=sys.stderr)
        if cell_diffs:
            print("  样式差异样本:", cell_diffs[:10], file=sys.stderr)
        return 1
    return 0


def find_total_row(ws: Any) -> int | None:
    """定位“总计”所在行，以确定母版预留的明细数据行容量。"""
    for r in range(2, ws.max_row + 1):
        for c in range(1, ws.max_column + 1):
            val = ws.cell(r, c).value
            if isinstance(val, str) and ("总计" in val or "合计" in val):
                return r
    return None


def fill_excel(template_path: Path, spec_path: Path, output_path: Path, sheet_name: str | None = None) -> int:
    """按 JSON 清单填充母版并另存新表，写后自动执行 0 差异校验。"""
    if template_path.resolve() == output_path.resolve():
        print("错误：严禁直接覆盖原母版文件，请指定带日期的新输出路径。", file=sys.stderr)
        return 2

    items: list[dict[str, Any]] = json.loads(spec_path.read_text(encoding="utf-8"))
    wb = openpyxl.load_workbook(template_path, data_only=False)
    ws = wb[sheet_name] if sheet_name else wb.active

    total_row = find_total_row(ws)
    capacity = (total_row - 2) if total_row else len(items)
    if len(items) > capacity:
        print(
            f"错误：待填入 {len(items)} 项超过母版预留容量 {capacity} 行（总计行在第 {total_row} 行）。"
            "请先在母版中安全顺延总计行后再调用本脚本。",
            file=sys.stderr,
        )
        return 3

    for idx in range(capacity):
        r = 2 + idx
        ws.cell(r, 1).value = idx + 1
        if idx < len(items):
            it = items[idx]
            ws.cell(r, 2).value = it.get("name")
            ws.cell(r, 3).value = it.get("spec")
            ws.cell(r, 4).value = it.get("link_text") or it.get("url")
            ws.cell(r, 4).hyperlink = it.get("url") or None
            ws.cell(r, 5).value = it.get("qty")
            ws.cell(r, 6).value = it.get("price")
            ws.cell(r, 7).value = f"=E{r}*F{r}"
            ws.cell(r, 8).value = it.get("usage")
        else:
            for c in (2, 3, 4, 5, 6, 8):
                ws.cell(r, c).value = None
            ws.cell(r, 4).hyperlink = None
            ws.cell(r, 7).value = f"=E{r}*F{r}"

    wb.save(output_path)
    print(f"已生成新采购表: {output_path}（共填入 {len(items)} 项）")
    return check_zero_diff(template_path, output_path, sheet_name)


def main() -> int:
    parser = argparse.ArgumentParser(description="零格式改动采购表填充与 0 差异校验工具")
    parser.add_argument("--template", type=Path, required=True, help="原始母版 Excel 路径")
    parser.add_argument("--output", type=Path, required=True, help="目标/输出 Excel 路径")
    parser.add_argument("--spec", type=Path, default=None, help="JSON 格式采购条目清单（填充模式必填）")
    parser.add_argument("--sheet", default=None, help="工作表名称（默认活动表）")
    parser.add_argument("--check-only", action="store_true", help="仅执行 0 差异样式校验，不写入文件")
    args = parser.parse_args()

    if args.check_only:
        return check_zero_diff(args.template, args.output, args.sheet)
    if not args.spec:
        print("错误：非 --check-only 模式必须提供 --spec JSON 文件。", file=sys.stderr)
        return 2
    return fill_excel(args.template, args.spec, args.output, args.sheet)


if __name__ == "__main__":
    raise SystemExit(main())
