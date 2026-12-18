<#
publish_sound_pack.ps1 - Dua goi tieng nhac cu (nghe thu) len home server. App tai goi nay khi nguoi dung chon
"Tai them nhac cu" o o nhac cu (sound_pack.py). Ban cai khong kem goi nay.

  .\installer\publish_sound_pack.ps1 -Version 1.0

Script dong goi assets\sounds, KY ban tin ngay tren may nay bang khoa cap nhat (installer\sign_update.py sign-sounds -
khoa khong bao gio len may chu), chep len (scp) roi chay `admin.sh sounds-release` trong container.
Go khoi may chu: ssh hxnos-ts bash server/sky-license/admin.sh sounds-withdraw
#>
param(
    [string]$Version = "1.0",
    [switch]$Yes,
    [string]$SshHost = "hxnos-ts",
    [string]$RemoteDir = "server/sky-license"   # tinh tu thu muc home tren may chu
)
$ErrorActionPreference = "Stop"
$sshOpts = @("-o", "BatchMode=yes", "-o", "ClearAllForwardings=yes")

$root = Split-Path -Parent $PSScriptRoot
$sounds = Join-Path $root "assets\sounds"
if (-not (Test-Path $sounds)) { throw "Khong co $sounds - can thu muc tieng mau de dong goi." }
$py = Join-Path $root ".venv-build\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
$env:PYTHONIOENCODING = "utf-8"

$dist = Join-Path $root "dist"
if (-not (Test-Path $dist)) { New-Item -ItemType Directory -Path $dist | Out-Null }
$pack = Join-Path $dist "SkyAutoPlayer-Sounds.zip"
& $py (Join-Path $root "sound_pack.py") $sounds $pack
if ($LASTEXITCODE -ne 0) { throw "Dong goi that bai." }

$sizeMb = "{0:N1}" -f ((Get-Item $pack).Length / 1MB)
Write-Host "Dua goi tieng nhac cu $Version ($sizeMb MB) len $SshHost" -ForegroundColor Cyan
if (-not $Yes) {
    $answer = Read-Host "Tiep tuc? (y/N)"
    if ($answer -notmatch '^(y|yes|c|co)$') { Write-Host "Da huy."; exit 1 }
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("sky-sounds-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    $manifest = Join-Path $tmp "sounds.json"
    & $py (Join-Path $root "installer\sign_update.py") sign-sounds $pack --version $Version --out $manifest
    if ($LASTEXITCODE -ne 0) { throw "Ky ban tin that bai." }

    $incoming = "$RemoteDir/data/incoming"
    & ssh @sshOpts $SshHost "mkdir -p $incoming"
    if ($LASTEXITCODE -ne 0) { throw "Khong ket noi duoc may chu." }
    & scp @sshOpts $pack $manifest "${SshHost}:$incoming/"
    if ($LASTEXITCODE -ne 0) { throw "scp that bai (ma $LASTEXITCODE)." }

    # Trong container, $RemoteDir/data = /data
    $name = Split-Path -Leaf $pack
    $cmd = "bash $RemoteDir/admin.sh sounds-release /data/incoming/$name --manifest /data/incoming/sounds.json; " +
           "code=`$?; rm -f $incoming/$name $incoming/sounds.json; exit `$code"
    & ssh @sshOpts $SshHost $cmd
    if ($LASTEXITCODE -ne 0) { throw "Phat hanh goi that bai (ma $LASTEXITCODE)." }
    Write-Host "Xong. Kiem tra: ssh $SshHost bash $RemoteDir/admin.sh sounds-info" -ForegroundColor Green
}
finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
