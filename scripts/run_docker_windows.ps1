# Windows で、Docker Desktop のコンテナ (Linux) の中でゲームを起動する。
#   -Mode wslg  : WSLg で普通のウィンドウとして表示する (既定。Windows 10 21H2 以降 / Windows 11)
#   -Mode novnc : ブラウザで表示する (WSLg が使えないとき。音は出ない)
param(
    [ValidateSet("wslg", "novnc")]
    [string]$Mode = "wslg"
)
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $PSScriptRoot
$ComposeFile = Join-Path $RootDir "docker\compose.yaml"

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Error "docker コマンドが見つかりません。Docker Desktop をインストールしてください。"
}
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Docker が起動していません。Docker Desktop を起動してから、もう一度実行してください。"
}

if ($Mode -eq "novnc") {
    Write-Host "起動したら、ブラウザで http://localhost:6080/vnc.html を開いてください。"
    docker compose -f $ComposeFile run --rm --build --service-ports novnc
} else {
    docker compose -f $ComposeFile run --rm --build wslg
}
exit $LASTEXITCODE
