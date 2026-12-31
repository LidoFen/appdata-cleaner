# Installs the setup, lets an old version update itself with it, then uninstalls.
# For CI (it installs into the current user's account). Run from the project root,
# after building dist\AppDataCleaner.exe and dist\AppDataCleaner-Setup.exe.
$ErrorActionPreference = "Stop"
$setup = "$PWD\dist\AppDataCleaner-Setup.exe"
$new = (Get-FileHash dist\AppDataCleaner.exe).Hash
$version = python -c "import version; print(version.VERSION)"
$folder = "$env:LOCALAPPDATA\Programs\AppData Cleaner"
$exe = "$folder\AppDataCleaner.exe"
$shortcut = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\AppData Cleaner.lnk"

function Find-Entry {
    Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*" |
        Where-Object { $_.PSObject.Properties["DisplayName"] -and $_.DisplayName -eq "AppData Cleaner" }
}
function Assert($ok, $what) { if (-not $ok) { throw "FAILED: $what" }; Write-Host "ok: $what" }
function Wait-Until($seconds, [scriptblock]$test) {
    $end = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $end) { if (& $test) { return $true }; Start-Sleep -Milliseconds 500 }
    return $false
}
function Find-Window { ((Get-Process AppDataCleaner -ErrorAction SilentlyContinue).MainWindowTitle -join "").Trim() -eq "AppData Cleaner" }
function Same-File { try { (Get-FileHash $exe -ErrorAction Stop).Hash -eq $new } catch { $false } }

Write-Host "--- install"
$p = Start-Process $setup "/VERYSILENT /SUPPRESSMSGBOXES /LOG=$PWD\install.log" -PassThru -Wait
Assert ($p.ExitCode -eq 0) "setup finished"
Assert (Same-File) "app installed for this user, in $folder"
Assert (Test-Path $shortcut) "Start menu shortcut"
$entry = Find-Entry
Assert ($entry.DisplayVersion -eq $version) "listed in Installed apps as $version"
Assert (-not (Get-Process AppDataCleaner -ErrorAction SilentlyContinue)) "a silent install does not open the app"

Write-Host "--- update"
pyinstaller --log-level WARN --onefile --windowed --name AppDataCleaner --paths . --distpath old --workpath old\build --specpath old --icon "$PWD\icon.ico" --add-data "$PWD\icon.ico;." --add-data "$PWD\icon.png;." tests\e2e\old_app.py
if ($LASTEXITCODE) { throw "could not build the old version" }
Copy-Item old\AppDataCleaner.exe $exe -Force
Assert (-not (Same-File)) "old version in place"
New-Item -ItemType Directory server | Out-Null
Copy-Item $setup server
@{ tag_name = "v$version"; assets = @(@{
    name = "AppDataCleaner-Setup.exe"; state = "uploaded"; size = (Get-Item $setup).Length
    browser_download_url = "http://127.0.0.1:8765/AppDataCleaner-Setup.exe"
    digest = "sha256:" + (Get-FileHash $setup).Hash.ToLower() }) } |
    ConvertTo-Json -Depth 5 | Set-Content server\release.json -Encoding ascii
$server = Start-Process python "-m http.server 8765 --bind 127.0.0.1 --directory server" -PassThru -RedirectStandardError server.log -RedirectStandardOutput server.out
try {
    Assert (Wait-Until 20 { try { (Invoke-WebRequest http://127.0.0.1:8765/release.json).StatusCode -eq 200 } catch { $false } }) "test server is up"

    # The app must come back even if the setup cannot replace it.
    $me = "$env:USERDOMAIN\$env:USERNAME"
    icacls $folder /deny "${me}:(DC)" | Out-Null
    icacls $exe /deny "${me}:(DE,WD,AD)" | Out-Null
    $old = Start-Process $exe -PassThru
    Assert (Wait-Until 60 { $old.HasExited }) "the old version closed for an update that will fail"
    Assert (Wait-Until 60 { Get-Process AppDataCleaner -ErrorAction SilentlyContinue }) "the app opened again after the failed update"
    Get-Process AppDataCleaner* | Stop-Process -Force
    Start-Sleep -Seconds 2
    icacls $exe /remove:d $me | Out-Null
    icacls $folder /remove:d $me | Out-Null
    Assert (-not (Same-File)) "still the old version"

    # A second window is open too, and does not press the button.
    $env:E2E_PASSIVE = "1"
    $second = Start-Process $exe -PassThru
    Assert (Wait-Until 30 { Find-Window }) "a second window is open"
    $env:E2E_PASSIVE = ""
    $old = Start-Process $exe -PassThru
    # Only looks at the size: opening the file could get in the setup's way.
    Assert (Wait-Until 90 { (Get-Item $exe -ErrorAction SilentlyContinue).Length -eq (Get-Item dist\AppDataCleaner.exe).Length }) "the old version replaced itself with $version"
    Assert (Wait-Until 5 { $old.HasExited -and $second.HasExited }) "both old windows closed"
    Assert (Wait-Until 60 { Find-Window }) "the new version opened by itself"
    Assert (Same-File) "the installed file is the new one"
    Start-Sleep -Seconds 5
    Assert (Get-Process AppDataCleaner -ErrorAction SilentlyContinue) "and stays open"
    Assert (Wait-Until 30 { -not (Test-Path "$env:LOCALAPPDATA\AppDataCleaner\updates\AppDataCleaner-Setup.exe") }) "the downloaded setup is cleaned up"
} catch {
    Write-Host "--- what was going on"
    Get-CimInstance Win32_Process | Where-Object { $_.Name -like "AppDataCleaner*" -or $_.Name -like "unins*" } |
        ForEach-Object { Write-Host $_.ProcessId $_.ParentProcessId $_.CommandLine }
    Get-Process | Where-Object MainWindowTitle | ForEach-Object { Write-Host $_.Id $_.ProcessName ":" $_.MainWindowTitle }
    Get-ChildItem "$env:LOCALAPPDATA\AppDataCleaner" -Recurse -File | ForEach-Object { Write-Host $_.FullName $_.Length }
    foreach ($log in "server.log", "$env:LOCALAPPDATA\e2e-old-app.log", "$env:LOCALAPPDATA\AppDataCleaner\updates\setup.log") {
        Write-Host "--- $log"
        Get-Content $log -ErrorAction SilentlyContinue | Out-Host
    }
    Add-Type -AssemblyName System.Windows.Forms, System.Drawing
    $size = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $image = New-Object System.Drawing.Bitmap $size.Width, $size.Height
    [System.Drawing.Graphics]::FromImage($image).CopyFromScreen(0, 0, 0, 0, $image.Size)
    $image.Save("$PWD\failure.png")
    throw
} finally {
    Stop-Process $server -Force -ErrorAction SilentlyContinue
}

Write-Host "--- uninstall while the app is open"
$p = Start-Process "$folder\unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES" -PassThru -Wait
Assert (Wait-Until 20 { -not (Test-Path $folder) }) "program folder removed"
Assert (-not (Test-Path $shortcut)) "shortcut removed"
Assert (-not (Find-Entry)) "no longer listed in Installed apps"
Assert (-not (Test-Path "$env:LOCALAPPDATA\AppDataCleaner")) "app data removed"
Assert (-not (Test-Path "HKCU:\Software\AppDataCleaner")) "settings removed"
