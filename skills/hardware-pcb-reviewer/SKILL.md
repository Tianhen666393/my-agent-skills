---
name: hardware-pcb-reviewer
description: 跨 EDA（嘉立创 EDA 专业版 / KiCad 10）独立只读审板与质检报告技能：融合确定性机检（原生 DRC + lceda_lint.js / kicad_gate_check.py）与高清多模态看图盲审，按五档分级（blocker / fix-before-order / verify-first-board / rev B / info）输出带坐标、网络与引脚锚定的客观审板报告。当用户要求审查原理图或 PCB、让独立 Agent/模型盲审板子、排查走线不合理/多余过孔/丝印观感或出打板前审查报告时使用；仅讨论或引用触发词时不执行，需要实际改图或画板请改用 lceda-pro-vibe-hardware 或 kicad-vibe-hardware，前端架构选型改用 hardware-arch-design。
---

# 独立只读硬件审板专家 (Hardware PCB Reviewer)

本技能定位为**纯只读裁判（Read-Only Auditor）**：只负责收集确定性机检证据、结合视觉参考图执行盲审并输出结构化审板报告，**严禁未经用户明确确认擅自修改原理图、PCB、封装或设计规则**。

> **单源规范与工具联动（SSOT，不重复抄写标准）**：
> - 个人工艺、审美、接口与五档盲审标准统一读取：`../hardware-design-standards/SKILL.md`
> - 嘉立创确定性静态质检脚本：`../lceda-pro-vibe-hardware/scripts/lceda_lint.js`
> - KiCad 10 确定性门禁脚本：`../kicad-vibe-hardware/scripts/kicad_gate_check.py`

---

## 一、四步标准审板流水线

### 步骤 1：加载个人规范与锁定审板对象
1. 先读取 `../hardware-design-standards/SKILL.md`（若板内含实验室 4P 座 `C7429634`、卧插 `SMA-KE-2` 或 M3 星月孔，按需同步读取其 `references/lab-interface-conventions.md`）。
2. 明确当前工程类型：
   - **嘉立创 EDA 专业版**：通过 `cmd /c "lceda-pro session list 2>&1"` 锁定目标 `sessionId`（只读查询，严禁 `close` / 改图）。
   - **KiCad 10**：锁定 `.kicad_sch` / `.kicad_pcb` 实体文件路径。

### 步骤 2：运行确定性机检（100% 必跑，严禁跳过）
- **嘉立创工程**：
  1. 跑原生界面同源真实 DRC：**`eda.pcb_Drc.check(true, false, false)` + `eda.pcb_Drc.check(true, false, true)`**（原理图跑 `eda.sch_Drc.check(true, false)`）；**严禁仅凭 `pcb_Drc.checkDetailed()` 空列表判 0 错**。
  2. 跑静态质检脚本补足官方 DRC 盲区：
     ```powershell
     cmd /c "lceda-pro invoke --session <SESSION_ID> --code-file <MY_SKILLS_DIR>/lceda-pro-vibe-hardware/scripts/lceda_lint.js 2>&1"
     ```
     重点核查：`via_in_pad`（盘中孔）、`acute_or_right_angle`（`< 120°` 拐角）、`dangling_track_end`（悬空断头）、`track_over_pad`（穿焊盘）、`gnd_smd_far_via`（接地焊盘离地孔 `> 1.8 mm`）、`redundant_via_near_th`（插件通孔旁多余换层孔）、`via_bypass_loop`（同网线绕孔小圈）、`mid_trace_micro_jog`（直线/45° 斜线中段 `0.05~4 mil` 微错位台阶或中段非正交微短歪段）、`bend_inside_pad`（焊盘/过孔铜皮内部折弯小勾）、`off_center_pad_entry`（走线端点偏心接入通孔/过孔 `> 0.5 mil`）、`short_via_hop`（非电源/地信号网 `≤ 260 mil` 短距连续双过孔换层）、`decoupling_far_from_ic` & `decoupling_no_direct_trace`（去耦电容远离 IC 电源脚 `> 4.0 mm` 或与 IC 电源脚未同层铜箔直连、各打过孔走内层的“假去耦”）、`pad_exit_micro_jog`（焊盘出口短折/扭腰）、`mixed_bus_widths`（同总线混用线宽）、`mounting_hole_grid`（定位孔 `10 mm` 整倍距）、`silk_over_pad` / `silkscreen_upside_down`；原理图模式同步核查 `decap_far`（是否把去耦电容排成一排孤立挂标签而非就近直连对应 IC 电源脚）与 `decouplingMap` 归属表、`sch_flag_backwards`（电源/地符号反向扎进导线）、`sch_symbol_overlap`（元件与相邻电源/地符号碰撞重叠）、`sch_text_overlap`（水平元件下方参数文字与邻近信号线/网络标签叠字）；并优先阅读输出中的 **`groupedSummary`**（按器件/网络聚合的高频根因统计），防止大量散落坐标淹没系统性偏移。
- **KiCad 10 工程**：
  - 运行 `uv run python <MY_SKILLS_DIR>/kicad-vibe-hardware/scripts/kicad_gate_check.py pcb <xxx.kicad_pcb>`（及 `sch` 模式），获取精确 `ERC / DRC / Unconnected / dangling / 角度 / 盘中孔 / 地孔覆盖` 机检数据。

### 步骤 3：多模态看图盲审（渐进式加载参考图）
凡用户提供了 PCB/原理图截图，或当前环境可导出 2D 顶/底层全图与局部放大图时，**必须按需读取本技能自带的三张实战正反例图对照盲审**：
- 走线与过孔反例对照：`assets/routing_anti_patterns.png`（通孔旁多余换层孔、同网线绕过过孔小圈、贴片焊盘内起拐/扭腰、通孔未从圆心 45° 直出）
- 插件通孔出线正反例区分：`assets/th_pad_exit_cases.png`（周边无遮挡时应直接从圆心 45° 斜出，严禁无故留短尾；但若狭缝内有相邻线并行避让，允许从圆心先短直线再 45° 斜出，不得误判为错）
- 排针带框丝印正反例对照：`assets/silkscreen_header_box.png`（`alignMode = 5` 正中对齐、外框与排针原框等宽、相邻同网合并共框并写入封装本体）
- 原理图去耦电容防重叠正反例对照：`assets/sch_decap_overlap.png`（左/上错例：GND 符号反向扎线、电容与邻脚 GND 图形碰撞、下方 `100nF` 与网络标签叠字；右/下正例：GND 优先标准朝下 `rot=0` 或严格外伸不碰邻脚、位号与参数值 `C7 100nF` 统一置于元件上方水平并排且不压电源标签）

视觉盲审必查 6 项：
1. **整体居中与机械对称**：器件群是否在板框内上下/左右均衡，定位孔是否避开排针/焊盘且优先满足 `10 mm (1 cm)` 整倍距；
2. **密脚 IC 与排针扇出观感**：是否存在小台阶扭腰、焊盘内折弯、偏心进出通孔、两排排针狭缝硬塞过孔；
3. **多余过孔与绕孔怪圈**：插件通孔旁是否多打同网换层孔、同网走线是否绕过过孔外侧；
4. **线宽与叠层匹配**：`7628`（50 Ω ≈ `13.7 mil`）vs `3313` 是否合理、同类普通信号总线线宽是否统一、电源干线是否足够粗；
5. **丝印质量**：默认 `45 × 6 mil`、英文 `Times New Roman` / 中文 `KaiTi`、排针带框丝印是否居中且与原框等宽、有无压焊盘/压过孔/倒置/印日期；
6. **铺铜与屏蔽**：四层板 `In1` 完整地、20H 电源内缩、无死铜孤岛（内电层关闭「保留孤岛」或改用信号层铺铜）、围栏地孔均匀分布。

### 步骤 4：按五档分级输出锚定证据的审板报告
每条结论必须严格锚定工程中真实存在的 **`位号 / 网络 / 引脚 / 坐标 (mil 或 mm)`**（严禁捏造未出现器件），并显式标注证据来源：`[deterministic]`（机检/DRC 实测）、`[datasheet_backed]`（规格书依据）、`[visual_review]`（看图盲审观察）。`DNP` 器件一律不得计为满足去耦/上拉/保护要求。

| 严重级别 | 判定标准 | 典型示例 |
| :--- | :--- | :--- |
| **`blocker`** | 打板必炸/不通/烧芯片，**必须清零才允许下单** | 原生 DRC 错误、短接/反接/镜像错位、倒灌、穿体自短路、未连接开路、盘中孔侵入未留阻焊桥 |
| **`fix-before-order`** | 不一定炸板但明显违背个人工程规范，**打板前强烈建议修掉** | 通孔旁多余换层孔、同网绕孔小圈、`< 120°` 直角/锐角、焊盘出口扭腰、悬空断头、远地孔 `> 1.8 mm`、丝印压焊盘/未居中/倒置 |
| **`verify-first-board`** | 回板焊接后**首次上电必测验证项** | 关键 LDO 输出电压（如 `1.80 V ± 0.05 V`）、电平转换方向跳线默认态、防反插核对 |
| **`rev B`** | 当前板可先打样，**下一版迭代优化建议** | 整体器件微调居中、定位孔凑整 `10 mm` 网格、同总线等长/统一线宽 |
| **`info`** | 客观统计与豁免确认项 | 过孔总数、走线段数、已确认豁免的 NC 悬空脚 |

---

## 二、铁律与防幻觉边界

1. **只读红线**：审板过程中严禁修改任何工程文件；若用户看完报告后要求“按报告修复第 X 项”，再转交 `lceda-pro-vibe-hardware` 或 `kicad-vibe-hardware` 执行（且改前按 `file-backup-cleanup` 做好备份）。
2. **机检优先**：AI 视觉判断绝不覆盖确定性 DRC / Lint 报错；任何未实测项必须如实写明「未实测/受限原因」，严禁虚报“0 错误完美通过”。
