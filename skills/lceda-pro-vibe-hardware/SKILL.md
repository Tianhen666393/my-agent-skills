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
6. **半离线双轨提醒（开工/改板前必提）**：在开始绘制新板或修改既有嘉立创工程前，主动提醒用户优先使用桌面客户端**半离线模式**，并将工程实体（`.eprj3`）保存至项目本地目录（如 `current/03_design/eda/`）——**画图/改图/覆铜/原生 DRC 走 `lceda-pro` CLI 实时桥接，深度审板机检、Git 追踪与版本封存走本地实体文件**，兼顾联网查立创商城真实库/3D 模型与本地完全可控，避免全在线模式无本地实体文件及云端团队权限锁。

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

0. **适用规模与黄金流水线分工**：本技能最擅长**接管已有嘉立创工程做精准增量修改、规则/DRC 修复、KiCad 导入自愈以及中小规模（数十颗器件内）原生绘制**；若为百颗器件以上的多层复杂板从零全自动生成，优先采用 **`kicad-vibe-hardware`（离线精确坐标 + 确定性 Courtyard/网表/DRC 门禁）→ 导入嘉立创 → 执行 `scripts/fix_kicad_import.js` 一键自愈** 的组合流水线，严禁在未做逐器件封装包围盒与防串线校验前用启发式脚本盲生成百颗级原生板。
1. **复用通用硬件工程底线**：立项选型、Datasheet 约束、个人库规范（如实验室 4P 2.54 mm `C7429634` 受电/供电镜像引脚）、嘉立创 4 层工艺与 `PCB_工艺与叠层参数表.md` 必交付文档等通用规范，直接沿用 `kicad-vibe-hardware`（及其 `references/personal-libs-index.md`），无需重复造轮子。其中三项高频 PCB 工艺与版面规范在原生嘉立创绘图中同样默认强制执行：
   - **专属丝印字体与字号**：纯英文/接口引脚丝印用 **`Times New Roman`**，中文及中英混排说明用 **`KaiTi`（楷体）**；**若用户未另行指定，外加丝印一律默认与位号同尺寸（字高 `45 mil` / 线宽 `6 mil`）**；
   - **排针/接口引脚带框丝印直接写入封装**：给排针标注引脚丝印时，必须用与该排针原丝印外框**等宽**的顶层丝印框（如原框 `10 mil` 则格子框也用 `10 mil`）包裹每个引脚，**一格一字严格居中（`pcb_PrimitiveString` 对齐枚举必须传 `alignMode = 5` `CENTER`，切勿用 `2` `LEFT_MIDDLE`）**，相邻引脚若电气网络相同（如连续 `GND` / `VCC`）则**合并共用一个框**；且整套丝印框与文字必须**直接写入该排针的 PCB 封装本体**（移动器件时不散乱；若器件已在 PCB 上生成板内实例封装，须直接通过 `lib_Footprint.openInEditor(comp.getState_Footprint().uuid, libUuid)` 修改其板内实例 `<pcbUuid>_<compId>` 并保存，确保画布立刻生效）；
   - **边框围栏地孔**：沿四边距板边 **`1.0 mm`** 环绕打一圈 `GND` 缝合过孔（自动避让圆角、丝印、焊盘与走线，禁止压字）；
   - **铺铜连接工艺**：焊盘/过孔与覆铜的连接方式（直连 `connectMode = 1` vs 十字发散 `connectMode = 0`，以及十字热焊盘的线宽、间距与角度）属于 PCB 工艺项，须按焊接散热/大电流需求在规则中明确设定并记录至工艺参数表。
2. **选型优先用立创原厂库**：通过 `eda.lib_Device.getByLcscIds(['C...'])` 或 `searchByProperties({ supplierId: 'C...' })` 直接放置带完整符号、封装与 3D 模型的立创原厂器件，并在放置前通过 `getAllPinsByPrimitiveId` 实测核对多脚/极性器件的真实引脚编号（绝不凭记忆套用 KiCad 编号）。
3. **原理图可读性铁律（严禁全标签敷衍与超图框）**：
   - 绘制前必须先将图框切换为 **A3 / A2**（确保全部图元严格落在图框内部，零 `网络图元超出图框外` 警告）；
   - 同功能区内的串联通路与局部并联阻容必须使用**物理导线直连**，仅在跨功能区总线上使用网络标签，严禁每个引脚都只拉短线挂标签；
   - 悬空未连接引脚（NC）必须正确处理，避免产生单端网络警告。
4. **PCB 布局与布线硬红线（严禁未经确认定板框、严禁盲抄坐标与走直角）**：
   - **PCB 动手前必问清单**：画板框与布局前，必须先向用户确认 **板框长宽尺寸、叠层结构（`JLC04161H-7628` 常规大间距优先 vs `JLC04161H-3313` 高密/USB 差分）、是否需要定位孔（M2/M3 及位置）** 与特殊排针孔径/接口朝向，严禁自行拍板；
   - **修改通孔钻孔必带外径**：调用 `pcb_PrimitivePad.modify` 改通孔焊盘 `hole` 时，**必须同时显式重传 `pad` 外径**（如 `['ELLIPSE', 63, 63]` / `['RECT', 63, 63, 0]`），严禁只传 `{ hole }` 导致 `ELLIPSE` 圆形通孔外径被清零成无铜环裸孔；
   - **先校朝向再落位**：立创原厂封装与 KiCad 封装的原点位置和 0° 默认朝向常有差异，布局前必须读取封装焊盘/外框真实包围盒校准旋转角，确保板边接口朝外、零封装碰撞；
   - **严禁无必要盘中孔（Via-in-Pad）**：除非高密 BGA 等确实无处扇出，过孔严禁打在任意贴片焊盘上或压进阻焊开窗，与任意 SMD 焊盘边缘留足 `≥ 6 mil` 净空；
   - **强制 45° 倒角布线**：所有拐弯一律采用 45° 倒角过渡（绕行双斜角保持对称），严禁走 90° 直角 L 形线；布线结束后用脚本扫描全板折角确保 0 个 `< 120°` 拐角；跨层绕线必须先检查目标层焊盘与既有线段净空；
   - **覆铜必须用显式闭合多边形**：严禁依赖 `'R'` 矩形简写以防 Y 轴方向铺到板框外部。
5. **修改前先读现网、修改后强制双验收**：
   - 修改设计规则前必须先 `getCurrentRuleConfiguration()` 取全量对象，仅改目标字段后将 **`current.config`**（而非外层 `{ config, name }`）传给 `overwriteCurrentRuleConfiguration()`，并回读确认生效；
   - 任何修改结束后必须执行 `rebuildAllCopperRegions()` 并跑 `sch_Drc.check` / **`pcb_Drc.check(true, false, false)` + `pcb_Drc.check(true, false, true)`**（与界面 DRC 面板 100% 同源；严禁仅凭 `pcb_Drc.checkDetailed()` 的空列表误报 0 错），实事求是汇报精确的错误与警告数；重大改动保留现场供用户目视复核。
6. **文档命名与板面丝印分工规范**：
   - 修改**原理图 / PCB 文档名**使用 `eda.dmt_Schematic.modifySchematicName` / `eda.dmt_Pcb.modifyPcbName`（云端团队工程的根工程名 `modifyProjectFriendlyName` 常因权限返回 `false`，直接改文档名即可）；
   - **文档名**统一带版本号与日期（如 `<名称> V1.0 YYYY.MM.DD`）；**板面丝印**只标名称与版本号（如 `<名称> V1.0`），不把日期塞进板面丝印。

## 5. 按需加载参考

- 遇到 CLI 报错、泪滴删除限制、规则字段细节，或需要配置 `lceda-pro --mcp stdio` 时，按需读取 `references/lceda-cli-pitfalls.md`。
- 本机官方文档原件随时可查：`D:\lceda-pro\docs\cli-for-ai.md`、`D:\lceda-pro\docs\easyeda-cli.md`、`D:\lceda-pro\docs\easyeda-format.md`。
