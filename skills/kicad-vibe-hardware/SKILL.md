---
name: kicad-vibe-hardware
description: 基于 KiCad 10 官方原版与 Python 脚本的 Vibe Hardware 硬件自动化设计规范，覆盖 BOM 选型核验、高可读性纯文本原理图生成、ERC/自短路/网表 diff 确定性门禁、独立盲审、以及严禁偷懒自动绕线的工程级 PCB 对齐布局与几何坐标布线闭环。当用户要求用 AI / 脚本在 KiCad 中画原理图、设计或审查电路、生成或优化 PCB 布局布线、核查嘉立创 4 层叠层阻抗或转换立创 .elibz2 封装时使用；仅讨论或引用触发词时不执行，纯电子料比价采购改用 bom-procurement-check，硬件模块资料归档改用 hardware-module-organize。
---

# KiCad Vibe Hardware 工程化设计技能

本技能沉淀“以代码与确定性门禁驱动 KiCad 10”的硬件工程师工作流，核心信条：**模仿人类资深硬件工程师的工程方法论，绝不一句话许愿，绝不用通用自动布线器偷懒瞎绕**。

> 执行前按需读取参考手册：
> - KiCad 10 + `kicad-sch-api` / `pcbnew` 实测避坑见 `references/kicad10-pitfalls.md`
> - 嘉立创 4 层免费叠层（`3313` / `7628`）、90 Ω/50 Ω 阻抗与 DFM 规则见 `references/jlcpcb-stackup-rules.md`

---

## 一、环境基线

- **EDA 版本**：优先使用国外 **KiCad 10.0+ 官方原版**（`kicad-cli.exe` 与自带 `python.exe` + `pcbnew` 路径标准，与海外开源工具链零冲突；同大版本切勿与华秋发行版共存以免共用 `%APPDATA%\kicad\10.0\` 冲突）。
- **Python 依赖**：使用 `uv` 管理原理图侧库（`kicad-sch-api`、`kicad-skip`、`kiutils`、`easyeda2kicad`）；PCB 侧直接调用 KiCad 自带 `python.exe` 驱动原生 `pcbnew`。
- **封装库混搭黄金方案（默认执行）**：
  - **贴片电阻/电容（0201~2512）**：默认直接调用用户本机已注册的永久全局封装库 **`Allegro_Passives`**（`C:\Users\tianhen\Documents\KiCad_Personal_Libs\Allegro_Passives.pretty\`，如 `Allegro_Passives:C_0603_Allegro`、`Allegro_Passives:R_0603_Allegro`，源自 Cadence Allegro 原版几何与 STEP 3D 模型）。
  - **本机永久自定义库 `LCSC_Personal`**：卧插 SMA（默认优先 `LCSC_Personal:SMA-KE-2`）、M3 星月定位孔、**实验室4P2.54mm**（`LCSC_Personal:ZX-XH2.54-4PZZ`, `C7429634` 受/供电镜像线序）等个人常用永久封装与对齐规范，**按需查阅 `references/personal-libs-index.md`**。
  - **其余所有器件（IC、连接器、晶振、LDO、MOS、LED 等）**：优先通过已安装的 **`easyeda2kicad --full --lcsc_id=Cxxxxx`** 拉取嘉立创官方原版符号、原版封装（含嘉立创原味丝印）与 3D 模型，并归档至项目本地库。
  - **用户自定义 `.elibz2` 补充**：若用户额外提供 `.elibz2` 封装，运行 `scripts/elibz2_to_kicad_mod.py` 1:1 转为项目本地库。

---

## 二、六阶段工程闭环与强制门禁

### 阶段 1：器件选型与 BOM 收敛（先算参数再画图）
> 若项目尚处于 0→1 需求立项、多芯片方案 PK 或既有电路深度重构阶段，请先调用 `hardware-arch-design` 完成架构拍板与 Datasheet 约束核验，再进入本阶段绘图。
1. 关键器件必须对照规格书核验极限参数：
   - 电源保护：自恢复保险丝 $I_{\text{hold}} / I_{\text{trip}}$ 须匹配实际负载与主机 USB 500 mA 限流；TVS 关断电压与 LDO 耐压核对；
   - 高速接口：USB 2.0 ESD 必须选低电容专用管（如 `USBLC6-2SC6`，~1 pF），严禁用 15 pF+ 普通低速 ESD 敷衍；串联匹配电阻按 MCU 官方推荐（如 STM32F103 用 `22 Ω`）；
   - 时钟与储能：晶振匹配电容按 $C = 2(C_L - C_{\text{stray}})$ 精确核算；对外供电 LDO 输出端至少 `10 µF` 防热插拔掉电复位；
   - 寄生漏电排查：排查挂在对外通信线（如 UART TX/RX）上的上拉 LED 是否会在目标板断电时倒灌供电。
2. 合并零散阻容值收敛 BOM 料号（减少嘉立创 SMT 换料费），所有器件写入标准 KiCad 封装与 `LCSC` C 编号，输出 `BOM_选型说明.md` 作为唯一真理源。

### 阶段 2：高可读性原理图生成（纯文本脚本）
1. **分区与导线直连铁律**：
   - 使用 `2.54 mm (100 mil)` 整数倍网格；按功能分虚线框并居中放标题；
   - **同功能区内必须用正交导线直连，禁止满页乱打网络标签**；去耦电容、上下拉电阻、晶振就近挂在芯片引脚旁；
   - 未用引脚全部显式打 `no_connect` 叉号，电源入口加 `PWR_FLAG`。
2. **防穿体短路与视觉整洁铁律**：
   - 2 脚阻容/LED/保险丝严禁硬猜旋转后的引脚 `1/2` 方向，必须按真实世界坐标动态排序 `lr_pins()` / `tb_pins()`；
   - `LCSC` 属性必须在 `(property "LCSC" ...)` 顶层加 `(hide yes)` 隐藏图纸显示（保留在 BOM）；
   - 所有中小器件 `Reference / Value` 统一外移至器件本体外侧并水平显示，**杜绝文字压器件与导线**；
   - 针对 `kicad-sch-api 0.5.6` + KiCad 10 的已知兼容坑（文件头版本、`Crystal_GND24` `private` 属性），按 `references/kicad10-pitfalls.md` 自动后处理。

### 阶段 3：确定性原理图门禁 + 视觉复查 + 独立子代理盲审
每次生成或修改原理图后，**强制执行三道检查**（未清零前严禁进入 PCB 阶段）：
1. 运行 `uv run python <skill>/scripts/kicad_gate_check.py sch <xxx.kicad_sch>`：
   - `kicad-cli sch erc` 必须 **0 Errors**；
   - **2 脚器件自短路断言**必须 100% `[PASS]`（防止导线穿体短接电阻/LED）；
   - **LED 极性检查**（`1=K 阴极, 2=A 阳极`）与网表 Diff 逐引脚核对；
   - **视觉与几何穿体静态巡检**必须 **0 导线穿体、0 竖排压字**（自动校验 KiCad 10 旋转叠加角 `(rot + prop_angle) % 180 == 0`）。
2. 用 `kicad-cli sch export pdf` 导出 PDF，亲眼核查各功能区文字重叠、出界与走线美观度。
3. **独立子代理盲审（电气 + 版面双重审查）**：每次原理图定稿前**强制派发独立审图子代理**，**仅提供 `.net` 网表 + `BOM_选型说明.md` + `datasheet_constraints.md` + 原理图 PDF，不提供设计者结论**，同时审查电气连接（极性、短接、倒灌、漏接）与版面可读性（位号压元件、连线穿体、标题栏遮挡），按 `blocker / fix-before-order / verify-first-board / rev B / info` 五档输出评审结果；`blocker` 必清零。

### 阶段 4：工程级 PCB 布局（严格行列对齐，绝不歪斜）
1. **先定机械与叠层规则**：按 `references/jlcpcb-stackup-rules.md` 写入 `.kicad_pro` 与板级规则（4 层优先 `JLC04161H-3313`：L1 信号/高速、L2 完整无分割 GND、L3 电源、L4 辅地/低速；过孔统一对齐嘉立创 `0.61 / 0.305 mm`）。
   - **板框原点与圆角**：板子**左下角定在原点 `(0, 0)`**（KiCad Y 向下即 `X: 0..W, Y: -H..0`，辅助原点同步设在 `(0, 0)`）；布局定尺寸阶段先用直角矩形，定稿后统一倒 **`R = 0.5 mm`** 微圆角（方正不割手）。
   - **专属丝印字体**：位号用清晰无衬线体（嘉立创默认 `高 1.143 mm × 线宽 0.152 mm`，紧凑板按需微调）；纯英文标题/接口丝印用 **`Times New Roman`**；中文及中英混排说明用 **`KaiTi`（楷体）**。
2. **先锁固定机械件**：安装孔（四角严格矩形对称，非金属化防浮空环）、两侧接口（Type-C、夹板/侧出排针）、板边测试/烧录焊盘。
3. **严格行列网格对齐**：
   - 同功能区阻容锁在同一 `X` 或 `Y` 基准线上，等间距排列（绝不手拍散乱小数导致歪歪扭扭）；
   - 密脚 IC（LQFP/QFN/Type-C）四边留足 ≥ 2.5 mm 扇出走廊，去耦电容置于对角或外侧对齐位，严禁堵死密脚出线口；
   - `0 courtyards_overlap`、`0 copper_edge_clearance`。

### 阶段 5：分块几何坐标“手画”布线（严禁偷懒瞎绕）
详细物理与工艺规范见 [references/pcb-layout-routing-spec.md](references/pcb-layout-routing-spec.md)，核心铁律如下：
1. **关键网络 100% 精确几何坐标“手画”，严禁通用 A* 自动绕线**：
   - **代码级角度熔断器**：`add_poly()` 必须强制拦截任何 `< 120°` 的折角（**0 锐角、0 90° 直角、0 锐角 T 型分叉**），全板统一 45° 钝角倒角；
   - **差分对（如 USB 90 Ω）**：按叠层精确线宽/线距（`3313` 用 `0.135 / 0.152 mm`），全程紧耦合平行 45° 走线，参考完整 L2 地平面；
   - **电源、LDO 与去耦电容**：LDO 输出端在顶层铺**实心全连接（`ZONE_CONNECTION_FULL`）**局部电源铜皮并打 **6~8 颗并联电源过孔阵列**直下内层电源层（须落在 20H 内缩区内避免 `via_dangling`）；去耦电容严格遵守「空间够则先过电容焊盘再进芯片，空间受限则过孔打在电容焊盘与芯片引脚之间」；
   - **无源晶体**：负载电容方向与位置 100% 正对晶体引脚，同层零交叉垂直直连 + 周边护地过孔。
2. **禁布区、盘中孔与过孔扇出洁癖**：
   - **严禁无必要盘中孔（Via-in-Pad）**：除非高密无处拉线，过孔严禁打在贴片焊盘上或压进阻焊开窗，与任意 SMD 焊盘边缘留足 `≥ 0.15 mm` 阻焊桥净空；
   - **定位孔禁布圈**：M2 定位孔中心周围 `R ≥ 2.5~2.8 mm` 内严禁走线或打过孔（含电源孔与普通地孔）；
   - 细间距 IC 引脚必须先沿焊盘轴线直出 `≥ 0.80 mm` 再 45° 扇出；禁止过孔压丝印、禁止过孔粘连成“葫芦孔”、禁止在连接器槽孔（`SH`）内打孔。
3. **四层 3D 法拉第屏蔽笼、GND 焊盘就近地孔与边框 1.0 mm 围栏地孔**：
   - `F.Cu` / `B.Cu` 铺 GND 铜（开启 `ISLAND_REMOVAL_MODE_ALWAYS` 自动去孤铜，间距 `0.30 mm ≈ 3H` 保护差分阻抗），不再为普通贴片 GND 焊盘手拉冗余长地线；但**走完信号线后必须全检全板所有 GND 贴片焊盘**，确保就近（≤ 1.8 mm）有直达 `In1.Cu` 的地孔或通孔 GND 脚；
   - `In1.Cu` 整板主 GND；`In2.Cu` 内部 `+3V3` 主电源按 20H 原则距板边内缩 `1.8 mm`，外圈保留 `1.4 mm` 边框 GND 包地环；
   - 沿四边距板边 **`1.0 mm`** 自动阵列打一圈 `GND` 围栏缝合过孔（自动避让定位孔、板边连接器及所有走线/焊盘）。
4. **清零断头残桩**：全板强制 **0 `track_dangling`**、**0 `via_dangling`**。

### 阶段 6：PCB DRC 终审 + 3D 视觉验收 + 制造工艺参数表交付
1. 运行 `uv run python <skill>/scripts/kicad_gate_check.py pcb <xxx.kicad_pcb>`：
   - 达标底线：**0 电气 DRC Error**（`0 shorting`、`0 clearance`、`0 tracks_crossing`、`0 solder_mask_bridge`、`0 courtyards_overlap`）、**0 Unconnected**、**0 `track_dangling`**、**0 `via_dangling`**；
   - 自动附带三项几何与工艺巡检：**全板跨线段全局 `< 120°` 锐角/直角扫描**、**盘中孔（Via-in-Pad）扫描**、**全板 GND 贴片焊盘就近地孔覆盖率扫描**。
2. 调用 `kicad-cli pcb render --side top/bottom` 导出正反面高清 3D 渲染图与 2D 走线放大图，亲眼检查：阻容是否齐整、差分线是否平行、过孔是否压丝印、接口与丝印方向（如 TX/RX、防倒灌提醒）是否清晰无误。
3. **强制交付《`PCB_工艺与叠层参数表.md`》**：每次 PCB 绘制完成后，必须在项目目录内输出一份结构化的 `PCB_工艺与叠层参数表.md`，明确列出该板实际使用的**板厚与外形、嘉立创免费叠层型号（如 `JLC04161H-3313` 及各层铜厚/用途）、各类走线宽度、过孔外径/钻孔/盖油策略、铺铜与安全间距（最小线距/铺铜距/板边距/阻焊扩展）、定位孔接地属性及嘉立创下单核对清单**，确保导入嘉立创 EDA 或板厂下单时规则 100% 一致。

---

## 三、交付与安全红线

- **先说明后执行**：修改或新建项目文件前简述方案；任何外部操作（如打板下单、推送仓库）必须等待用户显式确认。
- **文件清理**：严禁物理删除非临时文件；旧版清理或备份严格遵循 `file-backup-cleanup` 技能规范。
- **实事求是汇报**：汇报必须附带实测 `ERC / DRC / Unconnected` 精确数字与可点击文件路径，未归零项如实列出，严禁虚报“完美通过”。
- **位号连续性要求**：原理图删改定稿、导出网表进 PCB 前，必须刷新重排位号消除空号（如 `R1..Rn`、`C1..Cn`、`LED1..LEDn`、`U1..Un` 连续无断层）；若在 PCB 布局定稿后做地理重新标注（Geographical Re-annotation），必须同步反标回原理图与 BOM，严禁单边修改导致网表失配。
- **导入嘉立创 EDA 协同**：当用户需要将 KiCad 工程导入嘉立创 EDA 专业版继续微调，或修复导入后的过孔规则/缺封装/网表报错时，按需转交或联动调用 `lceda-pro-vibe-hardware` Skill。
