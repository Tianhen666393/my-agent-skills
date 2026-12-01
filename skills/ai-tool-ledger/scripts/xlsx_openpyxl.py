# /// script
# requires-python = ">=3.9"
# dependencies = ["openpyxl"]
# ///
"""openpyxl 后端：供 ai-tool-ledger/scripts/ledger.mjs 在缺少 @oai/artifact-tool 时读写 Excel 台账。"""

import json
import sys
from pathlib import Path

import openpyxl
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo


def _configure_stdio() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")


def cmd_read(xlsx_path: str) -> None:
    # data_only=False 保留原始公式字符串，便于检测工作表是否含公式
    wb = openpyxl.load_workbook(xlsx_path, data_only=False)
    sheets = []
    for name in wb.sheetnames:
        ws = wb[name]
        values = []
        has_formulas = False
        max_row = ws.max_row or 0
        max_col = ws.max_column or 0
        for r in range(1, max_row + 1):
            row_vals = []
            for c in range(1, max_col + 1):
                val = ws.cell(r, c).value
                if isinstance(val, str) and val.startswith("="):
                    has_formulas = True
                row_vals.append("" if val is None else val)
            values.append(row_vals)
        sheets.append({
            "name": name,
            "values": values,
            "hasFormulas": has_formulas,
        })
    wb.close()
    sys.stdout.write(json.dumps({"sheets": sheets}, ensure_ascii=False))


def cmd_write(xlsx_path: str) -> None:
    payload = json.loads(sys.stdin.read())
    date_str = payload["date"]
    names = payload["names"]
    headers = payload["headers"]
    fields = payload["fields"]
    records = payload["records"]

    wb = openpyxl.Workbook()
    # 移除默认空白页，按顺序重建
    default_ws = wb.active
    wb.remove(default_ws)

    widths = [30, 64, 36, 34, 12, 20, 80, 30, 48, 16, 90]
    base_font = Font(name="Microsoft YaHei", size=11)
    title_font = Font(name="Microsoft YaHei", size=16, bold=True, color="17365D")
    header_font = Font(name="Microsoft YaHei", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(fill_type="solid", start_color="17365D", end_color="17365D")
    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)

    warn_fill = PatternFill(fill_type="solid", start_color="FCE4D6", end_color="FCE4D6")
    warn_font = Font(name="Microsoft YaHei", size=11, color="9C0006")

    for idx, name in enumerate(names):
        ws = wb.create_sheet(title=name)
        ws.views.sheetView[0].showGridLines = False

        rows = [r for r in records if r.get("sheet") == name]
        end_row = max(4, len(rows) + 3)

        ws.merge_cells("A1:D1")
        ws["A1"] = f"{name}组件清单"

        ws.merge_cells("A2:D2")
        if rows:
            ws["A2"] = f"截至 {date_str}；{len(rows)} 条；共用表示单一真理源资产，各应用同步状态由对应 Agent 联合核验"
        else:
            ws["A2"] = f"截至 {date_str}；等待对应 agent 自检登记"

        for c_idx, h in enumerate(headers, start=1):
            ws.cell(3, c_idx, h)

        if rows:
            for r_offset, rec in enumerate(rows):
                r_num = 4 + r_offset
                for c_idx, field in enumerate(fields, start=1):
                    val = rec.get(field, "")
                    ws.cell(r_num, c_idx, "" if val is None else str(val))
        else:
            # 保留第 4 行空白以满足原生 Table 至少 1 行数据区域
            for c_idx in range(1, len(headers) + 1):
                ws.cell(4, c_idx, "")

        # 统一基础字体与对齐
        for r_num in range(1, end_row + 1):
            for c_idx in range(1, len(headers) + 1):
                cell = ws.cell(r_num, c_idx)
                cell.font = base_font
                cell.alignment = align_left

        ws.row_dimensions[1].height = 32
        ws["A1"].font = title_font
        ws.row_dimensions[2].height = 28

        ws.row_dimensions[3].height = 30
        for c_idx in range(1, len(headers) + 1):
            hcell = ws.cell(3, c_idx)
            hcell.font = header_font
            hcell.fill = header_fill
            hcell.alignment = align_center

        for r_num in range(4, end_row + 1):
            ws.row_dimensions[r_num].height = 42

        for c_idx, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(c_idx)].width = w

        table = Table(displayName=f"Ledger{idx}", ref=f"A3:K{end_row}")
        table.tableStyleInfo = TableStyleInfo(
            name="TableStyleLight9",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False,
        )
        ws.add_table(table)

        ws.freeze_panes = "A4"

        # 核实异常高亮：I4:I<end> 包含“不存在”
        rule = FormulaRule(
            formula=['ISNUMBER(SEARCH("不存在",I4))'],
            stopIfTrue=False,
            fill=warn_fill,
            font=warn_font,
        )
        ws.conditional_formatting.add(f"I4:I{end_row}", rule)

    Path(xlsx_path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(xlsx_path)
    wb.close()
    sys.stdout.write(json.dumps({"ok": True}, ensure_ascii=False))


def main() -> None:
    _configure_stdio()
    if len(sys.argv) < 3 or sys.argv[1] not in ("read", "write"):
        raise SystemExit("用法: xlsx_openpyxl.py <read|write> <xlsx_path>")
    action, target = sys.argv[1], sys.argv[2]
    if action == "read":
        cmd_read(target)
    else:
        cmd_write(target)


if __name__ == "__main__":
    main()
