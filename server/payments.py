"""
payments.py
-----------
Thanh toán tự động cho nâng cấp tài khoản: mã QR VietQR + webhook SePay (https://sepay.vn).

Luồng:
  1. App hỏi trạng thái → máy chủ trả "payment" gồm số tài khoản, số tiền, nội dung CK = mã đơn riêng của
     tài khoản + máy đó ("SKY" + 8 ký tự, license_db.LicenseDB.payment_order) và chuỗi QR VietQR (app tự vẽ QR).
  2. Khách quét QR bằng app ngân hàng → tiền vào tài khoản → SePay gọi POST /api/pay/sepay
     (header "Authorization: Apikey <khoá>").
  3. Máy chủ tìm mã đơn trong nội dung CK, đủ tiền → mở khoá vĩnh viễn máy đó (LicenseDB.record_payment).
     App đang mở trang Tài khoản hỏi lại mỗi vài giây nên tự mở khoá ngay.
Giao dịch không khớp (sai nội dung, thiếu tiền, trả 2 lần) được ghi lại để chủ app xử lý: `admin.py payments`.

Ủng hộ (trang «Ủng hộ» của app + web, GET /api/donate → donate_info): cùng tài khoản nhận tiền, QR không kèm số tiền,
nội dung CK = DONATE_CONTENT. Webhook thấy nội dung đó (is_donation) → ghi giao dịch kết quả "donation", không lẫn vào
danh sách cần xử lý. Tuỳ chọn trong payment.json: "donate_message" (lời nhắn), "donate_links" [{"name", "url"}] (https).

Cấu hình trong data/payment.json (xem payment.example.json / README):
    bank, account_number, account_name, amount   — hiện cho khách (đã có từ trước)
    bank_bin        — mã BIN ngân hàng 6 số (vd MB 970422, Vietcombank 970436) → có mã QR
    sepay_api_key   — khoá API đặt ở mục Webhook của SePay → bật thanh toán tự động
Chỉ dùng thư viện chuẩn.
"""

import hmac
import json
import re
from pathlib import Path

DEFAULT_AMOUNT = 50000
MAX_CONTENT = 300  # nội dung CK lưu lại tối đa bấy nhiêu ký tự
DONATE_CONTENT = "UNGHO SKY"   # nội dung CK khi ủng hộ (app ngân hàng điền sẵn khi quét QR)
_DONATE_MARK = "UNGHOSKY"      # = DONATE_CONTENT sau khi bỏ khoảng trắng / dấu (ngân hàng hay chèn, bỏ dấu cách)
MAX_DONATE_LINKS = 5


def load_config(path: Path) -> dict | None:
    """Đọc data/payment.json (đọc lại mỗi lần để chủ app sửa không cần khởi động lại). Lỗi / chưa có → None."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def price(cfg: dict | None) -> int:
    try:
        value = int((cfg or {}).get("amount") or DEFAULT_AMOUNT)
    except (TypeError, ValueError):
        return DEFAULT_AMOUNT
    return value if value > 0 else DEFAULT_AMOUNT


def sepay_key(cfg: dict | None) -> str:
    return str((cfg or {}).get("sepay_api_key") or "").strip()


def bank_bin(cfg: dict | None) -> str:
    value = re.sub(r"\D", "", str((cfg or {}).get("bank_bin") or ""))
    return value if len(value) == 6 else ""


# ------------------------------------------------------------------ VietQR

def _tlv(tag: str, value: str) -> str:
    return f"{tag}{len(value):02d}{value}"


def crc16_ccitt(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) — trường 63 của mã QR EMVCo."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def vietqr_payload(bin_code: str, account: str, amount: int, content: str) -> str:
    """Chuỗi QR chuyển khoản theo chuẩn VietQR (NAPAS, EMVCo): app ngân hàng quét ra sẵn số tài khoản,
    số tiền và nội dung. Nội dung chỉ giữ chữ không dấu, số, khoảng trắng (≤ 25 ký tự).
    amount ≤ 0 → QR tĩnh không kèm số tiền (người chuyển tự nhập — dùng cho ủng hộ)."""
    account = re.sub(r"[^0-9A-Za-z]", "", account)
    content = re.sub(r"[^0-9A-Za-z ]", "", content)[:25]
    beneficiary = _tlv("00", bin_code) + _tlv("01", account)
    merchant = _tlv("00", "A000000727") + _tlv("01", beneficiary) + _tlv("02", "QRIBFTTA")
    amount = int(amount)
    body = (_tlv("00", "01") + _tlv("01", "12" if amount > 0 else "11") + _tlv("38", merchant) + _tlv("53", "704")
            + (_tlv("54", str(amount)) if amount > 0 else "") + _tlv("58", "VN")
            + _tlv("62", _tlv("08", content)) + "6304")
    return body + f"{crc16_ccitt(body.encode('ascii')):04X}"


# ------------------------------------------------------------------- ủng hộ

def is_donation(content: str) -> bool:
    """Nội dung CK có DONATE_CONTENT (bỏ qua hoa thường, dấu cách, ký tự ngân hàng chèn thêm)."""
    return _DONATE_MARK in re.sub(r"[^A-Z0-9]", "", (content or "").upper())


def donate_info(cfg: dict | None) -> dict | None:
    """Thông tin cho trang Ủng hộ (công khai, không cần đăng nhập). Chưa cấu hình tài khoản nhận tiền → None."""
    if not cfg:
        return None
    info = {k: str(cfg.get(k) or "").strip()[:100] for k in ("bank", "account_number", "account_name")}
    if not info["account_number"]:
        return None
    info["content"] = DONATE_CONTENT
    bin_code = bank_bin(cfg)
    info["qr"] = vietqr_payload(bin_code, info["account_number"], 0, DONATE_CONTENT) if bin_code else ""
    info["message"] = str(cfg.get("donate_message") or "").strip()[:500]
    links = []
    for item in cfg.get("donate_links") or []:
        if not isinstance(item, dict):
            continue
        name, url = str(item.get("name") or "").strip()[:40], str(item.get("url") or "").strip()[:300]
        if name and re.match(r"^https://[^\s]+$", url):   # chỉ https — app / web mở bằng trình duyệt
            links.append({"name": name, "url": url})
    info["links"] = links[:MAX_DONATE_LINKS]
    return info


# ------------------------------------------------------------------- SePay

def check_sepay_auth(header: str | None, key: str) -> bool:
    """Header "Authorization: Apikey <khoá>" (SePay → Webhook → Kiểu chứng thực: API Key)."""
    if not key or not header:
        return False
    scheme, _, value = header.strip().partition(" ")
    if scheme.lower() != "apikey":
        return False
    return hmac.compare_digest(value.strip().encode("utf-8"), key.encode("utf-8"))


def parse_sepay(body: dict) -> dict | None:
    """Dữ liệu webhook SePay → {id, amount, content, reference, direction, account}. Thiếu trường → None.

    SePay gửi: id, gateway, transactionDate, accountNumber, code, content, transferType ("in"/"out"),
    transferAmount, accumulated, subAccount, referenceCode, description."""
    try:
        tx_id = int(body.get("id"))
        amount = int(body.get("transferAmount"))
    except (TypeError, ValueError):
        return None
    if tx_id < 0 or amount < 0:
        return None  # id = 0: giao dịch mẫu của nút «Gửi thử» trên SePay → nơi gọi trả thành công, không ghi
    direction = str(body.get("transferType") or "").strip().lower()
    # "code" = mã thanh toán SePay tự nhận ra (nếu đã cấu hình tiền tố ở SePay) → ghép vào để dò cùng nội dung
    content = " ".join(str(body.get(k) or "") for k in ("content", "code")).strip()
    return {"id": str(tx_id), "amount": amount, "content": content[:MAX_CONTENT],
            "reference": str(body.get("referenceCode") or "")[:64], "direction": direction,
            "account": re.sub(r"\D", "", str(body.get("accountNumber") or ""))}


def same_account(configured: str, reported: str) -> bool:
    """Webhook có báo số tài khoản thì phải trùng tài khoản nhận tiền đã cấu hình (SePay có thể gắn nhiều
    tài khoản). Một bên trống → không so."""
    a, b = re.sub(r"\D", "", configured or ""), re.sub(r"\D", "", reported or "")
    return not a or not b or a == b
