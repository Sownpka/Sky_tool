"""
Google giả cho test đăng nhập (google_auth.py): không gọi mạng ra ngoài.

    make_google(tmp)         GoogleAuth đọc cấu hình tạm, "Google" đổi code → {sub: "g-<code>", email: "<code>@gmail.com"}
    browser(url, who)        thay webbrowser.open: đi theo chuyển hướng như trình duyệt, chọn tài khoản Google `who`
    sign_up(client, url, name)   đăng nhập Google lần đầu + tạo tài khoản `name` (Google = name)
    sign_in(client, url, who)    đăng nhập Google đã gắn tài khoản
"""

import json
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import google_auth

AUTH_URL = "https://google.test/o/oauth2/v2/auth"


def fake_exchange(_cfg, code):
    return {"sub": "g-" + code, "email": code + "@gmail.com"}


def make_google(tmp, configured: bool = True) -> google_auth.GoogleAuth:
    path = Path(tmp) / "google_oauth.json"
    if configured:
        path.write_text(json.dumps({"client_id": "cid.apps.googleusercontent.com", "client_secret": "secret",
                                    "redirect_uri": "http://127.0.0.1/auth/google/callback"}), encoding="utf-8")
    return google_auth.GoogleAuth(path, exchange=fake_exchange, auth_url=AUTH_URL)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kw):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def location(url: str) -> str:
    """GET url, trả header Location của phản hồi 302."""
    try:
        _opener.open(url, timeout=5)
    except urllib.error.HTTPError as exc:
        if exc.code in (301, 302):
            return exc.headers["Location"]
        raise
    raise AssertionError(f"{url} không chuyển hướng")


def google_round(base: str, start_url: str, who: str = "", error: str = "") -> str:
    """Từ URL start → qua "Google" → URL máy chủ trả về (web: /#/login?…, app: http://127.0.0.1:<cổng>/callback?…)."""
    to_google = location(start_url)
    if not to_google.startswith(AUTH_URL):
        return to_google  # lỗi trước khi sang Google (vd chưa cấu hình)
    state = parse_qs(urlsplit(to_google).query)["state"][0]
    params = {"state": state, **({"error": error} if error else {"code": who})}
    return location(base + "/auth/google/callback?" + urlencode(params))


def browser(base: str, who: str = "", error: str = ""):
    def open_browser(url: str) -> bool:
        back = google_round(base, url, who, error)
        if back.startswith("http://127.0.0.1:"):
            urllib.request.urlopen(back, timeout=5).read()  # trình duyệt về cổng tạm của app
        return True
    return open_browser


def sign_up(client, base: str, username: str, who: str | None = None) -> None:
    link = client.google_sign_in(open_browser=browser(base, who or username), timeout=10)
    assert link is not None, "Google này đã gắn tài khoản"
    client.google_register(link["link"], username)


def sign_in(client, base: str, who: str) -> None:
    assert client.google_sign_in(open_browser=browser(base, who), timeout=10) is None
