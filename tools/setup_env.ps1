[CmdletBinding()]
param(
    [string]$EnvName = 'patent-drafting'
)

$isRequiredPowerShell =
    $PSVersionTable.PSEdition -eq 'Core' -and $PSVersionTable.PSVersion.Major -eq 7
if (-not $isRequiredPowerShell) {
    $pwsh = 'C:\Program Files\PowerShell\7\pwsh.exe'
    if (-not (Test-Path -LiteralPath $pwsh -PathType Leaf)) {
        throw '需要 PowerShell 7，且未找到 C:\Program Files\PowerShell\7\pwsh.exe'
    }
    & $pwsh -NoProfile -File $PSCommandPath -EnvName $EnvName
    exit $LASTEXITCODE
}

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:PYTHONUTF8 = '1'

$Here = Split-Path -Parent $PSCommandPath
$ConfigPath = Join-Path $Here 'puppeteer-config.json'

function Invoke-Checked {
    param(
        [Parameter(Mandatory)][string]$File,
        [Parameter(Mandatory)][string[]]$Arguments
    )
    & $File @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "命令失败（退出码 $LASTEXITCODE）：$File $($Arguments -join ' ')"
    }
}

if (-not (Get-Command conda -ErrorAction SilentlyContinue)) {
    throw '未找到 conda；请先安装并初始化 Conda，然后重新运行。'
}

Write-Host '[1/6] conda 环境'
$envListRaw = & conda env list --json
if ($LASTEXITCODE -ne 0) {
    throw 'conda env list --json 执行失败'
}
$envList = $envListRaw | ConvertFrom-Json
$exists = @($envList.envs | Where-Object { (Split-Path -Leaf $_) -eq $EnvName }).Count -gt 0
if ($exists) {
    Write-Host "      $EnvName 已存在，跳过创建"
}
else {
    Invoke-Checked -File 'conda' -Arguments @('create', '-n', $EnvName, 'python=3.11', '-y')
}

$runPrefix = @('run', '--no-capture-output', '-n', $EnvName)

Write-Host '[2/6] Python 包（Office/PDF/图像/文档/CNIPA）'
Invoke-Checked -File 'conda' -Arguments ($runPrefix + @(
    'python', '-m', 'pip', 'install',
    '-r', (Join-Path $Here 'requirements.txt'),
    '-r', (Join-Path $Here 'requirements-cnipa.txt')
))

Write-Host '[3/6] Playwright Chromium'
Invoke-Checked -File 'conda' -Arguments ($runPrefix + @('python', '-m', 'playwright', 'install', 'chromium'))

Write-Host '[4/6] Node.js 与 Mermaid CLI'
& conda @runPrefix node --version
if ($LASTEXITCODE -ne 0) {
    Invoke-Checked -File 'conda' -Arguments @('install', '-n', $EnvName, '-c', 'conda-forge', 'nodejs', '-y')
}
if (Test-Path -LiteralPath (Join-Path $Here 'package.json') -PathType Leaf) {
    Push-Location $Here
    try {
        Invoke-Checked -File 'conda' -Arguments ($runPrefix + @('npm', 'install'))
    }
    finally {
        Pop-Location
    }
}

Write-Host '[5/6] 生成本机 Puppeteer 配置'
Invoke-Checked -File 'conda' -Arguments ($runPrefix + @(
    'python', (Join-Path $Here 'gen_puppeteer_config.py'), $ConfigPath
))

Write-Host '[6/6] 材料接入与审阅工具静态检查'
$materialScripts = @(
    (Join-Path $Here 'material_intake.py'),
    (Join-Path $Here 'material_review.py')
)
Invoke-Checked -File 'conda' -Arguments ($runPrefix + @('python', '-m', 'py_compile') + $materialScripts)
foreach ($script in $materialScripts) {
    Invoke-Checked -File 'conda' -Arguments ($runPrefix + @('python', $script, '--help'))
}

Write-Host "[done] $EnvName 环境就绪。"
Write-Host "       工具入口：conda run --no-capture-output -n $EnvName python <tool>"
