<#
publish_omr_pack.ps1 - Phat hanh goi doc anh / PDF (OMR) dung san len home server (chay tren may Windows build app).

App da cai tai goi nay khi nguoi dung bam "Cai cong cu doc PDF" o trang Convert (omr_pack.py) - nguoi dung
khong can cai Python hay phan mem nao khac.

Quy trinh:
  1. python installer\build_omr_pack.py --version 1.0      -> dist\SkyAutoPlayer-OMR-1.0.zip
  2. .\installer\publish_omr_pack.ps1 -Version 1.0

Script KY ban tin goi ngay tren may nay bang khoa cap nhat (installer\sign_update.py sign-omr - khoa khong bao
gio len may chu), chep goi + omr.json len home server (scp) roi chay `admin.sh omr-release` trong container.

Goi de tren GitHub Releases (do ton bang thong may chu nha): tai file zip len Release cua repo truoc
(vd tag omr-2.0), roi chay voi -GitHubUrl <link tai file do>. Script chi ky + gui ban tin, khong chep goi.
  .\installer\publish_omr_pack.ps1 -Version 2.0 -GitHubUrl https://github.com/Sownpka/Sky_tool/releases/download/omr-2.0/SkyAutoPlayer-OMR-2.0.zip
#>
param(
    [string]$Version = "1.0",
    [switch]$Yes,
    [string]$SshHost = "hxnos-ts",
    [string]$RemoteDir = "server/sky-license",  # tinh tu thu muc home tren may chu
    [string]$GitHubUrl = ""                     # link goi tren GitHub Releases (trong = may chu giu file)
)
$ErrorActionPreference = "Stop"

function Invoke-Remote([string[]]$SshArgs) {
    & ssh -o BatchMode=yes -o ClearAllForwardings=yes @SshArgs
    if ($LASTEXITCODE -ne 0) { throw "Lenh tren may chu that bai (ma $LASTEXITCODE)." }
}

# Goi ~260 MB: scp bi dut giua chung la phai chep lai tu dau -> dung "sftp reput" (chep tiep phan con thieu),
# thu lai toi 20 lan, xong so SHA-256 tren may chu (sai thi xoa, chep lai tu dau)
function Send-Resumable([string]$Local, [string]$Remote, [string]$Sha, [string]$WorkDir) {
    $batch = Join-Path $WorkDir "sftp-batch.txt"
    $localFwd = $Local -replace '\\', '/'
    $utf8 = New-Object Text.UTF8Encoding $false
    for ($try = 1; $try -le 20; $try++) {
        # reput bao loi "stat remote: No such file" khi may chu chua co file -> lan dau (hoac sau khi xoa) dung put
        & ssh -o BatchMode=yes -o ClearAllForwardings=yes $SshHost "test -f $Remote"
        $verb = if ($LASTEXITCODE -eq 0) { "reput" } else { "put" }
        [IO.File]::WriteAllText($batch, "$verb `"$localFwd`" `"$Remote`"`n", $utf8)
        & sftp -o BatchMode=yes -o ClearAllForwardings=yes -o ServerAliveInterval=15 -b $batch $SshHost
        if ($LASTEXITCODE -eq 0) {
            $remoteSha = (& ssh -o BatchMode=yes -o ClearAllForwardings=yes $SshHost "sha256sum $Remote | cut -c1-64").Trim()
            if ($remoteSha -eq $Sha) { return }
            Write-Host "  SHA-256 tren may chu khong khop -> xoa, chep lai tu dau" -ForegroundColor Yellow
            Invoke-Remote @($SshHost, "rm -f $Remote")
        }
        else { Write-Host "  Mat ket noi (lan $try) - thu lai, chep tiep phan con thieu..." -ForegroundColor Yellow }
        Start-Sleep -Seconds 5
    }
    throw "Khong chep duoc goi len may chu sau 20 lan thu."
}

$root = Split-Path -Parent $PSScriptRoot
$name = "SkyAutoPlayer-OMR-$Version.zip"
$pack = Join-Path $root "dist\$name"
if (-not (Test-Path $pack)) { throw "Chua co $pack - chay: python installer\build_omr_pack.py --version $Version" }
$py = Join-Path $root ".venv-build\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

$sizeMb = "{0:N0}" -f ((Get-Item $pack).Length / 1MB)
Write-Host "Phat hanh goi doc anh / PDF $Version ($sizeMb MB) len $SshHost" -ForegroundColor Cyan
if (-not $Yes) {
    $answer = Read-Host "Tiep tuc? (y/N)"
    if ($answer -notmatch '^(y|yes|c|co)$') { Write-Host "Da huy."; exit 1 }
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("sky-omr-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    $manifest = Join-Path $tmp "omr.json"
    $signArgs = @((Join-Path $root "installer\sign_update.py"), "sign-omr", $pack, "--version", $Version, "--out", $manifest)
    if ($GitHubUrl) { $signArgs += @("--url", $GitHubUrl) }
    & $py @signArgs
    if ($LASTEXITCODE -ne 0) { throw "Ky ban tin that bai." }

    $incoming = "$RemoteDir/data/incoming"
    Invoke-Remote @($SshHost, "mkdir -p $incoming")
    $remoteFile = ""
    if (-not $GitHubUrl) {
        $sha = (Get-FileHash $pack -Algorithm SHA256).Hash.ToLower()
        Send-Resumable $pack "$incoming/$name" $sha $tmp
        $remoteFile = "/data/incoming/$name "
    }
    & scp -o BatchMode=yes -o ClearAllForwardings=yes $manifest "${SshHost}:$incoming/"
    if ($LASTEXITCODE -ne 0) { throw "scp that bai (ma $LASTEXITCODE)." }

    # Trong container, $RemoteDir/data = /data
    $cmd = "bash $RemoteDir/admin.sh omr-release $remoteFile--manifest /data/incoming/omr.json; " +
           "code=`$?; rm -f $incoming/$name $incoming/omr.json; exit `$code"
    Invoke-Remote @($SshHost, $cmd)
    Write-Host "Xong. Kiem tra: ssh $SshHost bash $RemoteDir/admin.sh omr-info" -ForegroundColor Green
}
finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
