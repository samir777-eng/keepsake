# Build the unsigned keepsake Windows installer (CI: windows-latest). Downloads exactly two pinned files and checks
# their SHA-256 before use; any mismatch stops the build.
#   powershell -NoProfile -ExecutionPolicy Bypass -File installer\windows\build.ps1
# Output: build\windows\out\keepsake-setup-<version>.exe
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

# ---- pins (update the version and the checksum together, from the publisher's release page)
$PythonVersion = '3.14.10'
$PythonUrl = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
$PythonSha256 = '90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159'
$InnoVersion = '6.7.4'
$InnoUrl = "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-$InnoVersion.exe"
$InnoSha256 = 'a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c'

$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Build = Join-Path $Repo 'build\windows'
$Cache = Join-Path $Repo 'build\cache'
if (Test-Path $Build) { Remove-Item -Recurse -Force $Build }
New-Item -ItemType Directory -Force -Path $Build, $Cache | Out-Null

function Get-Pinned([string]$Url, [string]$Sha256) {
    $file = Join-Path $Cache ([IO.Path]::GetFileName($Url))
    if (-not (Test-Path $file) -or (Get-FileHash -Algorithm SHA256 $file).Hash -ne $Sha256.ToUpper()) {
        Invoke-WebRequest -Uri $Url -OutFile $file -UseBasicParsing
    }
    $got = (Get-FileHash -Algorithm SHA256 $file).Hash
    if ($got -ne $Sha256.ToUpper()) { throw "SHA-256 mismatch for ${Url}: got $got, want $Sha256" }
    return $file
}

# ---- private Python: the embeddable package, with python3.exe as its only command
$py = Join-Path $Build 'python'
Expand-Archive -Path (Get-Pinned $PythonUrl $PythonSha256) -DestinationPath $py
Copy-Item (Join-Path $py 'python.exe') (Join-Path $py 'python3.exe')
# python.exe / pythonw.exe go: the folder is put first on the user PATH and must not shadow the user's own `python`
Remove-Item (Join-Path $py 'python.exe'), (Join-Path $py 'pythonw.exe')
$py3 = Join-Path $py 'python3.exe'

# ---- the code-only payload, copied by the private Python itself (no other Python needed)
& $py3 -I (Join-Path $Repo 'minstall.py') payload --src $Repo --dest (Join-Path $Build 'plugin')
if ($LASTEXITCODE -ne 0) { throw 'payload failed' }
& $py3 -I (Join-Path $Build 'plugin\minstall.py') check
if ($LASTEXITCODE -ne 0) { throw 'the embeddable Python cannot run keepsake (sqlite3 FTS5?)' }

# ---- the desktop app (app/, Tauri): a release keepsake.exe, no Tauri installer (Inno ships it). Needs Rust (rustup)
# and Node (npm); `npm ci` and the crates come from their registries, pinned by app/package-lock.json and Cargo.lock.
# The release overlay names the binary keepsake.exe and stamps keepsake's VERSION.
$version = (Get-Content -Raw (Join-Path $Repo 'VERSION')).Trim()
$overlay = Join-Path $Build 'tauri-release.json'
[IO.File]::WriteAllText($overlay, (@{ version = $version; mainBinaryName = 'keepsake' } | ConvertTo-Json -Compress))
Push-Location (Join-Path $Repo 'app')
try {
    npm ci --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw 'npm ci failed' }
    npx tauri build --no-bundle --ci --config $overlay
    if ($LASTEXITCODE -ne 0) { throw 'tauri build failed' }
} finally { Pop-Location }
$exe = Join-Path $Repo 'app\src-tauri\target\release\keepsake.exe'
if (-not (Test-Path $exe)) { throw "no $exe (the overlay's mainBinaryName names it)" }
$appDir = Join-Path $Build 'app'
New-Item -ItemType Directory -Force -Path (Join-Path $appDir 'licenses') | Out-Null
Copy-Item $exe (Join-Path $appDir 'keepsake.exe')
# what the macOS and Linux bundles carry as resources: the fonts' licence, NOTICE, LICENSE
Copy-Item (Join-Path $Repo 'app\src\fonts\OFL.txt') (Join-Path $appDir 'licenses\OFL-noto-arabic.txt')
Copy-Item (Join-Path $Repo 'NOTICE'), (Join-Path $Repo 'LICENSE') (Join-Path $appDir 'licenses')

# ---- Inno Setup, pinned, installed into the build folder only
$inno = Join-Path $Build 'innosetup'
$setup = Get-Pinned $InnoUrl $InnoSha256
$p = Start-Process -FilePath $setup -Wait -PassThru -ArgumentList @(
    '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', '/CURRENTUSER', '/NOICONS', "/DIR=`"$inno`"")
if ($p.ExitCode -ne 0) { throw "Inno Setup install failed ($($p.ExitCode))" }
$iscc = Join-Path $inno 'ISCC.exe'

& $iscc "/DAppVersion=$version" "/DBuildDir=$Build" (Join-Path $PSScriptRoot 'keepsake.iss')
if ($LASTEXITCODE -ne 0) { throw 'ISCC failed' }
Get-ChildItem (Join-Path $Build 'out')
