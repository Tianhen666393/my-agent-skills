---
name: kicad-vibe-hardware
description: 基于 KiCad 10 官方原版与 Python 脚本的 Vibe Hardware 硬件自动化工具驱动规范，覆盖本地封装库混搭、纯文本原理图生成与 KiCad 10 后处理、ERC/自短路/穿体/网表 Diff 硬门禁、独立子代理盲审、工程级 PCB 几何坐标生成及嘉立创 Gerber/CPL 生产包导出。当用户要求用 AI 或脚本在 KiCad 中画原理图、设计或审查 KiCad 电路与 PCB、或转换立创 .elibz2 封装时使用；仅讨论或引用触发词时不执行，纯电子料比价采购改用 bom-procurement-check，硬件模块资料归档改用 hardware-module-organize。
---

# KiCad 10 Vibe Hardware 工具驱动与门禁引擎

本技能专注于**用 Python 脚本与确定性 CLI 门禁驱动 KiCad 10**。跨 EDA 通用的个人设计习惯、工艺审美与审板标准统一由 `hardware-design-standards` 单源维护。

## 0. 强制前置规范与双保险红线锚点

- **按场景分流加载**：
  - 凡涉及**新建/修改原理图或 PCB、布局走线、添加丝印、独立审图**，动手前**必须先读取 `../hardware-design-standards/SKILL.md`**（及按需读取其下叠层、走线与实验室接口参考）。
  - 仅执行 `.elibz2` 封装转换、单点跑 `kicad_gate_check.py` 或导出 Gerber 生产包时，可直接跳至对应脚本章节。
- **零容忍红线速查锚点（防遗忘兜底）**：
  1. **PCB 动手前必问**：板框长宽、叠层（常规优先 `7628` vs 高密/USB 差分 `3313`）、定位孔规格位置、特殊接口朝向；左下角定原点 `(0, 0)`，定稿倒 `R = 0.5 mm` 微圆角。
  2. **原理图铁律**：同功能区内正交物理导线直连（禁满页短线打标签）、0 穿体自短路、中小器件位号与参数值水平外置、`LCSC` 隐藏显示。
  3. **PCB 走线铁律**：禁通用 A* 自动绕线，折角 100% `≥ 120°`（0 直角、0 锐角 T 分叉），严禁无必要盘中孔（Via-in-Pad），严守定位孔螺丝头禁布圈，0 断头线/悬空孔。
  4. **专属丝印铁律**：纯英文 `Times New Roman`、中文/混排 `KaiTi`（默认同位号 `45 × 6 mil`，板面不印日期）；排针引脚一格一字居中、相邻同网合并共框并**直接写入排针封装本体**。
  5. **法拉第笼与交付**：四层 `F.Cu/B.Cu` 铺 GND（自动去孤铜）+ `In1.Cu` 主地 + `In2.Cu` 20H 内缩电源；接地 SMD 焊盘 `≤ 1.8 mm` 就近下地孔 + 四边距边 `1.0 mm` 围栏地孔；定稿必交付《`PCB_工艺与叠层参数表.md`》。

---

## 一、KiCad 10 环境基线与封装库混搭

- **EDA 与 Python 栈**：使用国外 **KiCad 10.0+ 官方原版**（切勿同大版本混装华秋版以免 `%APPDATA%\kicad\10.0\` 配置冲突）；原理图侧通过 `uv` 调用 `kicad-sch-api` / `easyeda2kicad`，PCB 侧直接调用 KiCad 自带 `python.exe` 驱动原生 `pcbnew`。
- **封装库黄金混搭方案（默认执行）**：
  - **贴片阻容（0201–2512）**：统一调用全局库 **`Allegro_Passives`**（`C:\Users\tianhen\Documents\KiCad_Personal_Libs\Allegro_Passives.pretty\`，如 `Allegro_Passives:C_0603_Allegro`、`Allegro_Passives:R_0603_Allegro`）。
  - **本机永久自定义库 `LCSC_Personal`**：卧插 `SMA-KE-2`、M3 星月孔、**实验室 4P 2.54 mm `ZX-XH2.54-4PZZ`（`C7429634`）** 等 KiCad 专属坐标放置口诀，**查阅 `references/personal-libs-index.md`**。
  - **其余所有器件**：通过 `easyeda2kicad --full --lcsc_id=Cxxxxx` 拉取立创官方符号、封装与 3D 模型归入项目本地库；若有独立 `.elibz2` 文件（含 SMD/通孔/槽孔/星月缝合孔/多段丝印框），运行 `uv run python <skill>/scripts/elibz2_to_kicad_mod.py <in.elibz2> <out.kicad_mod>` 1:1 转换。
- **KiCad 10 API 避坑手册**：遇到符号旋转或属性序列化异常时查阅 `references/kicad10-pitfalls.md`。

---

## 二、四步确定性脚本与门禁流水线

### 1. 原理图脚本生成与 KiCad 10 自动后处理
若尚无定稿选型与引脚约束，先调用 `hardware-arch-design`。编写原理图生成脚本时，直接复用内置基建模块 **`scripts/kicad10_sch_helper.py`**：
- **GUI 锁文件护栏（`TARGET_LOCKED`）**：写入前自动检测同目录是否存在 KiCad GUI 锁文件 `~<name>.lck`（打开中的 GUI 退出/保存会从内存覆盖磁盘外部改动），存在则默认阻断（显式传 `allow_open=True` / `--allow-open` 豁免后须在 KiCad 执行 `File > Revert`）。
- 使用 `SchBuilder(sch)` 统一按 `2.54 mm (100 mil)` 网格落件，2 脚器件一律调用 `lr_pins(ref)` / `tb_pins(ref)` 获取真实世界坐标连线；未用脚打 `no_connect`，电源入口挂 `PWR_FLAG`。
- 保存后调用 `postprocess_kicad10_sch(sch_path)`（或命令行 `uv run python <skill>/scripts/kicad10_sch_helper.py <xxx.kicad_sch>`），一键完成 KiCad 10 文件头升级、`private` 属性安全剥离、`LCSC` 顶层 `(hide yes)` 注入及 `0° / 90° / 180° / 270°` 全角度 `Reference / Value` 水平外移。

### 2. 原理图硬门禁 + 符号自检 + 网表 Diff + 独立子代理盲审
每次生成或修改原理图后，未全绿前严禁进入 PCB 阶段：
1. 运行确定性门禁（若为改板重构，追加 `--diff-net <参考.tel|参考.net>` 逐引脚核对；若含自建/转换 `.kicad_sym`，先跑 `sym` 子命令拦截 ERC 查不出的**同坐标重合引脚**、非 100 mil 离格引脚与全 `unspecified` 电气类型）：
   ```powershell
   uv run python "<skill>/scripts/kicad_gate_check.py" sym "<xxx.kicad_sym>"
   uv run python "<skill>/scripts/kicad_gate_check.py" sch "<xxx.kicad_sch>"
   ```
   强制达成：**0 ERC Error**、**0 同坐标重合引脚**、**0 2 脚器件自短路（覆盖 `R/C/L/FB/F/D/LED/TVS`）**、**0 多折点导线穿体**、**0 竖排压字**，并核验全部 LED 极性（`1=K, 2=A`）。
2. 调用 `kicad-cli sch export pdf` 导出 PDF 目视核查分区排版与文字间距。
3. **派发独立盲审子代理**：仅提供 `.net` 网表 + `BOM_选型说明.md` + `datasheet_constraints.md` + 原理图 PDF（隐去设计者自评），按五档标准与防幻觉锚定纪律独立审查电气隐患与版面瑕疵，`blocker` 必须清零。

### 3. PCB 精确几何生成（复用 `pcbnew` 构件库）
确认完必问四要素后，使用 KiCad 自带 `python.exe` 导入 **`scripts/kicad10_pcb_helper.py`** 编写布局布线脚本：
- 调用 `add_edge_cuts(board, w, h, r=0.5)` 生成左下角 `(0, 0)` 原点微圆角板框；
- 全程通过内置 `< 120°` 角度熔断器的 `add_poly()` / `route_45()` 精确布线；
- 调用 `add_silk_text()`（自动按中英文切换 `KaiTi` / `Times New Roman`）及 `annotate_header_box_silk()`（直接向排针板内 `FOOTPRINT` 写入一格一字居中、相邻同网合并共框丝印）；
- 信号线布完后调用 `stitch_gnd_and_edge_fence()` 自动为超 `1.8 mm` 的接地 SMD 焊盘安全补地孔，并生成四边距边 `1.0 mm` 对称围栏地孔；最后调用 `sync_kicad_pro_rules()` 将最小线宽/线距/阻焊规则同步写入 `.kicad_pro`。

### 4. PCB 硬门禁 + 原理图↔PCB 跨端校验 + 嘉立创生产包导出
1. 运行 PCB 硬门禁与**原理图↔PCB 跨端等价性校验**（极高密 BGA 板若确需盘中孔须经用户确认后显式传 `--allow-vip`；若用户在 GUI 旋转/改过图，必须重跑 `verify` 捕捉贴脚标签静默互换）：
   ```powershell
   uv run python "<skill>/scripts/kicad_gate_check.py" pcb "<xxx.kicad_pcb>"
   uv run python "<skill>/scripts/kicad_gate_check.py" verify "<xxx.kicad_sch>" "<xxx.kicad_pcb>"
   ```
   强制达成：**0 DRC Error**、**0 Unconnected**、**0 断头线/悬空孔**、**0 `< 120°` 锐角/直角**、**0 未授权盘中孔**、**原理图↔PCB 焊盘级连通等价（0 裂网/并网/漏件/封装漂移/`DNP` 或 `in_bom` 标志失配）**，并核查全板接地 SMD 焊盘 `≤ 1.8 mm` 地孔覆盖率。
2. 调用 `kicad-cli pcb render --side top/bottom` 导出正反面高清 3D 渲染图目视复核，并输出《`PCB_工艺与叠层参数表.md`》。
3. **打板 / SMT 生产文件一键导出与防旧版校核**：当用户需要投板或下单嘉立创 SMT 时，运行：
   ```powershell
   uv run python "<skill>/scripts/export_jlcpcb_fab.py" "<xxx.kicad_pcb>" --sch "<xxx.kicad_sch>"
   ```
   自动打包嘉立创标准 Gerber + Excellon 钻孔 `.zip`、合并 BOM CSV 与 CPL 坐标 CSV，并自动执行 **Gerber 包完整性自检**（必备层齐全、铜层数匹配、**Outline Gerber 外框与 `.kicad_pcb` `Edge.Cuts` 偏差 ≤ 1 mm 防导出旧版**、钻孔坐标落在板框内）。

---

## 三、可选零造轮子外挂（`akcli`）与跨端协同

- **按需挂接 `akcli`（MIT / 纯标准库零依赖，无需重复造轮子）**：当需要前级 SPICE 仿真、深度启发式规则预审或库文件哈希基线锁定时，按需调用 `uvx --from akcli-kicad akcli ...`：
  - `akcli sim <sch> --sim <sim.json>`：直调 KiCad 自带 `libngspice*.dll` 做瞬态/AC/扫描断言与二极管表格拟合（注意 SPICE 规则：KiCad `1M` → `1MEG`、二极管按引脚名 `A/K` 而非编号排端子、上界断言必配下界防断路零值假通过）；
  - `akcli review analyze <sch> --profile deep --pcb <pcb>`：补充查 USB-C CC `5.1 kΩ`、I²C 上拉窗口、跨电压域 IO 耐压、EN 浮空与 EMC 预审；
  - `akcli library audit . --write-baseline`：投板前冻结项目符号/封装/3D 模型 SHA-256 基线。
- **安全与汇报纪律**：修改前先简述方案；旧文件归档或备份严格遵循 `file-backup-cleanup` 规范；汇报必须附带实测门禁精确数字与可点击文件路径。
- **导入嘉立创 EDA 协同**：若需将定稿 KiCad 工程导入嘉立创 EDA 专业版微调或修复导入后规则/封装报错，联动调用 `lceda-pro-vibe-hardware`。
