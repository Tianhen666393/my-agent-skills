---
name: lceda-pro-vibe-hardware
description: 嘉立创 EDA 专业版（JLCEDA Pro ≥ V4.1.70）官方原生 CLI (`lceda-pro`) 与 MCP 自动化工具驱动规范，覆盖连接已打开桌面窗口、动态查询 `eda.*` 扩展 API 绘制或修改原理图与 PCB、重建覆铜与双端同源 DRC 验收，以及内置一键修复 KiCad 导入报错脚本（过孔内外径写反、原理图缺封装、PWR_FLAG 警告、覆铜间距）。当用户要求用 AI 连接嘉立创 EDA、在嘉立创 EDA 中画/改原理图或 PCB、排查嘉立创 DRC，或修复 KiCad 工程导入嘉立创后的报错时使用；仅讨论或引用触发词时不执行，KiCad 离线脚本绘制改用 kicad-vibe-hardware，前端架构选型改用 hardware-arch-design，纯比价采购改用 bom-procurement-check。
---

# 嘉立创 EDA 专业版实时桥接与修复驱动 (JLCEDA Pro Vibe Hardware)

本技能通过嘉立创 EDA 专业版桌面端自带的命令行桥接工具（`lceda-pro`）驱动运行中的编辑器。跨 EDA 通用的个人设计习惯、工艺审美与实验室接口标准统一由 `hardware-design-standards` 单源维护。

## 0. 按场景分流加载前置规范与双保险锚点

- **按场景分流加载（省 Token 且防漏读）**：
  - **场景 A（仅运行 `scripts/fix_kicad_import.js` 一键自愈 KiCad 导入报错）**：无需加载外部规范，直接执行第 2、3 节。
  - **场景 B（在嘉立创 EDA 中新建/修改原理图或 PCB、改丝印、审板）**：动手前**必须先读取 `../hardware-design-standards/SKILL.md`**（及按需读取其下实验室固定接口与嘉立创叠层参考）。
- **零容忍红线速查锚点（场景 B 防遗忘兜底）**：
  1. **PCB 动手前必问**：板框长宽、叠层（常规大间距优先 `7628` vs 高密/USB 差分 `3313`）、定位孔规格位置、特殊接口朝向；左下角定原点 `(0, 0)`，定稿倒 `R = 0.5 mm` 微圆角。
  2. **原理图铁律**：先切 A3 / A2 图框防超框；同功能区内物理导线直连（禁满页短线挂标签）；未用脚显式 NC。
  3. **PCB 走线铁律**：折角 100% `≥ 120°`（45° 倒角，0 直角），严禁无必要盘中孔（距 SMD 焊盘边缘 `≥ 6 mil`），严守定位孔禁布圈。
  4. **专属丝印铁律**：纯英文 `Times New Roman`、中文/混排 `KaiTi`（默认同位号 `45 × 6 mil`；文档名带版本与日期，板面丝印不印日期）；排针一格一字居中、相邻同网合并共框并**直接写入排针封装实例**。
  5. **地孔与交付**：接地 SMD 焊盘 `≤ 1.8 mm` 就近下地孔 + 四边距边 `1.0 mm` 围栏地孔；定稿必交付《`PCB_工艺与叠层参数表.md`》。

---

## 1. Windows 环境与调用铁律

1. **前置核验**：要求桌面客户端 ≥ `V4.1.70`（本机默认 `D:\lceda-pro\lceda-pro.exe` 且已在 `PATH`；网页版不支持本地桥接）。
2. **PowerShell 防吞输出铁律**：`lceda-pro.exe` 为 GUI 子系统程序，直接 `$x = & lceda-pro ...` 会返回空输出，所有命令必须走 **`cmd /c "lceda-pro ... 2>&1"`** 或管道 `| Out-String`。
3. **长脚本必须走 `--code-file`**：多行 JS 或含引号/管道符的代码严禁内联 `--code`，一律写入临时 `.js` 并通过 `--code-file <正斜杠路径>` 执行。
4. **先探后用、严禁盲猜 API**：写调用代码前先用 `lceda-pro doc api` 实时核实类名、方法名与参数签名。
5. **切页必须等待就绪**：调用 `eda.dmt_EditorControl.openDocument(uuid)` 切换原理图/PCB 标签页后，必须等待 `300–600 ms` 再调 `sch_*` / `pcb_*` 接口，防止 `DOCUMENT_NOT_ACTIVE`。
6. **真持久化与写后回读铁律**：① CLI 外层 `ok: true` 或后台 autosave **不等于已保存**，重大改图收尾必须执行显式保存（核对真实保存结果）→ 建议重载/重新读取最新状态 → 复跑质检与 DRC；② `delete()` / `modify()` 返回 `true` 不等于实际生效（删线会合并相邻共线产生新 ID，封装内嵌过孔删除后重载会复活），**每次写入或删除必须执行写后 `getAll` 差集回读对账**。
7. **半离线双轨提醒（开工/改板前必提）**：提醒用户优先采用桌面端**半离线模式**并将 `.eprj3` 保存至项目本地目录——实时改图/覆铜/DRC 走 `lceda-pro` CLI，版本追踪与机检封存走本地实体文件，规避全在线云端权限锁。

---

## 2. 标准探测与会话连接流程

```powershell
cmd /c "lceda-pro doctor 2>&1"
cmd /c "lceda-pro session list 2>&1"
cmd /c "lceda-pro doc api --search drc 2>&1"
cmd /c "lceda-pro doc api PCB_Drc overwriteCurrentRuleConfiguration 2>&1"
```

- 核对工程名锁定目标 `sessionId`，切勿误触其他并行打开的窗口；用户手动打开的会话（`origin: "user"`）**严禁擅自 `session close` / `abort`**。

---

## 3. 场景 A：一键修复 KiCad 导入嘉立创的遗留 Bug

当 KiCad 工程（`.zip`）导入嘉立创后出现“过孔尺寸报错”“原理图缺封装”“`PWR_FLAG` 短接警告”“铺铜到泪滴报错”时，直接执行内置自愈脚本：

```powershell
cmd /c "lceda-pro invoke --session <SESSION_ID> --code-file <SKILL_DIR>/scripts/fix_kicad_import.js 2>&1"
```

脚本自动完成 5 项修复并返回同源验收 JSON：
1. **成对还原反置的过孔内外径规则**（修复导入器把 `viaInnerdiameter*` 与 `viaOuterdiameter*` 填反的 Bug，并按嘉立创工艺下限兜底校准）；
2. **清理原理图 `PWR_FLAG` 虚拟网络标记**；
3. **回写工程库封装**（按 PCB 位号 1:1 匹配无冲突后经 `eda.lib_Device.modify` 批量回写）；
4. **重建全板覆铜**（`eda.pcb_PrimitivePour.rebuildAllCopperRegions()`）；
5. **逐引脚网表 Diff + 双端同源 DRC 布尔验收**（同时返回 `pcb_Drc.check(true, false, false)` 与 `pcb_Drc.check(true, false, true)` 真实面板判定结果；若仅余同型号封装副本 UUID 差异，提示用户按 `Ctrl+S` 后在 UI 点一次“导入更新”归零）。

---

## 4. 场景 B：通用规范在嘉立创 `eda.*` API 中的精准实现映射

0. **规模边界与黄金组合流水线**：本技能最擅长**接管已有嘉立创工程做增量修改、规则/DRC 修复、KiCad 导入自愈及中小规模（数十颗器件内）原生绘制**；百颗器件以上多层复杂板从零生成，优先走 **`kicad-vibe-hardware` 离线生成与硬门禁 → 导入嘉立创 → 运行 `fix_kicad_import.js` 一键自愈**。
1. **立创原厂库放置、符号旋转避坑与改后必看图自检铁律**：
   - 优先用 `eda.lib_Device.getByLcscIds(['C...'])` 或 `searchByProperties({ supplierId: 'C...' })` 调取带 3D 模型的原厂器件，放置后**必须调用 `getAllPinsByPrimitiveId` 实测引脚号与极性**（立创原厂库 `LED` `1=A/2=K`、`SMA-KE-2` `5=RF/1~4=GND` 等与 KiCad 编号不同，绝不凭记忆硬连）；
   - **`createNetFlag` 旋转取反与 NC 引脚避坑**：嘉立创 `eda.sch_PrimitiveComponent.createNetFlag` 传入的 `rotation` 参数在落盘后 `getState_Rotation()` 会变为 `(360 - r) % 360`；实测 `Ground` 朝左外伸（引脚在右）需 `getState_Rotation() === 270`（调用传 `90`），朝右外伸（引脚在左）需 `getState_Rotation() === 90`（调用传 `270`）；且 `netflag` 不允许 `modify()`，改位置/方向必须 `delete + createNetFlag`；**标记原理图未用脚 `No Connect` 必须使用 `eda.sch_SourcePin.setNoConnect({ primitiveId, pinId, noConnect: true })`，严禁使用 `eda.sch_PrimitivePin.modify(pinId, { noConnected: true })`（后者会把引脚本体打飞到图框外负 Y 坐标触发 `OBJECTOUTSIDESHEET`）**；
   - **改完必导高清图多模态自检**：每次批量修改原理图或 PCB 后，**严禁只看 JSON 返回就交作业**；必须调用 `eda.dmt_EditorControl.getCurrentRenderedAreaImage()` 导出渲染图并裁剪局部放大图亲眼看图核验（查符号朝向、文字叠字、元件碰撞）以及跑 `eda.sch_Document.checkComponentOverlaps()`，确认眼见为实干净整齐后再汇报完工。
2. **排针带框共网丝印入封装 API 要点**：
   - 创建框内引脚文字时，`pcb_PrimitiveString` 对齐枚举**必须传 `alignMode = 5`（`CENTER`）**，严禁误传 `2`（`LEFT_MIDDLE`）；
   - 若器件已在 PCB 生成板内封装实例，须通过 `lib_Footprint.openInEditor(comp.getState_Footprint().uuid, libUuid)` 直接编辑板内实例 `<pcbUuid>_<compId>` 并保存，画布方可立即生效且随器件移动。
3. **PCB 图元修改、增量布线与几何 API 红线**：
   - **改通孔孔径必重传外径**：调用 `pcb_PrimitivePad.modify` 修改通孔 `hole` 时，**必须同时显式重传 `pad` 外径**（如 `['ELLIPSE', 63, 63]` / `['RECT', 63, 63, 0]`），禁止只传 `{ hole }` 导致圆形焊盘外径被清零成无铜环裸孔；
   - **锁定/修改过孔与走线防 `0.1 mil` 取整污染**：SDK 批量 `getAll` 返回的孔径/线宽可能按 `0.1 mil` 显示取整，修改或加锁前应优先调用 `toAsync() + reset()`（若可用）取精确几何并随修改字段一并传回，严禁只传锁位导致宿主按取整值写坏孔径；
   - **`otherProperty` 严禁带入平台投影键**：批量回写或修改器件属性时，必须剔除 `Designator` / `Unique ID` / `Name` / `Add into BOM` / `Manufacturer*` / `Supplier*` 等投影键，防止器件库默认 `C?` / `U?` 占位符把全板位号覆写清零；
   - **先读真实包围盒校朝向**：立创封装原点与 0° 默认朝向常与 KiCad 不同，落位前先读焊盘/外框包围盒校准旋转角；
   - **覆铜禁用 `'R'` 简写与内电层孤岛避坑**：`pcb_MathPolygon` 一律传显式闭合多边形顶点 `[x1, y1, 'L', x2, y1, x2, y2, x1, y2, x1, y1]`，防 Y 轴向上坐标系中 `'R'` 铺出板框外；明确配置铺铜连接 `connectMode`（直连 `1` vs 十字发散 `0`）并记入工艺表；若使用内电层（`PLANE`）务必关闭「保留孤岛」（或改用信号层覆铜 `preserveSilos = false`），避免密集插件焊盘间产生游离铜块报错；
   - **按网络绑定自动线宽规则 API**：在 `getCurrentRuleConfiguration().config.Physics.Track` 中新增自定义规则（如 `CLK_50OHM`、`POWER`）并调用 `overwriteCurrentRuleConfiguration()` 写回，再通过 `getNetRules()` 设置目标网络 `Track` 字段并调用 `overwriteNetRules()` 绑定；
   - **关键网前置与增量补线纪律**：差分对/等长组必须在布线前声明（否则原生 DRC 不计算 skew）；**GND 仅在电源芯片局部回流与晶振包地走线**，其余靠短桩过孔 + 铺铜 + 缝合孔连通；每轮按 DRC `Connection Error` 清单做增量补线，禁止轻易整板清空重来。
4. **独立静态质检与双端同源 DRC 验收铁律**：
   - 改规则先调 `getCurrentRuleConfiguration()`，仅改目标字段后将内层 **`current.config`**（非外层 `{ config, name }`）传给 `overwriteCurrentRuleConfiguration()` 并回读确认；
   - 原理图或 PCB 完成绘制/修改后，先运行内置静态质检脚本补足官方 DRC 盲区（覆盖原理图标识压脚/零长线/孤网/过度打标签/去耦远离，以及 PCB `<120°` 折角/非 45° 斜线/走线穿焊盘/孤立铜岛/盘中孔/丝印放反或压焊盘/无网络死铜皮/跨内电层告警）：
     ```powershell
     cmd /c "lceda-pro invoke --session <SESSION_ID> --code-file <SKILL_DIR>/scripts/lceda_lint.js 2>&1"
     ```
   - 每次铜皮/删线/修补完成后必须先执行 `rebuildAllCopperRegions()`（否则过期铺铜连通态会冒出大面积同网假开路），并确保 **EasyEDA 桌面窗口处于前台未遮挡状态**，再同时运行 `sch_Drc.check` 与 **`pcb_Drc.check(true, false, false)` + `pcb_Drc.check(true, false, true)`**（与 UI DRC 面板 100% 同源；**严禁仅凭 `pcb_Drc.checkDetailed()` 的空列表误报 0 错**，超时切前台单次重跑而非循环堆积），实事求是汇报精确结果。
5. **文档重命名 API**：使用 `eda.dmt_Schematic.modifySchematicName` / `eda.dmt_Pcb.modifyPcbName` 修改子文档名（绕过云端团队工程根名称权限锁）。

---

## 5. 按需加载参考

- CLI 捕获细节、孤立泪滴手动清理限制及原生 MCP Server（`lceda-pro --mcp stdio`）配置见 `references/lceda-cli-pitfalls.md`。
- 本机官方文档原件随时可查：`D:\lceda-pro\docs\cli-for-ai.md`、`D:\lceda-pro\docs\easyeda-cli.md`、`D:\lceda-pro\docs\easyeda-format.md`。
