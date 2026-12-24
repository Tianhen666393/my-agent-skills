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
- KiCad 9/10 的 IPC API 仅支持运行中的 **PCB 编辑器**，尚不支持原理图编辑器与无头模式；无头脚本化批处理仍以 `kicad-sch-api`（原理图）+ KiCad 自带 `python.exe` `pcbnew`（PCB）+ `kicad-cli`（ERC/DRC/渲染/导出）为最稳主力栈。
