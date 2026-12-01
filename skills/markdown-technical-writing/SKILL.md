---
name: markdown-technical-writing
description: 编写、修改或检查 Markdown 技术文档时，规范普通数值、物理量、单位与 LaTeX 数学公式写法，规范技术配图（电路图、曲线图、框图）的 HTML 混排尺寸控制与按需单文件 Base64 打包，并检查渲染兼容性。适用于电子信息学习笔记、实验报告、技术说明及含公式或配图的 Markdown 文档；纯文本或纯代码任务不触发。
---

# Markdown 技术文档规范

## 普通文本与公式

- 简单数值、物理量和常用单位用清晰的普通文本，例如 5 kHz、100 Hz、R = 10 kΩ、C = 10 nF、2 Vpp、100 μs。不要为简单单位套 LaTeX。
- 复杂公式、分式、传递函数、多步推导，以及带下标的变量使用规范 LaTeX。简单的下标变量可用行内数学，例如 `$V_{\mathrm{in}}$`；具体分隔符应与目标查看器兼容。
- 复杂公式独占一行，采用显示数学的 `$$` 分隔符；起止分隔符各占一行，公式块上下各留一空行，交给支持 MathJax 或 KaTeX 的 Markdown 查看器渲染。
- 不把需要渲染的公式放入代码块或反引号。只有说明 Markdown/LaTeX 源码时才使用代码展示，并明确这是源码示例。

## 示例

简单参数写成普通文本：

R = 10 kΩ，C = 10 nF，输入信号为 5 kHz、2 Vpp。

以下代码块仅展示公式块的 Markdown 源码；实际技术文档中的公式应移除外层代码围栏：

```markdown
一阶 RC 低通滤波器的传递函数为：

$$
H(s) = \frac{V_{\mathrm{out}}(s)}{V_{\mathrm{in}}(s)} = \frac{1}{1+sRC}
$$

其中，R 和 C 分别表示电阻与电容。
```

## 技术配图排版与打包规范

涉及电路原理图、数据手册特性曲线、波形图等图片时，提供两种交付模式：

### 1. 默认模式（外挂配图目录 + HTML 精细混排）

日常编写技术笔记默认采用本模式，以保持 `.md` 源码干净易读：
- **目录约定**：本地图片统一放入同级配图子目录（推荐命名 `notes_assets/`），移动文档时提示用户将 `.md` 与该配图目录保持同级一并移动。系统架构与信号流优先使用原生 `mermaid` 代码块绘制以减少外部文件依赖。
- **拒绝大图霸屏与表格硬拼**：弃用无法控宽的原生 `![]()`，以及带多余边框线的 Markdown 表格拼图；统一使用 HTML `<figure>` 控制比例居中，多图对比使用 `display: flex` 无边框横排。
- **画幅推荐比例**：近方或竖向电路框图推荐 `width: 45%～50%; max-width: 440px;`；宽幅原理图推荐 `width: 65%～70%; max-width: 640px;`。若裁剪图内部已自带原版图题，`<figcaption>` 仅补充页码出处或关键导读，避免标题重复。

单图居中与双图并排标准模板：

```html
<figure style="text-align: center; margin: 16px 0;">
<img src="notes_assets/fig7-1.png" alt="基本电源和信号连接" style="width: 48%; max-width: 420px; border-radius: 6px;">
<figcaption style="color: #666; font-size: 13px; margin-top: 6px;">来源：数据手册第 12 页（片内 4 颗 25 kΩ 激光微调电阻连接）</figcaption>
</figure>

<div style="display: flex; gap: 24px; justify-content: center; align-items: flex-start; margin: 18px 0;">
<figure style="width: 44%; max-width: 360px; margin: 0; text-align: center;">
<img src="notes_assets/fig_inv.png" alt="反相放大模态" style="width: 100%; border-radius: 6px;">
<figcaption style="color: #666; font-size: 13px; margin-top: 6px;">Logic = 0 等效模态（<i>G</i> = −1 反相器）</figcaption>
</figure>
<figure style="width: 44%; max-width: 360px; margin: 0; text-align: center;">
<img src="notes_assets/fig_buf.png" alt="同相缓冲模态" style="width: 100%; border-radius: 6px;">
<figcaption style="color: #666; font-size: 13px; margin-top: 6px;">Logic = 1 等效模态（<i>G</i> = +1 同相缓冲器）</figcaption>
</figure>
</div>
```

- **Typora / CommonMark 混写三条硬性防崩铁律**：
  1. **块内严禁空行**：`<figure>...</figure>` 或 `<div>...</div>` 块内部严禁出现任何空白行，否则 Markdown 解析器会提前结束 HTML 块导致后半段标签裸露为纯文本。
  2. **行首严禁缩进**：HTML 标签行首一律顶格（严禁 4 空格或 Tab 缩进，防止被解析为代码块）。
  3. **HTML 块内禁用 `$...$` 公式**：CommonMark 在 HTML 块内不解析 Markdown 行内数学公式，`<figcaption>` 中如需斜体变量或上下标，必须改用原生 HTML 标签（如 `<i>G</i>`、`V<sub>in</sub>`）或纯文本，避免 `$` 符号原样裸露。

### 2. 按需可选模式（脚本级单文件 Base64 内嵌打包）

仅当用户明确要求“单文件带走”“不想带图片文件夹”或“内嵌图片”时启用：
- **严禁大模型手敲 Base64**：绝对禁止在模型生成回复或编辑工具中直接拼写长串 Base64 编码（浪费大量上下文 Token 且极易截断报错）。
- **标准脚本化流程**：先按默认模式生成外挂图片版 `.md`，随后调用本技能自带脚本完成无损压缩与内嵌（黑白数据手册线稿自动执行 16 阶灰度调色板量化，体积通常可缩减 65% 以上且肉眼零损；彩色图保留色彩优化）：

```powershell
uv run --with pillow python "<skill-dir>/scripts/embed_images.py" "path/to/note.md"
```

## 输出检查与查看环境

- 检查数学分隔符、花括号和环境是否闭合，命令与上下标是否完整；确认独立 `$$` 公式块上下均留有空行，避免乱码、半截 LaTeX 和显示为正文的 `$$` 或未转义货币符号 `\$`。
- 含 HTML 配图时，静态检查 `<figure>` / `<div>` 是否成对闭合、块内是否零空行、行首是否零缩进、外挂图片相对路径是否真实存在。
- 目标查看器已知时（如 Typora、Obsidian、VS Code），使用其支持的语法；源码检查通过不等于渲染已验证，无法打开目标预览时，如实说明尚未验证实际渲染，不声称公式或配图已成功显示。
- 普通 Markdown 查看器若不支持数学或 Mermaid 渲染，优先说明环境限制并建议使用支持 MathJax / KaTeX 的查看器。本技能维护 Markdown 表达规范，不改变用户指定的交付格式。
