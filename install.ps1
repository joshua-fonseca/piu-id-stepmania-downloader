# PIUDSM Download Manager - installer
# Run:  irm https://raw.githubusercontent.com/joshua-fonseca/piu-id-stepmania-downloader/main/install.ps1 | iex

$Base    = 'https://raw.githubusercontent.com/joshua-fonseca/piu-id-stepmania-downloader/main'
$Files   = 'piu_manager.py', 'piu_sync.py', 'piu_dl_worker.py', 'songs_index.json'
$Packages = 'gdown', 'mega.py==1.0.8', 'tenacity==5.1.5'      # the tenacity pin is needed for MEGA downloads
$Dir     = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'PIUIDSM'

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

function Say($t, $c = 'Gray') { Write-Host $t -ForegroundColor $c }

Say 'PIUDSM Download Manager - installer' 'Cyan'

# ---- 1. Python (the Microsoft Store "python" stub does not count)
function Find-Python {
    foreach ($name in 'python', 'py') {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        try {
            $exe = (& $cmd.Source -c 'import sys; print(sys.executable)' 2>$null)
            if ($LASTEXITCODE -eq 0 -and $exe -and (Test-Path $exe)) { return $exe.Trim() }
        } catch { }
    }
    return $null
}

$py = Find-Python
if (-not $py) {
    Say 'Python 3 was not found.' 'Yellow'
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        $a = Read-Host 'Install Python 3.12 now with winget? (Y/n)'
        if ($a -eq '' -or $a -match '^[Yy]') {
            winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements
            $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
            $py = Find-Python
        }
    }
    if (-not $py) {
        Say 'Install Python 3 from https://www.python.org/downloads/ (tick "Add python.exe to PATH"), then run this installer again.' 'Red'
        return
    }
}
Say "Python: $py"

# ---- 2. Files (settings.json is never touched, so re-running updates the scripts and keeps your settings)
New-Item -ItemType Directory -Force -Path $Dir | Out-Null
foreach ($f in $Files) {
    Say "Downloading $f"
    Invoke-WebRequest -UseBasicParsing -Uri "$Base/$f" -OutFile (Join-Path $Dir $f)
}

# ---- 3. Python packages
Say 'Installing Python packages...'
& $py -m pip install --disable-pip-version-check --quiet @Packages
if ($LASTEXITCODE -ne 0) { Say 'pip failed - check your internet connection and run the installer again.' 'Red'; return }

# ---- 4. WinRAR (needed to unpack the .rar packs; it is a separate program, so it is only checked here)
$unrar = @("$env:ProgramFiles\WinRAR\UnRAR.exe", "${env:ProgramFiles(x86)}\WinRAR\UnRAR.exe") | Where-Object { Test-Path $_ }
if (-not $unrar -and -not (Get-Command UnRAR.exe -ErrorAction SilentlyContinue)) {
    Say 'WinRAR was not found. Packs cannot be unpacked until it is installed: https://www.win-rar.com/download.html' 'Yellow'
} else {
    Say 'WinRAR: found'
}

# ---- 5. Desktop shortcut
$lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'PIUDSM Download Manager.lnk'
$sh = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$sh.TargetPath       = $py
$sh.Arguments        = 'piu_manager.py'
$sh.WorkingDirectory = $Dir
$sh.Description      = 'PIUDSM Download Manager'
$sh.Save()
Say "Shortcut created on your desktop: $lnk"

# ---- 6. Start it
Say "Installed in $Dir" 'Green'
$a = Read-Host 'Start the manager now? (Y/n)'
if ($a -eq '' -or $a -match '^[Yy]') {
    Set-Location $Dir
    & $py piu_manager.py
}
