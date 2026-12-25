# Windows 版のランチャー。専用の WSL 環境 AquaDungeonC の導入・起動・更新・記録の書き出し・削除を行う。
#   -Action start  : 必要なら導入・更新してから、ゲームを起動する (AquaDungeonC.bat)
#   -Action manage : 記録の書き出しと削除のメニュー (Manage.bat)
# ほかの WSL 環境に影響しないように、止める・消すのは AquaDungeonC だけにし、wsl --shutdown は使わない。
# Windows 標準の Windows PowerShell 5.1 で動く書き方を保つこと。
param(
    [ValidateSet("start", "manage")]
    [string]$Action = "start"
)
$ErrorActionPreference = "Stop"

$DistroName = "AquaDungeonC"
$MinWslVersion = [version]"0.67.6"  # wsl.conf の systemd に対応した最初の版
$RequiredFreeBytes = 5GB
$RemoteDataDir = "/var/lib/aquadungeon/data"
# 引き継ぐ記録。ステージのデータ (mapdata) は、新しい版のものを使うので引き継がない
$RecordFiles = @("achievement.json", "foot_print.csv")

$PackageInfoFile = Join-Path $PSScriptRoot "package.json"
$DistroArchive = Join-Path $PSScriptRoot "aquadungeonc-wsl.tar.gz"
$AppDir = Join-Path $env:LOCALAPPDATA "AquaDungeonC"
$DistroDir = Join-Path $AppDir "distro"
$BackupRoot = Join-Path $AppDir "backup"
# 更新の途中で、まだ新しい環境に戻していない記録の場所を書いておくファイル
$PendingRestoreFile = Join-Path $AppDir "pending-restore.txt"

$IsJapanese = (Get-UICulture).TwoLetterISOLanguageName -eq "ja"
$ExitCode = 0

# region 表示と確認
function Get-Text([string]$Ja, [string]$En) {
    if ($IsJapanese) { $Ja } else { $En }
}

function Write-Step([string]$Ja, [string]$En) {
    Write-Host ("==> " + (Get-Text $Ja $En)) -ForegroundColor Cyan
}

function Stop-WithError([string]$Ja, [string]$En, [string]$Detail = "") {
    $message = Get-Text $Ja $En
    if ($Detail) { $message += [Environment]::NewLine + $Detail }
    throw $message
}

function Confirm-Yes([string]$Ja, [string]$En) {
    (Read-Host ((Get-Text $Ja $En) + " [y/N]")) -match "^\s*(y|yes)\s*$"
}
# endregion

# region WSL の呼び出し
# wsl.exe を実行し、終了コードと出力を返す。PowerShell 5.1 は外部コマンドの標準エラー出力をエラーとして扱うので、.NET で直接起動する
function Invoke-Wsl([string[]]$Arguments, [string]$InputText = $null) {
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = "wsl.exe"
    $startInfo.Arguments = $Arguments -join " "  # 渡すのは空白を含まない引数だけ
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardInput = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $startInfo.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $startInfo.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $process = [System.Diagnostics.Process]::Start($startInfo)
    $stdout = $process.StandardOutput.ReadToEndAsync()
    $stderr = $process.StandardError.ReadToEndAsync()
    if ($InputText) { $process.StandardInput.Write($InputText) }
    $process.StandardInput.Close()
    $process.WaitForExit()
    # WSL_UTF8 に対応していない版は、wsl.exe 自身のメッセージを UTF-16 で出すので、間に入る NUL を除く
    [pscustomobject]@{
        ExitCode = $process.ExitCode
        Output   = $stdout.Result.Replace("`0", "")
        Error    = $stderr.Result.Replace("`0", "")
    }
}

# 専用環境の中で、シェルを通さずにコマンドを実行する
function Invoke-InDistro([string[]]$Command, [string]$InputText = $null) {
    Invoke-Wsl (@("-d", $DistroName, "--cd", "/", "--exec") + $Command) $InputText
}

function Test-DistroInList([string[]]$ListOptions) {
    # 環境が1つもないときは、終了コードが 0 以外になる
    $result = Invoke-Wsl (@("--list", "--quiet") + $ListOptions)
    ($result.ExitCode -eq 0) -and (($result.Output -split "\r?\n" | ForEach-Object { $_.Trim() }) -contains $DistroName)
}

function Test-DistroInstalled { Test-DistroInList @() }

function Stop-Distro {
    if (Test-DistroInList @("--running")) {
        Invoke-InDistro @("sync") | Out-Null
        Invoke-Wsl @("--terminate", $DistroName) | Out-Null
    }
}

# ゲームが動いていれば、止めてよいかを確かめてから止める
function Stop-RunningGame {
    if (-not (Test-DistroInList @("--running"))) { return }
    $containers = Invoke-InDistro @("docker", "ps", "--quiet")
    if ($containers.ExitCode -eq 0 -and $containers.Output.Trim()) {
        if (-not (Confirm-Yes "ゲームがすでに動いています。止めて続けますか? (遊んでいるステージの途中経過は消えます)" `
                    "The game is already running. Stop it and continue? (Progress in the current stage will be lost)")) {
            Stop-WithError "取り止めました。" "Canceled."
        }
    }
    Stop-Distro
}
# endregion

# region WSL の確認と導入
function Get-WslVersion {
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { return $null }
    # Windows に最初から入っている wsl.exe は --version に対応せず、0 以外で終わる
    $result = Invoke-Wsl @("--version")
    if ($result.ExitCode -ne 0 -or $result.Output -notmatch "(\d+\.\d+\.\d+)") { return $null }
    [version]$Matches[1]
}

# WSL が使えれば $true。導入を始めたか、同意されなかったら $false
function Confirm-WslReady {
    $version = Get-WslVersion
    if ($version -and $version -ge $MinWslVersion) { return $true }

    Write-Host (Get-Text "このゲームには、Windows の機能 WSL2 (Linux を動かす仕組み) が必要ですが、入っていないか、古い版です。" `
            "This game needs WSL2, the Windows feature that runs Linux, but it is missing or too old.")
    Write-Host (Get-Text "導入には、管理者の許可、インターネット接続、Windows の再起動が必要です。" `
            "Installing it needs administrator permission, an internet connection and a restart of Windows.")
    if (-not (Confirm-Yes "WSL2 を導入 (更新) しますか?" "Install (or update) WSL2?")) { return $false }

    Start-Process -FilePath "cmd.exe" -ArgumentList '/c "wsl --install --no-distribution & wsl --update & pause"' -Verb RunAs -Wait
    Write-Host ""
    Write-Host (Get-Text "Windows を再起動してから、もう一度 AquaDungeonC.bat を開いてください。" `
            "Restart Windows, then open AquaDungeonC.bat again.") -ForegroundColor Yellow
    return $false
}
# endregion

# region 記録
# 専用環境にある記録のファイル名。確かめられないときは、記録がないとみなさずにエラーにする
function Get-RemoteRecordNames {
    $result = Invoke-InDistro @("find", "/var/lib", "-maxdepth", "3", "-type", "f", "-path", "$RemoteDataDir/*")
    if ($result.ExitCode -ne 0) {
        Stop-WithError "専用環境の記録を確かめられませんでした。" "Failed to check the records in the WSL environment." $result.Error
    }
    $paths = $result.Output -split "\r?\n"
    @($RecordFiles | Where-Object { $paths -contains "$RemoteDataDir/$_" })
}

function Get-RemoteHash([string]$Name) {
    $result = Invoke-InDistro @("sha256sum", "$RemoteDataDir/$Name")
    if ($result.ExitCode -ne 0 -or $result.Output -notmatch "^([0-9a-f]{64})\s") {
        Stop-WithError "記録 $Name を確かめられませんでした。" "Failed to verify the record $Name." $result.Error
    }
    $Matches[1]
}

function Test-RecordMatches([string]$LocalPath, [string]$Name) {
    (Get-FileHash -LiteralPath $LocalPath -Algorithm SHA256).Hash -eq (Get-RemoteHash $Name)
}

# 記録を専用環境から取り出し、中身が一致することを確かめる。取り出した数を返す
function Export-Records([string]$Destination) {
    $names = @(Get-RemoteRecordNames)
    if ($names.Count -eq 0) { return 0 }

    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    foreach ($name in $names) {
        # PowerShell 5.1 は外部コマンドの出力を文字として扱い、中身を変えることがあるので、base64 で受け取る
        $result = Invoke-InDistro @("base64", "--wrap=0", "$RemoteDataDir/$name")
        if ($result.ExitCode -ne 0) {
            Stop-WithError "記録 $name を取り出せませんでした。" "Failed to export the record $name." $result.Error
        }
        $path = Join-Path $Destination $name
        [System.IO.File]::WriteAllBytes($path, [Convert]::FromBase64String($result.Output.Trim()))
        if (-not (Test-RecordMatches $path $name)) {
            Stop-WithError "取り出した記録 $name の中身が一致しません。" "The exported record $name does not match the original."
        }
    }
    return $names.Count
}

function Import-Records([string]$Source) {
    foreach ($name in $RecordFiles) {
        $path = Join-Path $Source $name
        if (-not (Test-Path -LiteralPath $path)) { continue }
        $content = [Convert]::ToBase64String([System.IO.File]::ReadAllBytes($path))
        $result = Invoke-InDistro @("/usr/local/bin/aquadungeon", "import-record", $name) $content
        if ($result.ExitCode -ne 0 -or -not (Test-RecordMatches $path $name)) {
            Stop-WithError "記録 $name を戻せませんでした。記録は次の場所に残っています: $Source" `
                "Failed to restore the record $name. It is kept in: $Source" $result.Error
        }
    }
}

# 更新の途中で止まっていたら、退避した記録を戻す
function Restore-PendingRecords {
    if (-not (Test-Path -LiteralPath $PendingRestoreFile)) { return }
    $source = [System.IO.File]::ReadAllText($PendingRestoreFile).Trim()
    if (-not (Test-Path -LiteralPath $source)) {
        Stop-WithError "退避した記録のフォルダが見つかりません: $source" "The folder of the saved records was not found: $source"
    }
    Write-Step "記録を戻しています..." "Restoring the records..."
    Import-Records $source
    Remove-Item -LiteralPath $PendingRestoreFile
}

function New-Timestamp { Get-Date -Format "yyyyMMdd-HHmmss" }
# endregion

# region 導入・更新・起動・削除
function Get-PackageInfo {
    if (-not (Test-Path -LiteralPath $PackageInfoFile)) {
        Stop-WithError "package.json がありません。zip を「すべて展開」してから開いてください。" `
            "package.json is missing. Extract the whole zip file first."
    }
    [System.IO.File]::ReadAllText($PackageInfoFile) | ConvertFrom-Json
}

# 専用環境を入れられる状態かを確かめる。更新では、古い環境を消す前に行う
function Assert-Installable($Package) {
    if ($env:PROCESSOR_ARCHITECTURE -ne "AMD64") {
        Stop-WithError "このゲームは x64 (Intel / AMD) の Windows 専用です: $env:PROCESSOR_ARCHITECTURE" `
            "This game only runs on x64 (Intel / AMD) Windows: $env:PROCESSOR_ARCHITECTURE"
    }
    if (-not (Test-Path -LiteralPath $DistroArchive)) {
        Stop-WithError "aquadungeonc-wsl.tar.gz がありません。zip を「すべて展開」してから開いてください。" `
            "aquadungeonc-wsl.tar.gz is missing. Extract the whole zip file first."
    }
    New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
    $drive = New-Object System.IO.DriveInfo ([System.IO.Path]::GetPathRoot($AppDir))
    if ($drive.AvailableFreeSpace -lt $RequiredFreeBytes) {
        $requiredGB = $RequiredFreeBytes / 1GB
        Stop-WithError "ディスクの空きが足りません。$($drive.Name) に ${requiredGB}GB 以上の空きが必要です。" `
            "Not enough disk space. At least ${requiredGB}GB must be free on $($drive.Name)"
    }
    Write-Step "ファイルを確かめています..." "Checking the files..."
    if ((Get-FileHash -LiteralPath $DistroArchive -Algorithm SHA256).Hash -ne $Package.sha256) {
        Stop-WithError "ファイルが壊れています。zip をダウンロードし直してください。" "The file is damaged. Download the zip file again."
    }
}

function Install-Distro {
    Write-Step "ゲームの環境を入れています。数分かかることがあります..." "Installing the game environment. This may take several minutes..."
    New-Item -ItemType Directory -Force -Path $DistroDir | Out-Null
    & wsl.exe --import $DistroName $DistroDir $DistroArchive --version 2
    if ($LASTEXITCODE -ne 0) {
        Stop-WithError "ゲームの環境を入れられませんでした。WSL を導入した直後なら Windows を再起動してください。仮想化の機能が必要という内容なら、パソコンの設定 (BIOS / UEFI) で有効にしてください。" `
            "Failed to install the game environment. If you have just installed WSL, restart Windows. If the message above says virtualization is needed, enable it in BIOS / UEFI."
    }
}

function Remove-Distro {
    Stop-Distro
    $result = Invoke-Wsl @("--unregister", $DistroName)
    if ($result.ExitCode -ne 0) {
        Stop-WithError "ゲームの環境を削除できませんでした。" "Failed to delete the game environment." ($result.Output + $result.Error)
    }
}

function Update-Distro($Package) {
    Assert-Installable $Package
    Stop-RunningGame
    Write-Step "記録を退避しています..." "Saving the records..."
    $backupDir = Join-Path $BackupRoot (New-Timestamp)
    $count = Export-Records $backupDir
    if ($count -gt 0) {
        [System.IO.File]::WriteAllText($PendingRestoreFile, $backupDir)
        Write-Host (Get-Text "退避した場所: $backupDir" "Saved in: $backupDir")
    }
    try {
        Remove-Distro
    } catch {
        # 古い環境が残っているので、記録を戻す必要はない
        Remove-Item -LiteralPath $PendingRestoreFile -ErrorAction SilentlyContinue
        throw
    }
    Install-Distro
}

function Start-Game {
    $package = Get-PackageInfo
    if (-not (Confirm-WslReady)) { return }

    if (-not (Test-DistroInstalled)) {
        Assert-Installable $package
        Install-Distro
    } else {
        Stop-RunningGame
        Restore-PendingRecords
        $result = Invoke-InDistro @("/usr/local/bin/aquadungeon", "version")
        if ($result.ExitCode -ne 0) {
            Stop-WithError "入っているゲームの版を確かめられませんでした。" "Failed to check the installed version." ($result.Output + $result.Error)
        }
        $installedVersion = $result.Output.Trim()
        if ($installedVersion -ne $package.version) {
            if (Confirm-Yes "入っている版は $installedVersion です。$($package.version) に入れ替えますか? (記録は引き継ぎます)" `
                    "The installed version is $installedVersion. Replace it with $($package.version)? (Records are kept)") {
                Update-Distro $package
            }
        }
    }
    Restore-PendingRecords

    Write-Step "ゲームを起動しています。終わるまで、このウィンドウを閉じないでください。" "Starting the game. Keep this window open while you play."
    & wsl.exe -d $DistroName --cd / -- aquadungeon start
    $gameExitCode = $LASTEXITCODE
    Stop-Distro  # メモリを空ける
    if ($gameExitCode -ne 0) {
        Stop-WithError "ゲームがエラーで終了しました (終了コード $gameExitCode)。" "The game ended with an error (exit code $gameExitCode)."
    }
}

function Export-RecordsToDocuments {
    $destination = Join-Path ([Environment]::GetFolderPath("MyDocuments")) (Join-Path "AquaDungeonC" ("records-" + (New-Timestamp)))
    if ((Export-Records $destination) -eq 0) {
        Write-Host (Get-Text "記録はまだありません。" "There are no records yet.")
    } else {
        Write-Host (Get-Text "記録を書き出しました: $destination" "Exported the records to: $destination") -ForegroundColor Green
    }
}

function Uninstall-Game {
    Stop-RunningGame
    try {
        Restore-PendingRecords
        Export-RecordsToDocuments
    } catch {
        Stop-WithError "記録を書き出せなかったので、削除を中止しました。記録が消えてもよければ、PowerShell で次を実行すると削除できます: wsl --unregister $DistroName" `
            "Canceled because the records could not be exported. If you do not need them, you can delete the game with this command in PowerShell: wsl --unregister $DistroName" "$_"
    }
    if (-not (Confirm-Yes "ゲームの環境を削除しますか? 元に戻せません。" "Delete the game environment? This cannot be undone.")) { return }
    Remove-Distro
    Write-Host (Get-Text "削除しました。書き出した記録、このフォルダ、WSL 自体、ほかの WSL 環境は残っています。" `
            "Deleted. The exported records, this folder, WSL itself and other WSL environments are kept.") -ForegroundColor Green
}

function Show-Menu {
    if (-not (Get-WslVersion) -or -not (Test-DistroInstalled)) {
        Write-Host (Get-Text "ゲームはまだ入っていません。AquaDungeonC.bat を開くと導入できます。" "The game is not installed. Open AquaDungeonC.bat to install it.")
        return
    }
    Write-Host (Get-Text "1: 記録を「ドキュメント」に書き出す" "1: Export the records to Documents")
    Write-Host (Get-Text "2: ゲームを削除する (先に記録を書き出します)" "2: Delete the game (the records are exported first)")
    Write-Host (Get-Text "それ以外: 何もしない" "Other: do nothing")
    switch ((Read-Host (Get-Text "番号" "Number")).Trim()) {
        "1" { Export-RecordsToDocuments }
        "2" { Uninstall-Game }
    }
}
# endregion

$previousEncoding = [Console]::OutputEncoding
try {
    $env:WSL_UTF8 = "1"
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    if ($Action -eq "start") { Start-Game } else { Show-Menu }
} catch {
    Write-Host ""
    Write-Host ((Get-Text "エラー: " "Error: ") + $_.Exception.Message) -ForegroundColor Red
    $ExitCode = 1
} finally {
    [Console]::OutputEncoding = $previousEncoding
}
exit $ExitCode
