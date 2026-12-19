# Chính sách quyền riêng tư — Sky Auto Player / Privacy Policy

<!-- Bản tiếng Việt và bản tiếng Anh nằm giữa các dấu LANG bên dưới; app hiện đúng bản theo ngôn ngữ đã chọn
     lúc cài (privacy_dialog.py). Sửa chính sách thì sửa CẢ HAI bản và đổi ngày cập nhật. -->

<!-- LANG:vi -->
## Tiếng Việt

Cập nhật lần cuối: 19/12/2026

**Tóm tắt:** Sky Auto Player chạy trên máy của bạn. Bài nhạc, sheet và phím bạn gõ không bị gửi đi đâu.
App chỉ gửi dữ liệu lên máy chủ khi bạn dùng tài khoản (cần đăng nhập để dùng app), khi dùng Thư viện
cộng đồng (xem, tải, thích, chấm điểm, bình luận, đăng sheet), khi tìm ảnh bìa theo tên bài trong Thư viện,
khi tải thêm gói (đọc PDF, tiếng nhạc cụ), khi bạn gửi báo lỗi và khi kiểm tra bản cập nhật.
Không quảng cáo, không theo dõi hành vi, không bán dữ liệu.

### 1. Ai chịu trách nhiệm

Sky Auto Player do Fernxel Studio phát triển và vận hành ("chúng tôi"). App không liên quan tới
thatgamecompany hay Sky: Children of the Light.

Liên hệ về quyền riêng tư: **hxnos.dev@gmail.com**

### 2. Dữ liệu chỉ nằm trên máy bạn

- **File nhạc** bạn convert hoặc import (MIDI, .eop, MusicXML, ảnh, PDF) và các sheet tạo ra: đọc và lưu
  ngay trên máy. Đọc ảnh / PDF cũng chạy trên máy, không tải file lên đâu.
- **Cài đặt** của app (file settings.json cạnh app).
- **Yêu thích và playlist** của Thư viện (file playlists.json cạnh app). Không gửi lên máy chủ — trừ khi bạn
  đã đăng nhập và bấm Yêu thích một bài tải từ cộng đồng: khi đó app gửi thêm một lượt thích (xem mục 3).
- **Phím tắt toàn cục**: app nghe bàn phím chỉ để nhận ra phím tắt (ESC, F7, F8, F9). App không ghi lại,
  không lưu và không gửi những phím bạn gõ.
- **Kiểm tra cửa sổ Sky**: khi phát vào game, app đọc tên chương trình và tiêu đề của cửa sổ đang được chọn
  để biết đó có phải Sky không. Thông tin này không được lưu hay gửi đi.
- **Phát vào game**: app giả lập bấm phím vào Sky. App không đọc dữ liệu của game và không can thiệp vào
  chương trình game.

### 3. Dữ liệu gửi lên máy chủ

Máy chủ của app là license.hxnos.com. App **cần đăng nhập** (tài khoản Google) mới dùng được; sau khi đăng
nhập, Thư viện, Phát, Nghe thử, Tập chơi và Import sheet chạy hoàn toàn trên máy bạn, không gửi gì thêm lên
máy chủ. App hỏi máy chủ tài khoản có phải creator đã xác minh không (chỉ creator mới bán được sheet).

**Khi bạn dùng tài khoản:**

- **Tên đăng nhập** — để nhận ra tài khoản. Giữ tới khi tài khoản bị xoá.
- **Tài khoản Google** — đăng nhập chỉ bằng Google. Máy chủ lưu mã tài khoản Google (dãy số Google cấp, để
  nhận ra bạn ở lần sau) và email Google đã xác minh (chỉ để hỗ trợ khi bạn liên hệ, không hiện công khai,
  không gửi thư quảng cáo). Không lưu tên hay danh bạ Google, không thấy mật khẩu Google. Giữ tới khi tài
  khoản bị xoá.
- **Ảnh đại diện** — mỗi lần đăng nhập bằng Google, máy chủ tải ảnh hồ sơ Google (bản nhỏ 160 px) về và hiện
  công khai làm ảnh đại diện cạnh tên đăng nhập trên web. Đổi ảnh ở Google rồi đăng nhập lại là ảnh mới thay
  ảnh cũ. Giữ tới khi tài khoản bị xoá.
- **Mật khẩu cũ** — chỉ tài khoản tạo trước khi chuyển sang Google. Máy chủ chỉ lưu dạng băm (scrypt), dùng
  đúng một lần để bạn gắn tài khoản cũ vào Google; không ai, kể cả chúng tôi, đọc được mật khẩu gốc.
- **Mã thiết bị** — chuỗi băm SHA-256 của mã máy Windows (MachineGuid). Dùng để giữ quy tắc mỗi code dùng
  trên một máy. Từ mã này không suy ra được tên máy, tên người dùng hay phần cứng. Giữ tới khi tài khoản bị xoá.
- **Code mở khoá** — chỉ lưu dạng băm cùng 4 ký tự cuối, kèm thời điểm cấp, kích hoạt, thu hồi.
  Giữ tới khi tài khoản bị xoá.
- **Phiên đăng nhập** — lưu dạng băm, hết hạn sau 30 ngày (hoặc 14 ngày không dùng), khi bạn đăng xuất, hoặc khi bạn bấm «Đăng xuất mọi máy».
- **Ghi chú** bạn tự gõ khi bấm «Xin cấp lại cho máy này» hoặc khi gửi yêu cầu nâng cấp. Giữ tới khi tài
  khoản bị xoá.
- **Ảnh chuyển khoản** khi bạn nâng cấp tài khoản — để đối chiếu thanh toán. Ảnh thường có tên chủ tài
  khoản, ngân hàng, số tài khoản, số tiền và thời gian chuyển. Trước khi gửi, app thu nhỏ ảnh, nén lại và
  bỏ thông tin ẩn trong ảnh (EXIF: vị trí, loại máy chụp). Chỉ nhà phát triển xem ảnh. Giữ tới khi tài
  khoản bị xoá.
- **Mã đơn thanh toán và giao dịch chuyển khoản** khi bạn nâng cấp: máy chủ tạo một mã đơn cho tài khoản trên
  máy của bạn (làm nội dung chuyển khoản). Khi tiền về, dịch vụ SePay báo cho máy chủ số tiền, nội dung chuyển
  khoản, mã giao dịch và mã tham chiếu ngân hàng (nội dung có thể kèm tên người chuyển do ngân hàng tự thêm)
  để tự mở khoá. Chỉ nhà phát triển xem. Giao dịch khớp tài khoản giữ tới khi tài khoản bị xoá; giao dịch không
  khớp tài khoản nào (vd ghi sai nội dung) giữ tới khi nhà phát triển xử lý xong (gán cho đúng tài khoản hoặc
  hoàn tiền).
- **Tiền ủng hộ** (trang «Ủng hộ» trong app và trên web, không cần tài khoản): trang chỉ tải thông tin tài khoản
  nhận tiền, không gửi gì của bạn. Khi bạn chuyển khoản với nội dung «UNGHO SKY», SePay báo cho máy chủ số tiền,
  nội dung chuyển khoản, mã giao dịch và mã tham chiếu (nội dung có thể kèm tên người chuyển do ngân hàng tự thêm).
  Giao dịch không gắn với tài khoản nào, chỉ nhà phát triển xem, giữ để đối soát tiền.

**Khi bạn dùng Thư viện cộng đồng** (trong app hoặc trên trang web sky.hxnos.com). Xem và tải sheet
không cần tài khoản.

- **Sheet bạn đăng**: nốt nhạc, tên bài, ca sĩ, mô tả — hiện **công khai** cho mọi người, kèm tên đăng nhập
  của bạn và ngày đăng. Giữ tới khi bạn tự xoá bài (trang web, mục «Bài của tôi») hoặc xoá tài khoản. Bài bị
  gỡ vì vi phạm (vd bản quyền), hoặc bài bạn tự xoá trong lúc đang bị ẩn vì báo cáo, không còn hiện nhưng vẫn
  được giữ trên máy chủ để chặn đăng lại đúng bài đó (xoá tài khoản thì xoá hết). Riêng **sheet đã có người mua**
  thì không tự xoá được; khi bạn xoá tài khoản, bài đó thôi bán, không còn hiện công khai, bỏ tên đăng nhập và mô tả,
  chỉ giữ nốt nhạc, tên bài, ca sĩ để người đã mua vẫn tải được.
- **Lượt thích** (cần đăng nhập): gắn với tài khoản. Chỉ số lượt thích được công khai, không công khai ai đã
  thích. Giữ tới khi bạn bỏ thích hoặc xoá tài khoản.
- **Báo cáo** (cần đăng nhập): lý do và ghi chú bạn gõ, gắn với tài khoản. Chỉ nhà phát triển xem. Giữ tới
  khi bài được xem xét xong, bài bị xoá, hoặc bạn xoá tài khoản.
- **Bình luận** (cần đăng nhập): nội dung bạn viết hiện **công khai** dưới bài, kèm tên đăng nhập và thời gian
  viết. Giữ tới khi bạn tự xoá, người đăng bài xoá, nhà phát triển gỡ vì vi phạm, bài bị xoá, hoặc bạn xoá tài
  khoản.
- **Chấm điểm** (cần đăng nhập, 1–5 sao): gắn với tài khoản. Chỉ điểm trung bình và số lượt chấm được công khai,
  không công khai ai chấm bao nhiêu. Giữ tới khi bạn bỏ điểm, bài bị xoá, hoặc bạn xoá tài khoản.
- **Xin sheet** (cần đăng nhập): tên bài, ca sĩ và ghi chú bạn gõ hiện **công khai** kèm tên đăng nhập và
  ngày đăng; nếu có người gắn sheet đáp ứng thì hiện cả tên người đăng sheet đó. Giữ tới khi bạn tự xoá yêu cầu,
  nhà phát triển gỡ vì vi phạm, hoặc bạn xoá tài khoản.
- **Phiếu +1 cho bài được xin** (cần đăng nhập): gắn với tài khoản. Chỉ số phiếu được công khai, không công khai ai bầu.
  Giữ tới khi bạn bỏ phiếu, yêu cầu bị xoá, hoặc bạn xoá tài khoản.
- **Trang người đăng**: trang web hiện công khai tên đăng nhập, ngày tạo tài khoản và tổng số bài, lượt thích,
  lượt tải, điểm trung bình của các bài bạn đã đăng công khai.
- **Lượt tải**: chỉ đếm số lần tải của mỗi bài, không ghi ai tải.
- **Hồ sơ creator** (nếu bạn đăng ký làm creator trên trang web): tên hiển thị, giới thiệu, link kênh / trang và
  sheet mẫu bạn gửi; nhà phát triển xem để duyệt. Được duyệt thì tên hiển thị, giới thiệu và link hiện **công khai**
  trên trang người đăng. Giữ tới khi bạn xoá tài khoản.
- **Tài khoản nhận tiền của creator**: ngân hàng, số tài khoản, tên chủ tài khoản. Chỉ nhà phát triển xem, chỉ dùng
  để chuyển tiền bán sheet / tiền thưởng cho bạn. Xoá khi bạn xoá tài khoản.
- **Đơn chợ sheet** (mua sheet, thưởng xin sheet, gói Convert + Sửa nốt mua trên web): số tiền, bài, thời gian,
  trạng thái, mã đơn (nội dung chuyển khoản), lý do khiếu nại và tài khoản nhận hoàn tiền nếu bạn ghi. Người mua và
  creator của đơn thấy đơn đó; nhà phát triển thấy tất cả để xử lý. Giao dịch ngân hàng báo về cho đơn (số tiền, nội
  dung, mã tham chiếu) chỉ nhà phát triển xem. Đơn và giao dịch được **giữ để đối soát tiền** kể cả sau khi bạn xoá
  tài khoản, lúc đó không còn gắn với tên tài khoản. Lý do khiếu nại và tài khoản nhận hoàn tiền bạn ghi thì bị xoá
  khi bạn xoá tài khoản; đơn còn đang giữ tiền, khiếu nại hoặc chờ hoàn tiền thì giữ tới khi xử lý xong rồi xoá.
- **File nhạc khi Convert trên web** (MIDI, MusicXML, .eop — trang Convert): gửi lên máy chủ để convert
  thành sheet, máy chủ chỉ đọc trong bộ nhớ rồi bỏ, **không lưu** file. Sheet ra chỉ được lưu khi bạn bấm đăng hoặc lưu
  vào kho sheet.
- **Kho sheet** (trên web): sheet bạn lưu vào kho — nốt, tên bài, ca sĩ, nguồn, thời gian sửa. **Chỉ bạn xem
  được.** Giữ tới khi bạn xoá bài khỏi kho hoặc xoá tài khoản.
- **Trang web**: đăng nhập trên web thì trình duyệt giữ phiên đăng nhập (localStorage) tới khi bạn đăng xuất;
  trình duyệt cũng nhớ ngôn ngữ, giao diện sáng / tối, lựa chọn và kỷ lục ở trang Tập luyện (localStorage, chỉ trên
  máy bạn, không gửi lên máy chủ). Ngôn ngữ mặc định của trang chọn theo quốc gia Cloudflare suy ra từ địa chỉ IP
  (Việt Nam: tiếng Việt, nơi khác: tiếng Anh; vẫn đổi được), không lưu lại. Trang web không dùng cookie,
  quảng cáo hay công cụ theo dõi. Điều khoản sử dụng của trang web nằm ở mục «Điều khoản» cuối trang.

**Ảnh bìa bài hát** (trong app và trên trang web, không cần tài khoản): để hiện ảnh bìa trong danh sách bài, app
hỏi máy chủ ảnh của từng bài. Bài tải từ cộng đồng: app chỉ gửi số bài. Bài khác trong Thư viện: app gửi **tên
bài** (tên file sheet), không gửi nốt nhạc hay file. Máy chủ tìm ảnh trên Deezer / iTunes theo tên bài (họ
không thấy địa chỉ IP của bạn), lưu ảnh tìm được theo tên bài, không gắn với bạn hay tài khoản nào. Tên bài
có thể nằm trong nhật ký truy cập (mục dưới). Ảnh tải về lưu trong thư mục covers cạnh app; xoá thư mục đó
bất cứ lúc nào cũng được.

**Khi bạn gửi báo lỗi** (trang «Báo lỗi» trong app hoặc trên web, không cần tài khoản). Chỉ gửi khi bạn bấm
«Gửi báo lỗi», app không tự gửi.

- **Nội dung báo lỗi**: mô tả, cách liên hệ (nếu bạn ghi), ảnh và video bạn đính kèm. Ảnh được nén lại và bỏ
  thông tin ẩn (EXIF: vị trí, loại máy chụp) trước khi gửi, trừ ảnh GIF gửi từ web được giữ nguyên. **Video gửi
  nguyên file**, có thể còn thông tin ẩn do máy quay ghi vào; hãy xem lại và che thông tin riêng tư trước khi gửi.
- **Thông tin kèm theo**: từ app là phiên bản app và phiên bản Windows; từ web là tên trình duyệt và hệ điều hành.
  Nếu bạn đang đăng nhập thì kèm tài khoản của bạn, để chúng tôi liên hệ lại.
- Chỉ nhà phát triển xem, chỉ dùng để tìm và sửa lỗi. Tự xoá 30 ngày sau khi xử lý xong, chậm nhất 180 ngày kể
  từ lúc gửi; xoá tài khoản thì báo lỗi gắn với tài khoản cũng bị xoá. Gửi khi chưa đăng nhập mà muốn xoá sớm thì
  liên hệ theo mục 1, kèm số báo lỗi (#…).

**Mỗi lần app kết nối máy chủ** (kể cả kiểm tra bản cập nhật hay tải gói đọc PDF, gói tiếng nhạc cụ khi chưa có tài khoản):

- **Địa chỉ IP, thời gian, đường dẫn yêu cầu và phiên bản app.** Dùng để chống dò mật khẩu / spam (giới
  hạn số lần thử) và xử lý sự cố. Bộ đếm giới hạn số lần thử chỉ nằm trong bộ nhớ, tối đa 10 phút. Nhật ký
  truy cập bị giới hạn dung lượng (tối đa 15 MB), phần cũ tự bị xoá. Nhật ký không chứa mật khẩu, code hay
  tên đăng nhập.

### 4. Những việc chúng tôi không làm

- Không bán, cho thuê hay chia sẻ dữ liệu của bạn để quảng cáo.
- Không hiện quảng cáo, không gắn công cụ phân tích hành vi (analytics), không tự gửi báo cáo lỗi.
- Không thu số điện thoại hay danh bạ.

### 5. Bên thứ ba

- **Cloudflare**: kết nối tới máy chủ đi qua Cloudflare, nên Cloudflare xử lý địa chỉ IP và dữ liệu kết nối
  theo chính sách của họ.
- **Google**: đăng nhập diễn ra trên trang của Google (app mở trình duyệt), theo chính sách quyền riêng tư của
  Google; Google chỉ gửi lại cho chúng tôi mã tài khoản, email và ảnh hồ sơ (quyền «openid email profile»).
- **Ngân hàng**: tiền nâng cấp, tiền mua sheet và tiền thưởng do bạn tự chuyển khoản qua ngân hàng; tiền trả
  creator và tiền hoàn do nhà phát triển chuyển tay. App không xử lý thẻ hay tài khoản
  ngân hàng của bạn. Mã QR được app tự vẽ trên máy, không tải từ dịch vụ khác.
- **SePay** (sepay.vn): theo dõi tài khoản nhận tiền của nhà phát triển để báo cho máy chủ khi có tiền vào, nên
  SePay thấy giao dịch chuyển khoản của bạn (số tiền, nội dung, thời gian, thông tin ngân hàng gửi kèm) theo
  chính sách của họ. App không gửi gì cho SePay.
- **Deezer, Apple iTunes**: máy chủ tìm ảnh bìa trên dịch vụ tìm nhạc công khai của họ, chỉ gửi tên bài
  (và ca sĩ nếu có), không gửi gì về bạn.
- **Máy chủ**: do nhà phát triển tự vận hành. Dữ liệu nằm trên máy chủ đó và trên các bản sao lưu của nó.

### 6. Bảo mật

Kết nối dùng HTTPS. Mật khẩu cũ băm bằng scrypt; code và phiên đăng nhập băm bằng SHA-256; quyền mở khoá
được ký số (Ed25519) để không giả mạo được. Không hệ thống nào an toàn tuyệt đối, nhưng dữ liệu được giữ ở
mức ít nhất cần thiết.

### 7. Quyền của bạn

- **Xem** dữ liệu chúng tôi đang lưu về tài khoản của bạn.
- **Sửa** dữ liệu sai, hoặc gỡ / đổi tài khoản Google đã gắn.
- **Xoá tài khoản**: chúng tôi xoá tài khoản, code, các yêu cầu, ảnh chuyển khoản, mã đơn và giao dịch thanh
  toán, sheet bạn đã đăng lên
  cộng đồng cùng lượt thích, báo cáo, bình luận, điểm chấm, lời xin sheet, phiếu +1, hồ sơ creator, tài khoản
  nhận tiền, kho sheet, báo lỗi đã gửi của bạn (sheet đã có người mua và đơn chợ sheet được giữ ẩn danh, xem mục 3) chậm nhất 72 giờ sau khi xác minh bạn là chủ tài khoản. Bản sao lưu cũ tự hết theo chu kỳ sao lưu. Lưu ý: xoá tài khoản thì
  mất luôn quyền Convert / Sửa nốt đã mở khoá.
- **Rút lại đồng ý**: đăng xuất / ngừng dùng tài khoản bất cứ lúc nào (khi đó app không mở được nữa, trang
  web vẫn xem và tải sheet được không cần tài khoản). Sheet đã đăng thì bạn tự sửa hoặc xoá được bất cứ lúc nào trên trang web («Bài của tôi»).

Gửi yêu cầu qua kênh liên hệ ở mục 1, kèm tên đăng nhập.

**Tự xoá trên máy bạn:** đăng xuất sẽ xoá phiên đăng nhập trên máy (phiên lưu trên máy được mã hoá bằng DPAPI của Windows, chỉ tài khoản Windows của bạn đọc được). Gỡ app, rồi xoá thư mục
`%APPDATA%\SkyAutoPlayer` nếu muốn xoá sạch.

### 8. Trẻ em

Nhiều người chơi Sky còn nhỏ tuổi. Nếu bạn dưới 16 tuổi, hãy hỏi cha mẹ hoặc người giám hộ trước khi tạo
tài khoản hay chuyển khoản. Cha mẹ có thể liên hệ để xem hoặc xoá tài khoản của con.

### 9. Thay đổi chính sách

Khi chính sách thay đổi, ngày cập nhật ở đầu sẽ đổi và nội dung thay đổi được ghi trong ghi chú của bản
cập nhật app.
<!-- /LANG:vi -->

<!-- LANG:en -->
## English

Last updated: 19 December 2026

**In short:** Sky Auto Player runs on your computer. Your music, sheets and keystrokes are not sent
anywhere. The app only sends data to its server when you use an account (signing in is required to use the app),
when you use the community library (browse, download, like, rate, comment, upload sheets), when it looks up cover
art by the titles of songs in your Library, when you download extra packs (PDF reader, instrument sounds), when you
send a bug report and when it checks for updates.
No ads, no tracking, no selling data.

### 1. Who is responsible

Sky Auto Player is developed and operated by Fernxel Studio ("we"). The app is not affiliated with
thatgamecompany or Sky: Children of the Light.

Privacy contact: **hxnos.dev@gmail.com**

### 2. Data that stays on your computer

- **Music files** you convert or import (MIDI, .eop, MusicXML, images, PDF) and the sheets made from them
  are read and saved on your computer. Reading images / PDFs also runs locally; nothing is uploaded.
- **App settings** (settings.json next to the app).
- **Favourites and playlists** in the Library (playlists.json next to the app). Not sent to the server —
  except that, when you're signed in, favouriting a song downloaded from the community also likes it
  (see section 3).
- **Global hotkeys**: the app listens to the keyboard only to detect its hotkeys (ESC, F7, F8, F9). It does
  not record, store or send what you type.
- **Sky window check**: while playing into the game, the app reads the program name and title of the active
  window to tell whether it is Sky. This is not stored or sent.
- **Playing into the game**: the app simulates key presses in Sky. It does not read game data or tamper with
  the game program.

### 3. Data sent to the server

The app's server is license.hxnos.com. The app **requires signing in** (with a Google account); once signed
in, Library, Play, Preview, Practice and Import sheet run entirely on your computer and send nothing more to
the server. The app asks the server whether your account is a verified creator (only creators can sell
sheets).

**When you use an account:**

- **Username** — identifies your account. Kept until the account is deleted.
- **Google account** — sign-in is with Google only. The server stores your Google account ID (a number
  Google issues, to recognise you next time) and your verified Google email (only to help you when you contact
  us; never shown publicly, no marketing mail). We don't store your Google name or contacts and never see
  your Google password. Kept until the account is deleted.
- **Profile picture** — each time you sign in with Google, the server downloads your Google profile photo (a
  small 160 px copy) and shows it publicly as your avatar next to your username on the website. Change it on
  Google and sign in again to replace it. Kept until the account is deleted.
- **Old password** — only for accounts made before the switch to Google. The server stores only a hash
  (scrypt), used once so you can link the old account to Google; nobody, including us, can read the original.
- **Device ID** — a SHA-256 hash of the Windows machine ID (MachineGuid), used to keep one code on one PC.
  It does not reveal your PC name, user name or hardware. Kept until the account is deleted.
- **Unlock codes** — stored only as a hash plus the last 4 characters, with when they were issued,
  activated and revoked. Kept until the account is deleted.
- **Sign-in sessions** — stored as hashes; they expire after 30 days (or 14 days unused), when you sign out, or when you press “Sign out everywhere”.
- **Notes** you type when you press “Request for this PC” or send an upgrade request. Kept until the
  account is deleted.
- **Payment screenshot** when you upgrade — to check the payment. It usually shows the account holder's
  name, bank, account number, amount and time. Before sending, the app shrinks and re-compresses the image
  and removes hidden metadata (EXIF: location, camera model). Only the developer views it. Kept until the
  account is deleted.
- **Payment order code and bank transfers** when you upgrade: the server creates an order code for your
  account on your PC (used as the transfer message). When the money arrives, the SePay service tells the
  server the amount, transfer message, transaction ID and bank reference (the message may include the
  sender's name, added by the bank) so it can unlock automatically. Only the developer sees them. Transfers
  matched to an account are kept until the account is deleted; transfers that match no account (e.g. a wrong
  message) are kept until the developer sorts them out (assigns them to the right account or refunds).
- **Donations** (the “Donate” page in the app and on the website, no account needed): the page only loads the
  receiving account details and sends nothing about you. When you transfer with the message “UNGHO SKY”, SePay
  tells the server the amount, transfer message, transaction ID and bank reference (the message may include the
  sender's name, added by the bank). The transfer isn't linked to any account; only the developer sees it, and
  it is kept for accounting.

**When you use the community library** (in the app or on the website sky.hxnos.com). Browsing and
downloading sheets need no account.

- **Uploaded sheets**: the notes, title, artist and description are **public**, shown with your username and
  the upload date. Kept until you delete the sheet (website, “My sheets”) or delete your account. A sheet
  taken down for a violation (e.g. copyright), or one you delete while it is hidden after reports, is no
  longer shown but stays on the server so the same sheet can't be uploaded again (deleting your account
  removes it). **Sheets that someone has bought** are the exception: you can't delete them yourself, and when you delete
  your account they are no longer sold or shown publicly and your username and description are removed; only the notes,
  title and artist are kept so that buyers can still download them.
- **Likes** (sign-in needed): linked to your account. Only the like count is public, not who liked. Kept
  until you unlike or delete your account.
- **Reports** (sign-in needed): the reason and note you type, linked to your account. Only the developer
  sees them. Kept until the sheet is reviewed or deleted, or you delete your account.
- **Comments** (sign-in needed): what you write is **public** under the sheet, shown with your username and the
  time you posted. Kept until you delete it, the sheet's uploader deletes it, the developer removes it for a
  violation, the sheet is deleted, or you delete your account.
- **Ratings** (sign-in needed, 1–5 stars): linked to your account. Only the average and the number of ratings
  are public, not who gave which rating. Kept until you remove your rating, the sheet is deleted, or you
  delete your account.
- **Song requests** (sign-in needed): the title, artist and note you type are **public**, shown with your
  username and the date; if someone links a sheet that fills it, that sheet's uploader is shown too. Kept until
  you delete the request, the developer removes it for a violation, or you delete your account.
- **Request votes** (sign-in needed): linked to your account. Only the vote count is public, not who voted.
  Kept until you remove your vote, the request is deleted, or you delete your account.
- **Creator page**: the website publicly shows your username, the date your account was created, and the totals
  (sheets, likes, downloads, average rating) of the sheets you have published.
- **Downloads**: only a per-sheet download count; who downloaded is not recorded.
- **Creator profile** (if you apply to be a creator on the website): the display name, about text, channel / page
  links and sample sheets you send; the developer reviews them. Once approved, the display name, about text and
  links are **public** on your creator page. Kept until you delete your account.
- **Creator payout account**: bank, account number and holder name. Only the developer sees it, and only to send
  you your sales and bounties. Deleted when you delete your account.
- **Marketplace orders** (sheet purchases, request bounties, the Convert + Editor pack bought on the website):
  amount, sheet, time, status, order code (transfer message), complaint reason and refund account if you give one.
  The buyer and the creator of an order can see it; the developer sees all orders to handle them. Bank transactions
  reported for an order (amount, message, reference) are seen only by the developer. Orders and transactions are
  **kept for accounting** even after you delete your account; they are then no longer linked to your username.
  The complaint reason and refund account you gave are erased when you delete your account; for an order whose payment
  is still held, disputed or waiting for a refund, they are kept until it is settled and then erased.
- **Music files converted on the website** (MIDI, MusicXML, .eop — the Convert page): sent to the server to be
  converted into a sheet; the server reads them in memory and discards them, **without saving** the file. The resulting
  sheet is only stored when you post it or save it to your sheet vault.
- **Sheet vault** (on the website): the sheets you save there — notes, title, artist, source, edit time.
  **Only you can see it.** Kept until you delete them from the vault or delete your account.
- **Website**: when you sign in on the website, your browser keeps the sign-in session (localStorage) until
  you sign out; it also remembers the language, light / dark theme, and Practice settings and best results (localStorage, on your
  device only, never sent to the server). The default language is picked from the country Cloudflare derives from
  your IP address (Vietnam: Vietnamese, elsewhere: English; you can still switch); it isn't stored. The website uses
  no cookies, ads or trackers. The website's terms of use are under “Terms” at the bottom of the page.

**Song cover images** (in the app and on the website, no account needed): to show cover images in song lists,
the app asks the server for each song's picture. For songs downloaded from the community, the app sends only
the sheet number. For other songs in your Library it sends the **song title** (the sheet's file name) — never
the notes or the file. The server looks the title up on Deezer / iTunes (they don't see your IP address) and
stores the picture it finds by title, not linked to you or any account. The title may appear in the access
log (below). Downloaded pictures are kept in the covers folder next to the app; you can delete it at any time.

**When you send a bug report** (the “Report a bug” page in the app or on the website, no account needed). It is sent
only when you press “Send report”; the app never sends one by itself.

- **Bug report content**: your description, contact details (if you give any), and the images and videos you attach.
  Images are re-compressed and hidden metadata (EXIF: location, camera model) is removed before sending, except GIFs
  sent from the website, which are kept as they are. **Videos are sent unchanged** and may contain hidden metadata
  written by the recording device; check them and hide anything private first.
- **Sent along with it**: from the app, the app version and Windows version; from the website, your browser and
  operating system. If you are signed in, your account is included so we can get back to you.
- Only the developer sees it, and only to find and fix problems. Deleted automatically 30 days after it is resolved,
  and at most 180 days after you sent it; deleting your account also deletes the reports linked to it. To have a
  report sent without signing in deleted sooner, use the contact in section 1 and give the report number (#…).

**Every time the app contacts the server** (including update checks and downloading the PDF reader or the instrument sounds, even
without an account):

- **IP address, time, requested path and app version.** Used against password guessing / spam (attempt
  limits) and to fix problems. The attempt counters live only in memory for up to 10 minutes. Access logs
  are size-capped (15 MB at most) and older entries are deleted automatically. Logs contain no passwords,
  codes or usernames.

### 4. What we don't do

- We don't sell, rent or share your data for advertising.
- No ads, no behavioural analytics, no automatic crash reports.
- We don't collect phone numbers or contacts.

### 5. Third parties

- **Cloudflare**: connections to the server pass through Cloudflare, which processes IP addresses and
  connection data under its own policy.
- **Google**: sign-in happens on Google's own pages (the app opens your browser), under Google's privacy
  policy; Google only sends us your account ID, email and profile photo (the “openid email profile” scopes).
- **Banks**: you pay for upgrades, sheets and bounties by bank transfer yourself; creator payouts and refunds
  are sent by hand by the developer. The app never handles your card or bank account.
  The QR code is drawn by the app on your PC, not loaded from another service.
- **SePay** (sepay.vn): watches the developer's receiving account and tells the server when money arrives, so
  SePay sees your transfer (amount, message, time, details sent by the bank) under its own policy. The app
  sends nothing to SePay.
- **Deezer, Apple iTunes**: the server looks up cover images through their public music search, sending
  only the song title (and artist, if any) — nothing about you.
- **Server**: run by the developer. Data lives on that server and its backups.

### 6. Security

Connections use HTTPS. Old passwords are hashed with scrypt; codes and sessions with SHA-256; unlocks are
digitally signed (Ed25519) so they can't be forged. No system is perfectly secure, so we keep as little
data as needed.

### 7. Your rights

- **See** the data we hold about your account.
- **Correct** wrong data, or unlink / change the linked Google account.
- **Delete your account**: we delete the account, codes, requests, payment screenshots, payment orders and
  transfers, the sheets you
  uploaded to the community and your likes, reports, comments, ratings, song requests, votes, creator profile,
  payout account, sheet vault, bug reports (sheets that someone has bought and marketplace orders are kept, unlinked; see section 3) within 72 hours of confirming you own the account. Old backups expire with the backup cycle. Deleting the account also
  removes the Convert / Edit notes unlock you paid for.
- **Withdraw consent**: sign out / stop using the account at any time (the app then can't be opened; the
  website still lets you browse and download sheets without an account).
  You can edit or delete your uploaded sheets at any time on the website (“My sheets”).

Send requests to the contact in section 1, with your username.

**Removing data on your PC yourself:** signing out removes the session from your PC (the stored session is encrypted with Windows DPAPI, readable only by your Windows account). Uninstall the app, then
delete the `%APPDATA%\SkyAutoPlayer` folder to remove everything.

### 8. Children

Many Sky players are young. If you are under 16, ask a parent or guardian before creating an account or
paying. Parents can contact us to see or delete their child's account.

### 9. Changes

When this policy changes, the date at the top changes and the change is listed in the app's update notes.
<!-- /LANG:en -->
