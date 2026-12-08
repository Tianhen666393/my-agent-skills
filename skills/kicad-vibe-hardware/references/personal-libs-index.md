# 本机永久自定义封装库索引（`LCSC_Personal`）

本文件采用**按需读取**机制：仅当项目使用本机永久自定义立创器件（如卧插 SMA、M3 星月定位孔等）或新增 `.elibz2` 永久器件时查阅。

- **全局封装库路径**：`C:\Users\tianhen\Documents\KiCad_Personal_Libs\LCSC_Personal.pretty\`
- **配套 3D 模型路径**：`C:\Users\tianhen\Documents\KiCad_Personal_Libs\LCSC_Personal.3dshapes\`
- **KiCad 10 注册库名**：`LCSC_Personal`（已注册于 `%APPDATA%\kicad\10.0\fp-lib-table`）

---

## 1. 卧插 SMA 母座：`LCSC_Personal:SMA-KE-2`

- **选库铁律**：项目需要**卧插/板边夹板式 SMA 口**时，**默认优先直接调用 `LCSC_Personal:SMA-KE-2`**（禁止误用 KiCad 官方安费诺 `SMA_Amphenol_132289_EdgeMount`，其上下地脚中心距为 `8.50 mm`，比国产 `SMA-KE-2` 宽出 `3.40 mm` 会导致焊不上）。
- **对应实物与 3D 模型**：国产常见夹板卧插 `SMA-KE-2`（立创料号 `C496550` / `BWSMA-KE-P001`）；已绑定 `SMA-KE-2.step` 3D 模型（`offset=(2.7, 0, -0.8)`、`rotate=(0, 270, 0)`）。
- **原理图符号搭配**：直接使用 KiCad 原生 **`Connector:Conn_Coaxial`**（Pin `1` = 中心 RF 信号，Pin `2` = 外壳 GND）。封装已将立创原编号对齐为 `1`（中心信号 `4.80 × 1.20 mm`）与 `2`（正反 4 个**加宽易焊型地焊盘** `4.80 × 1.70 mm`，中心距 `Y = ±2.55 mm`）。
- **板框严丝合缝对齐规则（`2.7 mm` 口诀）**：
  - 封装 `F.Fab` 层在 `X = +2.700 mm` 处保留了 `PCB EDGE` 板边参考线（未放 `Edge.Cuts` 以避免 DRC 报板框线重叠），焊盘靠板边边缘距参考线精确为 **`0.30 mm`**。
  - 板级 DRC 规则将“铜皮到板边最小间距（`copper_edge_clearance`）”设为嘉立创标准的 **`0.30 mm`**，按以下坐标放置即可 **0 DRC 报错**且参考线与板框完全重合：

| 安装板边 | 封装旋转角度 | 封装原点坐标 | 对齐效果 |
| :--- | :---: | :--- | :--- |
| **左边**（板框 `X = 0`，朝左伸出） | `180°` | `X = 2.7 mm` | 参考线精确重合 `X = 0` |
| **右边**（板框 `X = W`，朝右伸出） | `0°` | `X = W - 2.7 mm` | 参考线精确重合 `X = W` |
| **上边**（板框 `Y = Y_top`，朝上伸出） | `90°` | `Y = Y_top + 2.7 mm` | 参考线精确重合上板框 |
| **下边**（板框 `Y = Y_bot`，朝下伸出） | `270°` | `Y = Y_bot - 2.7 mm` | 参考线精确重合下板框 |

---

## 2. M3 星月定位孔：`LCSC_Personal:MountingHole_3.2mm_M3_XingYue_v2`

- **来源**：1:1 无损转换自 `星月孔-第二版.elibz2`。
- **原理图符号搭配**：直接使用 KiCad 原生 **`Mechanical:MountingHole_Pad`**（1 脚；接地屏蔽接 `GND`，电气浮空打 `No Connect`）。
- **几何参数**：中心 `Ø3.20 mm` 金属化钻孔 / `Ø6.00 mm` 焊盘，外圈 `R = 2.30 mm` 均匀分布 8 颗 `Ø0.90 mm` 星月缝合过孔（全编为焊盘 `"1"`，天然共网 0 DRC 报错）。
- **禁布参考**：`F.CrtYd` 直径 `6.50 mm`；布局布线时孔心周围 `R ≥ 3.3 mm` 避免走无关信号线或打其它网络过孔。

---

## 3. 后续追加规范

- 新增常用自定义 `.elibz2` 器件时，转换并放入 `C:\Users\tianhen\Documents\KiCad_Personal_Libs\LCSC_Personal.pretty\`，同步在此文件追加一节索引即可，**无需改动主 `SKILL.md`**。
