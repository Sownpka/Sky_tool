"""
admin.py
--------
Công cụ của chủ app để quản lý tài khoản và code mở khoá (chạy trên home server, cạnh licenses.db).

    python admin.py init                       tạo khoá ký (1 lần), in public key để dán vào app
    python admin.py pubkey                     in lại public key
    python admin.py users                      liệt kê tài khoản + code đang hiệu lực
    python admin.py issue <tài_khoản> [--note "đã chuyển khoản 50k"]
                                               cấp code mới (code cũ của tài khoản bị thu hồi)
    python admin.py revoke <tài_khoản>         thu hồi code, không cấp code mới
    python admin.py history <tài_khoản>        lịch sử code của tài khoản
    python admin.py disable <tài_khoản>        khoá tài khoản (đăng xuất khỏi mọi máy)
    python admin.py enable <tài_khoản>
    python admin.py passwd <tài_khoản>         đặt lại mật khẩu cũ — chỉ để khách cũ (chưa gắn Google) quên mật
                                               khẩu vẫn gắn được Google; web / app chỉ đăng nhập bằng Google
    python admin.py google-unlink <tài_khoản>  gỡ Google khỏi tài khoản (khách gắn nhầm Google) → khách đăng nhập
                                               Google đúng rồi gắn lại bằng tên + mật khẩu cũ
    python admin.py delete-user <tài_khoản> [--yes]
                                               xoá hẳn tài khoản + code, yêu cầu, ảnh chuyển khoản (khách yêu cầu
                                               xoá dữ liệu — PRIVACY.md); không --yes thì phải gõ lại tên để xác nhận
    python admin.py requests                   yêu cầu "xin cấp lại cho máy này" đang chờ duyệt
    python admin.py approve <tài_khoản> [--device <mã_máy>]
                                               duyệt: máy trong yêu cầu được mở khoá, code cũ bị thu hồi
    python admin.py reject <tài_khoản> [--device <mã_máy>]
                                               từ chối yêu cầu
        --device: chỉ làm nếu yêu cầu đang chờ đúng mã máy đó; nếu khách vừa gửi lại với máy khác thì
        không đổi gì, báo lỗi ra stderr và thoát với mã 3.
    python admin.py upgrades                   yêu cầu nâng cấp (ảnh chuyển khoản) đang chờ duyệt
    python admin.py upgrade-approve <tài_khoản> [--id <số>] [--note "..."]
                                               duyệt: tài khoản mở khoá vĩnh viễn trên máy đã gửi ảnh
    python admin.py upgrade-reject <tài_khoản> [--id <số>] [--reason "..."]
                                               từ chối (lý do hiện trong app, khách gửi lại được)
        --id: số ở cột "#" của `upgrades`; nếu khách vừa gửi ảnh khác thì không đổi gì, thoát với mã 3.
    Thông tin tài khoản nhận tiền: sửa data/payment.json (xem server/README.md).

    Thanh toán tự động (payments.py, webhook SePay — tiền về đúng nội dung là tự mở khoá):
    python admin.py payments [--all] [--limit 50]
                                               giao dịch không khớp chưa xử lý (sai nội dung, thiếu tiền, trả 2 lần);
                                               --all: mọi giao dịch đã nhận
    python admin.py pay-assign <số> <tài_khoản> [--note "..."]
                                               gán giao dịch số # cho tài khoản → mở khoá máy đang chờ trả của tài
                                               khoản đó (khách ghi sai nội dung CK)
    python admin.py pay-resolve <số> [--note "đã hoàn tiền"]   đánh dấu đã xử lý (hoàn tiền / bỏ qua)
    python admin.py pay-test <tài_khoản> [--amount 50000] [--content "..."]
                                               giả lập 1 giao dịch tiền vào cho mã đơn của tài khoản (thử webhook
                                               mà không cần chuyển tiền thật — ghi giao dịch thật vào DB!)

    python admin.py release <file_cài.exe> --manifest <update.json> [--force]
                                               phát hành bản cập nhật: app đã cài thấy thông báo và tự cập nhật.
                                               update.json do installer/sign_update.py ký OFFLINE trên máy build
                                               (máy chủ không giữ khoá cập nhật); publish_update.ps1 làm hộ cả bước này
    python admin.py release-info               bản cập nhật đang phát hành
    python admin.py release-withdraw           ngừng phát hành (app thôi thấy thông báo)
    python admin.py omr-release <gói.zip> --manifest <omr.json>
    python admin.py omr-release --manifest <omr.json>   gói để trên GitHub Releases (bản tin ký với --url):
                                               máy chủ chỉ giữ bản tin, không cần file
                                               phát hành gói đọc ảnh / PDF (installer/build_omr_pack.py) — app
                                               tải gói này khi khách bấm «Cài công cụ đọc PDF»; publish_omr_pack.ps1
    python admin.py omr-info                   gói đọc ảnh / PDF đang phát hành

    python admin.py sounds-release <gói.zip> --manifest <sounds.json>
                                               phát hành gói tiếng nhạc cụ (sound_pack.py) — app tải khi khách chọn
                                               «Tải thêm nhạc cụ»; publish_sound_pack.ps1 làm hộ
    python admin.py sounds-info                gói tiếng đang phát hành
    python admin.py sounds-withdraw            gỡ gói tiếng: xoá bản tin + file, link tải cũ cũng hết dùng

    Thư viện sheet cộng đồng (community.py):
    python admin.py community [--reported] [--status public|hidden|removed]
                                               liệt kê sheet (số #, người đăng, lượt thích / tải, số báo cáo)
    python admin.py community-reports <số>     các báo cáo của 1 sheet (lý do, ghi chú)
    python admin.py community-show <số>        hiện lại sheet bị tự ẩn (xoá hết báo cáo của nó)
    python admin.py community-hide <số>        ẩn sheet (người đăng vẫn thấy trong «Bài của tôi»)
    python admin.py community-remove <số>      gỡ hẳn khỏi cộng đồng, giữ dấu nốt để không ai đăng lại đúng bài đó
                                               (vd khi chủ bản quyền yêu cầu gỡ)
    python admin.py community-delete <số>      xoá hẳn khỏi DB (đăng lại được)
    python admin.py community-comments [--sheet <số>] [--user <tên>] [--limit 50]   bình luận mới nhất
    python admin.py community-comment-delete <số bình luận>   xoá 1 bình luận (vi phạm, rác)
    python admin.py community-requests [--limit 50]            yêu cầu bài mới nhất
    python admin.py community-request-delete <số yêu cầu>    xoá 1 yêu cầu bài (vi phạm, rác)

    Báo lỗi khách gửi từ app / web (bug_reports.py; ảnh, video ở data/bug_reports/, xem tiện nhất trên trang admin):
    python admin.py bugs [--status open|done|all]   liệt kê (mặc định: chưa xử lý)
    python admin.py bug-show <số>              xem đủ mô tả, liên hệ, phiên bản, đường dẫn file đính kèm
    python admin.py bug-done <số>              đánh dấu đã xử lý (30 ngày sau tự xoá); bug-reopen <số> để mở lại
    python admin.py bug-delete <số>            xoá hẳn báo lỗi + file đính kèm

    Trang quản trị trên web (sky_web #/admin, web_admin.py) — cần CẢ đăng nhập tài khoản lẫn mã admin riêng:
    python admin.py web-admin-add <tài_khoản>    cho tài khoản vào trang admin; in mã admin (chỉ hiện 1 lần,
                                               máy chủ chỉ lưu bản băm). Chạy lại = đổi mã, mã cũ hết dùng được
    python admin.py web-admin-remove <tài_khoản> bỏ quyền admin web (phiên đang mở hết hiệu lực ngay)
    python admin.py web-admin-list               tài khoản đang có quyền admin web
    Nhật ký thao tác trên trang admin: data/admin_audit.log (mỗi dòng 1 JSON).

Khách đổi thiết bị → chạy `issue` để cấp code mới; thiết bị cũ mất quyền khi app kiểm tra lại
(mỗi lần mở app, 30 phút/lần khi đang chạy, hoặc muộn nhất khi phiếu offline hết hạn — mặc định 3 ngày).
"""

import argparse
import base64
import getpass
import json
import os
import sys
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import bug_reports
import media
import payments
import releases
import web_admin
from community import CommunityStore
from license_db import ORDER_PREFIX, LicenseDB, LicenseError
from license_server import (ADMINS_PATH, AVATARS_DIR, BUGS_DIR, DATA_DIR, DB_PATH, KEY_PATH, OMR_PATH, PAYMENT_PATH,
                            PAYMENTS_DIR, RELEASES_DIR, SOUNDS_PATH, UPDATE_PATH, load_signing_key)


def fmt_ts(ts) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "-"


def public_key_b64(private_key) -> str:
    raw = private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def cmd_init(_args):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if KEY_PATH.exists():
        print(f"Đã có khoá ký: {KEY_PATH} (không tạo lại — tạo lại sẽ làm mọi bản app cũ mất hiệu lực).")
    else:
        key = Ed25519PrivateKey.generate()
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
        KEY_PATH.write_bytes(pem)
        try:
            os.chmod(KEY_PATH, 0o600)
        except OSError:
            pass
        print(f"Đã tạo khoá ký: {KEY_PATH}  — GIỮ BÍ MẬT, sao lưu cẩn thận.")
    LicenseDB(DB_PATH).close()
    print(f"Cơ sở dữ liệu: {DB_PATH}")
    cmd_pubkey(_args)


def cmd_pubkey(_args):
    print("\nDán vào app_config.py của app:")
    print(f'LICENSE_PUBLIC_KEY = "{public_key_b64(load_signing_key())}"')


def cmd_users(_args):
    rows = LicenseDB(DB_PATH).list_users()
    if not rows:
        print("Chưa có tài khoản nào.")
        return
    print(f"{'Tài khoản':<22} {'Tạo lúc':<17} {'Code':<10} {'Thiết bị':<14} {'Kích hoạt':<17} Ghi chú")
    for r in rows:
        name = r["username"] + (" (khoá)" if r["disabled"] else "") + ("" if r["google_sub"] else " (chưa Google)")
        code = f"…{r['code_hint']}" if r["code_hint"] else "-"
        device = (r["device_id"] or "chưa gắn")[:12] if r["code_hint"] else "-"
        print(f"{name:<22} {fmt_ts(r['created_at']):<17} {code:<10} {device:<14} "
              f"{fmt_ts(r['activated_at']):<17} {r['note'] or ''}" + (f"  <{r['email']}>" if r["email"] else ""))
    pending = len(LicenseDB(DB_PATH).pending_requests())
    if pending:
        print(f"\n⏳ Có {pending} yêu cầu cấp lại đang chờ — xem: requests")
    upgrades = len(LicenseDB(DB_PATH).pending_upgrades())
    if upgrades:
        print(f"💳 Có {upgrades} yêu cầu nâng cấp đang chờ — xem: upgrades")


def cmd_requests(_args):
    rows = LicenseDB(DB_PATH).pending_requests()
    if not rows:
        print("Không có yêu cầu cấp lại nào đang chờ.")
        return
    print(f"{'Tài khoản':<22} {'Gửi lúc':<17} {'Máy cũ':<14} {'Máy mới':<14} Lời nhắn")
    for r in rows:
        print(f"{r['username']:<22} {fmt_ts(r['created_at']):<17} {(r['old_device'] or '-')[:12]:<14} "
              f"{r['device_id'][:12]:<14} {r['note']}")
    print("\nDuyệt: approve <tài_khoản>   ·   Từ chối: reject <tài_khoản>")


def cmd_approve(args):
    device = LicenseDB(DB_PATH).approve_request(args.username, args.note or "", args.device)
    print(f"Đã duyệt «{args.username}»: máy {device[:12]} được mở khoá (app tự cập nhật ở lần kiểm tra kế tiếp), "
          "code cũ đã bị thu hồi.")


def cmd_reject(args):
    LicenseDB(DB_PATH).reject_request(args.username, args.device)
    print(f"Đã từ chối yêu cầu của «{args.username}».")


def cmd_upgrades(_args):
    rows = LicenseDB(DB_PATH).pending_upgrades()
    if not PAYMENT_PATH.exists():
        print(f"⚠ Chưa có {PAYMENT_PATH} — app chưa hiện được số tài khoản nhận tiền (xem server/README.md).\n")
    if not rows:
        print("Không có yêu cầu nâng cấp nào đang chờ.")
        return
    print(f"{'#':<5} {'Tài khoản':<22} {'Gửi lúc':<17} {'Máy':<14} Lời nhắn")
    for r in rows:
        print(f"{r['id']:<5} {r['username']:<22} {fmt_ts(r['created_at']):<17} {r['device_id'][:12]:<14} {r['note']}")
        content = ORDER_PREFIX + r["order_code"] if r["order_code"] else f"SKY {r['username']}"
        print(f"      ảnh: {PAYMENTS_DIR / r['image']}   (nội dung CK cần có: {content})")
    print("\nDuyệt: upgrade-approve <tài_khoản> --id <#>   ·   Từ chối: upgrade-reject <tài_khoản> --id <#> "
          "--reason \"...\"")


def cmd_upgrade_approve(args):
    device = LicenseDB(DB_PATH).approve_upgrade(args.username, args.note or "", args.id)
    print(f"Đã duyệt nâng cấp «{args.username}»: mở khoá vĩnh viễn, máy {device[:12]} "
          "(app tự cập nhật ở lần kiểm tra kế tiếp).")


def cmd_upgrade_reject(args):
    LicenseDB(DB_PATH).reject_upgrade(args.username, args.reason or "", args.id)
    print(f"Đã từ chối yêu cầu nâng cấp của «{args.username}».")


PAY_RESULTS = {"paid": "đã mở khoá", "unmatched": "không thấy mã đơn", "underpaid": "thiếu tiền",
               "already": "đã mở khoá từ trước (trả 2 lần?)", "donation": "ủng hộ ♥"}


def cmd_payments(args):
    db = LicenseDB(DB_PATH)
    cfg = payments.load_config(PAYMENT_PATH)
    if not payments.sepay_key(cfg):
        print(f"⚠ Chưa bật thanh toán tự động: thêm \"sepay_api_key\" vào {PAYMENT_PATH} (xem server/README.md).\n")
    rows = db.payment_transactions(unresolved_only=not args.all, limit=args.limit)
    if not rows:
        print("Không có giao dịch nào cần xử lý." if not args.all else "Chưa nhận giao dịch nào.")
        return
    print(f"{'#':<5} {'Nhận lúc':<17} {'Số tiền':>10}  {'Kết quả':<30} {'Tài khoản':<18} Nội dung CK")
    for r in rows:
        result = PAY_RESULTS.get(r["result"], r["result"]) + (" ✓ đã xử lý" if r["resolved_at"] else "")
        print(f"{r['id']:<5} {fmt_ts(r['received_at']):<17} {r['amount']:>10,}  {result:<30} "
              f"{r['username'] or '-':<18} {r['content']}")
        if r["note"]:
            print(f"      ghi chú: {r['note']}")
    if not args.all:
        print("\nGán cho tài khoản: pay-assign <#> <tài_khoản>   ·   Đã hoàn tiền / bỏ qua: pay-resolve <#> --note \"...\"")


def cmd_pay_assign(args):
    device = LicenseDB(DB_PATH).assign_payment(args.id, args.username, args.note or "")
    print(f"Đã gán giao dịch #{args.id} cho «{args.username}»: mở khoá vĩnh viễn máy {device[:12]} "
          "(app tự cập nhật ở lần kiểm tra kế tiếp).")


def cmd_pay_resolve(args):
    LicenseDB(DB_PATH).resolve_payment(args.id, args.note or "")
    print(f"Đã đánh dấu giao dịch #{args.id} là đã xử lý.")


def cmd_pay_test(args):
    db = LicenseDB(DB_PATH)
    user = db.find_user(args.username)
    if not user:
        raise LicenseError("no_such_user", 404)
    content = args.content
    if content is None:
        row = db._conn.execute("SELECT code FROM pay_orders WHERE user_id = ? AND status = 'pending' "
                               "ORDER BY id DESC LIMIT 1", (user["id"],)).fetchone()
        if not row:
            raise LicenseError("no_pending_order", 404)
        content = f"TEST {ORDER_PREFIX}{row['code']} chuyen tien"
    cfg = payments.load_config(PAYMENT_PATH)
    amount = args.amount if args.amount is not None else payments.price(cfg)
    res = db.record_payment("test", f"test-{int(time.time() * 1000)}", amount, content, "", payments.price(cfg))
    print(f"Giao dịch thử #{res['id']} ({amount:,}đ, «{content}») → {PAY_RESULTS.get(res['result'], res['result'])}"
          + (f" — tài khoản «{res['username']}»" if res["username"] else ""))


def cmd_issue(args):
    code = LicenseDB(DB_PATH).issue(args.username, args.note or "")
    print(f"Code mới cho «{args.username}»:\n\n    {code}\n")
    print("Code chỉ hiện 1 lần (máy chủ chỉ lưu dạng băm). Code cũ của tài khoản này đã bị thu hồi.")


def cmd_create_code(args):
    note = args.note or ""
    if len(note) > 100 or any(ord(ch) < 32 or ord(ch) == 127 for ch in note):
        print("Ghi chú tối đa 100 ký tự, không chứa ký tự điều khiển.", file=sys.stderr)
        sys.exit(2)
    cid, code, hint, created = LicenseDB(DB_PATH).create_code(note)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(created))
    if args.json:
        print(json.dumps({"id": cid, "code": code, "hint": hint, "created_at": stamp}, ensure_ascii=False))
    else:
        print(f"Code miễn phí #{cid}:\n\n    {code}\n")
        print("Code chỉ hiện 1 lần. Người kích hoạt đầu tiên sẽ giữ code (gắn tài khoản + máy của họ).")


def cmd_revoke_code(args):
    LicenseDB(DB_PATH).revoke_code(args.id)
    print(f"Đã thu hồi code #{args.id}.")


def cmd_revoke(args):
    n = LicenseDB(DB_PATH).revoke(args.username)
    print(f"Đã thu hồi {n} code của «{args.username}»." if n else f"«{args.username}» không có code nào đang hiệu lực.")


def cmd_history(args):
    rows = LicenseDB(DB_PATH).license_history(args.username)
    if not rows:
        print("Chưa cấp code nào.")
    for r in rows:
        print(f"…{r['code_hint']}  {r['status']:<8} cấp {fmt_ts(r['created_at'])}  "
              f"kích hoạt {fmt_ts(r['activated_at'])}  thu hồi {fmt_ts(r['revoked_at'])}  "
              f"thiết bị {(r['device_id'] or '-')[:12]}  {r['note']}")


def cmd_disable(args):
    LicenseDB(DB_PATH).set_disabled(args.username, True)
    print(f"Đã khoá «{args.username}».")


def cmd_delete_user(args):
    """Xoá hẳn tài khoản + mọi dữ liệu gắn với nó (khách yêu cầu theo chính sách quyền riêng tư)."""
    db = LicenseDB(DB_PATH)
    if not db.find_user(args.username):
        raise LicenseError("no_such_user", 404)
    if not args.yes:
        print(f"Sẽ XOÁ HẲN tài khoản «{args.username}»: phiên đăng nhập, code, yêu cầu cấp lại, yêu cầu nâng cấp, "
              "ảnh chuyển khoản, báo lỗi đã gửi và sheet đã đăng lên cộng đồng (sheet đã có người mua: giữ lại ẩn danh "
              "cho người mua). Không khôi phục được.")
        owed = db.creator_owed(args.username)
        if owed:
            print(f"CHÚ Ý: web còn giữ / chưa trả creator này {owed:,}đ. Xoá là mất luôn số tài khoản nhận tiền — nên trả "
                  "trước ở trang quản trị (Trả creator).")
        try:
            typed = input("Gõ lại tên tài khoản để xác nhận: ").strip()
        except EOFError:
            typed = ""
        if typed.lower() != args.username.lower():
            print("Không khớp — không xoá gì.", file=sys.stderr)
            sys.exit(2)
    uid = db.find_user(args.username)["id"]
    result = db.delete_user(args.username)
    media.AvatarStore(AVATARS_DIR).delete(uid)  # ảnh đại diện Google đã tải về
    _bugs(db).remove_files(result["bug_files"])  # ảnh / video đính kèm báo lỗi
    removed = 0
    for name in result["images"]:
        path = PAYMENTS_DIR / name
        if name and os.path.basename(name) == name and path.exists():
            try:
                path.unlink()
                removed += 1
            except OSError as exc:
                print(f"Không xoá được ảnh {name}: {exc}", file=sys.stderr)
    print(f"Đã xoá «{result['username']}»: {result['licenses']} code, {result['sessions']} phiên, "
          f"{result['device_requests']} yêu cầu cấp lại, {result['upgrades']} yêu cầu nâng cấp, "
          f"{removed} ảnh chuyển khoản, {result['sheets']} sheet cộng đồng, "
          f"{result['sheet_likes']} lượt thích, {result['sheet_reports']} báo cáo, "
          f"{result['sheet_comments']} bình luận, {result['sheet_ratings']} lượt chấm điểm, "
          f"{result['bug_reports']} báo lỗi ({len(result['bug_files'])} file).")
    if result["sheets_kept"]:
        print(f"Giữ lại {result['sheets_kept']} sheet đã có người mua: đã ẩn, thôi bán, bỏ tên người đăng.")
    print("Lưu ý: bản sao lưu cũ của data/ vẫn còn dữ liệu này tới khi bản sao lưu đó bị xoá.")


def _bugs(db: LicenseDB) -> bug_reports.BugReportStore:
    return bug_reports.BugReportStore(db, BUGS_DIR)


def cmd_bugs(args):
    """Liệt kê báo lỗi, mới nhất trước."""
    store = _bugs(LicenseDB(DB_PATH))
    out = store.listing("" if args.status == "all" else args.status, args.page)
    if not out["items"]:
        print("Không có báo lỗi nào.")
        return
    for b in out["items"]:
        first = b["description"].splitlines()[0][:90]
        print(f"#{b['id']:<5} {fmt_ts(b['created_at'])}  lỗi {b['area']:<3} {b['app_version'] or '-':<8} "
              f"{'đã xử lý' if b['status'] == 'done' else 'chờ':<8} {b['username'] or '(khách)':<20} "
              f"{len(b['files'])} file  {first}")
    print(f"Trang {out['page']}/{out['pages']}, tổng {out['total']}. Xem đủ: admin.py bug-show <số>")


def cmd_bug_show(args):
    store = _bugs(LicenseDB(DB_PATH))
    b = store.get(args.id)
    print(f"Báo lỗi #{b['id']} ({'đã xử lý' if b['status'] == 'done' else 'chờ xử lý'}) gửi {fmt_ts(b['created_at'])} "
          f"từ {b['source']}, lỗi ở {b['area']}")
    print(f"Tài khoản: {b['username'] or '(không đăng nhập)'}   Email: {b['email'] or '-'}   Liên hệ: {b['contact'] or '-'}")
    print(f"Phiên bản app: {b['app_version'] or '-'}   Máy: {b['system'] or '-'}")
    print("\n" + b["description"] + "\n")
    for f in b["files"]:
        print(f"  {f['kind']:<5} {f['size'] / 1048576:6.1f} MB  {store.dir / f['name']}  ({f['label'] or '-'})")


def cmd_bug_status(status: str, message: str):
    def run(args):
        _bugs(LicenseDB(DB_PATH)).set_status(args.id, status)
        print(message.format(id=args.id))
    return run


def cmd_bug_delete(args):
    n = _bugs(LicenseDB(DB_PATH)).delete(args.id)
    print(f"Đã xoá báo lỗi #{args.id} và {n} file đính kèm.")


def cmd_web_admin_add(args):
    key = web_admin.add_admin(ADMINS_PATH, LicenseDB(DB_PATH), args.username)
    print(f"Mã admin web cho «{args.username}»:\n\n    {key}\n")
    print("Mã chỉ hiện 1 lần (máy chủ chỉ lưu bản băm) — cất vào trình quản lý mật khẩu. Vào trang: đăng nhập web\n"
          "bằng tài khoản này rồi mở #/admin và nhập mã. Mã cũ của tài khoản này (nếu có) đã hết dùng được.")


def cmd_web_admin_remove(args):
    if not web_admin.remove_admin(ADMINS_PATH, args.username):
        sys.exit(f"«{args.username}» không có quyền admin web.")
    print(f"Đã bỏ quyền admin web của «{args.username}».")


def cmd_web_admin_list(_args):
    admins = web_admin.load_admins(ADMINS_PATH)
    if not admins:
        print("Chưa có admin web nào — trang admin đang tắt (API trả 404). Thêm: web-admin-add <tài_khoản>")
        return
    for name, entry in sorted(admins.items()):
        print(f"{name:<22} thêm lúc {fmt_ts(entry.get('created_at'))}")


def cmd_enable(args):
    LicenseDB(DB_PATH).set_disabled(args.username, False)
    print(f"Đã mở «{args.username}».")


def cmd_passwd(args):
    pw = getpass.getpass("Mật khẩu mới: ")
    if pw != getpass.getpass("Nhập lại: "):
        sys.exit("Hai lần nhập không khớp.")
    LicenseDB(DB_PATH).set_password(args.username, pw)
    print(f"Đã đổi mật khẩu «{args.username}» (đăng xuất khỏi mọi máy).")


def cmd_google_unlink(args):
    if not LicenseDB(DB_PATH).google_unlink(args.username):
        sys.exit(f"«{args.username}» không có hoặc chưa gắn Google.")
    print(f"Đã gỡ Google khỏi «{args.username}». Khách đăng nhập Google rồi chọn «Gắn tài khoản cũ» (cần mật khẩu cũ"
          " — quên thì đặt lại bằng: passwd).")


def cmd_release(args):
    try:
        manifest = json.loads(open(args.manifest, encoding="utf-8-sig").read())
    except (OSError, ValueError) as exc:
        sys.exit(f"Không đọc được bản tin {args.manifest}: {exc}")
    try:
        info = releases.publish(args.file, manifest, RELEASES_DIR, UPDATE_PATH, force=args.force)
    except releases.ReleaseError as exc:
        sys.exit(str(exc))
    print(f"Đã phát hành bản {info['v']} ({info['size'] / 1024 / 1024:.1f} MB, sha256 {info['sha256'][:16]}…)"
          + (" — BẮT BUỘC cập nhật" if info["min"] else "") + ".")
    print("App đã cài sẽ thấy thông báo ở lần kiểm tra kế tiếp (lúc mở app, sau đó vài giờ/lần).")


def _release_info_json():
    """Một dòng JSON cho máy đọc; update.json hỏng → thoát mã 1, stdout trống."""
    if not UPDATE_PATH.exists():
        return {"release": None}
    info = releases.current_info(UPDATE_PATH)
    try:
        if not isinstance(info, dict):
            raise ValueError
        notes = info.get("notes") or {}
        name = releases.file_name_from_url(info["url"])
        out = {"version": info["v"], "min": info.get("min") or "", "required": bool(info.get("min")),
               "iat": int(info.get("iat") or 0), "url": info["url"], "file": name, "size": int(info["size"]),
               "sha256": info["sha256"], "notes": {"vi": notes.get("vi") or "", "en": notes.get("en") or ""},
               "file_exists": releases.release_file(RELEASES_DIR, name) is not None}
    except (KeyError, TypeError, ValueError, AttributeError):
        sys.exit("File bản tin (update.json) hỏng.")
    return {"release": out}


def cmd_release_info(args):
    if args.json:
        print(json.dumps(_release_info_json(), ensure_ascii=False, separators=(",", ":")))
        return
    info = releases.current_info(UPDATE_PATH)
    if not info:
        print("Chưa phát hành bản cập nhật nào.")
        return
    path = releases.release_file(RELEASES_DIR, releases.file_name_from_url(info["url"]))
    print(f"Phiên bản: {info['v']}" + ("   (bắt buộc cập nhật)" if info.get("min") else ""))
    print(f"Phát hành: {fmt_ts(info.get('iat'))}")
    print(f"File:      {info['url']}  ({info['size'] / 1024 / 1024:.1f} MB)" + ("" if path else "  ⚠ KHÔNG CÒN FILE"))
    print(f"SHA-256:   {info['sha256']}")
    for lang in ("vi", "en"):
        if (info.get("notes") or {}).get(lang):
            print(f"\nGhi chú ({lang}):\n{info['notes'][lang]}")


def cmd_release_withdraw(_args):
    print("Đã ngừng phát hành bản cập nhật." if releases.withdraw(UPDATE_PATH) else "Không có bản nào đang phát hành.")


def _read_manifest(path) -> dict:
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError) as exc:
        sys.exit(f"Không đọc được bản tin {path}: {exc}")


def cmd_sounds_release(args):
    try:
        info = releases.publish_sounds(args.file, _read_manifest(args.manifest), RELEASES_DIR, SOUNDS_PATH)
    except releases.ReleaseError as exc:
        sys.exit(str(exc))
    print(f"Đã phát hành gói tiếng nhạc cụ {info['v']} ({info['size'] / 1024 / 1024:.1f} MB, "
          f"sha256 {info['sha256'][:16]}…). App tải gói này khi khách chọn «Tải thêm nhạc cụ».")


def cmd_sounds_info(_args):
    info = releases.current_info(SOUNDS_PATH)
    if not info:
        print("Chưa phát hành gói tiếng nhạc cụ nào.")
        return
    path = releases.release_file(RELEASES_DIR, releases.file_name_from_url(info.get("url")))
    print(f"Gói:       {info.get('v')}   phát hành {fmt_ts(info.get('iat'))}")
    print(f"File:      {info.get('url')}  ({int(info.get('size') or 0) / 1024 / 1024:.1f} MB)"
          + ("" if path else "  ⚠ KHÔNG CÒN FILE"))
    print(f"SHA-256:   {info.get('sha256')}")


def cmd_sounds_withdraw(_args):
    print("Đã gỡ gói tiếng nhạc cụ (bản tin + file)." if releases.withdraw_sounds(RELEASES_DIR, SOUNDS_PATH)
          else "Không có gói tiếng nào đang phát hành.")


def cmd_omr_release(args):
    manifest = _read_manifest(args.manifest)
    try:
        info = releases.publish_omr(args.file, manifest, RELEASES_DIR, OMR_PATH)
    except releases.ReleaseError as exc:
        sys.exit(str(exc))
    print(f"Đã phát hành gói đọc ảnh / PDF {info['v']} ({info['size'] / 1024 / 1024:.0f} MB, "
          f"sha256 {info['sha256'][:16]}…). App tải gói này khi khách bấm «Cài công cụ đọc PDF».")


def cmd_omr_info(_args):
    info = releases.current_info(OMR_PATH)
    if not info:
        print("Chưa phát hành gói đọc ảnh / PDF nào.")
        return
    external = releases.external_omr_url_ok(info.get("url"), str(info.get("v") or ""))
    path = external or releases.release_file(RELEASES_DIR, releases.file_name_from_url(info.get("url")))
    print(f"Gói:       {info.get('v')}   phát hành {fmt_ts(info.get('iat'))}")
    print(f"File:      {info.get('url')}  ({int(info.get('size') or 0) / 1024 / 1024:.0f} MB)"
          + (" — trên GitHub" if external else "" if path else "  ⚠ KHÔNG CÒN FILE"))
    print(f"SHA-256:   {info.get('sha256')}")


def _store() -> CommunityStore:
    return CommunityStore(LicenseDB(DB_PATH))


def cmd_community(args):
    rows = _store().admin_list(status=args.status, reported=args.reported)
    if not rows:
        print("Không có sheet nào.")
        return
    print(f"{'#':>5}  {'trạng thái':<8}  {'người đăng':<16}  {'thích':>5}  {'tải':>5}  {'b.cáo':>5}  đăng lúc          tên")
    for r in rows:
        title = r["title"] + (f" — {r['artist']}" if r["artist"] else "")
        print(f"{r['id']:>5}  {r['status']:<8}  {r['uploader']:<16}  {r['likes']:>5}  {r['downloads']:>5}  "
              f"{r['reports']:>5}  {fmt_ts(r['created_at'])}  {title}")


def cmd_community_reports(args):
    store = _store()
    row = store.get(args.id, include_hidden=True)
    print(f"#{row['id']} «{row['title']}» của {row['uploader']} — {row['status']}")
    reports = store.admin_reports(args.id)
    if not reports:
        print("Chưa có báo cáo nào.")
    for r in reports:
        who = "tài khoản" if r["voter"].startswith("u:") else "máy"
        print(f"  {fmt_ts(r['created_at'])}  [{r['reason']}]  ({who})  {r['note']}")


def _community_status(status: str, done: str):
    def run(args):
        if _store().admin_set_status(args.id, status) == status:
            print(done.format(id=args.id))
        else:
            print(f"Sheet #{args.id}: người đăng đã xoá tài khoản nên chỉ mở lại cho người đã mua, không hiện công khai.")
    return run


def cmd_community_comments(args):
    rows = _store().admin_comments(args.sheet, args.user, args.limit)
    if not rows:
        print("Không có bình luận nào.")
    for r in rows:
        body = " ".join(r["body"].split())
        print(f"{r['id']:>6}  {fmt_ts(r['created_at'])}  #{r['sheet_id']} «{r['title']}»  {r['username']}: {body}")


def cmd_community_comment_delete(args):
    _store().admin_delete_comment(args.id)
    print(f"Đã xoá bình luận {args.id}.")


def cmd_community_requests(args):
    rows = _store().admin_requests(args.limit)
    if not rows:
        print("Không có yêu cầu nào.")
    for r in rows:
        title = r["title"] + (f" — {r['artist']}" if r["artist"] else "")
        done = f"  → sheet #{r['sheet_id']}" if r["sheet_id"] else ""
        note = " ".join(r["note"].split())
        print(f"{r['id']:>5}  {fmt_ts(r['created_at'])}  {r['username']:<16}  {r['votes']:>3} phiếu  {title}{done}"
              + (f"  ({note})" if note else ""))


def cmd_community_request_delete(args):
    _store().admin_delete_request(args.id)
    print(f"Đã xoá yêu cầu {args.id}.")


def cmd_community_delete(args):
    _store().admin_delete(args.id)
    print(f"Đã xoá hẳn sheet #{args.id}.")


ERRORS = {
    "no_such_user": "Không có tài khoản này.",
    "not_found": "Không có sheet cộng đồng nào với số này.",
    "owner_deleted": "Người đăng đã xoá tài khoản: sheet chỉ còn cho người đã mua, không hiện lại được.",
    "no_such_comment": "Không có bình luận nào với số này.",
    "no_such_bug": "Không có báo lỗi nào với số này.",
    "no_such_request": "Không có yêu cầu bài nào với số này.",
    "bad_password": "Mật khẩu phải dài 6–128 ký tự.",
    "no_such_code": "Không có code nào với id này.",
    "code_already_revoked": "Code này đã bị thu hồi từ trước.",
    "no_pending_request": "Tài khoản này không có yêu cầu cấp lại nào đang chờ.",
    "request_changed": "Yêu cầu đang chờ không còn là máy bạn đã xem (khách vừa gửi lại): không đổi gì. Xem lại: requests",
    "no_pending_upgrade": "Tài khoản này không có yêu cầu nâng cấp nào đang chờ.",
    "upgrade_changed": "Khách vừa gửi ảnh chuyển khoản khác (số # đã đổi): không đổi gì. Xem lại: upgrades",
    "no_such_payment": "Không có giao dịch nào với số này (hoặc giao dịch đã được xử lý).",
    "payment_already_used": "Giao dịch này đã được dùng để mở khoá / đã xử lý rồi.",
    "no_pending_order": "Tài khoản này chưa có đơn thanh toán (khách cần mở trang Tài khoản trong app một lần).",
    "already_upgraded": "Tài khoản này đã được mở khoá (đang có quyền gắn máy): không cấp đè, không đổi gì. "
                        "Cần đổi máy thì dùng yêu cầu cấp lại thiết bị.",
}
CHANGED_ERRORS = ("request_changed", "upgrade_changed")
EXIT_REQUEST_CHANGED = 3
EXIT_ALREADY_UPGRADED = 4


def main():
    for stream in (sys.stdout, sys.stderr):  # console Windows (cp1252) không in được tiếng Việt
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Quản lý tài khoản / code Sky Auto Player")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(func=cmd_init)
    sub.add_parser("pubkey").set_defaults(func=cmd_pubkey)
    sub.add_parser("users").set_defaults(func=cmd_users)
    sub.add_parser("requests").set_defaults(func=cmd_requests)
    p = sub.add_parser("approve")
    p.add_argument("username")
    p.add_argument("--note", help="ghi chú cho lần cấp lại")
    p.add_argument("--device", help="chỉ duyệt nếu yêu cầu đang chờ đúng mã máy này (mã 3 nếu khác)")
    p.set_defaults(func=cmd_approve)
    p = sub.add_parser("reject")
    p.add_argument("username")
    p.add_argument("--device", help="chỉ từ chối nếu yêu cầu đang chờ đúng mã máy này (mã 3 nếu khác)")
    p.set_defaults(func=cmd_reject)
    sub.add_parser("upgrades").set_defaults(func=cmd_upgrades)
    p = sub.add_parser("upgrade-approve")
    p.add_argument("username")
    p.add_argument("--id", type=int, help="chỉ duyệt nếu yêu cầu đang chờ đúng số # này (mã 3 nếu khác)")
    p.add_argument("--note", help="ghi chú (vd: đã nhận 50k 20/11)")
    p.set_defaults(func=cmd_upgrade_approve)
    p = sub.add_parser("upgrade-reject")
    p.add_argument("username")
    p.add_argument("--id", type=int, help="chỉ từ chối nếu yêu cầu đang chờ đúng số # này (mã 3 nếu khác)")
    p.add_argument("--reason", help="lý do, hiện cho khách trong app (vd: chưa nhận được tiền)")
    p.set_defaults(func=cmd_upgrade_reject)
    p = sub.add_parser("payments")
    p.add_argument("--all", action="store_true", help="mọi giao dịch, kể cả đã khớp / đã xử lý")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_payments)
    p = sub.add_parser("pay-assign")
    p.add_argument("id", type=int, help="số # ở lệnh payments")
    p.add_argument("username")
    p.add_argument("--note")
    p.set_defaults(func=cmd_pay_assign)
    p = sub.add_parser("pay-resolve")
    p.add_argument("id", type=int)
    p.add_argument("--note", help="vd: đã hoàn tiền 20/11")
    p.set_defaults(func=cmd_pay_resolve)
    p = sub.add_parser("pay-test")
    p.add_argument("username")
    p.add_argument("--amount", type=int, help="mặc định = giá trong payment.json")
    p.add_argument("--content", help="nội dung CK (mặc định: mã đơn đang chờ của tài khoản)")
    p.set_defaults(func=cmd_pay_test)
    p = sub.add_parser("issue")
    p.add_argument("username")
    p.add_argument("--note", help="ghi chú (vd: ngày thanh toán, số tiền)")
    p.set_defaults(func=cmd_issue)
    p = sub.add_parser("create-code")
    p.add_argument("--note", help="ghi chú (tối đa 100 ký tự)")
    p.add_argument("--json", action="store_true", help="in một dòng JSON cho máy đọc")
    p.set_defaults(func=cmd_create_code)
    p = sub.add_parser("revoke-code")
    p.add_argument("--id", type=int, required=True, help="số id của code")
    p.set_defaults(func=cmd_revoke_code)
    p = sub.add_parser("release")
    p.add_argument("file", help="file cài đặt SkyAutoPlayer-Setup.exe")
    p.add_argument("--manifest", required=True, help="update.json đã ký bằng installer/sign_update.py")
    p.add_argument("--force", action="store_true", help="cho phép phát hành phiên bản không lớn hơn bản hiện tại")
    p.set_defaults(func=cmd_release)
    p = sub.add_parser("release-info")
    p.add_argument("--json", action="store_true", help="in một dòng JSON cho máy đọc")
    p.set_defaults(func=cmd_release_info)
    sub.add_parser("release-withdraw").set_defaults(func=cmd_release_withdraw)
    p = sub.add_parser("omr-release")
    p.add_argument("file", nargs="?", help="gói SkyAutoPlayer-OMR-<v>.zip (installer/build_omr_pack.py); "
                                           "bỏ trống khi bản tin trỏ tới GitHub Releases")
    p.add_argument("--manifest", required=True, help="omr.json đã ký bằng installer/sign_update.py sign-omr")
    p.set_defaults(func=cmd_omr_release)
    sub.add_parser("omr-info").set_defaults(func=cmd_omr_info)
    p = sub.add_parser("sounds-release")
    p.add_argument("file", help="gói SkyAutoPlayer-Sounds-<v>.zip (python sound_pack.py ...)")
    p.add_argument("--manifest", required=True, help="sounds.json đã ký bằng installer/sign_update.py sign-sounds")
    p.set_defaults(func=cmd_sounds_release)
    sub.add_parser("sounds-info").set_defaults(func=cmd_sounds_info)
    sub.add_parser("sounds-withdraw").set_defaults(func=cmd_sounds_withdraw)
    p = sub.add_parser("delete-user")
    p.add_argument("username")
    p.add_argument("--yes", action="store_true", help="không hỏi xác nhận (dùng trong script)")
    p.set_defaults(func=cmd_delete_user)
    p = sub.add_parser("community")
    p.add_argument("--reported", action="store_true", help="chỉ sheet có báo cáo")
    p.add_argument("--status", choices=("public", "hidden", "removed"))
    p.set_defaults(func=cmd_community)
    p = sub.add_parser("community-comments")
    p.add_argument("--sheet", type=int, help="chỉ bình luận của sheet số này")
    p.add_argument("--user", help="chỉ bình luận của tài khoản này")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_community_comments)
    p = sub.add_parser("community-requests")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_community_requests)
    for name, func in (
            ("community-comment-delete", cmd_community_comment_delete),
            ("community-request-delete", cmd_community_request_delete),
            ("community-reports", cmd_community_reports),
            ("community-show", _community_status("public", "Đã hiện lại sheet #{id} (xoá báo cáo).")),
            ("community-hide", _community_status("hidden", "Đã ẩn sheet #{id}.")),
            ("community-remove", _community_status("removed", "Đã gỡ sheet #{id} (không đăng lại được).")),
            ("community-delete", cmd_community_delete)):
        p = sub.add_parser(name)
        p.add_argument("id", type=int)
        p.set_defaults(func=func)
    p = sub.add_parser("bugs")
    p.add_argument("--status", choices=("open", "done", "all"), default="open")
    p.add_argument("--page", type=int, default=1)
    p.set_defaults(func=cmd_bugs)
    for name, func in (("bug-show", cmd_bug_show),
                       ("bug-done", cmd_bug_status("done", "Đã đánh dấu báo lỗi #{id} là đã xử lý.")),
                       ("bug-reopen", cmd_bug_status("open", "Đã mở lại báo lỗi #{id}.")),
                       ("bug-delete", cmd_bug_delete)):
        p = sub.add_parser(name)
        p.add_argument("id", type=int)
        p.set_defaults(func=func)
    sub.add_parser("web-admin-list").set_defaults(func=cmd_web_admin_list)
    for name, func in (("revoke", cmd_revoke), ("history", cmd_history), ("disable", cmd_disable),
                       ("enable", cmd_enable), ("passwd", cmd_passwd), ("google-unlink", cmd_google_unlink),
                       ("web-admin-add", cmd_web_admin_add),
                       ("web-admin-remove", cmd_web_admin_remove)):
        p = sub.add_parser(name)
        p.add_argument("username")
        p.set_defaults(func=func)
    args = ap.parse_args()
    try:
        args.func(args)
    except LicenseError as exc:
        if exc.code in CHANGED_ERRORS:
            print(ERRORS[exc.code], file=sys.stderr)
            sys.exit(EXIT_REQUEST_CHANGED)
        if exc.code == "no_such_code":
            print(ERRORS[exc.code], file=sys.stderr)
            sys.exit(3)
        if exc.code in ("already_upgraded", "code_already_revoked", "payment_already_used"):
            print(ERRORS[exc.code], file=sys.stderr)
            sys.exit(EXIT_ALREADY_UPGRADED)
        sys.exit(ERRORS.get(exc.code, exc.code))


if __name__ == "__main__":
    main()
