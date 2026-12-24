# my-agent-skills

个人 AI Agent 技能仓库（Agent Skills），适用于 Codex、Antigravity (Gemini CLI)、Claude Code、CC Switch 等多 Agent 环境。

## 技能列表 (Skills)

### 一、 个人自研与深度定制技能 (Personal & Dedicated)

| 技能名称 | 目录 | 简要说明 |
| :--- | :--- | :--- |
| **file-backup-cleanup** | [`skills/file-backup-cleanup`](skills/file-backup-cleanup) | 本机全局文件安全删除（同盘日期回收站 `.agent_trash`）、操作分级授权（A/B/C 级）与工作备份集中管理（`.agent_backups` 及中文备份说明）核心安全规范。 |
| **article-to-pdf** | [`skills/article-to-pdf`](skills/article-to-pdf) | 将网页教程文章（微信公众号、CSDN 等）转为含原文排版、高清截图和页码的离线 A4 PDF，支持去广告、步聚防跨页断裂及索引自动维护。 |
| **ai-tool-ledger** | [`skills/ai-tool-ledger`](skills/ai-tool-ledger) | 维护跨 Agent 共用的 AI 工具安装台账（Excel），支持组件安装自检与核实、集中备份（`.agent_backups`）与过期自动归档（`.agent_trash`）。 |
| **baidu-netdisk-organize** | [`skills/baidu-netdisk-organize`](skills/baidu-netdisk-organize) | 百度网盘自动化分类整理：按文档/音频/截图/拍照/视频等固定桶分流、本地 OCR 与 CLIP 隐私隔离、待确认清单生成与服务端安全移动。 |
| **github-open-source-discovery** | [`skills/github-open-source-discovery`](skills/github-open-source-discovery) | 按触发词持续检索、核验并增量收录 GitHub 开源项目，包含“检索与推荐底线”、电赛与电子信息专项跟踪及到期项目定期复核机制。 |
| **markdown-technical-writing** | [`skills/markdown-technical-writing`](skills/markdown-technical-writing) | Markdown 技术文档与配图规范：规范数值单位与 LaTeX 公式排版，支持 HTML `<figure>`/`flex` 限宽并排配图及脚本级单文件 Base64 无损压缩打包，确保 Typora 与 MathJax/KaTeX 渲染兼容。 |
| **adversarial-doc-reviewer** | [`skills/adversarial-doc-reviewer`](skills/adversarial-doc-reviewer) | 学术论文与敏感方案红军对抗评审：模拟苛刻审稿人或对立视角挖掘逻辑漏洞与事实防御薄弱点，并在严格保全实验数据与事实前提下进行抗辩强化改写。 |
| **pc-app-ledger** | [`skills/pc-app-ledger`](skills/pc-app-ledger) | 本机应用安装台账管理：支持 Windows 注册表与自定义盘符智能扫描勘察、按设备（天选 5 Pro、台式机）分文件维护 6 列极简账本、路径有效性巡检与一键私有云端同步。 |
| **hardware-module-organize** | [`skills/hardware-module-organize`](skills/hardware-module-organize) | 电子信息与电赛硬件模块资料整理：按核心芯片规范命名、深度识别图纸/压缩包真实厂商并按厂商全称分层、防中文乱码安全解压与去套娃、合规归档副本并自动生成模块资料台账。 |
| **chat-to-tech-note** | [`skills/chat-to-tech-note`](skills/chat-to-tech-note) | 对话记录提纯结构化技术笔记：对多轮 AI 聊天导出记录去水提纯、清洗脏表格、联动同目录 PDF 数据手册核验截取 300 DPI 原图，并执行二次差集零丢失核查。 |
| **skill-dev-guide** | [`skills/skill-dev-guide`](skills/skill-dev-guide) | 个人 Skill 开发与维护规范：统一约束目录骨架、`openai.yaml` 与索引配套、省 Token 渐进式披露、Windows/Python 脚本安全基线，以及 `my-agent-skills` + CC Switch 无冲突分发闭环。 |
| **bom-procurement-check** | [`skills/bom-procurement-check`](skills/bom-procurement-check) | 跨平台选品比价与采购核价填表：支持电子元器件 BOM 与日常/工具耗材双模式，覆盖淘宝/1688/立创三平台比价、淘宝前台防风控检索、全维度 SKU 实机核验（规避 Windows `&skuId=` 截断）及复用母版零格式改动另存带日期采购表。 |
| **hardware-arch-design** | [`skills/hardware-arch-design`](skills/hardware-arch-design) | 硬件系统架构调研与自主选型设计：支持 0→1 全新立项、半成品除错补全与既有电路参数重算优化三大入口，覆盖多芯片方案 PK、Datasheet 逐脚硬核验与向 KiCad / 嘉立创绘图的方案拍板交接。 |
| **hardware-design-standards** | [`skills/hardware-design-standards`](skills/hardware-design-standards) | 个人跨 EDA 硬件工程规范与审板底座（SSOT）：统一维护 PCB 动手前必问清单、原理图正交直连与水平外置审美、45° 走线与零盘中孔铁律、四层法拉第笼与 `≤ 1.8 mm` 地孔覆盖、专属丝印（Times New Roman / 楷体 + 排针同网共框入封装）、实验室固定接口线序及五档盲审标准。 |
| **kicad-vibe-hardware** | [`skills/kicad-vibe-hardware`](skills/kicad-vibe-hardware) | KiCad 10 Vibe Hardware 工具驱动与门禁引擎：联动个人规范底座，内置原理图网格构建与 KiCad 10 自动后处理、ERC/自短路/多折点穿体/竖排字/网表 Diff 硬门禁、立创 `.elibz2` 全图元（含通孔/槽孔/星月缝合孔）封装转换、`pcbnew` 角度熔断构件库及嘉立创 Gerber/CPL/BOM 生产包导出。 |
| **lceda-pro-vibe-hardware** | [`skills/lceda-pro-vibe-hardware`](skills/lceda-pro-vibe-hardware) | 嘉立创 EDA 专业版（≥ V4.1.70）官方原生 CLI (`lceda-pro`) 与 MCP 工具驱动规范：联动个人规范底座，支持实时接管桌面窗口、动态查询 `eda.*` API 精准映射原理图与 PCB 操作，内置一键修复 KiCad 导入报错脚本与静态质检脚本 `lceda_lint.js`。 |
| **hardware-pcb-reviewer** | [`skills/hardware-pcb-reviewer`](skills/hardware-pcb-reviewer) | 跨 EDA（嘉立创 / KiCad 10）独立只读审板专家：联动原生 DRC、`lceda_lint.js` / `kicad_gate_check.py` 确定性机检与 `assets/` 实战正反例图多模态盲审，输出带坐标/网络/引脚锚定的五档审板报告。 |
| **excel-template-fill** | [`skills/excel-template-fill`](skills/excel-template-fill) | Excel 样表原格式保护规范：参照已有 `.xlsx`/`.xls` 样表填写或派生对比表时，强制直接复用母版、仅改值与超链接，并执行写后样式与布局 0 差异校验。 |

---

### 二、 社区开源精选与本地深度定制技能 (Curated & Customized Upstream)

以下技能衍生自开源社区优秀项目，日常由天痕根据个人多 Agent 规范进行本地路径修正、防幻觉加固与环境适配。出处及官方最新动态请见上游原仓库：

| 技能名称 | 目录 | 上游开源项目 (Upstream) | 简要说明与本地维护说明 |
| :--- | :--- | :--- | :--- |
| **find-skills** | [`skills/find-skills`](skills/find-skills) | [`vercel-labs/skills`](https://github.com/vercel-labs/skills)<br>*(by Vercel Labs)* | 查找、核实、介绍和比较开源 Agent Skills 生态技能。**天痕深度定制增强版**：中文本土化、防幻觉强制核验 skills.sh 详情页功能、标注动态查询日期，并严格执行未授权禁止私自安装安全门禁。 |
| **brainstorming** | [`skills/brainstorming`](skills/brainstorming) | [`obra/superpowers`](https://github.com/obra/superpowers)<br>*(by @obra)* | 协作式头脑风暴与架构设计：探索意图与约束、设计门禁把控、产出规范设计文档。本地版本修复了 `docs/specs/` 路径硬编码与断链依赖。 |
| **opencli-browser** | [`skills/opencli-browser`](skills/opencli-browser) | [`jackwener/OpenCLI`](https://github.com/jackwener/OpenCLI)<br>*(by Jack Wener)* | 驱动 Chrome/Edge 窗口执行页面交互、已登录会话绑定、网络请求分析与原生标签页/标签组管理（已同步至 `@jackwener/opencli@2.0.3`）。 |
| **opencli-usage** | [`skills/opencli-usage`](skills/opencli-usage) | [`jackwener/OpenCLI`](https://github.com/jackwener/OpenCLI)<br>*(by Jack Wener)* | OpenCLI 工具体系总入口与使用指南：提供命令发现、JSON 结构化输出、多配置文件与内置技能读取规范（已同步至 `@jackwener/opencli@2.0.3`）。 |
| **opencli-adapter-author** | [`skills/opencli-adapter-author`](skills/opencli-adapter-author) | [`jackwener/OpenCLI`](https://github.com/jackwener/OpenCLI)<br>*(by Jack Wener)* | 编写与完善 OpenCLI 站点 JS 适配器：结合实时页面侦察、网络接口分析、结构化校验与参考模板开发可复用命令（同步自 `@jackwener/opencli@2.0.3`）。 |
| **opencli-autofix** | [`skills/opencli-autofix`](skills/opencli-autofix) | [`jackwener/OpenCLI`](https://github.com/jackwener/OpenCLI)<br>*(by Jack Wener)* | OpenCLI 适配器自动自愈维修指南：采集失败 trace、分析 DOM/API 漂移并安全修补重试，验证通过后生成上游 Issue 草稿（同步自 `@jackwener/opencli@2.0.3`）。 |

---

## 目录结构规范

本仓库遵循标准 Agent Skill 仓库结构，支持通过各类技能管理工具（如 CC Switch、Magpie 等）或 Git 机制在各应用间无缝同步：

```text
my-agent-skills/
├── README.md
└── skills/
    └── <skill-name>/
        ├── SKILL.md                  # 核心技能说明与触发规范
        ├── agents/                   # Agent 界面与元数据配置 (openai.yaml 等)
        ├── assets/                   # 样式表、静态资源
        ├── references/               # 参考备忘、平台适配笔记
        └── scripts/                  # 辅助执行脚本与工具
```

## 在技能管理工具（如 CC Switch）中使用

1. 打开管理工具，进入 **技能 (Skills) ➔ 技能仓库管理**；
2. 添加本仓库：`Tianhen666393/my-agent-skills`（分支：`main`）；
3. 一键分发至所需的 Agent（Codex、Antigravity、Claude 等）；
4. 本地仓库执行 `git push` 更新后，在客户端点击 **“检测更新”** 即可一键全平台同步生效。
