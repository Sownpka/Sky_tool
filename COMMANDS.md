# Các câu lệnh của Sky Auto Player

Tổng hợp mọi lệnh dùng cho app, build, phát hành bản cập nhật và máy chủ license.
Lệnh trên máy Windows chạy trong PowerShell, đứng ở thư mục `sky_tool`.

## 1. Chạy app (từ source)

```powershell
python main.py              # mở giao diện (giống python main.py gui)
.\start.bat                 # mở giao diện, lần đầu tự cài thư viện trong requirements.txt
python main.py help         # in hướng dẫn ngắn
```

Cài công cụ đọc ảnh / PDF bản nhạc (homr) vào `.venv-omr` cạnh app khi chạy từ mã nguồn (cần Python 3.11–3.13).
Bản cài đặt không cần bước này: app tự tải gói dựng sẵn khi bấm **Cài công cụ đọc PDF** (xem mục gói OMR bên dưới).

```powershell
.\setup_omr.bat
```

Chạy thử trang web cộng đồng + máy chủ license trên máy (mở trình duyệt ở http://127.0.0.1:8787, Ctrl+C để dừng).
Trang web nằm ở repo riêng `..\sky_web` (cạnh sky_tool); script chạy máy chủ của repo này. Dữ liệu thử nằm riêng
ở `server\data\dev` (lần đầu tự tạo khoá ký), không đụng tới dữ liệu thật.

```powershell
..\sky_web\start_web.bat           # thêm số cổng nếu 8787 bận: ..\sky_web\start_web.bat 9000
$env:SKY_LICENSE_SERVER = "http://127.0.0.1:8787"; python main.py   # app (chạy source) trỏ vào máy chủ thử
```

## 2. Chuyển bản nhạc thành sheet (CLI)

Mọi lệnh CLI cần đã đăng nhập trong app (trang Tài khoản); `convert`, `eop`, `score` dùng được với mọi tài khoản.
Mặc định sheet xuất ra `sheets/<tên bài>.json`, đổi bằng `-o`.

### MIDI (.mid)

```powershell
python main.py convert bai_hat.mid
python main.py convert bai_hat.mid -o sheets/ten_khac.json --root C4 --melody-only
```

| Tuỳ chọn | Ý nghĩa |
|----------|---------|
| `-o FILE` | file sheet xuất ra |
| `--root C4` | nốt rơi vào phím Y (mặc định `auto` = tự dò giọng và quãng 8) |
| `--track N` | chỉ lấy 1 track (số thứ tự) |
| `--speed 1.5` | hệ số tốc độ (2.0 = nhanh gấp đôi) |
| `--melody-only` | chỉ giữ giai điệu (tay phải), bỏ bass/hợp âm |
| `--accomp smart\|fold\|drop` | nốt đệm ngoài tầm C4..C6: `smart` gập nhưng bỏ nốt chạm giai điệu (mặc định), `fold` gập hết, `drop` bỏ hết |

### Bản nhạc piano: MusicXML / .mxl / ảnh / PDF

```powershell
python main.py score ban_nhac.musicxml --list          # xem có những bè nào rồi thoát
python main.py score ban_nhac.musicxml --track 0
python main.py score ban_nhac.png --bpm 90 --melody-only
```

| Tuỳ chọn | Ý nghĩa |
|----------|---------|
| `-o`, `--root`, `--speed`, `--melody-only` | như lệnh `convert` |
| `--track N` | chỉ lấy 1 bè (xem `--list`) |
| `--bpm 90` | tempo khi bản nhạc không ghi tempo |
| `--engine auto\|homr\|audiveris\|oemer` | công cụ nhận dạng ảnh/PDF (mặc định `auto` = homr → Audiveris → oemer) |
| `--compress-gaps` | rút ngắn khoảng ngân sau nốt dài (bản nhạc mặc định tắt để giữ đúng nhịp) |
| `--list` | chỉ liệt kê các bè |

### Everyone Piano (.eop)

```powershell
python main.py eop bai_hat.eop [-o FILE] [--root C4] [--speed 1.0] [--melody-only]
```

### Sheet cộng đồng (.json Sky Studio / .txt A1..C5) — không cần mở khoá

```powershell
python main.py import sheet.txt [-o FILE] [--bpm 120] [--grid 4]
```

`--bpm`, `--grid` chỉ dùng cho sheet dạng chữ (file JSON tự có bpm). `--grid 4` = 4 ô trên 1 phách.

## 3. Phát nhạc vào game

```powershell
python main.py play sheets/bai_hat.json --delay 5 --speed 1.0 --loop
```

| Tuỳ chọn | Ý nghĩa |
|----------|---------|
| `--delay 5` | số giây đếm ngược trước khi phát (để kịp chuyển sang cửa sổ Sky) |
| `--speed 1.0` | tốc độ phát |
| `--loop` | lặp lại liên tục |

Bấm **ESC** để dừng.

## 4. Test

```powershell
python -m unittest discover -s tests        # toàn bộ test
python -m unittest tests.test_license       # máy chủ license ↔ app
python -m unittest tests.test_update        # phát hành ↔ máy chủ ↔ tự cập nhật
python -m unittest tests.test_song_search   # tìm bài Thư viện
python -m unittest tests.test_community     # thư viện cộng đồng: máy chủ ↔ app, trang web
python -m unittest tests.test_playlists     # yêu thích + playlist
```

## 5. Build exe và trình cài đặt

```powershell
.\build.bat                          # Nuitka standalone → dist\SkyAutoPlayer\SkyAutoPlayer.exe (+ dll/pyd)
.\installer\build_installer.bat      # Inno Setup → dist\SkyAutoPlayer-Setup.exe
```

Phiên bản lấy từ `APP_VERSION` trong `app_config.py`.

Ký số (giảm cảnh báo SmartScreen / Chrome / Edge) — đặt trước khi chạy 2 lệnh trên, cả hai tự ký:

```powershell
$env:SKY_SIGN_THUMBPRINT = "<SHA1 chứng chỉ ký code trong kho chứng chỉ>"   # hoặc:
$env:SKY_SIGN_PFX = "C:\duong\dan\cert.pfx"; $env:SKY_SIGN_PFX_PASSWORD = "<mật khẩu>"
$env:SKY_SIGN_REQUIRED = "1"         # bản phát hành: báo lỗi nếu quên cấu hình ký
```

### Build và ký trên GitHub Actions (SignPath)

Cần cấu hình SignPath trước (xem đầu file `.github/workflows/release.yml`). `none` = build thử, không ký.

```powershell
gh workflow run release.yml -R Sownpka/Sky_tool -f signing=none
gh workflow run release.yml -R Sownpka/Sky_tool -f signing=release-signing   # rồi duyệt 2 yêu cầu ký trên SignPath
gh run download -R Sownpka/Sky_tool -n SkyAutoPlayer -D dist                 # tải bản đã build về dist\
```

## 6. Phát hành bản cập nhật (app đã cài tự nhận)

Mỗi lần ra bản mới:

1. Tăng `APP_VERSION` trong `app_config.py` (vd `1.0.0` → `1.0.1`).
2. `.\build.bat`
3. `.\installer\build_installer.bat`
4. Ký và đẩy lên máy chủ:

```powershell
.\installer\publish_update.ps1 -Notes "Sửa lỗi phát nhạc" -NotesEn "Playback fixes"
```

| Tuỳ chọn | Ý nghĩa |
|----------|---------|
| `-Notes "..."` / `-NotesEn "..."` | ghi chú "Có gì mới" (tiếng Việt / English) |
| `-NotesFile f.txt` / `-NotesEnFile f.txt` | lấy ghi chú từ file UTF-8 (cho ghi chú nhiều dòng) |
| `-Required` | bắt buộc cập nhật: app cũ không có nút "Để sau" |
| `-Yes` | không hỏi xác nhận |
| `-SshHost` / `-RemoteDir` | mặc định `hxnos-ts` / `server/sky-license` |

Khoá ký cập nhật (chỉ trên máy build, **phải sao lưu**):
`%APPDATA%\SkyAutoPlayer-release\update_signing_key.pem`

```powershell
python installer\sign_update.py pubkey     # in khoá công khai (phải khớp UPDATE_PUBLIC_KEY)
python installer\sign_update.py init       # chỉ chạy 1 lần lúc đầu (đã chạy rồi)
python installer\sign_update.py sign dist\SkyAutoPlayer-Setup.exe --out update.json [--notes-file f.txt] [--notes-en-file f.txt] [--required]
```

`sign` là bước `publish_update.ps1` tự làm, thường không cần gọi tay.

### Gói đọc ảnh / PDF (OMR) cho bản cài đặt

Người dùng bấm **Cài công cụ đọc PDF** → app tải gói này từ máy chủ (không cần cài Python). Chỉ cần làm lại khi
đổi Python / homr / thư viện (tăng `--version`; gói 2.0 trở lên chạy homr, 1.x là oemer cũ):

```powershell
.venv-build\Scripts\python.exe installer\build_omr_pack.py --version 2.0   # → dist\SkyAutoPlayer-OMR-2.0.zip
.\installer\publish_omr_pack.ps1 -Version 2.0                              # ký bằng khoá cập nhật + đẩy lên máy chủ
```

### Gói tiếng nhạc cụ (nghe thử)

Bản cài chỉ có tiếng tổng hợp; người dùng bấm **Tải thêm nhạc cụ** → app tải gói này từ máy chủ. Chỉ cần làm lại khi đổi
tiếng trong `assets/sounds` (tăng `-Version`):

```powershell
.\installer\publish_sound_pack.ps1 -Version 1.0   # đóng gói assets\sounds, ký bằng khoá cập nhật, đẩy lên máy chủ
```

Gỡ gói khỏi máy chủ (vd có yêu cầu gỡ vì bản quyền), người dùng không tải được nữa:

```powershell
ssh hxnos-ts "bash ~/server/sky-license/admin.sh sounds-withdraw"
```

## 7. Quản lý khách trên máy chủ license (license.hxnos.com)

Chạy từ máy Windows qua SSH:

```powershell
ssh hxnos-ts "bash ~/server/sky-license/admin.sh users"
```

Hoặc đăng nhập vào máy chủ rồi chạy `bash ~/server/sky-license/admin.sh <lệnh>`:

| Lệnh | Việc làm |
|------|----------|
| `users` | danh sách tài khoản + code đang hiệu lực + thiết bị |
| `issue <tài_khoản> --note "50k 19/11"` | cấp code mới (in ra 1 lần duy nhất), code cũ hết tác dụng |
| `revoke <tài_khoản>` | thu hồi code, không cấp code mới |
| `history <tài_khoản>` | lịch sử code của tài khoản |
| `disable <tài_khoản>` / `enable <tài_khoản>` | khoá / mở lại tài khoản |
| `passwd <tài_khoản>` | đặt lại mật khẩu khi khách quên |
| `requests` | yêu cầu "Xin cấp lại cho máy này" đang chờ |
| `approve <tài_khoản> [--note "..."] [--device <mã máy>]` | duyệt: máy mới mở khoá, máy cũ mất quyền |
| `reject <tài_khoản> [--device <mã máy>]` | từ chối yêu cầu đổi máy |
| `upgrades` | ảnh chuyển khoản nâng cấp đang chờ (số `#`, đường dẫn ảnh) |
| `upgrade-approve <tài_khoản> --id <#> --note "50k 20/11"` | duyệt nâng cấp vĩnh viễn |
| `upgrade-reject <tài_khoản> --id <#> --reason "chưa nhận được tiền"` | từ chối (lý do hiện trong app) |
| `release-info` | bản cập nhật app đang phát hành |
| `release-withdraw` | ngừng phát hành (app thôi thấy thông báo) |
| `release /data/incoming/<file>.exe --manifest /data/incoming/update.json [--force]` | phát hành (`publish_update.ps1` tự chạy) |
| `omr-info` | gói đọc ảnh / PDF đang phát hành |
| `omr-release /data/incoming/<gói>.zip --manifest /data/incoming/omr.json` | phát hành gói (`publish_omr_pack.ps1` tự chạy) |
| `sounds-info` / `sounds-withdraw` | gói tiếng nhạc cụ đang phát hành / gỡ hẳn khỏi máy chủ |
| `pubkey` | in khoá công khai license (`LICENSE_PUBLIC_KEY`) |

`--id` / `--device` chống duyệt nhầm: nếu yêu cầu đang chờ đã khác thì lệnh không đổi gì và thoát với mã 3.

Xem ảnh chuyển khoản trên máy Windows:

```powershell
scp hxnos-ts:server/sky-license/data/payments/<tên_file> .
```

Thông tin nhận tiền hiện trong app: `~/server/sky-license/data/payment.json` (sửa xong không cần khởi động lại).

## 8. Vận hành máy chủ

Kiểm tra máy chủ còn chạy:

```powershell
curl.exe https://license.hxnos.com/health        # {"ok": true}
curl.exe https://license.hxnos.com/api/update    # bản cập nhật đang phát hành
```

Trên máy chủ (`ssh hxnos-ts`):

```bash
docker ps --filter name=sky-license              # container còn chạy không
docker logs --tail 50 sky-license                # nhật ký
# cập nhật code máy chủ: chép server/*.py vào ~/server/sky-license/app/ (sao lưu trước), rồi:
cd ~/server && docker compose -f docker-compose.yml -f sky-license/docker-compose-sky-license.yml up -d --build --no-deps sky-license
```

Sao lưu định kỳ `~/server/sky-license/data/` (DB tài khoản + khoá ký license).

Chạy máy chủ thử trên máy mình (khi phát triển):

```powershell
python server\license_server.py --port 8787       # thêm --trust-proxy khi chạy sau proxy
```
