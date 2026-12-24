"""Dùng chung nhiều máy trong mạng nội bộ.

Mỗi máy ở 1 trong 3 chế độ (lưu ở congnocn_mang.json cạnh file dữ liệu, riêng từng máy):
- local : chỉ dùng trên máy này (mặc định, như trước).
- host  : máy chủ. Cửa sổ trên máy vẫn dùng như cũ; mở thêm cổng cho máy khác vào, bắt buộc đăng nhập.
- client: máy trạm. App trên máy chỉ chuyển tiếp sang máy chủ, không dùng dữ liệu tại chỗ.
Máy trạm đi qua cổng 127.0.0.1 của chính nó nên trình duyệt coi là an toàn (copy ảnh vẫn chạy).
"""
import http.client
import json
import os
import platform
import re
import secrets
import socket
import sys
import threading
import time
from urllib.parse import quote, urlsplit

PORT = 5080
APP_ID = "congnocn"
_lock = threading.RLock()
WRITE = threading.RLock()          # mỗi lúc chỉ 1 thao tác ghi: hai máy không gạch trùng cùng 1 hóa đơn


# ------------------------------------------------------------------ cấu hình
def _path():
    import db
    return os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), "congnocn_mang.json")


def load():
    try:
        with open(_path(), encoding="utf-8") as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    c.setdefault("users", {})
    c.setdefault("pc", {})
    return c


def _save(c):
    p = _path()
    tmp = p + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def pc():
    """Cấu hình của riêng máy này (thư mục dữ liệu có thể nằm trên ổ mạng nhiều máy cùng mở)."""
    x = load()["pc"].get(platform.node(), {})
    return {"mode": x.get("mode", "local"), "port": x.get("port", PORT), "server": x.get("server", "")}


def set_pc(**kw):
    with _lock:
        c = load()
        c["pc"].setdefault(platform.node(), {}).update(kw)
        _save(c)


def secret():
    """Khóa ký phiên đăng nhập: ngẫu nhiên cho từng nơi cài, không để cố định trong mã nguồn."""
    with _lock:
        c = load()
        if not c.get("secret"):
            c["secret"] = secrets.token_hex(32)
            _save(c)
        return c["secret"]


# ------------------------------------------------------------------ người dùng
ROLES = {"admin": "Quản lý", "staff": "Nhân viên"}


def users():
    return [{"name": k, "role": v["role"]} for k, v in sorted(load()["users"].items())]


def _check_pw(pw):
    if len(pw or "") < 6:
        raise ValueError("Mật khẩu phải có ít nhất 6 ký tự")


def save_user(name, role, pw):
    from werkzeug.security import generate_password_hash
    name = (name or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{2,30}", name):
        raise ValueError("Tên đăng nhập chỉ gồm chữ không dấu, số, dấu . _ - (2–30 ký tự)")
    with _lock:
        c = load()
        u = c["users"].get(name)
        if not u or pw:
            _check_pw(pw)
            u = dict(u or {}, pw=generate_password_hash(pw, method="pbkdf2:sha256"), sv=secrets.token_hex(8))
        u["role"] = role if role in ROLES else "staff"
        c["users"][name] = u
        _save(c)
    return name


def delete_user(name):
    with _lock:
        c = load()
        c["users"].pop(name, None)
        _save(c)


_DUMMY = [None]
_fails = {}            # ip -> [số lần sai, khóa đến lúc]


def login(name, pw, ip):
    """Trả về (tên, dấu phiên) hoặc báo lỗi. Sai 5 lần thì chờ 1 phút."""
    from werkzeug.security import check_password_hash, generate_password_hash
    n, until = _fails.get(ip, (0, 0))
    if until > time.time():
        raise ValueError("Sai mật khẩu quá nhiều lần, hãy chờ 1 phút rồi thử lại")
    name = (name or "").strip().lower()
    u = load()["users"].get(name)
    if not _DUMMY[0]:
        _DUMMY[0] = generate_password_hash("x", method="pbkdf2:sha256")
    if not check_password_hash(u["pw"] if u else _DUMMY[0], pw or "") or not u:
        n += 1
        _fails[ip] = (0, time.time() + 60) if n >= 5 else (n, 0)
        raise ValueError("Sai tên đăng nhập hoặc mật khẩu")
    _fails.pop(ip, None)
    return name, u["sv"]


def session_user(name, sv):
    """Người dùng của phiên: None nếu đã bị xóa hoặc đã đổi mật khẩu."""
    u = load()["users"].get(name or "")
    return {"name": name, "role": u["role"]} if u and sv and u["sv"] == sv else None


# ------------------------------------------------------------------ máy chủ
_srv = {"server": None, "err": ""}


def _lan_wsgi(app):
    def f(environ, start_response):
        environ["congnocn.lan"] = True          # app bắt buộc đăng nhập với mọi yêu cầu qua cổng này
        return app(environ, start_response)
    return f



def make_server(host, port, wsgi):
    from werkzeug.serving import WSGIRequestHandler, make_server as mk

    class H(WSGIRequestHandler):
        def log_request(self, *a, **k):
            pass
    return mk(host, port, wsgi, threaded=True, request_handler=H)


def _port_busy(port):
    # Windows cho phép 2 chương trình cùng mở 1 cổng (SO_REUSEADDR) → phải thử kết nối trước
    try:
        socket.create_connection(("127.0.0.1", port), 0.5).close()
        return True
    except OSError:
        return False


def start_host(app, port):
    stop_host()
    try:
        if _port_busy(port):
            raise OSError("đang có chương trình khác dùng cổng này")
        try:
            s = make_server("0.0.0.0", port, _lan_wsgi(app))
        except SystemExit:                       # werkzeug thoát chương trình khi cổng bận
            raise OSError("đang có chương trình khác dùng cổng này") from None
        threading.Thread(target=s.serve_forever, daemon=True).start()
        _srv.update(server=s, err="")
    except OSError as e:
        _srv["err"] = f"Không mở được cổng {port}: {e}"
    return not _srv["err"]


def stop_host():
    s, _srv["server"] = _srv["server"], None
    _srv["err"] = ""
    if s:
        s.shutdown()
        s.server_close()


def host_status():
    return {"on": bool(_srv["server"]), "err": _srv["err"]}


def addresses(port):
    """Địa chỉ để máy khác gõ vào."""
    ips = []
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))         # không gửi gì, chỉ hỏi hệ điều hành dùng card mạng nào
        ips.append(s.getsockname()[0])
    except OSError:
        pass
    finally:
        s.close()
    try:
        ips += [x[4][0] for x in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    out = []
    for ip in ips:
        if not ip.startswith("127.") and f"{ip}:{port}" not in out:
            out.append(f"{ip}:{port}")
    return out


def on_network_drive():
    """Dữ liệu nằm trên ổ mạng: nhiều máy cùng mở 1 file SQLite qua mạng có thể làm hỏng file."""
    import db
    p = os.path.abspath(db.DB_PATH)
    if sys.platform != "win32":
        return False
    if p.startswith("\\\\"):
        return True
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(os.path.splitdrive(p)[0] + "\\") == 4


# ------------------------------------------------------------------ máy trạm
def parse_server(s):
    """'192.168.1.10', 'MAY-KE-TOAN:5080', 'http://…/' → (host, port)."""
    s = (s or "").strip()
    u = urlsplit(s if "://" in s else "http://" + s)
    try:
        host, port = u.hostname, u.port or PORT
    except ValueError:
        host = None
    if not host or not re.fullmatch(r"[A-Za-z0-9._-]+", host):
        raise ValueError("Địa chỉ máy chủ không hợp lệ. VD: 192.168.1.10:5080")
    return host, port


def ping(server):
    """Kiểm tra máy chủ. Trả về '' nếu dùng được, ngược lại là lý do."""
    try:
        host, port = parse_server(server)
        c = http.client.HTTPConnection(host, port, timeout=4)
        try:
            c.request("GET", "/ping")
            r = c.getresponse()
            ok = r.status == 200 and json.loads(r.read(2000)).get("app") == APP_ID
        finally:
            c.close()
        return "" if ok else "Địa chỉ này không phải máy chủ CongNoCN"
    except (OSError, http.client.HTTPException):
        return "Không kết nối được máy chủ"
    except ValueError as e:
        return str(e) if "Địa chỉ" in str(e) else "Địa chỉ này không phải máy chủ CongNoCN"
    except AttributeError:
        return "Địa chỉ này không phải máy chủ CongNoCN"


_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade",
        "host", "content-length", "origin", "date", "server"}


def same_origin(environ):
    """Yêu cầu ghi phải đến từ chính trang của app (chặn trang web lạ gửi lệnh vào cổng nội bộ)."""
    if environ["REQUEST_METHOD"] in ("GET", "HEAD", "OPTIONS"):
        return True
    o = environ.get("HTTP_ORIGIN")
    return not o or urlsplit(o).netloc == environ.get("HTTP_HOST")


def _proxy(environ, start_response, server):
    path = environ.get("PATH_INFO", "/")
    api = path.startswith("/api/") or environ["REQUEST_METHOD"] != "GET"
    if not same_origin(environ):
        start_response("403 Forbidden", [("Content-Type", "text/plain")])
        return [b"forbidden"]
    n = int(environ.get("CONTENT_LENGTH") or 0)
    body = environ["wsgi.input"].read(n) if n else None
    head = {"X-CongNo-Client": "1"}
    for k, v in environ.items():
        if k.startswith("HTTP_"):
            h = k[5:].replace("_", "-").lower()
            if h not in _HOP and h != "x-congno-client":
                head[h] = v
    if environ.get("CONTENT_TYPE"):
        head["Content-Type"] = environ["CONTENT_TYPE"]
    url = quote(path.encode("latin-1"), safe="/:@!$&'()*+,;=~-._") + ("?" + environ["QUERY_STRING"] if environ.get("QUERY_STRING") else "")
    sent = False
    try:
        host, port = parse_server(server)
        c = http.client.HTTPConnection(host, port, timeout=5)
        try:
            c.connect()
            c.sock.settimeout(300)               # nạp file lớn có thể lâu
            sent = True
            c.request(environ["REQUEST_METHOD"], url, body, head)
            r = c.getresponse()
            data = r.read()
        finally:
            c.close()
    except (OSError, ValueError, http.client.HTTPException):
        if not api:
            start_response("302 Found", [("Location", "/ket-noi")])
            return [b""]
        msg = "Mất kết nối máy chủ." + (" Có thể đã lưu hoặc chưa: tải lại trang để kiểm tra trước khi nhập lại."
                                        if sent else " Chưa lưu gì.")
        if path.startswith("/api/"):
            out = json.dumps({"ok": False, "error": msg, "results": [{"ok": False, "error": msg, "row": None}]}, ensure_ascii=False)
            start_response("200 OK", [("Content-Type", "application/json; charset=utf-8")])
        else:
            out = f"<!doctype html><meta charset=utf-8><p style='font-family:sans-serif'>{msg} <a href='/'>Tải lại</a></p>"
            start_response("503 Service Unavailable", [("Content-Type", "text/html; charset=utf-8")])
        return [out.encode()]
    hs = [(k, v) for k, v in r.getheaders() if k.lower() not in _HOP] + [("Content-Length", str(len(data)))]
    start_response(f"{r.status} {r.reason}", hs)
    return [data]


def local_wsgi(app):
    """Cổng của cửa sổ app trên máy này: máy trạm thì chuyển tiếp sang máy chủ, trừ trang kết nối."""
    def f(environ, start_response):
        p = pc()
        path = environ.get("PATH_INFO", "/")
        if p["mode"] == "client" and path.split("/")[1] not in ("ket-noi", "logo.png"):
            return _proxy(environ, start_response, p["server"])
        return app(environ, start_response)
    return f
