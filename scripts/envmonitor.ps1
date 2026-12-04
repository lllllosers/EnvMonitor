param(
    [Parameter(Mandatory)]
    [ValidateSet('Setup', 'Dev', 'Check', 'Build', 'Serve')]
    [string]$Action,

    [ValidateRange(1024, 65535)]
    [int]$Port = 8088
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

function Invoke-Checked([string]$Executable, [string[]]$Arguments) {
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Executable exited with code $LASTEXITCODE."
    }
}

function Assert-FreePort([int]$Port) {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $Port)
    $listener.Server.ExclusiveAddressUse = $true
    try {
        $listener.Start()
    } catch {
        throw "Cannot bind 127.0.0.1:${Port}. Check whether the port is occupied. $($_.Exception.Message)"
    } finally {
        $listener.Stop()
    }
}

function Start-Api([int]$ListenPort) {
    Push-Location $backend
    try {
        Invoke-Checked $venvPython @('-m', 'uvicorn', 'envmonitor.main:app', '--host', '127.0.0.1', '--port', "$ListenPort")
    } finally {
        Pop-Location
    }
}

if ($Action -ne 'Setup' -and $Action -ne 'Build' -and !(Test-Path -LiteralPath $venvPython)) {
    throw 'Missing the project Python environment. Run Setup first.'
}
if ($Action -in @('Dev', 'Check', 'Build') -and !(Test-Path -LiteralPath $vite)) {
    throw 'Missing frontend dependencies. Run Setup first.'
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
            Write-Host "Dev Web: http://127.0.0.1:$webPort/"
            Write-Host 'Press Ctrl+C in this window to stop both services.'
            Start-Api $apiPort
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
            Invoke-Checked $venvPython @('-m', 'pytest')
        } finally {
            Pop-Location
        }
        Invoke-Checked (Get-Command npm.cmd).Source @('--prefix', $frontend, 'run', 'typecheck')
    }
    'Build' {
        Invoke-Checked (Get-Command npm.cmd).Source @('--prefix', $frontend, 'run', 'build')
    }
    'Serve' {
        if (!(Test-Path -LiteralPath (Join-Path $frontend 'dist/index.html'))) {
            throw 'Missing the frontend build. Run Build first.'
        }
        Assert-FreePort $Port
        Write-Host "EnvMonitor: http://127.0.0.1:$Port/"
        Write-Host 'Press Ctrl+C in this window to stop.'
        Start-Api $Port
    }
}
