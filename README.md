<div align="center">

<img src="assets/icon.png" width="96" alt="">

# Sky Auto Player

**Tự động chơi nhạc cụ trong _Sky: Children of the Light_ (PC) từ file MIDI hoặc sheet cộng đồng.**
<br>
*Auto-play instruments in Sky: Children of the Light (PC) from MIDI files or community sheets.*

[Tiếng Việt](#tiếng-việt) · [English](#english)

<img src="docs/screenshot.png" width="760" alt="Sky Auto Player">

</div>

---

## Tiếng Việt

### Tính năng

- **Convert MIDI → sheet**: đưa file `.mid` bất kỳ vào lưới 15 phím của Sky, **tự dò giọng** để chọn root note, xử lý đúng bài đổi tempo giữa chừng, bỏ qua kênh trống, chọn từng track hoặc chỉ lấy giai điệu.
- **Đọc file Everyone Piano (`.eop`)**: bản nhạc của phần mềm Everyone Piano convert thẳng sang sheet Sky (đúng nốt, đúng thời gian như khi bấm trong EOP).
- **Đọc bản nhạc piano (ảnh / PDF / MusicXML)**: file `.musicxml` / `.mxl` (xuất từ MuseScore…) đọc được ngay;
  ảnh chụp / scan và PDF sheet piano được **nhận dạng nốt tự động (OMR)** rồi convert như MIDI.
- **Sửa nốt ngay trong app**: xem bài dạng piano roll 15 hàng phím, **nốt lạc giọng sau khi convert được tô đỏ**,
  nhảy qua từng nốt lạc, nghe thử từ bất kỳ đoạn nào, sửa bằng phím `Y…/` hoặc kéo chuột, thêm / xoá nốt, hoàn tác.
- **Import sheet cộng đồng**: file `.json` (Sky Music Sheet / Sky Studio) hoặc `.txt` ký hiệu `A1…C5`.
- **Thư viện bài hát**: tìm kiếm, xem số nốt và thời lượng, thêm file bằng 1 nút, xoá bài (nút 🗑 hoặc phím `Delete`, file vào Thùng rác nên khôi phục được).
- **Nghe thử ngay trong app**: phát bài bằng tiếng đàn tổng hợp, đúng cao độ và timing như trong game, không gửi phím nào vào game. Bấm chuột vào lưới hoặc gõ `Y U I O P…` để tự chơi.
- **Tập chơi**: tự đánh bài bằng bàn phím trong app, lưới phím **sáng lên chỉ phím cần bấm**.
  Chế độ *Chờ phím* (bài chờ bạn bấm đúng, phím tiếp theo sáng mờ) hoặc *Theo nhịp*
  (phím sáng dần khi nốt tới gần, chấm Chuẩn / Tốt / Trượt, combo, độ chính xác).
- **Phát vào game**: đếm ngược để kịp chuyển sang game, chỉnh tốc độ 0.5×–1.5×, lặp lại, **lưới 15 phím sáng theo nốt đang phát**, thanh tiến trình.
- **Nhấn `ESC` ở bất kỳ đâu để dừng** — kể cả khi đang ở trong game. Phím đang giữ được nhả ra ngay, không bị kẹt.
- **Phím tắt ngay trong game**: `F8` phát / dừng (đang đứng trong Sky thì phát luôn, không đếm ngược), `F7` / `F9` chậm / nhanh hơn — đổi tốc độ khi đang phát mà không lệch nhịp.
- **Chỉ bấm phím vào Sky**: lỡ Alt+Tab sang cửa sổ khác thì app tạm dừng (không gõ bừa vào chỗ khác), quay lại game là phát tiếp. Tắt được bằng công tắc *Chỉ bấm phím vào Sky*.
- Giao diện sáng / tối. **Chọn ngôn ngữ (Tiếng Việt / English) khi cài đặt** — gọn, không rối.

> ✅ **Miễn phí, mã nguồn mở (MIT)** — không cần code mở khoá. Cần **đăng nhập Google** để dùng app; đăng nhập rồi
> thì mọi tính năng (kể cả Convert, Sửa nốt) đều mở. Chỉ tài khoản **creator đã xác minh** (đăng ký miễn phí trên
> trang web) mới **bán được sheet**.

### Tải về & chạy

**Cách 1 — trình cài đặt (khuyến nghị):**
1. Vào trang [tải về](https://sky.hxnos.com/#/download) và tải `SkyAutoPlayer-Setup.exe` (trang có mã SHA-256 để kiểm tra file), hoặc tải từ [GitHub Releases](https://github.com/Sownpka/Sky_tool/releases/latest).
2. Mở file, **chọn ngôn ngữ cài đặt** (Tiếng Việt / English) rồi cài. App chạy đúng ngôn ngữ đã chọn. Cài theo người dùng (không cần quyền admin); `sheets\` và cài đặt nằm trong thư mục cài.
3. **Tự cập nhật:** khi có bản mới, app hiện thông báo. Bấm **Cập nhật ngay** là app tự tải, cài rồi mở lại (bài hát và cài đặt vẫn giữ nguyên).

> Windows SmartScreen có thể cảnh báo vì file chưa ký số → bấm **More info → Run anyway**.
> Nếu là **Smart App Control** («Kiểm soát Ứng dụng Thông minh») chặn thì không có nút bỏ qua: hãy chờ bản đã ký số
> (xem [Chính sách ký số](CODE_SIGNING_POLICY.md)).
> Một số phần mềm diệt virus có thể báo nhầm vì app giả lập bàn phím; **toàn bộ mã nguồn công khai ở repo này** — bạn có thể đọc code hoặc chạy từ source (cách 2) để tự kiểm tra.

**Cách 2 — chạy từ source (Python 3.10+):**

```powershell
git clone https://github.com/Sownpka/Sky_tool.git
cd Sky_tool
pip install -r requirements.txt
python main.py
```

Hoặc bấm đúp `start.bat` (tự cài thư viện ở lần chạy đầu).

> Từ bản 1.0.23, bản cài chỉ có tiếng đàn tổng hợp. Muốn thêm nhạc cụ cho phần nghe thử, bấm **Tải thêm nhạc cụ** ngay
> dưới ô *Nhạc cụ nghe thử* (~7 MB). Có gói tiếng riêng thì chọn **＋ Thêm từ file .zip…** ở cuối ô đó rồi mở file `.zip` chứa `<nhạc cụ>/<số>.mp3` (id và số nốt: `INSTRUMENTS` trong `instrument.py`).

### Cách dùng

1. **Có sẵn sheet Sky?** Vào **Import sheet Sky**, chọn file `.json`/`.txt` → Import.
   **Có file MIDI / bản nhạc?** Vào **Convert MIDI / PDF**, chọn file (`.mid`, `.eop`, `.musicxml`, `.mxl`, `.pdf`, `.png`, `.jpg`) → Convert.
   Để Root note là *Tự động* nếu không chắc.
2. Vào **Thư viện**, chọn bài, bấm **Nghe thử** để kiểm tra bài nghe có ổn không.
3. Mở Sky, **cầm nhạc cụ lên**, rồi quay lại app bấm **Phát vào game**.
4. Trong lúc đếm ngược, **click vào cửa sổ game** để Sky được focus.
5. Nhấn `ESC` bất cứ lúc nào để dừng. Lần sau có thể ở luôn trong game và nhấn `F8` để phát bài đang chọn.

**Tập chơi**

<img src="docs/screenshot-practice.png" width="640" alt="Tập chơi">

Chọn bài trong thư viện → bấm **✦ Tập chơi** → **Bắt đầu**, rồi gõ phím `Y U I O P · H J K L ; · N M , . /`
(hoặc bấm chuột vào ô). Phím **vàng rực** là phím cần bấm ngay; ở chế độ *Chờ phím*, phím **vàng mờ**
là phím của bước tiếp theo. Mới tập thì dùng *Chờ phím*, quen rồi chuyển sang *Theo nhịp* và tăng dần tốc độ.
Nhấn `ESC` để dừng.

**Sửa nốt lạc**

Sau khi convert, nếu bài có nốt lạc giọng (nốt thăng/giáng không có trên lưới 15 phím, đã bị nắn về nốt kề)
app hiện nút **✎ Sửa nốt lạc**; hoặc chọn bài trong thư viện → **✎ Sửa nốt**.

- Nốt **đỏ** = lạc giọng đã bị nắn, nốt **xanh** = bị gập quãng 8. Bấm `◀` `▶` (hoặc `Tab`) để nhảy giữa các nốt lạc.
- Chọn nốt rồi gõ phím `Y…/` để đặt đúng phím, `↑` `↓` để lên/xuống 1 bậc, `←` `→` để dời thời gian, hoặc kéo chuột.
- Nghe ổn rồi thì `Enter` (**Giữ nguyên**) để bỏ đánh dấu và sang nốt lạc kế tiếp.
- `Space` nghe thử từ con trỏ, nhấp đúp ô trống để thêm nốt, `Del` xoá, `Ctrl+Z` / `Ctrl+Y`, `Ctrl+S` lưu.

**Đọc ảnh / PDF sheet piano**

Ảnh và PDF cần một công cụ nhận dạng bản nhạc (OMR) — app tự dùng cái nào có sẵn:

| Công cụ | Cài thế nào | Ghi chú |
|---|---|---|
| **homr** (khuyên dùng) | Bản cài đặt: bấm **Cài công cụ đọc PDF** ở trang *Convert* — app tự tải gói dựng sẵn (một lần), **không cần cài Python hay phần mềm nào khác**. Chạy từ mã nguồn: bấm đúp `setup_omr.bat` (cần Python 3.11–3.13) | Đọc đúng trường độ, dấu nối, hợp âm; chạy bằng CPU khoảng 15–20 giây mỗi trang. Gói được giải nén vào `omr-runtime\` cạnh app. Không đọc được tempo — nhập số «♩ = …» trên bản nhạc vào ô *Tempo gốc*. |
| **Audiveris** | Tải bộ cài tại [audiveris.org](https://audiveris.github.io/audiveris/) | Đọc thẳng PDF nhiều trang (chưa kiểm thử kỹ với app). Dùng được cả với bản `.exe`. App tự tìm trong `Program Files`, hoặc đặt biến môi trường `AUDIVERIS` trỏ tới file chạy. |
| **oemer** (cũ) | Gói đọc PDF bản 1.x đã cài trước đây | Chỉ dùng khi chưa có homr; đọc sai trường độ nhiều, 5–7 phút mỗi trang. App gợi ý cài lại để lên homr. |

- File **MusicXML** (`.musicxml` / `.mxl`) không cần công cụ nào — nếu có thể, hãy xuất bản nhạc ra MusicXML (MuseScore: *File → Export*).
- OMR **không hoàn hảo**: ảnh chụp nghiêng, mờ, viết tay hay bản nhạc dày đặc sẽ sai nốt. Sau khi convert hãy
  **nghe thử** và sửa trong **✎ Sửa nốt**. Ảnh scan thẳng, rõ nét, nền trắng cho kết quả tốt nhất.
- Bản nhạc thường không ghi tempo mà OMR đọc được → nhập **Tempo gốc (BPM)** ở trang Convert.
- Piano 2 tay → chọn bè *staff 1* (tay phải) ở mục *Track*, hoặc bật *Chỉ lấy giai điệu*. Dấu nhắc lại (repeat) không được mở rộng.
- Kết quả nhận dạng được lưu trong `omr_cache/`, convert lại cùng file (đổi root, track…) không phải chờ nhận dạng lại.

**Mẹo để bài nghe hay hơn**
- File MIDI một bè (chỉ giai điệu) cho kết quả tốt nhất. MIDI piano 2 tay → bật *Chỉ lấy giai điệu*.
- Nhiều nhạc cụ trong 1 file → chọn đúng track giai điệu ở mục *Track*.
- Bài piano 2 tay: app tự tách tay phải (giai điệu) / tay trái theo cao độ. Giai điệu được dịch quãng 8 **theo cả đoạn**
  để không nhảy quãng 8 giữa câu. *Nốt đệm ngoài tầm*: **Thông minh** (mặc định) gập bass/hợp âm vào lưới nhưng bỏ nốt
  chồng hoặc sát giai điệu; **Gập hết** giữ đủ nốt nhưng dễ nghe lạc; **Bỏ hết** gọn nhất nhưng mất bass.
- Để root *Tự động* (dò cả giọng lẫn quãng 8). Sau khi convert, app báo % nốt lạc giọng — trên ~15% thì bài nhiều bè hoặc nhiều nốt thăng/giáng, nên chọn 1 track hoặc bật *Chỉ lấy giai điệu*.
- Bài nhanh quá bị miss phím → giảm *Tốc độ* khi phát.

### Dùng bằng dòng lệnh

```powershell
python main.py convert bai_hat.mid                 # root tự dò, lưu vào sheets/bai_hat.json
python main.py convert bai_hat.mid --root G3 --track 1 --melody-only --speed 0.9 -o sheets/ten.json
python main.py eop bai_hat.eop --melody-only       # bản nhạc Everyone Piano
python main.py score ban_nhac.pdf --list            # nhận dạng & liệt kê các bè
python main.py score ban_nhac.pdf --track 0 --bpm 90 # convert bè 0 (tay phải), tempo 90
python main.py import sheet.txt --bpm 120 --grid 4
python main.py play sheets/bai_hat.json --delay 5 --speed 1.0 --loop
```

### Layout phím

Mặc định dùng keybind PC chuẩn của Sky (hàng trên = nốt thấp nhất):

```
Y U I O P
H J K L ;
N M , . /
```

Nếu đã đổi keybind trong game, sửa `DEFAULT_KEY_LAYOUT` trong `midi_converter.py` (15 phím, trên → dưới, trái → phải).

### Lỗi thường gặp

| Hiện tượng | Cách xử lý |
|---|---|
| Game không nhận phím | Đảm bảo cửa sổ Sky đang được focus khi bắt đầu phát. Nếu Sky chạy bằng quyền Administrator, chạy app cũng bằng quyền Administrator. |
| ESC không dừng được | Thư viện `keyboard` có thể bị chặn trên một số máy → dùng nút **Dừng**, hoặc chạy app bằng quyền Administrator. |
| Sai nốt nhiều | Đổi root note, chọn đúng track, hoặc bật *Chỉ lấy giai điệu*. |
| Ảnh / PDF báo "chưa có công cụ đọc" | Bấm **Cài công cụ đọc PDF** ngay dưới nút Convert (cần mạng, tải một lần), hoặc cài Audiveris. |
| Ảnh / PDF ra sai nhiều nốt | Dùng ảnh scan rõ, thẳng; nếu app gợi ý thì bấm **Cài công cụ đọc PDF** để lên homr; hoặc tìm bản MusicXML của bài. Sửa phần còn lại trong *Sửa nốt*. |
| Hợp âm nhanh bị miss | Giảm tốc độ phát xuống 0.8–0.9×. |

### Đóng góp

Issue và pull request đều được chào đón. Comment, docstring và chuỗi giao diện viết bằng tiếng Việt; chuỗi giao diện song ngữ nằm trong `i18n.py`.
Build app: chạy `build.bat` (biên dịch bằng Nuitka sang mã máy native) → thư mục `dist\SkyAutoPlayer\` (bản standalone, không dùng onefile vì exe tự giải nén hay bị antivirus báo nhầm).
Tạo trình cài đặt: cài [Inno Setup](https://jrsoftware.org/isdl.php) 6.5+ rồi chạy `installer\build_installer.bat` → `dist\SkyAutoPlayer-Setup.exe`.
Ký số bằng chứng chỉ riêng: đặt `SKY_SIGN_THUMBPRINT` (hoặc `SKY_SIGN_PFX` + `SKY_SIGN_PFX_PASSWORD`) trước khi build — cả hai script tự ký app, trình cài và trình gỡ. Chi tiết trong `installer\sign_files.ps1`.
Phát hành bản cập nhật cho app đã cài: tăng `APP_VERSION` trong `app_config.py`, build lại, rồi chạy `installer\publish_update.ps1` (xem `server/README.md`).
Bản cài đặt trên [Releases](https://github.com/Sownpka/Sky_tool/releases) tới 1.0.22 build trên máy của chủ dự án. Từ 1.0.23 build trên GitHub Actions bằng workflow [release.yml](.github/workflows/release.yml), và được ký số khi dự án được SignPath Foundation chấp nhận.

### Code signing policy / Chính sách ký số

Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by [SignPath Foundation](https://signpath.org)
— áp dụng khi dự án được chấp nhận; các bản tới 1.0.24 chưa ký số. Vai trò, file được ký và quyền riêng tư:
[CODE_SIGNING_POLICY.md](CODE_SIGNING_POLICY.md).

---

## English

### Features

- **MIDI → sheet**: maps any `.mid` file onto Sky's 15-key grid with **automatic key detection**, correct handling of mid-song tempo changes, drum channel skipping, per-track selection and a melody-only mode.
- **Everyone Piano `.eop` files** are converted directly, with the exact notes and timing played in EOP.
- **Piano sheet images / PDF / MusicXML**: `.musicxml` / `.mxl` files are read directly; photos, scans and PDFs are
  run through **optical music recognition** (`homr` by default, or Audiveris / the older `oemer` — the installed app downloads a ready-made
  package with one click, no Python or other software needed).
- **Note editor**: a 15-row piano roll where **off-key notes from the MIDI conversion are shown in red**;
  jump between them, preview from any point, fix them with the `Y…/` keys or by dragging, add / delete notes, undo.
- **Import community sheets**: `.json` (Sky Music Sheet / Sky Studio) or `.txt` `A1…C5` notation.
- **Song library** with search, note count and length; delete songs with 🗑 or the `Delete` key (they go to the Recycle Bin).
- **In-app preview**: hear the song with a synthesized harp at the same pitch and timing as in game, without sending any keys. Click the grid or type `Y U I O P…` to play by hand.
- **Practice mode**: play the song yourself on your keyboard while the grid **lights up the keys to press**.
  *Wait for me* pauses until you hit the right keys (next keys shown dimmed); *Follow tempo* makes keys glow
  as notes approach and scores Perfect / Good / Miss with combo and accuracy.
- **Play in game** with countdown, 0.5×–1.5× speed, loop, a **live 15-key grid** that lights up as notes play, and a progress bar.
- **Press `ESC` anywhere to stop**, even while in game. Held keys are released immediately.
- **In-game hotkeys**: `F8` play / stop (starts right away when Sky is active, no countdown), `F7` / `F9` slower / faster — change speed mid-song without losing the beat.
- **Only sends keys to Sky**: Alt+Tab away and playback pauses instead of typing into other windows; return to the game and it continues. Turn off with the *Only send keys to Sky* switch.
- Light / dark theme. **Pick the language (Vietnamese / English) at install time.**

> ✅ **Every feature is free and open source (MIT)** — no unlock code. You need to **sign in with Google** to use the app.
> Only **verified creators** (free registration on the website) can sell sheets.

<img src="docs/screenshot-convert.png" width="640" alt="Convert MIDI screen">

### Download & run

**Option 1 — installer (recommended):** download `SkyAutoPlayer-Setup.exe` from the [download page](https://sky.hxnos.com/#/download) (it lists the SHA-256 so you can verify the file) or from [GitHub Releases](https://github.com/Sownpka/Sky_tool/releases/latest), run it and **choose the install language** (Vietnamese / English). The app then runs in that language. It installs per-user — no admin needed.
When a new version is out, the app tells you — click **Update now** and it downloads, installs and reopens itself (your songs and settings are kept).

SmartScreen may warn if the file is unsigned → **More info → Run anyway**. **Smart App Control** has no such button: wait for
a signed release (see the [code signing policy](CODE_SIGNING_POLICY.md)).

**Option 2 — from source (Python 3.10+):**

```powershell
git clone https://github.com/Sownpka/Sky_tool.git
cd Sky_tool
pip install -r requirements.txt
python main.py
```

> Installers from 1.0.23 on only include the built-in synth. To add instruments for the preview, click **Download more
> instruments** under the *Preview instrument* list (~7 MB), or pick **＋ Add from .zip file…** at the end of that list and open a `.zip` with `<instrument>/<number>.mp3` (ids and note counts: `INSTRUMENTS` in
> `instrument.py`).

### How to use

1. Import a Sky sheet (**Import Sky sheet**) or convert a MIDI / score file (**Convert MIDI / PDF**). Leave Root note on *Auto* if unsure.
   For images and PDFs, click **Install PDF reader** under the Convert button once (the app downloads ~260 MB; nothing else
   to install), or install [Audiveris](https://audiveris.github.io/audiveris/). From source, run `setup_omr.bat` instead (needs Python 3.10–3.12);
   recognition is not perfect, so listen and fix notes in **✎ Edit notes**.
2. Pick the song in the **Library** and press **Preview** to check how it sounds.
3. Open Sky, take out an instrument, then press **Play in game**.
4. During the countdown, **click the game window** so Sky has focus.
5. Press `ESC` anytime to stop. Next time you can stay in the game and press `F8` to play the selected song.

To practice: pick a song, press **✦ Practice** → **Start**, then type `Y U I O P · H J K L ; · N M , . /`
following the glowing keys.

To fix off-key notes after converting: press **✎ Fix off-key notes** (or **✎ Edit** in the library). Red notes were
adjusted because their pitch is not on the grid; select one and type the right key (`Y…/`), or press `Enter` to keep it.
`Space` previews from the cursor, `Ctrl+S` saves.

Command-line usage and troubleshooting are the same as the Vietnamese section above.

### Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by [SignPath Foundation](https://signpath.org)
— in effect once the project is accepted; releases up to 1.0.24 are not signed. Team roles, what is signed and privacy:
[CODE_SIGNING_POLICY.md](CODE_SIGNING_POLICY.md).

---

## Lưu ý / Disclaimer

- Đây là dự án cộng đồng, **không liên kết với thatgamecompany**. *Sky: Children of the Light* là thương hiệu của chủ sở hữu tương ứng.
  This is a fan-made project, **not affiliated with thatgamecompany**.
- Phần mềm tự động hoá có thể không được điều khoản của game cho phép. Hãy dùng có trách nhiệm và tự chịu rủi ro.
  Automation tools may not be permitted by the game's terms of service. Use responsibly and at your own risk.
- Repo **không kèm sheet bài hát nào**. Hãy chỉ convert/chia sẻ những bản nhạc bạn có quyền sử dụng.
  This repo ships **no song sheets**. Only convert and share music you have the right to use.
- **Quyền riêng tư**: app gửi dữ liệu gì lên máy chủ và khi nào (tài khoản, cộng đồng, ảnh bìa theo tên bài, cập nhật…) — xem
  [PRIVACY.md](PRIVACY.md) (cũng mở được trong app: trang Tài khoản → *Chính sách quyền riêng tư*).
  **Privacy**: what the app sends to its server and when (account, community, cover art by song title, updates…) — see
  [PRIVACY.md](PRIVACY.md) (also in the app: Account page → *Privacy policy*).

## License

[MIT](LICENSE)
