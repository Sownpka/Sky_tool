# Máy chủ license Sky Auto Player

Máy chủ nhỏ để quản lý tài khoản và code mở khoá **Convert** + **Sửa nốt**. Chỉ cần Python 3.10+
và gói `cryptography`. Dữ liệu nằm trong SQLite. Thư mục này **không** được đóng gói vào file .exe.

## Quy tắc

- Khách đăng nhập **bằng Google** trong app (trang **Tài khoản**) hoặc trên web; lần đầu tạo tài khoản mới (chọn
  tên) hoặc gắn tài khoản cũ (tên + mật khẩu cũ, một lần). Không còn đăng ký / đăng nhập bằng mật khẩu
  (`/api/login`, `/api/register` trả `410 google_only` — app bản cũ phải cập nhật). Xem «Đăng nhập bằng Google».
- Bạn cấp code cho **đúng tài khoản** đó (`admin.py issue`). Mỗi tài khoản chỉ có 1 code còn hiệu lực.
- Lần kích hoạt đầu tiên gắn code vào thiết bị của khách. Code đó không dùng được trên máy khác.
- Khách đổi máy: khách bấm **Xin cấp lại cho máy này** trong app (chỉ tài khoản đã từng kích hoạt code), bạn xem
  `admin.py requests` rồi `admin.py approve <tài_khoản>`. Máy mới được mở khoá luôn (không cần gửi code),
  máy cũ bị khoá lại ở lần kiểm tra kế tiếp. Hoặc chạy `issue` lần nữa để cấp code mới gửi tay cho khách.
  App kiểm tra lúc mở và 30 phút/lần. Nếu máy cũ không có mạng, nó bị khoá muộn nhất khi phiếu offline hết hạn
  (mặc định 3 ngày, đổi bằng biến môi trường `SKY_LEASE_DAYS`).

## Nâng cấp tài khoản bằng chuyển khoản (vĩnh viễn)

Khách không cần chờ bạn gửi code: trong app (trang **Tài khoản**) có khung **Nâng cấp tài khoản** hiện mã QR,
số tài khoản nhận tiền, số tiền và nội dung chuyển khoản = **mã đơn** riêng của tài khoản trên máy đó (vd
`SKYAB2C3D4E`, không đổi giữa các lần mở app). Bật thanh toán tự động (mục dưới) thì tiền về là app tự mở khoá.
Dự phòng / chưa bật: khách chụp màn hình rồi bấm **Gửi ảnh**. Ảnh được lưu ở `data/payments/` (máy chủ chỉ kiểm
tra đúng là JPEG/PNG, ≤ 3 MB, không mở ảnh).

1. Điền thông tin nhận tiền: chép `payment.example.json` thành `data/payment.json` rồi sửa. Máy chủ đọc lại file
   mỗi lần app hỏi, sửa xong không cần khởi động lại. Chưa có file thì app báo chưa lấy được thông tin chuyển khoản.
   `bank_bin` = mã BIN 6 số của ngân hàng (vd MB 970422, Vietcombank 970436, Techcombank 970407, ACB 970416 —
   tra ở danh sách ngân hàng VietQR) → app hiện mã QR; để trống thì chỉ hiện chữ.
2. Xem yêu cầu: `python admin.py upgrades` (in số `#`, tài khoản, đường dẫn ảnh, nội dung CK cần có). Mở ảnh, đối
   chiếu với sao kê ngân hàng (đúng số tiền, đúng nội dung).
3. Duyệt: `python admin.py upgrade-approve khach1 --id 3 --note "50k 20/11"` → tài khoản mở khoá vĩnh viễn trên
   máy đã gửi ảnh (app tự mở khoá trong vòng 1 phút). Đổi máy sau này khách dùng **Xin cấp lại cho máy này**,
   không phải trả lại.
4. Hoặc từ chối: `python admin.py upgrade-reject khach1 --id 3 --reason "chưa nhận được tiền"` (lý do hiện trong
   app, khách gửi lại được).

`--id` để chắc chắn duyệt đúng ảnh bạn vừa xem: nếu khách đã gửi ảnh khác thì lệnh không đổi gì và thoát với mã 3.
Khách gửi lại khi đang chờ thì ảnh cũ (chưa duyệt) bị xoá, chỉ giữ ảnh mới nhất.

### Thanh toán tự động (SePay)

[SePay](https://sepay.vn) theo dõi tài khoản ngân hàng nhận tiền và gọi webhook của máy chủ mỗi khi có tiền vào.
Máy chủ (`payments.py`) tìm mã đơn trong nội dung CK; đủ tiền thì mở khoá vĩnh viễn máy của đơn đó, app đang mở
trang Tài khoản hỏi lại mỗi 5 giây nên mở khoá gần như ngay.

1. Đăng ký SePay, liên kết tài khoản ngân hàng ghi trong `data/payment.json`.
2. Tạo khoá ngẫu nhiên: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
3. Ở SePay, mục **Webhooks** → thêm webhook: sự kiện *có tiền vào*, URL `https://license.hxnos.com/api/pay/sepay`,
   chứng thực **API Key** = khoá vừa tạo. Không cần bật lọc theo "code thanh toán" của SePay (máy chủ tự dò mã).
4. Thêm `"sepay_api_key": "<khoá>"` vào `data/payment.json` (không cần khởi động lại). App thấy `auto: true` và
   đổi lời hướng dẫn sang "tiền về là tự mở khoá".
5. Thử: mở app (trang Tài khoản) bằng 1 tài khoản thử để có mã đơn, rồi `python admin.py pay-test <tài_khoản>` —
   ghi 1 giao dịch giả vào DB và mở khoá thật tài khoản đó. Muốn thử cả đường webhook thì dùng tính năng giả lập
   giao dịch của SePay (nếu tài khoản SePay có), hoặc chuyển thật 1 lần.

Giao dịch không tự mở khoá được (ghi sai nội dung, thiếu tiền, trả 2 lần) vẫn được ghi lại:
`python admin.py payments` liệt kê; `pay-assign <#> <tài_khoản>` gán cho tài khoản (mở khoá máy đang chờ trả của
tài khoản đó); `pay-resolve <#> --note "đã hoàn tiền"` đánh dấu đã xử lý. `payments --all` xem mọi giao dịch.
SePay gửi lại cùng giao dịch thì máy chủ bỏ qua (chống mở khoá / ghi 2 lần). Tài khoản đã mua thì app không hiện
QR nữa (chỉ còn **Xin cấp lại cho máy này**), tránh khách trả lần hai.

**Ủng hộ** (trang «Ủng hộ» của app, #/donate trên web): `GET /api/donate` trả cùng tài khoản trong `data/payment.json`
kèm QR VietQR tĩnh (không có số tiền, người ủng hộ tự nhập), nội dung CK `UNGHO SKY`. Tuỳ chọn trong `payment.json`:
`"donate_message"` (lời cảm ơn thay câu mặc định) và `"donate_links": [{"name": "Ko-fi", "url": "https://..."}]` (chỉ
https, tối đa 5). Webhook thấy nội dung đó → giao dịch ghi `donation`, không vào danh sách cần xử lý;
`python admin.py payments --all` để xem. Chưa có `account_number` thì trang báo chưa có thông tin ủng hộ.

## Báo lỗi (bug_reports.py)

Trang «Báo lỗi» của app và `#/report` trên web: mô tả + tối đa 5 ảnh / video, **không cần đăng nhập** (người không mở
nổi app báo qua web). Xem tiện nhất ở trang **#/admin**, thẻ «Báo lỗi» (xem ảnh, phát video, đánh dấu đã xử lý, xoá);
trên máy chủ thì `python admin.py bugs | bug-show <#> | bug-done <#> | bug-reopen <#> | bug-delete <#>`.

- File đính kèm ở `data/bug_reports/` (tên do máy chủ đặt). Chỉ nhận đúng ảnh / video theo chữ ký đầu file: ảnh ≤ 10 MB,
  video ≤ 90 MB (Cloudflare chặn yêu cầu > 100 MB), 150 MB / báo lỗi, 2 GB cho tất cả; ổ đĩa còn dưới 4 GB thì thôi
  nhận file (mô tả vẫn nhận). Đổi các số này ở đầu `bug_reports.py` (app + web có bản sao, test so khớp với app).
- Tự xoá 30 ngày sau khi đánh dấu đã xử lý, chậm nhất 180 ngày (máy chủ quét 30 phút/lần). Đổi thì sửa cả PRIVACY.md
  (2 bản) và `sky_web/site/docs.js`.
- File là của người lạ gửi: nên xem trên trang admin thay vì tải về mở bằng phần mềm khác. Đường dẫn xem file có chữ
  ký, hạn 30 phút và chỉ mở được từ đúng IP của admin.

## Creator, bán sheet và thưởng xin sheet (market.py)

Tiền đi qua **cùng tài khoản nhận tiền** trong `data/payment.json` (và cùng webhook SePay). Không thu phí: creator nhận
đủ số tiền người mua trả. Nội dung CK của đơn chợ là `SKM` + 8 ký tự (khác `SKY…` của nâng cấp trong app), webhook tự
phân biệt. Mọi việc của chủ app làm trên trang web **#/admin**:

- **Creator**: duyệt / từ chối hồ sơ (tên hiển thị, giới thiệu, link, sheet mẫu, tài khoản nhận tiền). Thu hồi được;
  creator bị thu hồi không bán được nữa (sheet đã bán vẫn tải được với người đã mua).
- **Giao dịch** (mặc định lọc «Cần xử lý»): đơn khách báo «đã chuyển khoản» mà chưa tự khớp (chưa bật SePay / ghi sai
  nội dung) → đối chiếu sao kê rồi bấm **Đã nhận tiền**. Khiếu nại → **Trả creator** / **Hoàn tiền** (thưởng: **Mở lại
  cho creator khác**). Đơn chờ hoàn → chuyển trả vào tài khoản khách ghi rồi bấm **Đã hoàn xong**. Cuối thẻ có danh
  sách tiền vào chưa khớp (thiếu / dư tiền, trả trùng); đơn có khoản như vậy cũng nằm trong «Cần xử lý» (`unresolved_amount`).
  Chuyển nhiều lần thì các khoản cộng dồn, đủ giá là đơn tự khớp; phần dư thành dòng `overpaid` để hoàn.
  Khách báo đã chuyển mà không có tiền: `market-resolve` với `action: reject_claim` → đơn huỷ, khách thấy lý do, creator xoá
  được sheet; tiền về sau vẫn vào đơn (hoặc «chờ hoàn» nếu khách đã trả đơn khác). Đơn đã nhận một phần tiền thì không từ chối
  được (`order_part_paid`): hoàn và đánh dấu xử lý khoản đó trước. Bấm **Đã nhận tiền** cho đơn đã có một phần tiền: khoản
  đó vẫn ở danh sách chưa xử lý để bạn kiểm rồi đánh dấu.
  Nếu đơn đó có sheet đã mất (đơn chuyển «chờ hoàn»), tổng «chưa xử lý» tính cả khoản một phần lẫn số tiền đủ của đơn (vd đơn 20.000đ,
  đã nhận 15.000đ: hiện 35.000đ): kiểm sao kê rồi hoàn đúng số thật, đừng hoàn theo con số này.
- **Trả creator**: tiền đã xác nhận gộp theo creator, kèm QR VietQR tới tài khoản creator (cần creator khai mã BIN).
  Chuyển xong bấm **Đã trả**.

Đơn: `pending` (chờ CK) → `held` (web giữ; mua sheet: người mua tải được ngay, có `HOLD_DAYS` = 3 ngày xác nhận /
khiếu nại; thưởng: chờ creator nộp sheet, nộp rồi mới đếm 3 ngày) → `released` (chờ trả creator; tự chuyển khi hết hạn
không khiếu nại) → `paid_out`. Nhánh khác: `disputed`, `refund` → `refunded`, `cancelled`. Gói Convert + Sửa nốt mua
trên web: tiền về là mở khoá luôn (`done`); quyền chưa gắn máy, app mở bằng tài khoản đó thì tự gắn máy đầu tiên.
Convert / Sửa nốt (#/studio) / Kho sheet trên web: **mọi tài khoản đã đăng nhập** (từ 2026-12-12, `market.tools_unlocked`).
Chỉ creator đã duyệt mới **bán được sheet** (đặt giá — `check_price`) và nhận thưởng xin sheet (`submit_bounty`).
Trang Convert trên web (#/convert) chạy **trên máy chủ** (`web_convert.py`, route `/api/market/convert`, máy chủ tự kiểm
quyền) bằng chính code convert của app: MIDI, MusicXML (.musicxml / .xml / .mxl), Everyone Piano (.eop), đủ tuỳ chọn như
app. Ảnh / PDF (OMR) chỉ trong app. Bản triển khai cần **chép các file app sau vào `app/`** cạnh `license_server.py`:
`midi_converter.py score_importer.py eop_importer.py app_config.py omr_pack.py updater.py`, và **build lại image**
(deploy/Dockerfile đã thêm `mido`). Thiếu thì trang Convert báo «Máy chủ chưa bật Convert» (`convert_unavailable`), phần
còn lại vẫn chạy. File ≤ 2 MB, chỉ đọc trong bộ nhớ.
**Kho sheet** (#/vault, bảng `creator_vault` — tên cũ): mỗi tài khoản cất riêng tối đa `VAULT_LIMIT` (300) sheet, chỉ chủ kho
đọc được. Xoá tài khoản xoá luôn kho.

Sheet có giá: ai chưa mua chỉ nghe thử / tập `PREVIEW_SECONDS` (20) giây đầu; `GET …/file` trả 402 (app bản cũ báo lỗi
khi tải sheet bán — người mua tải trên web). Sheet đã có người mua không xoá được (`has_sales`); có đơn chưa trả ≤ 3 ngày
hoặc đơn đã báo chuyển khoản ≤ 30 ngày thì tạm chưa xoá được (`has_orders`). Đơn đã báo chuyển khoản: đổi giá không huỷ đơn,
người mua huỷ được sau 3 ngày (`order_claimed` nếu sớm hơn). Tiền về cho sheet không còn (đã xoá / gỡ / creator xoá tài
khoản) → đơn `refund`, hiện ở «Cần xử lý». Bài tự ẩn vì báo cáo: người đã mua vẫn tải được; bài chủ app ẩn / gỡ thì không.
Xoá tài khoản xoá hồ sơ creator + tài khoản nhận tiền; sheet đã bán giữ lại cho người mua (ẩn, thôi bán, tên `deleted-…`);
đơn chợ được giữ (bỏ gắn tài khoản) để đối soát, lý do khiếu nại + tài khoản hoàn tiền của người mua xoá khi đơn xong. Test: `python -m unittest tests.test_market`.

## Cài lần đầu (trên home server)

```bash
cd server
pip install -r requirements.txt
python admin.py init
```

`init` tạo `data/signing_key.pem` (khoá ký, **giữ bí mật và sao lưu**) và `data/licenses.db`, rồi in ra một dòng:

```
LICENSE_PUBLIC_KEY = "...."
```

Dán dòng đó vào `app_config.py` của app. Điền thêm `LICENSE_SERVER_URL` (địa chỉ https ở bước dưới) và
`LICENSE_CONTACT` (chỗ khách liên hệ mua code). Sau đó build lại exe.
Nếu tạo lại khoá ký, mọi bản exe đã phát hành sẽ không mở khoá được nữa.

## Đăng nhập bằng Google (bắt buộc — không cấu hình thì không ai đăng nhập được)

1. https://console.cloud.google.com → tạo project → **APIs & Services → OAuth consent screen**: loại *External*,
   điền tên app, email hỗ trợ, trang chủ `https://sky.hxnos.com`, link Chính sách quyền riêng tư
   (`https://sky.hxnos.com/#/privacy`) và Điều khoản (`#/terms`). Phạm vi: `openid` + `email` + `profile`
   (`profile` để lấy ảnh đại diện Google làm avatar trên web — media.py; cả 3 đều không cần Google duyệt app). Bấm **Publish app** để ai cũng đăng nhập được (để *Testing* thì chỉ test user).
2. **Credentials → Create credentials → OAuth client ID**, loại **Web application**. *Authorized redirect URIs*:
   `https://sky.hxnos.com/auth/google/callback` (đúng tên miền trang web, `SKY_WEB_HOST`) và, để chạy thử trên máy,
   `http://127.0.0.1:8787/auth/google/callback`. App máy tính dùng chung client này (máy chủ đổi code, app chỉ mở
   trình duyệt) — không cần client riêng cho app.
3. Chép `google_oauth.example.json` thành `data/google_oauth.json`, điền `client_id`, `client_secret`,
   `redirect_uri` (một trong các URI ở bước 2). Máy chủ đọc lại file mỗi lần, không cần khởi động lại.
   `client_secret` là bí mật: chỉ nằm trong `data/` (đã .gitignore), không đưa vào app.

Trên web, mở trang ở **đúng tên miền của `redirect_uri`** (vd chạy thử: `http://127.0.0.1:8787`, không phải
`localhost`; nếu Google Console không nhận `127.0.0.1` thì dùng `http://localhost:8787/...` cho cả hai) — trang giữ mã bí mật trong sessionStorage của tên miền đó, khác tên miền thì báo «vé không hợp lệ».

Luồng chi tiết và lý do an toàn: đầu file `google_auth.py`. Máy chủ lưu `users.google_sub` (mã Google) + `email`;
tài khoản tạo bằng Google có `pw_hash` rỗng. Khách gắn nhầm Google: `admin.py google-unlink <tài_khoản>`. Khách cũ
quên mật khẩu cũ nên không gắn được: `admin.py passwd <tài_khoản>` rồi đưa mật khẩu mới cho khách để gắn.

## Chạy máy chủ

```bash
python license_server.py --port 8787 --trust-proxy
```

Mặc định máy chủ chỉ nghe `127.0.0.1`. Hãy đưa nó ra Internet qua một reverse proxy có **HTTPS**, vì app từ chối
gửi mật khẩu qua `http://` (trừ `localhost`):

- **Cloudflare Tunnel** (dễ nhất với home server: không cần mở port trên router, có sẵn HTTPS):
  `cloudflared tunnel --url http://127.0.0.1:8787`, hoặc tạo tunnel cố định gắn với tên miền của bạn.
- **Caddy** (nếu bạn mở port 443): `license.ten-mien.com { reverse_proxy 127.0.0.1:8787 }`

Chỉ bật `--trust-proxy` khi chạy sau **Cloudflare**: máy chủ lấy IP thật từ header `CF-Connecting-IP` (Cloudflare
ghi đè, khách không giả được). `X-Forwarded-For` KHÔNG được dùng (khách tự đặt được → lách giới hạn); thiếu
`CF-Connecting-IP` thì dùng IP kết nối. Proxy khác (Caddy, nginx) → không bật cờ này.
Giới hạn tần suất: route cần đăng nhập tính theo **tài khoản** (bảng `RATE_LIMITS`), theo IP được nới ×10
(`SHARED_IP_FACTOR` — nhiều người dùng chung IP mạng di động); đăng nhập / kích hoạt code / tải file chỉ tính theo IP.
Phiên đăng nhập hết hạn 30 ngày sau lúc đăng nhập hoặc 14 ngày không dùng; `/api/logout-all` = «Đăng xuất mọi máy».
Kiểm tra máy chủ: `curl https://license.ten-mien.com/health` phải trả về `{"ok": true}`.

Chạy nền bằng systemd (Linux), file `/etc/systemd/system/sky-license.service`:

```ini
[Unit]
Description=Sky Auto Player license server
After=network.target

[Service]
WorkingDirectory=/duong/dan/sky_tool/server
ExecStart=/usr/bin/python3 license_server.py --port 8787 --trust-proxy
Restart=always
User=sky

[Install]
WantedBy=multi-user.target
```

Trên Windows: dùng Task Scheduler với trigger "At startup" để chạy `python license_server.py ...`.

## Thư viện sheet cộng đồng + trang web

`community.py` thêm thư viện sheet do người dùng đăng, dùng chung DB và tài khoản với license. Trang web tĩnh
nằm ở **repo riêng `sky_web`** (cạnh sky_tool, thư mục `site/`: index.html, app.js, style.css, icon.svg) và được
phục vụ ở gốc máy chủ, tên miền riêng `https://sky.hxnos.com/` (đặt `SKY_WEB_HOST` → trang chủ mở ở tên miền khác,
vd `license.hxnos.com/`, được chuyển hướng 301 sang đó; API và `/static/` vẫn chạy ở mọi tên miền). `license_server.find_web_dir()` tìm thư mục web theo thứ tự:
biến `SKY_WEB_DIR` → `web/` cạnh `license_server.py` (bản triển khai) → `../../sky_web/site` (máy dev).
Trong app là trang **Cộng đồng**.

- Xem, nghe thử, tải về: không cần tài khoản. Đăng bài, thích, báo cáo, bình luận, chấm điểm (1–5 sao): cần
  đăng nhập (mã thiết bị của app giả được nên không dùng để đếm thích hay ẩn bài).
- Bình luận: tối đa 1000 ký tự, 60 bình luận / tài khoản / 24 giờ. Người viết hoặc người đăng bài xoá được;
  bạn xoá bình luận vi phạm bằng `community-comment-delete`. Chấm điểm: 1 điểm / tài khoản / bài, chấm lại = sửa,
  không tự chấm bài của mình; xếp «Điểm cao» cộng sẵn 2 lượt 3 sao để bài 1 lượt 5 sao không vượt lên đầu.
- Nhận file sheet của app (`{"events": [...]}`) và Sky Studio / Sky Music (cả bản mã hoá). Tải về được 2 dạng:
  dạng app và dạng Sky Studio (`?format=skystudio`).
- Chống rác: tối đa 20 bài / tài khoản / 24 giờ, giới hạn số lần gọi theo IP, không đăng trùng chuỗi nốt.
- Bài hiện ngay. Đủ **3 tài khoản khác nhau** (mỗi tài khoản đã tạo ≥ 24 giờ) báo cáo thì bài tự ẩn, chờ bạn
  xem. Bài bạn đã `community-show` thì không tự ẩn lại nữa (báo cáo mới vẫn hiện trong `community --reported`).
  Người đăng tự xoá bài đang bị ẩn → bài thành `removed` (không xoá rồi đăng lại để né được):

```bash
python admin.py community --reported          # bài có báo cáo (số #, trạng thái, số báo cáo)
python admin.py community-reports 12          # lý do + ghi chú từng báo cáo
python admin.py community-show 12             # báo cáo sai → hiện lại (xoá báo cáo)
python admin.py community-remove 12           # gỡ hẳn (vd chủ bản quyền yêu cầu), không ai đăng lại được bài đó
python admin.py community-hide 12             # tự ẩn tay (người đã mua cũng không tải được)
python admin.py community-delete 12           # xoá hẳn khỏi DB (đăng lại được)
python admin.py community-comments --sheet 12 # bình luận mới nhất (lọc --sheet / --user)
python admin.py community-comment-delete 345  # xoá 1 bình luận
```

`delete-user` xoá luôn bài (trừ sheet đã có người mua, xem chợ sheet ở trên), lượt thích, báo cáo, bình luận và điểm chấm
của tài khoản đó. Creator còn tiền chưa trả thì lệnh nhắc trả trước.

**Triển khai:** ngoài `*.py` (và các file convert của app ở trên, cho Convert trên web), chép nội dung `sky_web/site/` vào `~/server/sky-license/app/web/` (container đọc
`/app/web`). Không cần đổi Dockerfile hay docker-compose. Bảng mới tự tạo lúc máy chủ khởi động.

## Quản lý khách

```bash
python admin.py users                         # tài khoản + code đang hiệu lực + thiết bị + email Google
python admin.py issue khach1 --note "50k 19/11"   # cấp code (in ra 1 lần duy nhất)
python admin.py issue khach1 --note "đổi máy"     # đổi thiết bị: code mới, code cũ hết tác dụng
python admin.py revoke khach1                 # thu hồi, không cấp code mới
python admin.py history khach1
python admin.py disable khach1                # khoá tài khoản
python admin.py passwd khach1                 # đặt mật khẩu cũ mới để khách cũ gắn được Google
python admin.py google-unlink khach1          # gỡ Google đã gắn (khách gắn nhầm) → khách gắn lại
python admin.py delete-user khach1           # xoá hẳn tài khoản + code, yêu cầu, ảnh chuyển khoản (khách yêu cầu)
python admin.py requests                      # yêu cầu cấp lại cho máy mới đang chờ
python admin.py approve khach1                # duyệt: máy mới mở khoá, máy cũ mất quyền
python admin.py reject khach1                 # từ chối
```

Máy chủ chỉ lưu bản băm của code, nên code chỉ hiện đúng một lần khi `issue`. Nếu làm mất, cứ `issue` lại.
Nên sao lưu `data/` định kỳ (DB + khoá ký).

## Trang quản trị trên web (`#/admin`)

Làm trên trình duyệt những việc thường làm bằng `admin.py`: xem số liệu tổng quan, kiểm duyệt sheet bị báo cáo
(hiện lại / ẩn / gỡ / xoá), xoá bình luận và lời xin sheet, duyệt / từ chối nâng cấp (xem được ảnh chuyển khoản)
và yêu cầu đổi máy, **đăng nhiều sheet một lúc** (không tính giới hạn 20 bài / ngày). Code: `web_admin.py`,
giao diện `sky_web/site/admin.js`. Chưa thêm admin nào thì mọi route `/api/admin/...` trả 404 (trang đang tắt).

```bash
python admin.py web-admin-add sown      # cho tài khoản "sown" vào trang admin; in mã admin 1 lần duy nhất
python admin.py web-admin-list          # ai đang có quyền
python admin.py web-admin-remove sown   # bỏ quyền (phiên đang mở hết hiệu lực ngay)
```

Vào trang: đăng nhập web bằng tài khoản đó, mở `https://<trang web>/#/admin`, nhập mã admin. Link «Quản trị» chỉ
hiện trên thanh điều hướng khi đang trong phiên admin. Các lớp bảo vệ:

- Phải có **cả** phiên đăng nhập của tài khoản trong danh sách **và** mã admin riêng. Mã ngẫu nhiên 32 ký tự,
  `data/web_admins.json` chỉ giữ bản băm scrypt và id tài khoản (xoá tài khoản rồi đăng ký lại đúng tên không dùng
  được mã cũ). Mất mã thì chạy lại `web-admin-add` để đổi mã.
- Phiên admin chỉ nằm trong RAM máy chủ: hết sau 30 phút không thao tác hoặc 4 giờ kể từ lúc vào, gắn với IP lúc
  vào, khởi động lại máy chủ là đăng xuất hết. Trình duyệt giữ phiên trong `sessionStorage` (đóng tab là mất),
  không lưu mã admin.
- Nhập sai mã 5 lần trong 15 phút → tài khoản bị chặn vào trang admin 15 phút; thêm giới hạn 10 lần / 10 phút
  theo IP. Đứng sau Cloudflare thì chạy với `--trust-proxy` để giới hạn và kiểm IP theo IP thật của người dùng.
- Mọi lần vào, nhập sai, thao tác ghi vào `data/admin_audit.log` (mỗi dòng 1 JSON: giờ, IP, tài khoản, việc, số #).

## Quyền riêng tư

Cam kết với khách nằm ở [PRIVACY.md](../PRIVACY.md) — đổi cách máy chủ lưu / ghi dữ liệu thì sửa chính sách theo.

- Khách xin xoá dữ liệu: xác minh đúng chủ tài khoản rồi chạy `delete-user` **trong 72 giờ** (chính sách đã hứa).
  Lệnh xoá cả ảnh trong `data/payments/`; bản sao lưu cũ thì hết theo chu kỳ sao lưu.
- Khách xin xem dữ liệu: `users`, `history <tài_khoản>`, `upgrades` + ảnh trong `data/payments/`.
- Nhật ký truy cập (IP + đường dẫn) giới hạn 3 × 5 MB trong `deploy/docker-compose-sky-license.yml` — chỉ có tác
  dụng sau khi tạo lại container (`up -d --no-deps sky-license`).

## Phát hành bản cập nhật (app tự cập nhật)

App đã cài hỏi `GET /api/update` lúc mở và 3 giờ/lần. Có bản mới thì app hiện thông báo, người dùng bấm
"Cập nhật ngay" → app tải `GET /download/<file>`, kiểm SHA-256, chạy trình cài đặt, tự đóng rồi mở lại.

Bản tin cập nhật (`data/update.json`) được ký bằng **khoá cập nhật riêng, ký OFFLINE trên máy Windows build app**
(`installer/sign_update.py`). Khoá này khác khoá ký phiếu license và **không bao giờ nằm trên máy chủ**. App kiểm
bằng `UPDATE_PUBLIC_KEY` nhúng sẵn và chỉ cập nhật lên bản **mới hơn**. Vì vậy dù máy chủ bị chiếm, kẻ tấn công cũng
không ký được bản cập nhật giả để đẩy file lạ xuống máy khách.

Lần đầu (trên máy build): `python installer\sign_update.py init`. Lệnh này tạo khoá ở
`%APPDATA%\SkyAutoPlayer-release\update_signing_key.pem` và điền `UPDATE_PUBLIC_KEY` vào `app_config.py`.
**Sao lưu file khoá.** Mất khoá thì các bản đã cài không nhận được cập nhật nữa. Lộ khoá thì người khác ký được
bản giả.

Mỗi lần phát hành (trên máy build):

```powershell
# 1. tăng APP_VERSION trong app_config.py   2. build.bat   3. installer\build_installer.bat
.\installer\publish_update.ps1 -Notes "Sửa lỗi phát nhạc" -NotesEn "Playback fixes"
.\installer\publish_update.ps1 -NotesFile ghi-chu.txt -NotesEnFile notes.txt -Required   # bắt buộc cập nhật
```

Script ký bản tin trên máy build, chép file cài và `update.json` lên máy chủ, rồi chạy `admin.sh release`.
Trên máy chủ:

```bash
python admin.py release <file cài.exe> --manifest update.json   # kiểm bản tin khớp file rồi phát hành
python admin.py release-info                  # bản đang phát hành
python admin.py release-withdraw              # ngừng phát hành (app thôi thấy thông báo)
```

- Phiên bản phát hành phải lớn hơn bản đang phát hành (`--force` để thay). App so với `APP_VERSION` của chính nó.
- File cài được chép vào `data/releases/SkyAutoPlayer-Setup-<phiên bản>.exe`. Máy chủ chỉ giữ 2 bản mới nhất.
  URL tải có thêm `?sha=…`, nên Cloudflare không trả nhầm file cũ đã cache.
- Chỉ bản cài bằng trình cài đặt mới tự cập nhật được. Bản `.exe` rời chỉ thấy thông báo kèm nút tải trình cài đặt.

## Lưu ý bảo mật

Khoá ở phía app chỉ chặn được người dùng bình thường. Người rành Python vẫn có thể giải nén file exe và sửa code
để bỏ qua bước kiểm tra. Vì vậy đừng phát hành source của app nếu bạn bán code.

## Bản đang chạy trên home server (license.hxnos.com)

Triển khai theo mẫu các app khác trong `~/server` (file mẫu ở `server/deploy/`):

- Code: `~/server/sky-license/app/` (chỉ đọc trong container). Dữ liệu + khoá ký: `~/server/sky-license/data/`.
- Container `sky-license` (python:3.13-slim + cryptography) nghe `127.0.0.1:8790`. Cloudflare Tunnel `home-server`
  trỏ `license.hxnos.com` (API của app) và `sky.hxnos.com` (trang web, `SKY_WEB_HOST`) vào cổng này.
- Cập nhật code: chép lại các file `.py` vào `~/server/sky-license/app/`, rồi chạy
  `cd ~/server && docker compose -f docker-compose.yml -f sky-license/docker-compose-sky-license.yml up -d --build --no-deps sky-license`
- Quản lý khách: `bash ~/server/sky-license/admin.sh users | requests | approve | reject | upgrades | upgrade-approve | upgrade-reject | payments | pay-assign | pay-resolve | issue <tài_khoản> --note "..." | revoke | history | disable | passwd | google-unlink | delete-user | bugs | bug-show | bug-done | bug-delete`
- Đăng nhập bằng Google: `~/server/sky-license/data/google_oauth.json` (`redirect_uri` =
  `https://sky.hxnos.com/auth/google/callback`).
- Thông tin nhận tiền: `~/server/sky-license/data/payment.json`. Ảnh chuyển khoản: `~/server/sky-license/data/payments/`
  (`upgrades` in đường dẫn trong container là `/data/payments/...`). Xem ảnh từ máy Windows:
  `scp hxnos-ts:server/sky-license/data/payments/<tên_file> .`
- Bản cập nhật app: `~/server/sky-license/data/releases/` + `data/update.json`. Script `installer/publish_update.ps1`
  chép file cài + `update.json` đã ký vào `data/incoming/` rồi chạy `admin.sh release /data/incoming/... --manifest ...`
  (xem mục "Phát hành bản cập nhật").
- Gỡ tên miền khỏi tunnel: `sudo bash ~/server/sky-license/add-ingress.sh license.hxnos.com --remove`
