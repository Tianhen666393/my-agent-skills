# KiCad 10 + Python 自动化实测避坑手册

以下均为 Windows + **KiCad 10.0.8 官方原版** + **`kicad-sch-api 0.5.6`** + **`pcbnew 10.0.8`** 实机踩坑验证后的确定性解决方案。

---

## 1. 原理图侧（`kicad-sch-api` + `kicad-cli`）

### 坑 1：KiCad 10 符号库中 `Crystal_GND24` 的 `private` 属性导致加载失败
- **现象**：`kicad-cli sch erc` 报 `加载原理图失败 (exit code 3)`。
- **根因**：KiCad 10 官方库新增 `(property private "KLC_S3.3" "...")`，`kicad-sch-api 0.5.6` 会将其错误序列化为 `(property "private" "KLC_S3.3" 无引号文本)`，且文件头仍写 KiCad 9 的 `(version 20250114)`。
  - 修复：直接调用 `scripts/kicad10_sch_helper.py` 中的 `postprocess_kicad10_sch()`，自动完成：
  1. 将头部 `(version 20250114)` 替换为 `(version 20251024)`，`(generator_version "9.0")` 替换为 `(generator_version "10.0")`；
  2. 用括号深度匹配删除 `(property "private" ...)` 完整子块（仅影响库注释检查，电气 100% 正常）。

### 坑 2：KiCad 10 隐藏属性 `(hide yes)` 的语法位置
- **现象**：把 `(hide yes)` 写在 `(effects ...)` 内部在 KiCad 10 中无效，导致 `LCSC` 料号满图飘紫字压住导线。
- **修复**：KiCad 8/9/10 规范中 `(hide yes)` 必须放在 `(property "LCSC" ...)` 顶层、紧跟 `(at ...)` 之后。

### 坑 3：`kicad-sch-api` 旋转 90°/270° 后引脚坐标与 KiCad 渲染镜像
- **现象**：硬写 `pin("LED1", "2")` 或 `pin("R4", "1")` 在旋转 90° 后容易把导线穿过元件本体造成**自短路**或 **LED 反接**，而 ERC 查不出阻容自短路！
- **修复**：
  1. 封装通用辅助函数 `lr_pins(ref)`（按 X 坐标排序返回 `(左脚, 右脚)`）与 `tb_pins(ref)`（按 Y 坐标排序返回 `(上脚, 下脚)`）；
  2. `Device:LED`（1=K 阴极，2=A 阳极）竖放时用 `rotation=90` 配合 `tb_pins()`，并在门禁脚本中强制运行**2 脚器件自短路断言**和**LED 极性打印核验**；
  3. `Device:Crystal_GND24` 尽量保持 `rotation=0`（避免旋转后隐藏引脚 4 偏移未连）。

### 坑 4：SOT-23 三极管 `S8050` 引脚映射错用 TO-92 符号
- **现象**：`Transistor_BJT:S8050` 继承自 `Q_NPN_EBC`（TO-92 直插，`1=E, 2=B, 3=C`），若直接配 `SOT-23` 封装会导致 B/E 接反。
- **修复**：SOT-23 贴片 `S8050` 必须使用 **`Transistor_BJT:Q_NPN_BEC`**（`1=B, 2=E, 3=C`），并将 Value 设为 `S8050`。

### 坑 5：中小器件 `Reference / Value` 压在符号本体上或旋转 90° 后竖排
- **现象**：`kicad-sch-api` 旋转阻容/电感/磁珠/LED 后，默认文字留在元件中心；且在 KiCad 10 中，实例化属性 `(at x y angle)` 的角度会与器件自身旋转角**叠加**——若给 `rotation=90°` 器件写 `angle=0`，文字反而会在画布上呈 **90° 竖排压住本体**！
- **修复**：保存前遍历实例化 `(symbol (lib_id ...))`，按元件朝向统一将 `Reference / Value` 偏移至外侧；对于 `rotation=90°` 水平放置的器件，属性角必须设为 **`90`**（`90° + 90° = 180° → 0°` 水平显示），并用 `kicad_gate_check.py sch` 第 4 项自动巡检 0 竖排文字与 0 导线穿体。

---

## 2. PCB 侧（`pcbnew 10.0.8` + `kicad-cli`）

### 坑 6：`PCB_SHAPE` 圆弧 API 变更
- **现象**：KiCad 10 `pcbnew.PCB_SHAPE` 不再支持 `SetMid()`。
- **修复**：使用三点法 `arc.SetArcGeometry(start_vec, mid_vec, end_vec)`。

### 坑 7：`.kicad_pro` 默认 0.20 mm 最小线宽导致上百条 `track_width` DRC 报错
- **现象**：脚本里设了 `ds.m_TrackMinWidth = FromMM(0.12)`，但 `kicad-cli pcb drc` 优先读 `.kicad_pro` 里的 `min_track_width`（默认 0.20 mm），导致 5.3 mil / 6 mil 走线全部报错。
- **修复**：生成 PCB 时同步更新 `.kicad_pro` 中 `board.design_settings.rules` 的 `min_track_width`、`min_clearance`、`solder_mask_clearance` 等字段。

### 坑 8：禁止对关键网络与 GND/电源过孔使用“盲拉直线”或“通用 A* 瞎绕”
- **教训**：
  1. USB 90 Ω 差分对、晶振与电源主干必须按几何坐标手工规划平行通道，绝不交给 A* 自动绕线（否则会出现穿电阻肚皮、差分不平行、葫芦过孔）；
  2. 焊盘下地/下电源打过孔时，禁止只检查过孔终点空位就盲拉直线过去（极易横穿旁边焊盘与走线造成短路）；
  3. 4 层板 `F.Cu` / `B.Cu` 铺设 GND 铜皮时，必须开启 `pcbnew.ISLAND_REMOVAL_MODE_ALWAYS` 自动清除孤立死铜，并按叠层设置 `≥ 3H` 避让间距（`3313` 取 0.30 mm），防止残留无回流的悬空孤岛铜皮。

### 坑 9：KiCad 9/10 官方 IPC API（`kicad-python`）边界
- KiCad 9/10 的 IPC API 仅支持运行中的 **PCB 编辑器**，尚不支持原理图编辑器与无头模式；无头脚本化批处理仍以 `kicad-sch-api`（原理图）+ KiCad 自带 `python.exe` `pcbnew`（PCB）+ `kicad-cli`（ERC/DRC/渲染/导出）为最稳主力栈（待 KiCad 11 正式版补齐原理图与规则 IPC API 后再按需演进）。

---

## 3. 文件格式、库表与人机协同 4 条隐蔽硬坑

### 坑 10：磁盘名称 `{...}` 转义导致符号/封装比对误判缺失
- **现象**：含 `/`、`"`、`:` 等字符的符号名或 `lib_id`（如 `SMD1812P050TF/30`）在 `.kicad_sym` / `.kicad_sch` 磁盘原文中会被 KiCad 写成 `{slash}`（`SMD1812P050TF{slash}30`），脚本做原始字符串比对时会误判“器件缺失”。
- **修复**：比对名称前统一做 `{slash}`→`/`、`{colon}`→`:`、`{dblquote}`→`"` 等反转义归一化，写回磁盘时恢复转义形式以保持 KiCad 零 diff。

### 坑 11：原理图属性 `(at x y angle)` 是页面绝对坐标，非相对符号原点
- **现象**：脚本直接平移 `(symbol (at x y))` 但未平移其内部各 `(property ... (at ...))`，导致上百个位号和阻容值残留在旧坐标满图飘飞；相反，实例化 `(pin "N" (uuid ...))` 本身不携带 `(at)`，由 `lib_symbols` 变换派生。
- **修复**：平移器件必须同步平移其全部属性 `(at)`，绝不向实例化 `(pin ...)` 注入 `(at)`。

### 坑 12：KiCad 10 全局库表采用嵌套 `(type "Table")` 间接指向
- **现象**：KiCad 10 用户级 `%APPDATA%\kicad\10.0\fp-lib-table` / `sym-lib-table` 可能只有一条 `(lib (name "KiCad") (type "Table") (uri "..."))` 间接条目；若解析器不递归展开 `type "Table"`，会把 `Device`、`power` 等全部官方标准库误报为“未注册”。
- **修复**：读取全局库表时必须按深度与防循环保护递归展开 `(type "Table")` 指向的真实表文件。

### 坑 13：KiCad GUI 打开持锁覆盖 + 旋转对称 2 脚件导致贴脚标签静默互换
- **现象**：① KiCad GUI 打开工程时会在同目录生成 `~<文件名>.lck`，并在退出/保存时从内存覆盖外部脚本写盘结果（修改 `kicad_common.json` 自定义变量同样会被退出覆盖）；② 在 eeschema GUI 中将带贴脚标签的 2 脚对称器件旋转 180° 或镜像时，标签坐标不动而引脚对调，**ERC 全绿但两条网络静默互换**！
- **修复**：① 所有外部写入前默认检查 `~*.lck` 锁文件阻断竞争（`TARGET_LOCKED`），若强制放行须立即在 KiCad 中执行 `File > Revert`；② 每次人工在 GUI 改动过原理图后，必跑 `kicad_gate_check.py verify <sch> <pcb>` 或 `sch --diff-net` 按引脚连通等价类抓隐蔽拓扑漂移。

### 坑 14：自建/转换符号库“同坐标重合引脚”导致 ERC 失明短路
- **现象**：手写或脚本转换 `.kicad_sym` 时若把两个不同引脚放在同一连接坐标，KiCad 会将其视为同一电气节点直接短接，且 **ERC 不会报错**。
- **修复**：每次新增或转换自定义符号库后运行 `kicad_gate_check.py sym <xxx.kicad_sym>`，硬拦截非显式堆叠的同坐标重合引脚、非 `100 mil` 离格引脚及过量 `unspecified` 类型引脚。
