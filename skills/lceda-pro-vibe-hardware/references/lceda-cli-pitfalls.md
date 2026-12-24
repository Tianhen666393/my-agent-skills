# 嘉立创 EDA 专业版 CLI / API 实战避坑与 MCP 配置参考

## 1. Windows PowerShell 捕获输出避坑

`lceda-pro.exe` 是 Windows GUI 子系统程序，PowerShell 默认不等待且不捕获其 stdout：

```powershell
# 错误写法（返回空字符串 / 空文件）：
$out = & lceda-pro doctor
& lceda-pro --help > help.txt

# 正确写法（任选其一）：
cmd /c "lceda-pro doctor 2>&1"
lceda-pro doctor | Out-String
```

## 2. KiCad 导入嘉立创 EDA 的 4 个高频坑

1. **过孔内外径规则写反**：
   - KiCad 导入器会把 `Physics["Via Size"].viaSize.form` 里的 `viaInnerdiameterMin/Default/Max` 与 `viaOuterdiameterMin/Default/Max` 数值填反，导致全板所有 `0.3 mm / 0.6 mm` 过孔报物理错误。
   - 通过 `eda.pcb_Drc.overwriteCurrentRuleConfiguration()` 换正后即可归零。
2. **原理图元件丢失封装属性**：
   - 导入后 PCB 上所有封装其实都已存入工程内部库（`libraryUuid` 为当前工程 UUID），只是工程库器件定义里 `Footprint` 为空。
   - **切忌在补绑封装前点“从原理图更新到 PCB”**，否则会误删 PCB 上已有器件。先运行 `scripts/fix_kicad_import.js` 回写封装，再按需在 UI 点“导入更新”统一同型号器件的封装副本 UUID。
3. **`PWR_FLAG` 报电源短接警告**：
   - `PWR_FLAG` 是 KiCad ERC 专用虚拟符号，嘉立创 EDA 会将其视作普通网络 `PWR_FLAG` 导致与 `GND` 报短接警告，直接删除原理图上所有 `netflag` 类型的 `PWR_FLAG` 即可。
4. **添加泪滴后报大量铺铜间距错误 & 孤立泪滴**：
   - 在嘉立创 EDA 中添加泪滴后，必须重建全部覆铜（`Shift + B` 或 `eda.pcb_PrimitivePour.rebuildAllCopperRegions()`），否则原铜皮会压在新泪滴上。
   - 官方扩展 API 当前未开放 `TearDrop` 图元单独删除接口；若极个别焊盘出现无网络名（`泪滴 -`）的孤立泪滴报错，需用户在 UI 切换到对应层双击报错定位后按 `Delete` 删除或重新生成泪滴。

## 2.5 原生绘制与真机运维 10 条高频避坑

1. **默认图框为 A4 (`1170 × 825`，单位 10 mil)**：大电路不先换 A3/A2 图框直接放器件会触发大量 `网络图元超出图框外` 警告。
2. **多脚/极性器件引脚号差异**：立创库与 KiCad 存在显著差异（实测案例：`AMS1117` 4 脚为 `VOUT`、`LED` 为 `1=A/2=K`、`SMA-KE-2` 为 `5=信号/1~4=GND`、个人库 `9V转接模块` 为 `1=IN-/2=IN+/3=OUT-/4=OUT+`），必须先用 `getAllPinsByPrimitiveId` 实测再连线。
3. **`pcb_MathPolygon` 的 `'R'` 简写方向陷阱**：在 Y 轴向上的 PCB 坐标系中，`'R'` 矩形可能向 `-Y` 延伸至板框外部；覆铜轮廓一律改用显式闭合折线 `[x1, y1, 'L', x2, y1, x2, y2, x1, y2, x1, y1]`。
4. **立创封装原点与 0° 朝向校准**：切勿把 KiCad 坐标与旋转角直接硬套到立创原厂封装上；先查焊盘分布与外形包围盒校准旋转角，再用 45° 倒角折线布线，严禁 90° 直角。
5. **前景窗口 DRC 约束**：EasyEDA 窗口最小化或被遮挡在后台时，webview 内的 DRC 画布重算可能永远挂起；若 `pcb_Drc.check` 超时，须先将编辑器切至前台后**仅重试一次**，严禁循环重试把多个重算任务堆死进程。
6. **真保存与重载复核（不信 autosave 与 `ok: true`）**：`invoke` 返回外层 `ok: true` 或后台防抖自动保存均不能证明已持久化；重大改动收尾须显式保存并验证保存布尔值，重载后重新读取关键对象与 DRC 确认不回退。
7. **`delete()` / `modify()` 假成功与 ID 瞬时漂移**：① 删一条分支线后宿主会把相邻共线主干合并成一个**全新 `primitiveId`**，继续拿旧 ID 删线会失效或残留；② 封装内嵌过孔（如 QFN EPAD 散热孔）调 `delete()` 虽返回 `true`，但下次保存重载会原地复活（须靠改绑定网络或改封装处理）；③ 删线/改铜后若突现大面积同网（尤其 GND）开路，是铺铜连通态过期，先 `rebuildAllCopperRegions()` 再判 DRC。
8. **SDK 批量读取 `0.1 mil` 截断导致修改/加锁写坏过孔**：`getAll()` 批量返回的过孔/线段尺寸常按 `0.1 mil` 显示取整（如 `24.02/12.01 → 24/12`），若只传 `{ primitiveLock: true }` 调 `modify()`，宿主会把取整值覆盖写回；修改或加锁前应先调 `toAsync() + reset()`（若支持）读取精确几何并随修改字段一并传入。
9. **`otherProperty` 平台投影键覆写全板位号事故**：器件库记录的 `otherProperty` 常自带 `Designator: "C?"` 等占位键；批量合并属性时严禁带入 `Designator` / `Unique ID` / `Name` / `Add into BOM` / `Manufacturer*` / `Supplier*`，否则平台会同步覆盖顶层位号导致整板变 `U?`/`C?`。
10. **内电层（PLANE）双暗坑 & 新网表接口**：① 先把内层翻成负片 `PLANE` 再新建异网过孔，可能缺失反焊盘触发 `Hole/Via to Plane Zone`（可通过重载 + 重建覆铜并查 DRC 确认）；② 文档重载后内电层铺铜可能对 `pcb_PrimitivePour.getAll()` 不可见，不可据此误判无铺铜而重复叠铺，以 DRC 连通性为最终仲裁；③ 官方逐步废弃 `sch_Netlist.getNetlist()`，优先探测 `sch_ManufactureData.getNetlistFile()` 并保留旧接口回退兼容。

## 3. 配置为原生 MCP Server（按需）

嘉立创 EDA 专业版 V4.1.70+ 原生内置 MCP Server，无需额外安装第三方桥接插件：

### stdio 模式（本地 AI 客户端：Claude Code / Cursor / Antigravity / Codex）
```json
{
  "mcpServers": {
    "lceda-pro": {
      "command": "lceda-pro",
      "args": ["--mcp", "stdio"]
    }
  }
}
```

### HTTP 模式（远程或跨进程调用）
```powershell
lceda-pro --mcp http --host 127.0.0.1 --port 3030 --token <your-token>
```

> **提示**：即便不配置 MCP，只要终端可调用 `cmd /c "lceda-pro ... 2>&1"`，Agent 也已经具备与 MCP 完全等价的会话接管、动态查 API 与执行 JS 能力。
