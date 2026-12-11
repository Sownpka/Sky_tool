<#
sign_files.ps1 - Ky so (Authenticode) file exe / dll / pyd cua Sky Auto Player bang signtool.

Ky so giup Windows SmartScreen, Chrome/Edge va antivirus tin file hon: uy tin gan voi chung chi,
nen moi ban moi khong bi coi la "file la" tu dau nua.

Dung:
  sign_files.ps1 -Dir dist\SkyAutoPlayer     # build.bat goi: ky moi file .exe/.dll/.pyd CHUA co chu ky
  sign_files.ps1 -File dist\Setup.exe        # Inno Setup goi (SignTool) de ky trinh cai + trinh go

Cau hinh bang bien moi truong (khong ghi vao file nao trong repo):
  SKY_SIGN_THUMBPRINT     SHA1 cua chung chi ky code trong kho chung chi Windows
                          (chung chi tren USB token / Certum SimplySign / PFX da import)
  SKY_SIGN_PFX            HOAC duong dan file .pfx ...
  SKY_SIGN_PFX_PASSWORD   ... va mat khau cua no
  SKY_SIGN_ARGS           HOAC tham so signtool tu viet (vd Azure Trusted Signing: /dlib ... /dmdf ...),
                          dung thay cho 2 cach tren
  SKY_SIGN_TIMESTAMP      may chu dau thoi gian RFC 3161 (mac dinh http://timestamp.digicert.com)
  SKY_SIGNTOOL            duong dan signtool.exe (mac dinh: ban moi nhat trong Windows Kits)
  SKY_SIGN_REQUIRED=1     bao loi neu chua cau hinh (dung khi build ban phat hanh)

Chua cau hinh gi: in canh bao va thoat 0 (build van chay, file chua ky).
#>
param(
    [string]$Dir = "",
    [string]$File = ""
)
$ErrorActionPreference = "Stop"

function Split-Args([string]$s) {
    # tach chuoi tham so kieu dong lenh, giu nguyen cum "co dau cach" trong ngoac kep
    $out = @()
    foreach ($m in [regex]::Matches($s, '"([^"]*)"|(\S+)')) {
        if ($m.Groups[1].Success) { $out += $m.Groups[1].Value } else { $out += $m.Groups[2].Value }
    }
    return $out
}

function Find-SignTool {
    if ($env:SKY_SIGNTOOL) {
        if (-not (Test-Path $env:SKY_SIGNTOOL)) { throw "SKY_SIGNTOOL khong ton tai: $env:SKY_SIGNTOOL" }
        return $env:SKY_SIGNTOOL
    }
    $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $kits = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
    $found = Get-ChildItem $kits -Recurse -Filter signtool.exe -ErrorAction SilentlyContinue |
        Where-Object { $_.Directory.Name -eq "x64" } | Sort-Object FullName -Descending | Select-Object -First 1
    if ($found) { return $found.FullName }
    throw "Khong tim thay signtool.exe. Cai Windows SDK (thanh phan 'Signing Tools') hoac dat SKY_SIGNTOOL."
}

$targets = @()
if ($File) {
    $targets = @((Resolve-Path $File).Path)
} elseif ($Dir) {
    if (-not (Test-Path $Dir)) { throw "Khong co thu muc $Dir" }
    # bo qua file da co chu ky hop le (python311.dll cua PSF, runtime cua Microsoft...)
    $targets = @(Get-ChildItem $Dir -Recurse -File -Include *.exe, *.dll, *.pyd |
        Where-Object { (Get-AuthenticodeSignature $_.FullName).Status -ne "Valid" } |
        ForEach-Object { $_.FullName })
} else {
    throw "Can -Dir <thu muc> hoac -File <file>."
}

$certArgs = @()
if ($env:SKY_SIGN_ARGS) {
    $certArgs = Split-Args $env:SKY_SIGN_ARGS
} elseif ($env:SKY_SIGN_THUMBPRINT) {
    $certArgs = @("/sha1", ($env:SKY_SIGN_THUMBPRINT -replace '\s', ''))
} elseif ($env:SKY_SIGN_PFX) {
    if (-not (Test-Path $env:SKY_SIGN_PFX)) { throw "SKY_SIGN_PFX khong ton tai: $env:SKY_SIGN_PFX" }
    $certArgs = @("/f", $env:SKY_SIGN_PFX)
    if ($env:SKY_SIGN_PFX_PASSWORD) { $certArgs += @("/p", $env:SKY_SIGN_PFX_PASSWORD) }
}

if ($certArgs.Count -eq 0) {
    if ($env:SKY_SIGN_REQUIRED -eq "1") {
        throw "SKY_SIGN_REQUIRED=1 nhung chua cau hinh chung chi (SKY_SIGN_THUMBPRINT / SKY_SIGN_PFX / SKY_SIGN_ARGS)."
    }
    Write-Host "[sign] Chua cau hinh chung chi ky so -> bo qua, $($targets.Count) file KHONG duoc ky." -ForegroundColor Yellow
    Write-Host "[sign] File chua ky de bi SmartScreen / trinh duyet canh bao. Xem installer\sign_files.ps1." -ForegroundColor Yellow
    exit 0
}
if ($targets.Count -eq 0) { Write-Host "[sign] Khong co file nao can ky."; exit 0 }

$signtool = Find-SignTool
$ts = if ($env:SKY_SIGN_TIMESTAMP) { $env:SKY_SIGN_TIMESTAMP } else { "http://timestamp.digicert.com" }
$common = @("sign", "/fd", "sha256", "/tr", $ts, "/td", "sha256", "/d", "Sky Auto Player") + $certArgs

# ky theo tung nhom de dong lenh khong qua dai
$batch = 40
for ($i = 0; $i -lt $targets.Count; $i += $batch) {
    $chunk = $targets[$i..([Math]::Min($i + $batch, $targets.Count) - 1)]
    Write-Host "[sign] Ky $($chunk.Count) file ($($i + 1)-$($i + $chunk.Count)/$($targets.Count)) ..."
    & $signtool @common @chunk | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "signtool that bai (ma $LASTEXITCODE)." }
}

$bad = @($targets | Where-Object { (Get-AuthenticodeSignature $_).Status -ne "Valid" })
if ($bad.Count -gt 0) { throw "Sau khi ky van con $($bad.Count) file khong hop le, vd: $($bad[0])" }
Write-Host "[sign] Da ky $($targets.Count) file." -ForegroundColor Green
