---
name: excel-template-fill
description: 当用户提供已有 Excel 表格或样表（.xlsx/.xls），要求参照原表样式填写、新增或生成对比表格时触发，强制保持原表零格式改动。仅讨论或引用时不执行；跨平台商品比价采购填表改用 bom-procurement-check。
---

# Excel 样表原格式保护规范

基于用户提供的已有表格或样表填写、更新或派生新表格时，必须严格遵守“零格式改动”原则。

## 核心铁律

1. **直接复用母版**：必须直接加载原样表文件作为底板（派生新表时另存为新文件名，严禁覆盖原样表）。
2. **仅改值与超链接**：只允许修改目标单元格的 `.value` 和 `.hyperlink`。
3. **严禁修改任何样式与布局**：
   - 禁止改动 `column_dimensions`（列宽）与 `row_dimensions`（行高）
   - 禁止改动 `font`（字体、字号、加粗、颜色、下划线——包含超链接单元格，保持样表原本字体外观）
   - 禁止改动 `alignment`（水平/垂直对齐、自动换行 `wrap_text`）
   - 禁止改动 `border`（边框）、`fill`（填充色）、`number_format`（数字/货币格式）及 `merged_cells`（合并单元格）
4. **保持原表字段风格**：填写内容的详略程度与原样表对应列宽匹配（例如原表窄列如“用途”仅放简短分类词，详细对比说明改在对话回复中给出，不撑破原表排版）。

## 写后必检（0 差异校验）

保存输出 `.xlsx` 后，必须用 Python 对比原样表与输出文件：
- 校验 `column_dimensions`、`row_dimensions`、`merged_cells` 完全一致。
- 校验涉及区域内所有单元格的 `(font.name, font.size, font.bold, font.underline, alignment.horizontal, alignment.vertical, alignment.wrap_text, number_format)` 差异数为 `0`。
