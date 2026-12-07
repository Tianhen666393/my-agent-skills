---
name: skill-dev-guide
description: 编写、重构、升级或审查个人 Agent Skill 时的本机标准规范，涵盖目录骨架、防误触门禁、省 Token 渐进式披露、配套元数据（openai.yaml 与 README）、Windows/Python 脚本安全基线，以及 my-agent-skills 配合 GitHub 与 CC Switch 的无冲突上架闭环。当用户要求创建新 Skill、把某套流程沉淀为 Skill、修改或规范既有 Skill 时使用。
---

# 个人 Agent Skill 开发与维护规范 (Skill Dev Guide)

本技能定义天痕多 Agent 环境（Codex、Antigravity、Claude Code 等）下编写与维护 Skill 的统一工程标准，确保不同时期、不同 Agent 产出的技能规格一致且跨端同步零冲突。

## 1. 标准目录骨架与配套清单

共用技能统一在唯一真理源仓库 `C:\Users\tianhen\Documents\my-agent-skills\skills\<skill-name>\` 下维护，标准结构如下：

```text
skills/<skill-name>/
├── SKILL.md                  # 必需：YAML frontmatter + 核心执行规则（建议 ≤ 150 行）
├── agents/
│   └── openai.yaml           # 必需：多端面板展示元数据
├── references/               # 按需：大段枚举字典、字段定义、平台适配细节
├── scripts/                  # 按需：确定性执行脚本（Python / Node / PowerShell）
└── assets/                   # 按需：样式表、模板等静态资源
```

新建或重命名共用技能时，必须同步配齐以下两处元数据（严禁只写单个 `SKILL.md` 漏项）：
1. **`agents/openai.yaml`**：提供清晰的中文界面名称、一句话简介及带 `$<skill-name>` 的默认唤醒提示词：
   ```yaml
   interface:
     display_name: "技能中文展示名"
     short_description: "一句话说明核心能力与适用边界"
     default_prompt: "使用 $<skill-name> 执行……"
   ```
2. **仓库索引表**：在 `C:\Users\tianhen\Documents\my-agent-skills\README.md` 的《一、个人自研与深度定制技能》表格中同步新增或更新该技能条目。

## 2. SKILL.md 编写准则（精准触发 + 节约 Token）

1. **Frontmatter 命名与防误触门禁**：
   - `name` 必须采用英文小写连字符（`kebab-case`），与所在文件夹名完全一致。
   - `description` 须同时写明**核心功能**、**明确触发条件/触发词**及**不适用排除项**（如“讨论、引用或转述触发词时不执行操作；某某相邻场景改用某某技能”），防止正常对话误触发。
2. **渐进式披露（Progressive Disclosure）**：
   - `SKILL.md` 正文只保留判断逻辑、标准步骤、安全红线与脚本调用命令，杜绝空泛背景科普，控制在紧凑高密度篇幅（通常 60～150 行）。
   - 凡超过 50 行的参考表（如厂商指纹库、Excel 列格式定义、长篇模板），一律拆入 `references/*.md`，并在 `SKILL.md` 对应步骤注明“执行前先读取 `references/xxx.md`”。
3. **代码与确定性优先**：凡可由本地脚本确定性完成的重体力活（如批量哈希比对、Excel 样式读写、PDF 矢量裁图、图片压缩转 Base64），应固化为 `scripts/` 下的可复用工具，严禁让大模型消耗对话 Token 硬算或手敲长编码。

## 3. 附属脚本与本机安全基线

编写 `scripts/` 工具或技能内置命令模板时，强制对齐本机全局规范：
- **中文注释**：代码注释默认使用简体中文，解释设计原因与边界约束（Why），不复述字面逻辑（What）；严禁使用空 `catch` / `except` 静默吞错。
- **Python 脚本**：优先设计为支持 `uv run`（或 `uv run --with <pkg>`）隔离运行的命令行脚本，入口显式配置 `sys.stdout.reconfigure(encoding="utf-8")`。
- **Windows 终端脚本**：
  - `.ps1` 含中文输出或交互时，强制保存为 **UTF-8 with BOM**，脚本头部声明 `$ErrorActionPreference = 'Stop'` 与 `[Console]::OutputEncoding = [System.Text.Encoding]::UTF8`；严禁裸用 `>` 重定向文本。
  - `.bat` / `.cmd` 统一保存为 **ANSI / GBK** 编码。
- **文件清理与备份红线**：技能流程中凡涉及移走非临时缓存文件或主动生成备份，必须联动引用 `file-backup-cleanup` 技能（归档走同盘 `.agent_trash\YYYY-MM-DD\` 并做重名检测，备份走同盘 `.agent_backups\YYYY-MM-DD\任务名称\` 附中文 `备份说明.md`，严禁生成 `rm -rf` 或 `Remove-Item -Recurse -Force` 等物理删除命令）。

## 4. 上架、修改与跨端分发流程（CC Switch 防冲突铁律）

### A. 跨端共用 Skill（默认标准路径）
只要技能通过 GitHub 与 CC Switch 在多 Agent 间共享，必须严格执行以下单向流水线：
1. **唯一修改源头**：只在 `C:\Users\tianhen\Documents\my-agent-skills\skills\<skill-name>\` 中新建或修改文件。**绝对禁止**直接在 `.gemini\config\skills\`、`.codex\skills\`、`.claude\skills\` 等任何 Agent 运行时目录中新建、修改或 `Copy-Item` 手拷覆盖（否则会破坏 CC Switch 文件指纹校验，导致“同名但内容不同拒绝覆盖”及“未托管野生 Skill”报错）。
2. **推送远端（需获确认）**：本地校验无误并获用户明确确认后，在 `my-agent-skills` 仓库执行 Conventional Commits 风格提交并 `git push origin main`。
3. **CC Switch 官方分发**：提示用户在 **CC Switch** 客户端点击“检测更新 / 全部更新”并勾选目标 Agent 复选框，由 CC Switch 统一写入各端运行时目录。
4. **台账登记与触发词（后置执行）**：待用户在 CC Switch 完成同步落地后，调用 `ai-tool-ledger` 技能在《共用Skill与插件》表中完成双重核验登记；若需绑定固定快捷短语，经用户确认后同步追加至 `C:\Users\tianhen\.codex\AGENTS.md` 第 6 节触发词对照表。

### B. 单 Agent 独享私有 Skill（例外路径）
仅当用户明确指定**不使用** GitHub / CC Switch 同步、且其他任何目录均无同名技能时，才允许直接在该单一 Agent 的私有技能目录下创建修改，并通过 `ai-tool-ledger` 登记至对应应用的“自带”工作表。
