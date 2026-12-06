param(
    [Parameter(Mandatory)]
    [ValidateSet('Setup', 'Dev', 'Check', 'Build', 'Serve', 'ConfigureDb', 'Migrate', 'InitAdmin', 'ResetPassword', 'Console')]
    [string]$Action,

    [ValidateRange(1024, 65535)]
    [int]$Port = 8088,

    [ValidateSet('Dev', 'Test')]
    [string]$Database = 'Dev',

    [string]$ValidationBuild,
    [string]$ValidationSchema,

    [switch]$Integration
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$venvPython = Join-Path $backend '.venv/Scripts/python.exe'
$vite = Join-Path $frontend 'node_modules/vite/bin/vite.js'
$tooling = Join-Path $root '.tooling'
$apiPort = 8765
$webPort = 5176
$profile = $Database.ToLowerInvariant()
$validationOptions = @()
if ($ValidationBuild -or $ValidationSchema) {
    if ($Action -notin @('Serve', 'Console') -or !$ValidationBuild -or !$ValidationSchema) {
        throw '隔离验证需要 Console 或 Serve、独立构建目录和专用 schema。'
    }
    $validationOptions = @('--validation-build', (Join-Path $root $ValidationBuild), '--validation-schema', $ValidationSchema)
}

function Invoke-Checked([string]$Executable, [string[]]$Arguments) {
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "命令执行失败，退出码 $LASTEXITCODE。"
    }
}

function Assert-FreePort([int]$ListenPort) {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $ListenPort)
    $listener.Server.ExclusiveAddressUse = $true
    try {
        $listener.Start()
    } catch {
        throw "本机端口 $ListenPort 不可用，请检查端口占用。"
    } finally {
        $listener.Stop()
    }
}

function Invoke-App([string[]]$Arguments) {
    Push-Location $backend
    try {
        Invoke-Checked $venvPython (@('-X', 'utf8', '-m', 'envmonitor.cli') + $Arguments + @('--profile', $profile))
    } finally {
        Pop-Location
    }
}

function Wait-Vite($Process) {
    $deadline = [DateTime]::UtcNow.AddSeconds(20)
    while ([DateTime]::UtcNow -lt $deadline) {
        if ($Process.HasExited) { throw 'Vite 启动失败，请检查依赖或前端配置。' }
        try {
            $response = Invoke-WebRequest -Uri "http://127.0.0.1:$webPort/@vite/client" -UseBasicParsing -TimeoutSec 1
            if ($response.StatusCode -eq 200 -and $response.Headers['Content-Type'] -match 'javascript') { return }
        } catch {
            Start-Sleep -Milliseconds 200
        }
    }
    throw 'Vite 启动超时，请检查前端配置和端口。'
}

if ($Action -notin @('Setup', 'Build') -and !(Test-Path -LiteralPath $venvPython)) {
    throw '缺少项目 Python 虚拟环境，请先运行 Setup。'
}
if ($Action -in @('Dev', 'Check', 'Build') -and !(Test-Path -LiteralPath $vite)) {
    throw '缺少前端依赖，请先运行 Setup。'
}

switch ($Action) {
    'Setup' {
        $uv = (Get-Command uv.exe).Source
        $systemPython = (Get-Command python.exe).Source
        $npm = (Get-Command npm.cmd).Source
        $previousCache = $env:UV_CACHE_DIR
        try {
            $env:UV_CACHE_DIR = Join-Path $tooling 'uv-cache'
            Invoke-Checked $uv @('sync', '--locked', '--project', $backend, '--python', $systemPython, '--no-python-downloads')
        } finally {
            $env:UV_CACHE_DIR = $previousCache
        }
        Invoke-Checked $npm @('--prefix', $frontend, '--cache', (Join-Path $tooling 'npm-cache'), 'ci', '--no-audit', '--no-fund')
    }
    'Dev' {
        Assert-FreePort $apiPort
        Assert-FreePort $webPort
        $node = (Get-Command node.exe).Source
        $webProcess = $null
        try {
            $webProcess = Start-Process -FilePath $node -ArgumentList ('"{0}"' -f $vite) -WorkingDirectory $frontend -WindowStyle Hidden -PassThru
            Wait-Vite $webProcess
            Write-Host "开发工作台：http://127.0.0.1:$webPort/"
            Write-Host '在此窗口按 Ctrl+C 停止前后端。'
            Invoke-App @('serve', '--port', "$apiPort")
        } finally {
            if ($null -ne $webProcess) {
                if (!$webProcess.HasExited) { $webProcess.Kill() }
                $webProcess.Dispose()
            }
        }
    }
    'Check' {
        Push-Location $backend
        try {
            $options = @('-X', 'utf8', '-m', 'pytest')
            if ($Integration) { $options += '--integration' }
            Invoke-Checked $venvPython $options
        } finally {
            Pop-Location
        }
        Invoke-Checked (Get-Command npm.cmd).Source @('--prefix', $frontend, 'run', 'typecheck')
    }
    'Build' {
        Invoke-Checked (Get-Command npm.cmd).Source @('--prefix', $frontend, 'run', 'build')
    }
    'Serve' { Invoke-App (@('serve', '--port', "$Port", '--require-build') + $validationOptions) }
    'ConfigureDb' { Invoke-App @('configure') }
    'Migrate' { Invoke-App @('migrate') }
    'InitAdmin' { Invoke-App @('init-admin') }
    'ResetPassword' { Invoke-App @('reset-password') }
    'Console' { Invoke-App (@('console', '--port', "$Port") + $validationOptions) }
}
