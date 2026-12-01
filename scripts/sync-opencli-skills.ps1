<#
.SYNOPSIS
    检查并同步全局 @jackwener/opencli 内置 Skills 到 my-agent-skills 仓库。
.DESCRIPTION
    默认仅执行只读检查：对比本地与 npm 最新版 @jackwener/opencli，
    并忽略本地的“上游出处”注释块后逐文件比对 Skill 是否有上游实质变更。
    加上 -UpgradeCli 可升级全局 CLI；加上 -Apply 可备份并同步到仓库。
.EXAMPLE
    .\sync-opencli-skills.ps1
    仅检查 CLI 版本与 Skill 差异（不改任何文件）。
.EXAMPLE
    .\sync-opencli-skills.ps1 -UpgradeCli -Apply
    升级 @jackwener/opencli 到最新版，并将有变更的 Skills 备份后同步至仓库。
#>
[CmdletBinding()]
param(
    [switch]$UpgradeCli,
    [switch]$Apply
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# 强制控制台使用 UTF-8，避免 Windows PowerShell / CMD 输出中文乱码
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$RepoSkillsDir = Join-Path $RepoRoot 'skills'

function Get-NormalizedSkillContent {
    param([string]$Text)
    # 归一化换行并移除本地附加的“上游出处”提示块，避免因维护说明产生误报差异
    $norm = $Text -replace "`r`n", "`n"
    $norm = [regex]::Replace(
        $norm,
        '(?m)^> \[!NOTE\]\n> \*\*上游出处 \(Upstream Source\)\*\*[^\n]*\n> \*\*本地维护说明\*\*[^\n]*\n\n?',
        ''
    )
    return $norm.Trim()
}

function Add-UpstreamNote {
    param(
        [string]$RawContent,
        [string]$SkillName,
        [string]$Version
    )
    $descMap = @{
        'opencli-usage'          = 'OpenCLI 工具总入口与适配器总览。官方最新文档及更新请访问原仓库。'
        'opencli-browser'        = '用于配合本机 OpenCLI 工具执行 Chrome/Edge 实机自动化交互。官方最新动态与适配器更新请访问原仓库。'
        'opencli-adapter-author' = '用于开发与完善 OpenCLI 站点 JS 适配器。官方最新动态与更新请访问原仓库。'
        'opencli-autofix'        = '用于在 OpenCLI 站点适配器失败时收集 trace 并自动修复验证。官方最新动态与更新请访问原仓库。'
    }
    $localNote = if ($descMap.ContainsKey($SkillName)) {
        $descMap[$SkillName]
    } else {
        '由上游 OpenCLI 同步至个人技能仓库维护。官方最新文档及更新请访问原仓库。'
    }

    $noteBlock = @(
        '> [!NOTE]'
        "> **上游出处 (Upstream Source)**：本技能源自开源项目 [``jackwener/OpenCLI``](https://github.com/jackwener/OpenCLI)（作者：Jack Wener，同步自 ``@jackwener/opencli@$Version``）。"
        "> **本地维护说明**：$localNote"
    ) -join "`n"

    $norm = $RawContent -replace "`r`n", "`n"
    # 将上游说明插在首个一级标题 (# ...) 之后
    if ($norm -match '(?m)^# [^\n]+') {
        return [regex]::Replace($norm, '(?m)^(# [^\n]+)\n+', "`$1`n`n$noteBlock`n`n", 1)
    }
    return "$noteBlock`n`n$norm"
}

function Get-FileSha256 {
    param([string]$Path)
    return (Get-FileHash -Path $Path -Algorithm SHA256).Hash
}

Write-Host '=== 1. 检查 @jackwener/opencli 版本 ===' -ForegroundColor Cyan

$localVersion = ''
try {
    $localVersion = (opencli --version 2>$null | Select-Object -First 1).Trim()
} catch {
    throw "未检测到可用的 opencli 命令，请先安装：npm install -g @jackwener/opencli。错误：$($_.Exception.Message)"
}
if (-not $localVersion) {
    throw '无法获取本地 opencli 版本，请确认 opencli 已正确安装。'
}

$latestVersion = ''
try {
    $latestVersion = (npm view @jackwener/opencli version 2>$null | Select-Object -First 1).Trim()
} catch {
    Write-Warning "查询 npm 最新版本失败，将继续使用本地已安装版本比对：$($_.Exception.Message)"
}

Write-Host "本地 CLI 版本：$localVersion"
if ($latestVersion) {
    Write-Host "npm 最新版本：$latestVersion"
    if ($localVersion -ne $latestVersion) {
        Write-Host "发现 CLI 新版本：$localVersion -> $latestVersion" -ForegroundColor Yellow
        if ($UpgradeCli) {
            Write-Host '正在升级 @jackwener/opencli 到最新版...' -ForegroundColor Cyan
            npm install -g '@jackwener/opencli@latest'
            if ($LASTEXITCODE -ne 0) {
                throw "npm 升级失败，退出码：$LASTEXITCODE"
            }
            $localVersion = (opencli --version 2>$null | Select-Object -First 1).Trim()
            Write-Host "升级完成，当前版本：$localVersion" -ForegroundColor Green
        } else {
            Write-Host '提示：如需顺带升级 CLI，请加参数 -UpgradeCli。' -ForegroundColor DarkYellow
        }
    } else {
        Write-Host 'CLI 已是最新版本。' -ForegroundColor Green
    }
}

Write-Host "`n=== 2. 对比内置 Skills 与 my-agent-skills 仓库 ===" -ForegroundColor Cyan

$npmRoot = (npm root -g).Trim()
$pkgSkillsDir = Join-Path $npmRoot '@jackwener\opencli\skills'
if (-not (Test-Path $pkgSkillsDir)) {
    throw "未找到全局包内置 Skills 目录：$pkgSkillsDir"
}

$upstreamSkills = Get-ChildItem -Path $pkgSkillsDir -Directory | Sort-Object Name
$changedSkills = [System.Collections.Generic.List[object]]::new()

foreach ($skillDir in $upstreamSkills) {
    $name = $skillDir.Name
    $targetDir = Join-Path $RepoSkillsDir $name

    if (-not (Test-Path $targetDir)) {
        Write-Host "[新增] $name（仓库中尚无此技能）" -ForegroundColor Yellow
        $changedSkills.Add([pscustomobject]@{ Name = $name; Status = 'NEW'; Source = $skillDir.FullName; Target = $targetDir })
        continue
    }

    $srcFiles = Get-ChildItem -Path $skillDir.FullName -Recurse -File
    $hasDiff = $false
    $diffReasons = [System.Collections.Generic.List[string]]::new()

    foreach ($sf in $srcFiles) {
        $rel = $sf.FullName.Substring($skillDir.FullName.Length + 1)
        $tf = Join-Path $targetDir $rel
        if (-not (Test-Path $tf)) {
            $hasDiff = $true
            $diffReasons.Add("缺少文件: $rel")
            continue
        }

        if ($rel -ieq 'SKILL.md') {
            $srcNorm = Get-NormalizedSkillContent ([System.IO.File]::ReadAllText($sf.FullName, [System.Text.UTF8Encoding]::new($false)))
            $dstNorm = Get-NormalizedSkillContent ([System.IO.File]::ReadAllText($tf, [System.Text.UTF8Encoding]::new($false)))
            if ($srcNorm -ne $dstNorm) {
                $hasDiff = $true
                $diffReasons.Add('SKILL.md 正文有更新')
            }
        } else {
            if ((Get-FileSha256 $sf.FullName) -ne (Get-FileSha256 $tf)) {
                $hasDiff = $true
                $diffReasons.Add("文件内容有变更: $rel")
            }
        }
    }

    if ($hasDiff) {
        Write-Host "[有更新] $name -> $($diffReasons -join '; ')" -ForegroundColor Yellow
        $changedSkills.Add([pscustomobject]@{ Name = $name; Status = 'CHANGED'; Source = $skillDir.FullName; Target = $targetDir })
    } else {
        Write-Host "[已同步] $name" -ForegroundColor Green
    }
}

if ($changedSkills.Count -eq 0) {
    Write-Host "`n所有 OpenCLI 内置 Skills 均与仓库一致，无需同步。" -ForegroundColor Green
    exit 0
}

if (-not $Apply) {
    Write-Host "`n检测到 $($changedSkills.Count) 个技能有变更。当前为只读检查模式，未修改任何文件。" -ForegroundColor Yellow
    Write-Host "如需备份并同步到仓库，请运行：.\scripts\sync-opencli-skills.ps1 -Apply" -ForegroundColor Cyan
    exit 0
}

Write-Host "`n=== 3. 备份旧版并同步到仓库 ===" -ForegroundColor Cyan

$driveRoot = [System.IO.Path]::GetPathRoot($RepoRoot)
$today = Get-Date -Format 'yyyy-MM-dd'
$ts = Get-Date -Format 'HHmmss_fff'
$backupDir = Join-Path $driveRoot ".agent_backups\$today\opencli-skills-sync_$ts"
New-Item -ItemType Directory -Path "$backupDir\skills" -Force | Out-Null

$backedUp = [System.Collections.Generic.List[string]]::new()
foreach ($item in $changedSkills) {
    if (Test-Path $item.Target) {
        Copy-Item -Path $item.Target -Destination (Join-Path "$backupDir\skills" $item.Name) -Recurse
        $backedUp.Add($item.Target)
    }
}

$backupNote = @"
# 备份说明

1. **原文件完整路径**：$(if ($backedUp.Count -gt 0) { $backedUp -join '；' } else { '本次为纯新增技能，无覆盖原目录' })
2. **备份文件或目录对应关系**：`skills\<name>` 对应原仓库 `my-agent-skills\skills\<name>`
3. **备份时间**：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
4. **执行 Agent**：sync-opencli-skills.ps1（用户手动/脚本触发）
5. **备份原因**：同步 `@jackwener/opencli@$localVersion` 内置 Skills 前保留旧版以便回退。
6. **恢复方法**：将本目录 `skills\*` 覆盖回 `$RepoSkillsDir` 对应位置即可。
7. **适用的保留期限**：验证同步无误后由用户自行清理。
"@
[System.IO.File]::WriteAllText((Join-Path $backupDir '备份说明.md'), $backupNote, [System.Text.UTF8Encoding]::new($false))
Write-Host "已创建备份：$backupDir" -ForegroundColor Green

foreach ($item in $changedSkills) {
    New-Item -ItemType Directory -Path $item.Target -Force | Out-Null
    $srcFiles = Get-ChildItem -Path $item.Source -Recurse -File
    foreach ($sf in $srcFiles) {
        $rel = $sf.FullName.Substring($item.Source.Length + 1)
        $dstPath = Join-Path $item.Target $rel
        $dstParent = Split-Path -Path $dstPath -Parent
        if (-not (Test-Path $dstParent)) {
            New-Item -ItemType Directory -Path $dstParent -Force | Out-Null
        }

        if ($rel -ieq 'SKILL.md') {
            $raw = [System.IO.File]::ReadAllText($sf.FullName, [System.Text.UTF8Encoding]::new($false))
            $withNote = Add-UpstreamNote -RawContent $raw -SkillName $item.Name -Version $localVersion
            [System.IO.File]::WriteAllText($dstPath, $withNote, [System.Text.UTF8Encoding]::new($false))
        } else {
            Copy-Item -Path $sf.FullName -Destination $dstPath -Force
        }
    }
    Write-Host "已同步：$($item.Name)" -ForegroundColor Green
}

Write-Host "`n=== 4. 下一步操作 ===" -ForegroundColor Cyan
Write-Host "1. 检查变更：git -C `"$RepoRoot`" status"
Write-Host "2. 确认无误后提交并推送至 GitHub：git -C `"$RepoRoot`" add skills && git -C `"$RepoRoot`" commit -m `"feat(skills): sync opencli $localVersion skills`" && git -C `"$RepoRoot`" push"
Write-Host '3. 打开 CC Switch 点击“检测更新”，即可同步至全部 Agent。'
