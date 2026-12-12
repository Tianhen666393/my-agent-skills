---
name: bom-procurement-check
description: >-
  跨平台商品选品比价（淘宝/1688/立创商城）、淘宝防风控检索、全维度 SKU 参数实机核验及零格式改动 Excel 采购表填写，同时覆盖电子元器件 BOM 采购与日常用品/工具耗材找货。核心原则为“在确保品质底线的前提下追求高性价比”。当用户要求找商品、比价选型、对比淘宝/1688/立创价格、核对采购表价格与规格、结合购物车参考补全或生成带日期的 Excel 采购表时使用；讨论或引用触发词时不执行，纯通用 Excel 样式修改改用 excel-template-fill，硬件模块资料归档改用 hardware-module-organize。
---

# 跨平台选品比价与采购核价填表 (BOM Procurement Check)

本技能固化**电子元器件 BOM 采购**与**日常用品/工具耗材跨平台找货**两类工作流，核心目标是：**在确保品质底线的前提下，做淘宝 / 1688 / 立创三平台联合比价、严格遵守淘宝防风控策略、核验全维度 SKU，并在需要填表时零格式改动产出带日期采购表**。

## 1. 模式路由与按需加载

开始检索前，先按用户意图选择对应模式，并**仅按需读取**对应参考文档（避免无谓上下文开销）：

- **模式 A（元器件 BOM 与采购表模式）**：涉及芯片、阻容感、连接器、实验室/电赛元器件采购或 Excel 采购表核价填表。
  - **必读参考**：[`references/platform-selection-guide.md`](references/platform-selection-guide.md) 与 [`references/taobao-anti-risk-guide.md`](references/taobao-anti-risk-guide.md)。
- **模式 B（日常用品 / 工具耗材 / 劳保找货模式）**：无采购表，需要帮忙选品、跨平台比价、排查智商税或设计缺陷（如水壶、防水手套、工具等）。
  - **必读参考**：仅需读取 [`references/taobao-anti-risk-guide.md`](references/taobao-anti-risk-guide.md)。

## 2. 核心原则

1. **绝不买差货，也不花冤枉钱**：
   - 芯片、贴片阻容、标准化品牌连接器优先查**立创商城（SZLCSC）**一线平替或高库存扩展库爆款（如 UMW 友台、长电、SHOU HAN 首韩、Ckmtw 灿科盟），避开淘宝翻新散片与虚标铁壳；
   - 通用耗材、线材、IC 座、工具与日常用品联合排查 **1688 源头厂**（核实起订量 MOQ、运费与 7 天无理由）与 **淘宝/天猫靠谱大店**，并尽量**同店合单省运费**。
2. **淘宝防风控铁律**：外围先定型、单次大 `limit` 精搜 + 按需精看 3~5 个、强制前台持久会话（`--window foreground --site-session persistent --keep-tab true`）、单标签串行间隔 8–15 秒、遇滑块立即熔断不重试（完整细则见 `references/taobao-anti-risk-guide.md`）。
3. **SKU 全维度防漏铁律**：凡淘宝/天猫含多维 SKU（如颜色 + 接口类型 + 长度 + 线材规格），**严禁只填局部词**，必须实机核验全部维度并排雷配件引流价，确保点开链接即可一键选对。

## 3. 模式 A：元器件 BOM 采购与填表流程

### 步骤 1：盘点上下文与需求
- 列出当前采购目录的 `.xlsx` 文件，读取目标采购表与历史样表/参考表的列结构、合并单元格与公式。
- 若需参考用户购物车，通过 `opencli` 驱动本机已登录 Edge 打开 `https://cart.taobao.com/cart.htm`（或 `opencli taobao cart`）提取相关商品、SKU 与单价。

### 步骤 2：三平台选型比价（立创 + 1688 + 淘宝）
- 按品类分流检索，核实**实时阶梯单价**（如 10+ / 50+ / 100+）、**库存现货**、**MOQ 与是否支持开票**、**运费/合单成本**。
- 对存在明显档位差异的器件，给出清晰对比表说明价差原因，请用户拍板后再定稿。

### 步骤 3：实机核价与全维度 SKU 核验
对已有或新拟的采购表运行确定性核价脚本（默认前台窗口 + 淘宝 8–15 秒随机延时 + 遇风控自动熔断，并通过 Base64 导航避开 Windows `cmd.exe` 对 `&skuId=` 的截断）：

```powershell
uv run --with openpyxl python "<skill-dir>/scripts/verify_bom_prices.py" "<采购表.xlsx>"
```

- 核对表内单价 vs 实时价、全部已选 SKU 维度、运费与同店合单情况；超过 5~8 条淘宝链接建议分批核验。

### 步骤 4：零格式改动填表与另存带日期新表
严格联动 `excel-template-fill` 规范，使用确定性填表脚本基于母版另存新文件（默认命名 `*-YYYYMMDD.xlsx`，严禁覆盖原样表）：

```powershell
uv run --with openpyxl python "<skill-dir>/scripts/fill_bom_excel.py" --template "<母版.xlsx>" --spec "<items.json>" --output "<新表-YYYYMMDD.xlsx>"
```

- **仅改 `.value` 与 `.hyperlink`**，严禁修改原表列宽、行高、字体、边框、对齐与数字格式；
- 报销预算单价对立创四位小数（如 `0.2018`）可向上微留 1 分钱余量（如 `0.21`）并在回复中注明实价；若原有空行不足需顺延总计行，须完整复制空行模板样式并同步更新 `=SUM(...)` 与合并单元格。

### 步骤 5：写后 0 差异校验与汇报
```powershell
uv run --with openpyxl python "<skill-dir>/scripts/fill_bom_excel.py" --check-only --template "<母版.xlsx>" --output "<新表-YYYYMMDD.xlsx>"
```

汇报须包含：新表路径、变更/新增明细表、跨平台降本对比与运费合单提示、0 差异校验结果。

## 4. 模式 B：日常用品 / 工具耗材跨平台找货流程

1. **痛点收敛与外围摸底**：明确核心使用场景与防踩坑要素，先用网页搜索 + `opencli 1688 search` 摸清材质工艺、源头价位与精准搜索词。
2. **淘宝前台精搜与按需核验**：严格按防风控铁律执行 1 次 `opencli taobao search --limit 30`，初筛后按需精看 **3~5 个**候选详情页（或 1688 `item`），排雷配件引流价、不合理结构与起订量限制。
3. **输出可拍板清单**：按预算档位输出对比表（平台、实测价、销量/回头率、核心优缺点与避坑提示、直达链接），并顺手提供 **2~3 个精准拼多多比价关键词**。

## 5. 安全与防踩坑红线

- **浏览器驱动规范**：淘宝/天猫/1688/立创优先使用 `opencli` 驱动本机已登录 Edge；Windows 下向 `opencli.cmd` 传含 `&` 的 URL 时，必须通过浏览器内 `location.href = atob(...)` 跳转，严禁直接拼接裸 URL。
- **风控熔断红线**：遇淘宝滑块、登录校验或访问受限提示时立刻暂停并通知用户在前台窗口手动验证，严禁自动重试或后台并发轰炸。
- **原表保护与清理红线**：严禁覆盖原样表或物理删除旧采购表；清理旧表须先加载 `file-backup-cleanup` 技能归档至同盘 `.agent_trash\YYYY-MM-DD\`。
- **会话清理**：批量核价脚本执行完毕后应释放临时会话；前台交互式持久选品标签页可按需复用并在任务结束后清理。
