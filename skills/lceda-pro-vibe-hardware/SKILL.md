---
name: lceda-pro-vibe-hardware
description: 嘉立创 EDA 专业版（JLCEDA Pro ≥ V4.1.70）官方原生 CLI (`lceda-pro`) 与 MCP 自动化硬件设计规范，覆盖连接用户已打开的桌面窗口、动态查询 `eda.*` 扩展 API 绘制或修改原理图与 PCB、重建覆铜与双端 DRC 验收，以及内置一键修复 KiCad 导入报错脚本（过孔内外径写反、原理图缺封装、PWR_FLAG 警告、覆铜间距）。当用户要求用 AI 连接嘉立创 EDA、在嘉立创 EDA 中画/改原理图或 PCB、修改嘉立创设计规则、排查嘉立创 DRC，或修复 KiCad 工程导入嘉立创后的报错时使用；仅讨论或引用触发词时不执行，KiCad 离线脚本绘制改用 kicad-vibe-hardware，前端架构选型改用 hardware-arch-design，纯比价采购改用 bom-procurement-check。
---

# 嘉立创 EDA 专业版自动化设计规范 (JLCEDA Pro Vibe Hardware)

本技能通过嘉立创 EDA 专业版桌面端自带的官方命令行桥接工具（`lceda-pro`）直接驱动运行中的编辑器，实现原理图/PCB 实时读写、规则修正、DRC 验收与 KiCad 导入后遗症一键自愈。

## 1. 环境与调用铁律（Windows 必读）

1. **前置核验**：要求桌面客户端 ≥ `V4.1.70`（本机默认位于 `D:\lceda-pro\lceda-pro.exe` 且已在 `PATH`）。网页版不支持本地桥接。
2. **PowerShell 防吞输出铁律**：`lceda-pro.exe` 为 GUI 子系统程序，在 Windows PowerShell 中直接执行 `$x = & lceda-pro ...` 会得到**空输出**。所有命令必须通过 **`cmd /c "lceda-pro ... 2>&1"`** 或管道 `| Out-String` 捕获 stdout。
3. **长脚本必须走 `--code-file`**：涉及多行 JS 或含引号/管道符的代码，严禁内联 `--code`（易触发 PowerShell 转义错误或 Windows 32 KB 命令行长度上限），一律写入临时 `.js` 文件并通过 `--code-file <正斜杠路径>` 执行。
4. **先探后用、严禁凭记忆猜 API**：官方扩展 API 随版本演进，写调用代码前必须先用 `lceda-pro doc api` 实时核实类名、方法名与入参结构。
5. **切页必须等待就绪**：每次调用 `eda.dmt_EditorControl.openDocument(uuid)` 切换原理图/PCB 标签页后，必须短暂等待（300~600 ms）再调用 `sch_*` / `pcb_*` 接口，否则会报 `DOCUMENT_NOT_ACTIVE`。

## 2. 标准探测与连接流程

```powershell
# 1. 探测本地桥接服务与客户端版本
cmd /c "lceda-pro doctor 2>&1"

# 2. 列出所有已打开的编辑器会话（含用户手动打开的 origin: "user" 窗口）
cmd /c "lceda-pro session list 2>&1"

# 3. 动态检索官方 API 文档（示例：查询规则、覆铜、器件接口）
cmd /c "lceda-pro doc api --search drc 2>&1"
cmd /c "lceda-pro doc api PCB_Drc overwriteCurrentRuleConfiguration 2>&1"
```

- 选中目标工程对应的 `sessionId`（不要误操作用户同时打开的其他无关工程窗口）。
- 仅关闭由 Agent 自己 `open` 出来的临时会话；用户自己打开的窗口（`origin: "user"`）严禁擅自 `session close` / `abort`。

## 3. 场景 A：一键修复 KiCad 导入嘉立创的遗留 Bug

当用户将 KiCad 工程（`.zip`）导入嘉立创 EDA 专业版并遇到“过孔尺寸报错”“原理图全部缺封装”“`PWR_FLAG` 短接警告”“铺铜到泪滴报错”时，直接调用本技能内置脚本（将 `<SESSION_ID>` 替换为 `session list` 查到的目标 ID）：

```powershell
cmd /c "lceda-pro invoke --session <SESSION_ID> --code-file <SKILL_DIR>/scripts/fix_kicad_import.js 2>&1"
```

脚本自动完成 5 项确定性修复并输出验收 JSON：
1. **换正过孔内外径规则**：修复嘉立创 KiCad 导入器把 `viaInnerdiameter*` 与 `viaOuterdiameter*` 填反的 Bug，校准为嘉立创免费四层板标准（内径 `0.30~6.30 mm` / 外径 `0.50~10.00 mm`）。
2. **清理 `PWR_FLAG`**：自动删除原理图中嘉立创不认识的 KiCad 虚拟电源标记。
3. **回写工程库封装**：按 PCB 元件位号 1:1 匹配已导入工程库的封装 UUID，检测无冲突后通过 `eda.lib_Device.modify` 批量回写至原理图器件库。
4. **全板重建覆铜**：调用 `eda.pcb_PrimitivePour.rebuildAllCopperRegions()` 消除加泪滴或改规则后的铜皮间距报错。
5. **逐引脚网表 Diff + 双端 DRC**：输出原理图 DRC、PCB DRC 与 `pinDiffCount`；若仅剩同型号器件的封装副本 UUID 差异，提示用户按 `Ctrl+S` 保存后在 UI 点击一次“导入更新”即可全绿归零。

## 4. 场景 B：直接在嘉立创 EDA 中绘制或修改原理图 / PCB

1. **选型优先用立创原厂库**：通过 `eda.lib_Device.getByLcscIds(['C...'])` 或 `searchByProperties({ supplierId: 'C...' })` 直接放置带完整符号、封装与 3D 模型的立创原厂器件，彻底避免跨软件转换损耗。
2. **修改前先读现网**：修改设计规则前必须先 `getCurrentRuleConfiguration()` 取全量对象并仅改目标字段再 `overwriteCurrentRuleConfiguration()`，严禁构造残缺配置覆写导致其他规则丢失。
3. **修改后强制双验收**：任何原理图/PCB 修改结束后，必须执行 `rebuildAllCopperRegions()`（若动了布线/泪滴/规则）并跑 `sch_Drc.check` / `pcb_Drc.checkDetailed`，实事求是汇报精确的 `totalCount` 与剩余条目。
4. **不替用户盲目覆盖保存**：重大批量修改后保留编辑器现场供用户目视复核，由用户确认后按 `Ctrl+S` 保存（或经用户明确授权再调用保存 API）。

## 5. 按需加载参考

- 遇到 CLI 报错、泪滴删除限制、规则字段细节，或需要配置 `lceda-pro --mcp stdio` 时，按需读取 `references/lceda-cli-pitfalls.md`。
- 本机官方文档原件随时可查：`D:\lceda-pro\docs\cli-for-ai.md`、`D:\lceda-pro\docs\easyeda-cli.md`、`D:\lceda-pro\docs\easyeda-format.md`。
