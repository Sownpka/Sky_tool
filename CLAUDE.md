# CLAUDE.md — Sky Auto Player

Context cho Claude Code khi tiếp tục làm việc trên project này.

## Mục đích
Tool CLI Python, chạy trên Windows, tự động chơi nhạc cụ trong game
**Sky: Children of the Light** (bản PC/Steam) bằng cách:
1. Convert file `.mid` → sheet JSON (map nốt MIDI vào lưới 15-nốt của Sky)
2. Giả lập bàn phím (`pydirectinput`) phát lại sheet đó theo đúng timing

## Trạng thái hiện tại
Scaffold đầy đủ, **chưa test thực tế trong game** (được tạo trong sandbox không có
Windows/game để verify). Cần test và debug các phần sau khi chạy thật:

- [ ] Verify `pydirectinput` thực sự gửi được input mà Sky nhận (game Unity đôi khi
      cần `pydirectinput` thay vì `pyautogui`, đã chọn sẵn nhưng chưa confirm)
- [ ] Verify độ chính xác timing khi phát (có audio latency/drift không, đặc biệt với
      bài dài >2 phút)
- [ ] Verify layout phím `DEFAULT_KEY_LAYOUT` trong `midi_converter.py` khớp đúng với
      keybind mặc định thực tế trong game (lấy từ community, chưa verify trực tiếp)
- [ ] OMR (ảnh/PDF): mặc định homr 0.7.1 (ONNX, CPU ~15–20 giây/trang). Đo trên 7 trang ảnh chụp màn hình
      người dùng: 115/128 ô nhịp đủ phách (oemer 51/121), trang 1 «wimp» khớp 29/29 nốt đầu đúng phách (oemer 11/29).
      Không đọc tempo → người dùng nhập BPM. homr giấy phép AGPL-3.0, model có dữ liệu CC BY-NC — chủ app đã chọn
      dùng dù vậy (2026-11-26). Gói OMR 2.0 (homr) đã phát hành 2026-12-09 cùng app 1.0.15; gói 1.x (oemer) vẫn chạy được.
      Audiveris mới viết theo tài liệu CLI (`-batch -export -output`), CHƯA test thật
- [ ] Xử lý hợp âm (chord/nhiều nốt cùng lúc) — hiện tại đã hỗ trợ về mặt logic
      (nhiều key "down" cùng timestamp) nhưng chưa test xem `pydirectinput.keyDown`
      gọi liên tiếp nhanh có bị miss phím không

## Kiến trúc

```
main.py             → CLI router (convert / import / play / gui); không tham số = mở GUI
gui.py              → GUI CustomTkinter: Thư viện (phát + lưới 15 phím sáng), Convert, Import.
                       Worker thread → queue → _poll() cập nhật UI. ESC toàn cục qua `keyboard`.
practice.py         → logic Tập chơi (không phụ thuộc UI): WaitSession (chờ bấm đúng từng bước/hợp âm),
                       TempoSession (chấm Chuẩn ≤80ms / Tốt ≤160ms / Trượt, approach() cho độ sáng phím)
practice_page.py    → trang Tập chơi (CustomTkinter), tick 30ms, dùng instrument để phát tiếng khi bấm
                       Trên lưới phím là note_lane.NoteLane: dòng nốt rơi dọc (như «Dòng nốt» web nhưng xoay dọc),
                       15 làn Y…/ trái→phải, vạch bấm gần đáy, làn nốt cần bấm tô vàng, lời nhắn Chuẩn/Trượt ở góc.
                       Nốt = practice.TempoNote (WaitSession.marks cho Chờ phím, TempoSession.focus() = nhóm cần bấm/kế)
                       Thống kê nằm 2 bên lưới phím; cỡ phím tự to theo khung (_fit_keys, KeyGrid.set_size,
                       56–120), dòng nốt chỉ giữ phần còn lại (≥ LANE_MIN / LANE_SHARE)
sheet_editor.py     → logic Sửa nốt (không phụ thuộc UI): SheetDoc — đổi phím/dời/thêm/xoá/giữ nguyên nốt lạc,
                       undo/redo, lưu (ghi file tạm rồi thay), phát hiện file bị ghi đè từ ngoài
editor_page.py      → trang Sửa nốt: piano roll tk.Canvas (15 hàng, phím cao ở trên), nốt lạc tô đỏ, nghe thử
                       từ con trỏ bằng player.play_sheet + instrument. Doc giữ trên app._editor_doc để không mất
                       khi dựng lại giao diện. Lưu ý: CTkFrame dùng sẵn self._canvas / _draw → đừng đặt trùng tên
                       Chế độ Thêm nốt (nút ✚ / Ctrl+N / Insert): gõ Y…/ thêm nốt tại con trỏ, giữ nhiều phím = hợp âm
                       (theo keycode, bỏ qua autorepeat), nhả hết phím → con trỏ tiến 1 bước (app._editor_step)
ui_common.py        → bảng màu C, font(), fmt_time(), mix(), mix_hex() dùng chung. icon(tên, cỡ, màu) = CTkImage vẽ
                       từ font biểu tượng Windows (Segoe Fluent Icons / MDL2, bảng ICONS) — không dùng emoji làm icon.
                       Segmented (chữ mục đang chọn đọc rõ trên nền vàng), switch(), AutoScrollFrame (thanh cuộn chỉ
                       hiện khi nội dung dài: Convert / Import / Tài khoản / khung phát Thư viện). gui._page_header(…, icon_name) → .sub/.tools
                       Tooltip(widget, text) = chú thích khi rê chuột cho nút chỉ có biểu tượng.
                       Kéo dãn cửa sổ mượt nhờ 3 chỗ — đừng gỡ: (1) _patch_forced_redraws bỏ update_idletasks() trong
                       CTkOptionMenu/CTkScrollbar._draw; (2) reduce_resize_repaint bỏ CS_HREDRAW|CS_VREDRAW của lớp
                       TkChild/TkTopLevel (Windows vẽ lại MỌI widget mỗi bước kéo); (3) gui._shell: cả giao diện trong 1
                       khung cỡ cố định, chỉ đổi theo cửa sổ khi ngừng kéo RESIZE_SETTLE_MS (dàn lại cả trang ~130 ms)
song_list.py        → SongList: danh sách bài Thư viện trên 1 tk.Canvas, chỉ vẽ dòng đang hiện (thay CTkScrollableFrame
                       + 1 CTkButton/bài: tải lại 0.66s→0.08s, chọn bài 150ms→37ms). Cuộn mượt, thanh cuộn kéo được,
                       phím ↑/↓ chọn bài. Tránh đặt tên trùng tkinter: _setup, _w (dùng _rebuild, _vw).
                       Dòng có "cover" + SongList(covers=CoverCache) → vẽ ảnh bìa bo góc thay ô chữ cái khi tải xong
cover_cache.py      → ảnh bìa cho SongList (Thư viện + Cộng đồng): hỏi máy chủ /api/cover/<id> (bài cộng đồng / tải từ
                       cộng đồng) hoặc /api/cover-find?t=<tên file> (bài khác); 1 luồng tải, đệm ở {app}/covers
                       (có ảnh 30 ngày, không có 1 ngày). 404 kèm X-Cover: pending → hỏi lại (chờ gấp đôi, tối đa 10 phút),
                       none → nhớ không có. Máy chủ tìm ảnh: server/media.py (Deezer → iTunes, đệm data/covers, tìm sẵn)
intro.py            → intro lúc mở app: phát assets/intro.webp (dựng sẵn bằng installer/build_intro.py, cùng kịch bản
                       intro web) trong cửa sổ không viền rồi mờ dần. gui._prepare_for_intro làm trước lần vẽ lại toàn bộ
                       của CTk (~1 s) + hiện cửa sổ chính trong suốt → intro không khựng. KHÔNG có intro vẫn phải gọi
                       gui._prepare_first_show trước deiconify (không thì CTk mainloop ẩn luôn cửa sổ). Bấm / Esc bỏ qua; settings
                       show_intro (công tắc ở thanh bên); Windows tắt hiệu ứng hoạt hình thì bỏ qua
song_search.py      → tìm bài Thư viện: bỏ dấu (đ→d), coi _-.() như khoảng trắng, bỏ qua khoảng trắng, từ theo
                       thứ tự bất kỳ, chữ cái đầu ("bdmt"), sai 1–2 chữ, gõ thiếu chữ; filter_rank() xếp bài khớp
                       nhất lên đầu, khớp tên file gốc (source) chỉ tính nửa điểm. Test: tests/test_song_search.py
key_grid.py         → KeyGrid: lưới 15 phím vuông vẽ trên 1 tk.Canvas (hình tròn / thoi nét mảnh như trong game, KEY_SHAPES), vòng hoạt ảnh ~60fps chỉ chạy khi có chuyển động.
                       press/release (sáng ngay + lún lò xo + vòng sóng + hạt sáng, nhả thì tắt dần, nốt ngắn vẫn
                       sáng trọn MIN_FLASH), flash (nháy báo), set_guides (gợi ý Tập chơi: "wait" thở nhẹ /
                       "tempo" vòng thu nhỏ về phím). Kéo chuột lướt qua phím = bấm lần lượt. gui nhả phím theo
                       keycode (KeyRelease có thể không có char) và nhả hết khi cửa sổ mất focus
i18n.py             → chuỗi giao diện song ngữ (vi, en) — thêm chuỗi mới ở đây, dùng t("key")
app_config.py       → BASE_DIR / SHEETS_DIR / settings.json (cạnh .exe khi chạy bản đóng gói)
midi_converter.py   → parse MIDI (mido, có tempo map) → detect_transpose (dịch giọng cả bài về Đô trưởng
                       C4..C6, ưu tiên giai điệu trong tầm) → detect_key_sections (root auto: bài chuyển giọng thì
                       mỗi đoạn dịch riêng — quy hoạch động theo khối 2s, phạt đổi giọng + số nửa cung bị nhảy,
                       sheet ghi "key_changes"; tắt bằng --one-key / chọn root tay) → gập quãng 8 + nắn nốt lạc
                       giọng → sheets/*.json. Test: tests/test_key_sections.py
                       Giai điệu = melody_indices (skyline, KHÔNG chia 2 tay: nốt cao nhất mỗi lần bấm, trừ khi
                       nốt giai điệu cao hơn còn ngân ≥ SKYLINE_HOLD);
                       giai điệu dịch quãng 8 theo đoạn (melody_octave_shifts, quy hoạch động); nốt đệm ngoài tầm
                       theo accomp: smart (bỏ nốt gập chạm giai điệu) / fold / drop. Nốt kéo dài thu về
                       1 lần nhấn ≤ TAP_DURATION (0.1s) vì Sky không ngân theo thời gian giữ phím;
                       compress_long_gaps rút khoảng ngân sau nốt dài về ≤ max(2 × trung vị khoảng bấm, 0.4s),
                       chỗ lặng thật giữ nguyên (mặc định bật, tắt bằng --keep-gaps / công tắc trang Convert).
                       Bản nhạc (score_importer) mặc định TẮT (bật: --compress-gaps): trường độ đã ghi đúng, rút thì
                       lệch nhịp (nốt đen chấm dôi 186 BPM = 0.48s bị cắt). gui._set_midi_file đặt công tắc theo loại file
trash.py            → move_to_trash(): chuyển file vào Thùng rác Windows (SHFileOperationW qua ctypes) — nút 🗑 thư viện
sky_importer.py     → import sheet cộng đồng (.json Sky Studio / .txt A1..C5). Tự giải mã sheet JSON mã hoá
                       (isEncrypted / songNotes là mảng số; mặt nạ 32 số lấy từ Sky-Auto-Piano, MIT). Lỗi =
                       SheetImportError(code) với thông điệp i18n "imp_err_<code>" (vị trí dòng/cột JSON hỏng, nốt
                       thứ mấy sai); phím lạ thì bỏ qua và đếm vào summary["skipped"]. Test: tests/test_sky_importer.py
eop_importer.py     → file Everyone Piano .eop (định dạng tự giải mã, không có tài liệu): XOR khoá 32 byte
                       (0x71 + k//4 + k%4) → "EveryonePiano"; bảng phím 42 byte/bản ghi (scancode → nốt MIDI hoặc
                       chức năng K±/LO±/RO±...); sự kiện 16 byte (f64 ms, 0x90/0x80, scancode). Mới test với 1 file
score_importer.py   → bản nhạc → sheet: parse MusicXML/.mxl (hợp âm, tie, backup/forward, tempo, bè = part+staff),
                       ảnh/PDF qua OMR — available_engines theo thứ tự homr (`python -m homr.main --no-title`) →
                       Audiveris → oemer (`python -m oemer.ete`, gói 1.x cũ); find_omr_python(module) dò thư viện đó
                       trong gói / venv. Cache kết quả trong omr_cache/<sha1>_<engine>/. Dùng midi_converter.convert_notes.
                       Ô ĐẦU có dấu lặng tròn / lặng cả ô ở 1 tay = ô lấy đà: không để dấu lặng đó kéo dài ô (homr ghi
                       lặng cả ô thành 4 phách → cả bài trễ nhịp), trừ khi ô không có gì khác.
                       Bản .exe không nhúng homr/PyMuPDF; Python chạy OMR: omr-runtime/ (gói tải về) → .venv-omr
                       (setup_omr.bat, chỉ chạy source, cần Python 3.11–3.13). Trang PDF → ảnh chạy bằng Python đó
                       (_PDF_RENDER_SCRIPT: pymupdf nếu có, không thì pypdfium2 của homr).
                       Test: tests/test_score_pdf.py, tests/test_score_homr.py
omr_pack.py         → gói OMR dựng sẵn cho bản .exe (người dùng không cài gì): nút «Cài công cụ đọc PDF» → GET /api/omr
                       (bản tin "t": "omr" ký bằng KHOÁ CẬP NHẬT, như updater) → tải zip (updater.download_verified,
                       so size + SHA-256) → giải nén an toàn vào {app}/omr-runtime.new rồi thay omr-runtime, ghi
                       .installed SAU CÙNG. Chạy source: SKY_OMR_PACK=1 để thử. Gói dựng bằng installer/build_omr_pack.py
                       (Python nhúng 3.11.9 python.org + wheel win_amd64 của homr[cpu], model tải bằng `homr --init`,
                       bỏ sympy). Gói 2.0+ = homr, 1.x = oemer (~260 MB nén) — gui gợi ý cài lại («omr_upgrade») khi
                       máy chỉ có oemer. Phát hành: installer/publish_omr_pack.ps1 → admin.py omr-release
                       (server data/omr.json, file SkyAutoPlayer-OMR-<v>.zip). Test: tests/test_omr_pack.py
instrument.py       → nhạc cụ ảo để nghe thử, phát qua pygame.mixer 44.1 kHz. Bản cài chỉ có "synth" = 15 nốt gảy dây tự tổng
                       hợp (Python thuần). Tiếng mẫu assets/sounds/<nhạc cụ>/<số>.mp3 (19 nhạc cụ, thu từ game, gitignore) KHÔNG
                       đóng gói (không phải mã nguồn mở); available_instruments() chỉ liệt kê nhạc cụ đủ file. Chọn ở Thư viện / Tập chơi
                       (gui._instrument_menu, settings "instrument"); cao độ cố định C4 trưởng như trong game
sound_pack.py       → gói tiếng .zip: nút «Tải thêm nhạc cụ» dưới ô nhạc cụ (gui._download_sounds, ẩn khi đủ tiếng) tải từ
                       máy chủ qua SoundPack (kế thừa omr_pack.OmrPack: GET /api/sounds, bản tin "t": "sounds" ký khoá cập
                       nhật), hoặc mở file .zip trên máy (mục cuối ô nhạc cụ, gui._add_sound_pack). install_pack chỉ ghi
                       assets/sounds/<id>/<số>.mp3, bỏ qua nhạc cụ thiếu nốt. Phát hành: installer/publish_sound_pack.ps1 →
                       admin.py sounds-release (data/sounds.json + releases/SkyAutoPlayer-Sounds-<v>.zip); gỡ hẳn (vd bị yêu
                       cầu gỡ vì bản quyền): admin.sh sounds-withdraw. Test: tests/test_sound_pack.py
player.py           → phát sheet bằng pydirectinput; play_sheet(..., speed, on_event, press, release):
                       press/release thay được → chế độ nghe thử dùng instrument.play_key; callback
                       cho GUI; luôn nhả hết phím khi dừng; stop()/reset_stop()/is_stopped().
                       Đồng hồ theo thời gian bài (cộng dt × tốc độ) → set_speed() đổi tốc độ khi đang phát,
                       position() cho thanh tiến độ. can_send (vd sky_window.is_sky_foreground) trả False →
                       nhả hết phím, đứng đồng hồ, sự kiện "paused"/"resumed". Test: tests/test_player.py
sky_window.py       → is_sky_foreground(): cửa sổ đang chọn là Sky.exe hoặc tiêu đề "Sky" (cache theo hwnd).
                       gui: công tắc «Chỉ bấm phím vào Sky» (settings focus_guard, mặc định bật); CLI: --any-window.
                       Phím tắt toàn cục (gui._register_hotkey): ESC dừng, F8 phát/dừng (đứng trong Sky thì bỏ đếm
                       ngược), F7/F9 chậm/nhanh hơn 0.05× — đổi trong settings.json hotkey_play/_slower/_faster.
                       Tránh phím nốt Sky vì phím tắt không chặn phím, game vẫn nhận
playlists.py        → Yêu thích + playlist của Thư viện (logic, không UI), lưu playlists.json cạnh app, nhận bài theo
                       TÊN FILE trong sheets/. gui: menu chọn mục xem (Tất cả / Yêu thích / playlist, ⋯ = đổi tên,
                       xoá), nút Yêu thích / Playlist / Chia sẻ ở khung phát, công tắc «Phát tiếp bài kế» (settings
                       play_next). Xoá bài trong app → forget_song(). Test: tests/test_playlists.py
community_client.py → phía app của thư viện cộng đồng (server/community.py): search/detail/download/upload/like/report.
                       Dùng server_url + token + device_id của license_client. Tải về ghi sheet có "source_community"
                       (số bài) → player.sheet_info()["community_id"]; tải lại cùng bài thì ghi đè file cũ
community_page.py   → trang Cộng đồng: danh sách (SongList, mục "c:<id>"), xếp Mới / Được thích / Tải nhiều, Xem thêm,
                       nghe thử (player.play_sheet + instrument, dừng khi rời trang), tải về, thích (bài đã tải thì
                       Yêu thích đi theo, và ngược lại: Yêu thích ở Thư viện gửi lượt thích lên máy chủ), báo cáo
                       (cần đăng nhập), UploadDialog (đăng file sheet). Test: tests/test_community.py
market_page.py      → trang «Sheet trả phí»: MarketPage = lớp con CommunityPage (PRICE="paid"; trang Cộng đồng giờ chỉ
                       hiện sheet miễn phí, PRICE="free"). Chưa mua: nghe thử 20s đầu (máy chủ cắt), nút «Mua · giá» →
                       BuyDialog (client.buy → QR VietQR + nội dung "SKM…", hỏi /api/market/order mỗi PAY_POLL_SECONDS,
                       «Tôi đã chuyển khoản» = claim, Huỷ đơn) → tiền về là tự tải qua /api/market/file. Đã mua / người đăng:
                       nghe đủ (full_detail), tải về; đơn held → «Sheet ổn» (confirm) / khiếu nại trên web #/orders.
                       Hook lớp con của CommunityPage: _build_tools, _list_extra/_apply_list_extra, _render_extra (khung
                       self._extra), _detail_job, _download_job. Test: tests/test_market_client.py
license_client.py   → tài khoản phía app. Từ 2026-12-12: PHẢI đăng nhập mới vào app (gui._login_required: thanh bên chỉ
                       còn Tài khoản, mọi trang chuyển về đó; đăng xuất / phiên hết hạn → dừng phát, về lại). Đăng nhập
                       rồi thì mọi tính năng mở, kể cả Convert / Sửa nốt. Bán sheet (đặt giá) chỉ creator đã xác minh —
                       máy chủ kiểm (market.check_price / buy_sheet / submit_bounty), app chỉ hiện trạng thái: can_sell =
                       đăng nhập + creator.status "approved" từ POST /api/market/me (hỏi lúc đăng nhập + mỗi refresh(),
                       lưu license.json) → dòng trạng thái ở trang Tài khoản + ghi chú trong UploadDialog.
                       CLI: license_client.require_login_cli (mọi lệnh cần đăng nhập).
                       Mã nguồn công khai → khoá phía app chỉ là chặn giao diện, không phải bảo mật. Máy chủ trả phiếu
                       (lease) ký Ed25519 {tài khoản, mã thiết bị, exp}; app kiểm bằng LICENSE_PUBLIC_KEY trong
                       app_config → dùng offline tới khi phiếu hết hạn (3 ngày). Mã thiết bị = SHA-256 MachineGuid.
                       Phiên lưu %APPDATA%/SkyAutoPlayer/license.json, token mã hoá DPAPI ("token_dpapi"; file cũ
                       token chữ thường tự ghi lại). logout_all() = «Đăng xuất mọi máy» (/api/logout-all). Biến môi trường SKY_LICENSE_SERVER/_PUBKEY/_STORE
                       chỉ có tác dụng khi chạy source (test). Chỉ cho http:// với localhost.
                       Nâng cấp tài khoản: submit_upgrade(ảnh) → prepare_image (Pillow: xoay EXIF, cạnh dài ≤1800,
                       JPEG ≤2.5 MB) → /api/upgrade; resp["payment"] = thông tin chuyển khoản, resp["upgrade"] = trạng thái
                       Thanh toán tự động: payment["content"] = mã đơn "SKY"+8 ký tự (riêng tài khoản + máy), ["qr"] = chuỗi
                       VietQR (account_page vẽ bằng segno, không tải ảnh ngoài), ["auto"] = máy chủ bật webhook SePay →
                       account_page hỏi /api/status mỗi PAY_POLL_SECONDS (5s, tối đa 20 phút, chỉ khi đang ở trang).
                       resp["purchased"] = đã mua ở máy khác → không hiện QR, chỉ «Xin cấp lại cho máy này»
app_config.IS_PACKAGED → bản .exe (Nuitka KHÔNG đặt sys.frozen, chỉ có __compiled__ — đừng tự xem sys.frozen).
                       app_config.dev_override(): biến môi trường SKY_* chỉ có tác dụng khi chạy source
updater.py          → tự cập nhật: GET /api/update → bản tin ký Ed25519 bằng KHOÁ CẬP NHẬT RIÊNG (ký offline trên
                       máy build bằng installer/sign_update.py, KHÔNG ở máy chủ; app kiểm bằng app_config.UPDATE_PUBLIC_KEY;
                       trường t="update") → chỉ nhận bản MỚI HƠN APP_VERSION → tải %LOCALAPPDATA%/SkyAutoPlayer/updates, so
                       size + SHA-256 → chạy Setup /SILENT /UPDATE=1 /LANG=.. rồi app tự đóng. Chỉ tự cài khi có
                       unins000.exe cạnh exe (bản rời: mở link tải). Chạy source: bật bằng SKY_UPDATE_CHECK=1
update_dialog.py    → hộp thoại "Có bản mới" (ghi chú, thanh tải, Để sau / bắt buộc → Thoát app). gui: _update_tick
                       (4s sau khi mở, rồi 3 giờ/lần), nút "Có bản mới" ở thanh bên, prepare_for_update() hỏi lưu bài.
                       ĐANG PHÁT thì KHÔNG mở hộp thoại (giành focus khỏi Sky) → _update_dialog_pending, mở khi phát xong
PRIVACY.md          → Chính sách quyền riêng tư (vi + en giữa <!-- LANG:xx -->). Đóng gói vào exe (build.bat
                       --include-data-files); privacy_dialog.py hiện bản đúng ngôn ngữ, mở từ trang Tài khoản (dòng
                       đồng ý khi đăng ký + ghi chú cạnh nút gửi ảnh chuyển khoản). ĐỔI DỮ LIỆU APP/MÁY CHỦ THU HOẶC
                       THỜI GIAN GIỮ → SỬA CẢ 2 BẢN. Liên hệ: hxnos.dev@gmail.com (cả PRIVACY.md lẫn CONTACT trong sky_web/site/docs.js) — đổi thì sửa cả 2 trước khi phát
                       hành. Test: tests/test_privacy.py (2 bản cùng số mục, nhắc đủ dữ liệu máy chủ lưu)
donate_page.py      → trang «Ủng hộ» (app; web: #/donate trong sky_web/site/market.js): GET /api/donate →
                       payments.donate_info (tài khoản nhận tiền trong server/data/payment.json + QR VietQR TĨNH không kèm
                       số tiền, nội dung "UNGHO SKY"; tuỳ chọn donate_message, donate_links [{name, url https}]). Webhook
                       SePay thấy nội dung đó → pay_transactions.result = "donation" (không vào danh sách cần xử lý).
                       Mở được khi chưa đăng nhập (gui.OPEN_PAGES). Thanh bên 9 mục: đừng tăng cỡ mục (vừa 960×690)
bug_report.py / bug_report_page.py → trang «Báo lỗi» (app; web: #/report trong sky_web/site/bugs.js): mô tả + ≤5 ảnh / video +
                       liên hệ, KHÔNG cần đăng nhập (gui.OPEN_PAGES). Lối vào ở góc dưới thanh bên cạnh logo, không phải mục
                       thứ 10. Ảnh nén lại bằng license_client.prepare_image (bỏ EXIF), video gửi nguyên file theo luồng.
                       Nội dung đang gõ giữ ở app._bug_draft. Đừng đặt hàm tên _label trong AutoScrollFrame (CTk dùng sẵn)
account_page.py     → trang Tài khoản (đăng nhập Google / tạo / gắn tài khoản cũ, đăng xuất, dòng trạng thái creator);
                       cũng là màn chặn khi chưa đăng nhập; kiểm tra lại máy chủ
                       30 phút/lần. Giao diện nâng cấp / code / xin cấp lại đã gỡ (code client + máy chủ còn giữ).
                       Lưu ý: CTkEntry 5.2.2 không gỡ trace StringVar khi huỷ → render() tự gỡ trước khi dựng lại
server/             → máy chủ license chạy trên home server của chủ app (KHÔNG đóng gói vào exe):
                       license_db.py (SQLite, scrypt, quy tắc 1 code/tài khoản/thiết bị), license_server.py (HTTP
                       thư viện chuẩn, rate limit theo IP), admin.py (issue/revoke/users/... — issue = cấp code mới và
                       thu hồi code cũ khi khách đổi máy; requests/approve/reject = duyệt yêu cầu "Xin cấp lại cho máy này"
                       gửi từ app → máy mới mở khoá thẳng, không cần code; upgrades/upgrade-approve/upgrade-reject =
                       duyệt ảnh chuyển khoản nâng cấp vĩnh viễn, --id chống duyệt nhầm ảnh khi khách vừa gửi lại;
                       delete-user = xoá hẳn tài khoản + code/yêu cầu/ảnh khi khách xin xoá dữ liệu, PRIVACY.md hứa ≤72 giờ).
                       Phiên: 30 ngày từ lúc đăng nhập / 14 ngày không dùng (license_db.SESSION_*, dùng là gia hạn).
                       Rate limit: route cần token (ACCOUNT_ROUTES) tính theo tài khoản, IP nới × SHARED_IP_FACTOR;
                       IP thật CHỈ từ CF-Connecting-IP (--trust-proxy), không tin X-Forwarded-For.
                       Log Docker giới hạn 3 × 5 MB (deploy/docker-compose-sky-license.yml) — chính sách dựa vào đó.
                       Thông tin nhận tiền: data/payment.json (mẫu payment.example.json), ảnh: data/payments/.
                       payments.py = thanh toán tự động: VietQR (bank_bin) + webhook POST /api/pay/sepay (header
                       "Authorization: Apikey <sepay_api_key>"). license_db: pay_orders (1 đơn chờ / tài khoản + máy),
                       pay_transactions (UNIQUE provider+tx_id chống SePay gửi lại), record_payment khớp mã đơn trong
                       nội dung CK (bỏ ký tự lạ ngân hàng chèn) + đủ tiền → _grant_permanent (dùng chung với duyệt ảnh).
                       Không khớp / thiếu tiền / trả 2 lần → admin.py payments / pay-assign / pay-resolve; pay-test giả lập
                       bug_reports.py = báo lỗi từ app / web: POST /api/bug-report (mô tả, JSON) → {id, upload_key} rồi
                       /api/bug-report/file (thân nhị phân, đọc theo luồng, khoá ở header) vào data/bug_reports/; kiểm loại file
                       bằng sniff(), giới hạn ở đầu file; tự xoá 30 ngày sau khi xử lý / 180 ngày (prune, chạy trong warm_loop).
                       Trang admin xem file qua vé ký /api/bug-file/<vé> (30 phút, gắn IP, có Range để tua video).
                       admin.py bugs / bug-show / bug-done / bug-reopen / bug-delete. Test: tests/test_bug_reports.py
                       releases.py + admin.py release --manifest/release-info/release-withdraw = phát hành bản cập nhật:
                       máy chủ KHÔNG ký, chỉ kiểm bản tin (ký sẵn) khớp file → data/releases/SkyAutoPlayer-Setup-<v>.exe
                       (giữ 2 bản) + data/update.json; GET /download/<tên>?sha=.. chỉ phục vụ tên đúng releases.FILE_RE
                       Dữ liệu + khoá ký ở server/data/ (gitignore).
                       Bản chạy thật: container sky-license trên home server → https://license.hxnos.com (API), web ở https://sky.hxnos.com (server/deploy/)
                       community.py = thư viện sheet cộng đồng (bảng sheets / sheet_likes / sheet_reports trong
                       licenses.db, CASCADE theo tài khoản): parse sheet app + Sky Studio (cả mã hoá), chặn trùng theo
                       băm nốt, 20 bài/ngày (upload_log), thích + báo cáo cần đăng nhập, 3 tài khoản ≥ 24 giờ báo cáo → tự ẩn
                       (bài đã community-show thì không; sheets.reviewed 1 = chủ app quyết, 2 = máy chủ ẩn → người đã mua vẫn tải được), tự xoá bài đang ẩn → removed; admin.py community* để duyệt.
                       Bình luận (sheet_comments, ≤1000 ký tự, 60/ngày; người viết hoặc người đăng bài xoá) + chấm điểm
                       (sheet_ratings 1–5 sao, 1 lượt/tài khoản/bài, không tự chấm) — cần đăng nhập; sort "rated" cộng
                       sẵn RATING_PRIOR (2 lượt 3 sao). admin.py community-comments / community-comment-delete.
                       Trang web cộng đồng tĩnh (JS thuần, không build) ĐÃ TÁCH sang repo riêng ../sky_web (thư mục
                       site/, chạy thử: ..\sky_web\start_web.bat) — phục vụ ở "/" + /static/<file>, CSP chặt (chỉ script
                       của trang), dữ liệu người dùng đưa vào DOM bằng textContent. Nghe thử bằng WebAudio.
                       license_server.find_web_dir(): SKY_WEB_DIR → server/web/ (bản triển khai) → ../sky_web/site.
                       Triển khai phải chép cả sky_web/site/ vào app/web/ trên máy chủ (không chỉ *.py)
tests/test_license.py → test máy chủ ↔ client thật: python -m unittest tests.test_license
build.bat           → Nuitka biên dịch gui.py sang mã máy native (chống dịch ngược: không còn .pyc để
                       decompile) → thư mục dist/SkyAutoPlayer/ (STANDALONE, không onefile: exe tự giải nén vào %TEMP%
                       hay bị antivirus / SmartScreen báo nhầm; Inno đã gói thành 1 file cài). .github/workflows/release.yml
                       chỉ chạy tay (build + thử cài). KHÔNG ký số Authenticode (SignPath từ chối 2026-12-19, chủ app bỏ hẳn).
                       Nuitka tự đi theo import nên không cần liệt kê module.
installer/          → trình cài đặt Inno Setup (build_installer.bat → ISCC → dist/SkyAutoPlayer-Setup.exe).
                       SkyAutoPlayer.iss: cài theo người dùng (%LOCALAPPDATA%\Programs), hộp thoại chọn ngôn ngữ cài
                       (vi/en) → ghi {app}/lang.cfg; app đọc lang.cfg (app_config.load_language) để khoá ngôn ngữ,
                       không còn nút đổi ngôn ngữ trong GUI. Vietnamese.isl = gói ngôn ngữ tiếng Việt cho Inno Setup 6.5+
                       (đã chạy với Inno Setup 7). /UPDATE=1: chờ app thoát (WMI theo tên tiến trình) rồi mở lại app.
                       Phiên bản = APP_VERSION (build.bat / build_installer.bat đọc từ app_config).
                       build_privacy_rtf.py = PRIVACY.md → dist/privacy-vi.rtf, privacy-en.rtf (build_installer.bat tự chạy), trang
                       chính sách quyền riêng tư hiện trước khi cài (InfoBeforeFile; /SILENT không hiện).
                       build_intro.py = dựng assets/intro.webp (cần numpy, ~4 phút) — chạy lại khi đổi logo.
                       publish_update.ps1 = ký bản tin (sign_update.py) + đẩy lên home server (scp + admin.sh release).
                       Khoá cập nhật: %APPDATA%/SkyAutoPlayer-release/update_signing_key.pem (SKY_UPDATE_KEY) — chủ app
                       phải sao lưu; đổi khoá = bản đã cài không nhận cập nhật nữa
tests/test_update.py → test phát hành ↔ máy chủ ↔ updater: python -m unittest tests.test_update
```

Repo public KHÔNG kèm sheet bài hát (bản quyền) — `sheets/*` bị .gitignore.

### Format sheet.json
```json
{
  "source_midi": "ten_bai.mid",
  "root_note": "C4",
  "key_layout": [...15 phím...],
  "events": [
    {"time": 0.5, "duration": 0.3, "key": "y"},
    ...
  ]
}
```
`time`/`duration` tính bằng giây, tuyệt đối từ lúc bắt đầu phát.
Sheet từ convert MIDI có thêm `"transpose"` (nửa cung đã dịch) và trên event có thể có
`"flag": "snapped"|"folded"` + `"orig": "G#5"` (nốt bị nắn/gập, kèm nốt gốc) — trình Sửa nốt dùng,
player/practice bỏ qua; sửa phím hoặc "giữ nguyên" thì xoá cờ.
Bài chuyển giọng: thêm `"key_changes": [{"time", "transpose", "root_note"}]` (chỉ để xem, time theo
thời gian phát); `"transpose"`/`"root_note"` khi đó = đoạn nhiều nốt nhất.

## Việc tiếp theo có thể cần làm
1. Test với 1 file MIDI đơn giản thật, xem output sheet có "nghe hợp lý" không
   (dùng tai để đối chiếu, chưa có cách tự động verify).
2. Convert MIDI nhiều bè (piano 2 tay, dàn nhạc) vẫn có thể "rối" do bass/đệm bị gập quãng 8
   chồng lên giai điệu — cân nhắc tuỳ chọn bỏ nốt đệm ngoài tầm thay vì gập.
3. Cân nhắc thêm GUI đơn giản (Tkinter) nếu dùng CLI bất tiện — hiện chưa làm vì
   ưu tiên có bản chạy được trước.
4. Nếu muốn hỗ trợ multi-track (hoà âm nhiều bè cùng lúc thay vì chỉ 1 track),
   cần nghĩ lại cách map vì Sky chỉ chơi được 1 nốt/tay tại 1 thời điểm (thực ra
   Sky cho phép giữ nhiều phím cùng lúc để tạo hợp âm, code hiện tại đã hỗ trợ
   điều này ở mức cơ bản).

## Ghi chú ngôn ngữ
Toàn bộ comment, docstring, CLI messages, README đều viết bằng tiếng Việt theo
yêu cầu — giữ nguyên convention này khi thêm code mới.

---

## Harness: Sky Auto Player

**Mục tiêu:** Team agent chuyên biệt cho convert MIDI → sheet, debug playback, và QA chất lượng.

**Trigger:** Mọi yêu cầu liên quan sky_tool (convert, debug, sửa lỗi, thêm tính năng, review sheet) → dùng skill `orchestrate-sky`. Câu hỏi đơn giản có thể trả lời trực tiếp.

**Agents:** `.claude/agents/` — `sky-converter`, `sky-player`, `sky-qa`  
**Skills:** `.claude/skills/` — `midi-analysis`, `timing-debug`, `sheet-reviewer`, `orchestrate-sky`

**Biến đổi:**
| Ngày | Thay đổi | Đối tượng | Lý do |
|------|----------|-----------|-------|
| 2026-08-09 | Khởi tạo harness | Toàn bộ | Scaffold xong, cần team agent để debug và phát triển |
| 2026-11-18 | GUI CustomTkinter, i18n, đóng gói exe, README/LICENSE | gui/player/converter | Chuẩn bị public cho cộng đồng |
| 2026-11-19 | Đọc file Everyone Piano .eop | eop_importer/gui | Người dùng có bản nhạc .eop |
| 2026-11-19 | Đọc bản nhạc MusicXML / ảnh / PDF (OMR) | score_importer/gui/converter | Người dùng có sheet piano dạng ảnh, PDF |
| 2026-11-19 | Trang Sửa nốt (piano roll) + cờ nốt lạc trong sheet | editor_page/sheet_editor/converter | Sửa tay nốt lạc sau khi convert |
| 2026-11-19 | Tài khoản + code mở khoá Convert/Sửa nốt, máy chủ license riêng | license_client/account_page/server | Bán code: 1 code / tài khoản / thiết bị |
| 2026-11-20 | Nâng cấp tài khoản vĩnh viễn: chuyển khoản 50k + gửi ảnh từ app, admin duyệt | account_page/license_client/server | Khách tự mua không cần chờ gửi code |
| 2026-11-20 | Danh sách bài vẽ trên Canvas, cuộn mượt, phím ↑/↓ | song_list/gui | Thư viện nhiều bài bị nặng khi cuộn, chọn, tìm |
| 2026-11-20 | Lưới phím Canvas có hoạt ảnh (sáng/giữ/tắt dần, vòng sóng), giảm độ trễ phím + âm thanh | key_grid/gui/practice_page/instrument | Bấm phím bị khựng, gõ nhanh không thấy rõ |
| 2026-11-20 | Làm mới giao diện: bảng màu, icon vector, thanh bên, tiêu đề trang, form chia nhóm, trang cuộn được | ui_common/gui/các trang | Icon emoji lệch cỡ, chữ khó đọc, thư viện bị cắt ở cửa sổ mặc định |
| 2026-11-19 | Viết lại thuật toán convert MIDI (dịch giọng cả bài, ưu tiên giai điệu, nắn nốt theo ngữ cảnh) | midi_converter | Root cũ giới hạn C3–B4 → gập quãng 8 sai, khớp chỉ ~70% |
| 2026-11-20 | Tìm bài nhạy hơn: bỏ dấu, sai chính tả, chữ cái đầu, xếp theo độ khớp | song_search/gui | Gõ không dấu hoặc sai 1 chữ là không ra bài |
| 2026-11-20 | Convert thu nốt kéo dài về 1 lần nhấn ngắn (0.1s) | midi_converter | Sky không giữ/ngân được nốt dài |
| 2026-11-20 | Rút ngắn khoảng ngân sau nốt dài khi convert (tuỳ chọn, bật sẵn) | midi_converter/eop/score/gui/i18n | Thu nốt thành 1 nhấn để lại khoảng trống → nghe ngắt quãng |
| 2026-11-20 | Trình cài đặt Inno Setup + biên dịch Nuitka (chống dịch ngược), chọn ngôn ngữ lúc cài, bỏ nút đổi ngôn ngữ trong app | build.bat/installer/gui/app_config | Phát hành bản cài đặt cho người dùng, chống dịch ngược, ngôn ngữ cố định theo lúc cài |
| 2026-11-20 | Tự cập nhật app: bản tin ký số trên máy chủ license, thông báo + tải + cài trong app; sửa lỗi biến môi trường SKY_* vẫn có tác dụng ở bản Nuitka | updater/update_dialog/server releases/installer/app_config | Phát hành bản mới tới người dùng đã cài |
| 2026-11-20 | Gói đọc ảnh / PDF dựng sẵn tải từ máy chủ license (Python nhúng + oemer + model), nút cài trong trang Convert | omr_pack/score_importer/gui/server releases/installer | Bản cài đặt không đọc được PDF; người dùng không phải cài Python |
| 2026-11-21 | Đọc sheet Sky mã hoá + báo lỗi import dễ hiểu (song ngữ) | sky_importer/i18n/gui | Sheet mã hoá làm import lỗi «'int' object has no attribute 'get'» |
| 2026-11-21 | Chỉ gửi phím khi Sky đang được chọn (tạm dừng/phát tiếp), phím tắt F8/F7/F9, đổi tốc độ khi đang phát | player/sky_window/gui/app_config/i18n | Alt+Tab khi đang phát làm gõ phím vào cửa sổ khác; muốn điều khiển ngay trong game |
| 2026-11-21 | Chính sách quyền riêng tư (PRIVACY.md song ngữ, xem trong app), admin.py delete-user, giới hạn log Docker | PRIVACY/privacy_dialog/account_page/server | Cần công bố dữ liệu thu thập trước khi thu tiền; khách có quyền xin xoá |
| 2026-11-21 | Thư viện sheet cộng đồng (máy chủ + trang web + trang Cộng đồng trong app), Yêu thích + playlist ở Thư viện, phát tiếp bài kế | server/community/web, community_client/community_page, playlists, gui, PRIVACY | Người dùng muốn chia sẻ / tìm sheet của nhau và gom bài theo danh sách |
| 2026-11-22 | Bình luận + chấm điểm 1–5 sao trên web cộng đồng (cần đăng nhập), xếp «Điểm cao», gõ phím để chơi thử khi nghe | server/community/web, admin, PRIVACY | Người dùng muốn nhận xét và đánh giá sheet của nhau |
| 2026-11-22 | Tách trang web cộng đồng (server/web + start_web.bat) sang repo riêng ../sky_web | server/license_server, sky_web | Làm giao diện web độc lập với app / máy chủ |
| 2026-11-23 | Kéo dãn cửa sổ mượt (~260 → ~6 ms/bước), khung phát Thư viện cuộn được + bố cục lại (♡ ở tiêu đề, thanh công cụ, nút phát ngay dưới tiến độ, «Tuỳ chọn phát» mỗi dòng tên trái / điều khiển phải) | gui/ui_common/i18n | Kéo cửa sổ giật khựng; khung phát bị cắt mất nút, không cuộn được; bố cục rối |
| 2026-11-24 | Thanh toán tự động: mã QR VietQR + webhook SePay, tiền về đúng mã đơn là tự mở khoá; giữ gửi ảnh làm dự phòng | server payments/license_db/license_server/admin, license_client/account_page, PRIVACY | Không phải duyệt tay từng ảnh chuyển khoản |
| 2026-11-24 | Trang «Sheet trả phí» trong app: nghe thử 20s, mua bằng QR (đơn giữ tiền trung gian), tự tải khi tiền về, xác nhận sheet ổn; trang Cộng đồng chỉ còn sheet miễn phí | market_page/community_page/community_client/gui/i18n | Creator bán sheet (server/market.py) — người chơi cần mua ngay trong app |
| 2026-11-25 | Convert: dịch giọng theo từng đoạn khi bài chuyển giọng; giai điệu kiểu skyline, bỏ chia 2 tay | midi_converter/eop/score/gui/i18n | Bài piano J-pop chuyển giọng bị nắn 20–30% nốt giai điệu → nghe lạc giọng |
| 2026-11-25 | Tập chơi: dòng nốt rơi dọc trên lưới phím (giống dòng nốt web, xoay dọc), thống kê chuyển sang 2 bên lưới | note_lane/practice_page/practice | Nhìn trước được các nốt sắp tới thay vì chỉ thấy phím sáng |
| 2026-11-26 | Đọc ảnh / PDF bằng homr thay oemer (gói OMR 2.0, setup_omr.bat), sửa ô lấy đà bị kéo dài, nhắc nhập tempo | score_importer/omr_pack/gui/i18n/installer | oemer đọc sai trường độ (11/29 nốt đúng phách), ~6 phút/trang; homr 29/29, ~17 giây/trang |
| 2026-12-09 | Logo mới «Sky Sheet» (assets/icon.png, icon.ico 16–256 px; web icon.png/favicon.png, bỏ icon.svg; ảnh gốc 1024 px ở docs/logo.png) | assets/gui/sky_web | Chủ app đổi nhận diện |
| 2026-12-10 | Ghi «Phát triển bởi Fernxel» + logo (assets/fernxel-dark.png, fernxel-light.png, bản gốc docs/; web site/fernxel-*.png ở chân trang), nhà phát hành exe/cài đặt = Fernxel Studio, chính sách + điều khoản: «Fernxel Studio phát triển và vận hành» | gui/app_config/i18n/build.bat/installer/PRIVACY/sky_web | Chủ app đưa studio Fernxel làm đơn vị phát triển, vận hành |
| 2026-12-11 | Bỏ bán gói mở khoá Convert + Sửa nốt: mọi tính năng miễn phí, gỡ ổ khoá / trang nâng cấp / kiểm tra ở CLI; chuẩn bị công khai mã nguồn | gui/account_page/license_client/main/i18n/README | Đăng mã nguồn công khai trên GitHub để người dùng tự kiểm tra, đỡ bị cảnh báo |
| 2026-12-12 | Ảnh bìa bài hát trong Thư viện + Cộng đồng (máy chủ tự tìm trên Deezer / iTunes, API /api/cover-find theo tên bài), intro lúc mở app giống intro web | cover_cache/song_list/intro/gui/server media+license_server/installer/PRIVACY | Ô chữ cái đơn điệu; web đã có ảnh bìa + intro, app cần giống |
| 2026-12-12 | Bắt buộc đăng nhập mới vào app (cả CLI); Convert / Sửa nốt mở cho mọi tài khoản cả app lẫn web (Convert / Studio / Kho sheet web: market.tools_unlocked = True); chỉ creator đã xác minh bán được sheet — app hiện trạng thái creator; sửa lỗi tắt intro thì _poll / kiểm tra tài khoản / cập nhật không chạy | license_client/gui/account_page/community_page/main/i18n/server market/PRIVACY/README, sky_web | Chủ app muốn app gắn tài khoản; công cụ cho mọi người, quyền bán dành cho creator |
| 2026-12-12 | Trang «Ủng hộ» ở app + web: QR VietQR tĩnh + tài khoản nhận tiền lấy từ máy chủ (/api/donate), tiền nội dung «UNGHO SKY» ghi là ủng hộ | donate_page/gui/community_client/ui_common/i18n/server payments+license_db+license_server+admin/PRIVACY, sky_web market/app/docs | Chủ app muốn nhận ủng hộ |
| 2026-12-14 | Rate limit theo tài khoản (IP nới ×10), phiên 30 ngày / 14 ngày không dùng + «Đăng xuất mọi máy» (app + web), token desktop mã hoá DPAPI, bỏ tin X-Forwarded-For | server license_db+license_server, license_client/account_page/i18n/PRIVACY, sky_web app/docs | Người dùng chung IP (CGNAT) bị chặn lẫn nhau; token 60 ngày lưu chữ thường; X-Forwarded-For giả được để lách giới hạn |
| 2026-12-15 | Trang «Báo lỗi» ở app + web: mô tả, ảnh, video, không cần đăng nhập; thẻ «Báo lỗi» ở trang quản trị + lệnh admin.py bugs | bug_report/bug_report_page/gui/i18n/ui_common/server bug_reports+license_server+web_admin+admin+license_db/PRIVACY, sky_web bugs/app/admin/docs | Khách gặp lỗi chưa có chỗ gửi ảnh, video (vd app không mở lên) |
| 2026-12-15 | Sửa app mở lên không thấy cửa sổ khi không phát intro (Windows tắt hiệu ứng hoạt hình / tắt công tắc intro): luôn gọi _prepare_first_show trước deiconify đầu tiên | gui/tests test_intro | Người dùng Windows 10 mở app không lên, cài lại vẫn vậy (bản 1.0.19–1.0.21) |
| 2026-12-18 | Chuẩn bị nộp đơn SignPath Foundation: bản cài chỉ còn tiếng tổng hợp, tiếng khác cài bằng gói .zip (sound_pack), workflow build + ký, chính sách ký số | build.bat/installer/release.yml/.signpath/instrument/gui/README/CODE_SIGNING_POLICY | Smart App Control chặn file cài chưa ký số |
| 2026-12-18 | Gói tiếng nhạc cụ để trên máy chủ, nút «Tải thêm nhạc cụ» ngay dưới ô nhạc cụ nghe thử | sound_pack/omr_pack/gui/i18n/server releases+license_server+admin/sign_update/publish_sound_pack/PRIVACY | Bản cài chỉ còn tiếng tổng hợp; người dùng cần lấy tiếng game dễ dàng |
| 2026-12-19 | Trình cài đặt hiện chính sách quyền riêng tư theo ngôn ngữ đã chọn; sửa phần tóm tắt chính sách cho khớp app hiện tại | installer build_privacy_rtf+iss+build_installer.bat/PRIVACY/README/CODE_SIGNING_POLICY/test_privacy | SignPath Foundation yêu cầu hiện chính sách khi cài |
| 2026-12-19 | Chợ sheet an toàn cho đơn đã trả: đổi giá / huỷ / xoá sheet không làm mất đơn đã báo chuyển khoản, tiền về cho sheet đã mất → chờ hoàn, người mua vẫn tải được sheet bị ẩn vì báo cáo hoặc của creator đã xoá tài khoản (dòng users đổi thành «deleted-…»), hiện số tiền thiếu, xoá thông tin hoàn tiền khi đơn xong | server market+community+license_db+admin+web_admin, i18n, PRIVACY, tests test_market_safety | Người mua có thể mất tiền hoặc mất sheet đã mua |
| 2026-12-19 | Bỏ ký số Authenticode: gỡ SignPath, sign_files.ps1, biến SKY_SIGN_*, CODE_SIGNING_POLICY.md và bước ký trong workflow (chữ ký Ed25519 của bản cập nhật vẫn giữ) | build.bat/installer/release.yml/.signpath/README/COMMANDS, sky_web app | SignPath Foundation từ chối vì dự án chưa đủ phổ biến; chủ app không ký số nữa |
| 2026-12-20 | «Đơn đã mua» trong app (trạng thái, tải lại, thanh toán tiếp); chuyển khoản nhiều lần cộng dồn, hiện số thiếu + QR đúng phần thiếu, phần dư chờ hoàn; chủ app từ chối lời báo chuyển khoản (reject_claim); trả trùng → chờ hoàn; đổi tài khoản thì xoá dữ liệu đơn cũ (app 1.0.25) | market_page/community_client/i18n/server market+community+admin+web_admin, sky_web market/admin/docs, tests | Khách chuyển thiếu / báo nhầm làm đơn kẹt; người mua chưa xem được đơn trong app |
