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
