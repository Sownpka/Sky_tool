<#
publish_update.ps1 - Phat hanh ban cap nhat cho app da cai (chay tren may Windows build app).

App da cai se thay thong bao "Co ban moi" o lan kiem tra ke tiep (luc mo app, sau do 3 gio/lan)
va tu cap nhat khi nguoi dung bam "Cap nhat ngay".

Quy trinh:
  1. Tang APP_VERSION trong app_config.py (vd 1.0.0 -> 1.1.0)
  2. build.bat  ->  installer\build_installer.bat
  3. .\installer\publish_update.ps1 -Notes "Sua loi ..." -NotesEn "Fixed ..."
     (ghi chu dai: -NotesFile ghi-chu.txt -NotesEnFile notes.txt, file UTF-8)
     File cai build tren GitHub Actions (artifact SkyAutoPlayer): them -SetupFile <duong dan SkyAutoPlayer-Setup.exe>
     -Required: ban cu hon BAT BUOC cap nhat moi dung tiep.

Script KY ban tin cap nhat ngay tren may nay (installer\sign_update.py, khoa cap nhat chi o may nay - lan dau
chay `python installer\sign_update.py init`), roi chep file cai + update.json len home server (scp) va chay
`admin.sh release` trong container sky-license. May chu khong giu khoa cap nhat.
Can ssh vao home server khong hoi mat khau (Windows OpenSSH, host mac dinh hxnos-ts).
#>
param(
    [string]$Notes = "",
    [string]$NotesEn = "",
    [string]$NotesFile = "",
    [string]$NotesEnFile = "",
    [string]$SetupFile = "",
    [switch]$Required,
    [switch]$Yes,
    [string]$SshHost = "hxnos-ts",
    [string]$RemoteDir = "server/sky-license"   # tinh tu thu muc home tren may chu
)
$ErrorActionPreference = "Stop"

function Get-NormVersion([string]$v) {
    $parts = @($v.Trim().Split(".") | ForEach-Object { [int]$_ })
    while ($parts.Count -gt 1 -and $parts[-1] -eq 0) { $parts = $parts[0..($parts.Count - 2)] }
    return ($parts -join ".")
}

function Invoke-Remote([string[]]$SshArgs) {
    & ssh -o BatchMode=yes -o ClearAllForwardings=yes @SshArgs
    if ($LASTEXITCODE -ne 0) { throw "Lenh tren may chu that bai (ma $LASTEXITCODE)." }
}

$root = Split-Path -Parent $PSScriptRoot
$cfg = [IO.File]::ReadAllText((Join-Path $root "app_config.py"))
if ($cfg -notmatch '(?m)^APP_VERSION\s*=\s*"([0-9][0-9.]*)"') { throw "Khong doc duoc APP_VERSION trong app_config.py" }
$version = $Matches[1]

$setup = if ($SetupFile) { (Resolve-Path $SetupFile).Path } else { Join-Path $root "dist\SkyAutoPlayer-Setup.exe" }
if (-not (Test-Path $setup)) { throw "Chua co $setup - chay build.bat roi installer\build_installer.bat truoc." }
$built = (Get-Item $setup).VersionInfo.ProductVersion
if ((Get-NormVersion $built) -ne (Get-NormVersion $version)) {
    throw "File cai la ban $built nhung APP_VERSION = $version. Build lai (build.bat + build_installer.bat)."
}
$exe = Join-Path $root "dist\SkyAutoPlayer\SkyAutoPlayer.exe"
# File cai tai tu GitHub Actions (release.yml) thi khong co / khong can thu muc build tren may nay
$signed = (Get-AuthenticodeSignature $setup).Status -eq "Valid"
$localBuild = -not $signed -and -not $SetupFile
if ($localBuild -and -not (Test-Path $exe)) { throw "Chua co $exe - chay build.bat (ban standalone) roi installer\build_installer.bat." }
if ($localBuild -and (Get-Item $exe).LastWriteTime -gt (Get-Item $setup).LastWriteTime) {
    throw "SkyAutoPlayer.exe moi hon file cai - chay lai installer\build_installer.bat."
}
# File cai chua ky so -> SmartScreen / Chrome / Edge de canh bao "nguy hiem" (xem installer\sign_files.ps1)
if (-not $signed) {
    Write-Host "CANH BAO: file cai CHUA duoc ky so - nguoi tai se de gap canh bao SmartScreen / trinh duyet." -ForegroundColor Yellow
}

$utf8 = New-Object Text.UTF8Encoding $false
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("sky-release-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    $vi = if ($NotesFile) { [IO.File]::ReadAllText((Resolve-Path $NotesFile)) } else { $Notes }
    $en = if ($NotesEnFile) { [IO.File]::ReadAllText((Resolve-Path $NotesEnFile)) } else { $NotesEn }
    $name = "SkyAutoPlayer-Setup-$version.exe"
    Copy-Item $setup (Join-Path $tmp $name)
    [IO.File]::WriteAllText((Join-Path $tmp "notes-vi.txt"), $vi, $utf8)
    [IO.File]::WriteAllText((Join-Path $tmp "notes-en.txt"), $en, $utf8)
    $py = Join-Path $root ".venv-build\Scripts\python.exe"
    if (-not (Test-Path $py)) { $py = "python" }

    $sizeMb = "{0:N1}" -f ((Get-Item $setup).Length / 1MB)
    Write-Host "Phat hanh ban $version ($sizeMb MB) len $SshHost" -ForegroundColor Cyan
    if ($Required) { Write-Host "  BAT BUOC cap nhat: ban cu hon se phai cap nhat moi dung tiep." -ForegroundColor Yellow }
    Write-Host "  Ghi chu (vi): $vi"
    Write-Host "  Ghi chu (en): $en"
    if (-not $Yes) {
        $answer = Read-Host "Tiep tuc? (y/N)"
        if ($answer -notmatch '^(y|yes|c|co)$') { Write-Host "Da huy."; exit 1 }
    }

    # Ky ban tin OFFLINE tren may nay (khoa cap nhat khong bao gio len may chu)
    $manifest = Join-Path $tmp "update.json"
    $signArgs = @((Join-Path $root "installer\sign_update.py"), "sign", (Join-Path $tmp $name), "--out", $manifest,
                  "--version", $version, "--notes-file", (Join-Path $tmp "notes-vi.txt"),
                  "--notes-en-file", (Join-Path $tmp "notes-en.txt"))
    if ($Required) { $signArgs += "--required" }
    & $py @signArgs
    if ($LASTEXITCODE -ne 0) { throw "Ky ban tin that bai." }

    $incoming = "$RemoteDir/data/incoming"
    Invoke-Remote @($SshHost, "mkdir -p $incoming")
    & scp -o BatchMode=yes -o ClearAllForwardings=yes (Join-Path $tmp $name) $manifest "${SshHost}:$incoming/"
    if ($LASTEXITCODE -ne 0) { throw "scp that bai (ma $LASTEXITCODE)." }

    # Trong container, $RemoteDir/data = /data
    $cmd = "bash $RemoteDir/admin.sh release /data/incoming/$name --manifest /data/incoming/update.json; " +
           "code=`$?; rm -f $incoming/$name $incoming/update.json; exit `$code"
    Invoke-Remote @($SshHost, $cmd)
    Write-Host "Xong. Kiem tra: ssh $SshHost bash $RemoteDir/admin.sh release-info" -ForegroundColor Green
}
finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
