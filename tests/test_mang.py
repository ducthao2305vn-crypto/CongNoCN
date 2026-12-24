"""Kiểm tra dùng chung nhiều máy: máy chủ + máy trạm là 2 tiến trình thật, nói chuyện qua mạng. Dữ liệu giả.
Chạy:  python tests/test_mang.py"""
import http.cookiejar
import json
import os
import platform
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "CongNoCN")
D1, D2 = tempfile.mkdtemp(), tempfile.mkdtemp()
T = date.today().isoformat()


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


HOST, LAN, CLI = port(), port(), port()


def run(d, p):
    env = dict(os.environ, CONGNO_DB=os.path.join(d, "t.db"), PORT=str(p), NO_BROWSER="1", PYTHONUTF8="1")
    x = subprocess.Popen([sys.executable, "app.py"], cwd=SRC, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", p), 0.3).close()
            return x
        except OSError:
            time.sleep(0.1)
    raise SystemExit("app không khởi động")


class NoRedir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


class Br:
    """Trình duyệt tối giản: có cookie, không tự chuyển trang."""
    def __init__(self, p):
        self.u = f"http://127.0.0.1:{p}"
        self.o = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedir,
                                             urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def __call__(self, path, form=None, js=None, method=None, **h):
        data = json.dumps(js).encode() if js is not None else urllib.parse.urlencode(form, True).encode() if form is not None else None
        if js is not None:
            h["Content-Type"] = "application/json"
        try:
            r = self.o.open(urllib.request.Request(self.u + path, data, h, method=method), timeout=60)
        except urllib.error.HTTPError as e:
            r = e
        self.head = r.headers
        return r.status, r.read().decode("utf-8", "replace")

    def login(self, u, pw):
        s, _ = self("/dang-nhap", {"user": u, "pw": pw})
        return s == 302


def dep(b, amt, **k):
    s, t = b("/api/nop-tien", js=dict(dict(dep_date=T, branch_code="BC01", amount=amt, bank="BNU", service="BCCS", note=""), **k))
    return json.loads(t)["results"][0]


procs = []
try:
    procs.append(run(D1, HOST))
    h = Br(HOST)
    h("/lang/vi")
    q = lambda s: sqlite3.connect(os.path.join(D1, "t.db")).execute(s).fetchall()
    # ---- máy chủ: chưa bật thì không có cổng mạng
    assert socket.socket().connect_ex(("127.0.0.1", LAN)) != 0
    for n, r, pw in (("ana", "staff", "matkhau1"), ("boss", "admin", "matkhau2"), ("rui", "staff", "matkhau3")):
        h("/dung-chung/nguoi-dung", {"name": n, "role": r, "pw": pw})
    h("/dung-chung/nguoi-dung", {"name": "yeu", "role": "staff", "pw": "123"})
    h("/dung-chung", {"mode": "host", "port": LAN})
    s, t = h("/dung-chung")
    assert "là máy chủ" in t and "ana" in t and "yeu<" not in t, t[-3000:]
    raw = open(os.path.join(D1, "congnocn_mang.json"), encoding="utf-8").read()
    assert "matkhau" not in raw

    # ---- chưa đăng nhập: không xem / ghi được gì qua cổng mạng
    x = Br(LAN)
    for p in ("/", "/nop-tien", "/sao-luu", "/bao-cao?service=BCCS&export=1", "/dung-chung", "/doi-mat-khau"):
        s, t = x(p)
        assert s == 302 and x.head["Location"] == "/dang-nhap", (p, s)
    assert x("/api/moi")[0] == 401 and x("/api/nop-tien", js={})[0] == 401
    assert q("SELECT COUNT(*) FROM deposits") == [(0,)]
    assert x("/", **{"X-CongNo-Client": "1", "X-Forwarded-For": "127.0.0.1"})[0] == 302
    assert not x.login("ana", "sai") and not x.login("khong", "matkhau1")
    # phiên giả ký bằng khóa cũ nằm trong mã nguồn không dùng được
    sys.path.insert(0, SRC)
    from flask import Flask
    f = Flask("x")
    f.secret_key = "congno-local"
    ck = f.session_interface.get_signing_serializer(f).dumps({"u": "boss", "sv": "x"})
    assert x("/", Cookie="congnocn=" + ck)[0] == 302

    # ---- máy trạm: kết nối bằng trang cài đặt của chính nó
    procs.append(run(D2, CLI))
    c0 = Br(CLI)
    c0("/dung-chung", {"mode": "client", "server": f"127.0.0.1:{port()}"})
    assert json.load(open(os.path.join(D2, "congnocn_mang.json"), encoding="utf-8"))["pc"].get(platform.node(), {}).get("mode", "local") == "local"
    c0("/dung-chung", {"mode": "client", "server": f"127.0.0.1:{LAN}"})
    s, t = c0("/")
    assert s == 302 and c0.head["Location"] == "/dang-nhap"
    assert c0.login("ana", "matkhau1")
    s, t = c0("/nop-tien")
    assert s == 200 and "👤 ana" in t and "Đổi máy chủ" in t
    r = dep(c0, 11)
    assert r["ok"], r
    assert q("SELECT amount FROM deposits") == [(11.0,)] and q("SELECT user FROM oplog ORDER BY id DESC LIMIT 1") == [("ana",)]
    assert sqlite3.connect(os.path.join(D2, "t.db")).execute("SELECT COUNT(*) FROM deposits").fetchone() == (0,)
    s, t = c0("/nhac-no")
    assert s == 200
    d = c0.o.open(c0.u + "/nop-tien/mau")          # tải file Excel qua máy trạm
    assert d.read()[:2] == b"PK" and "attachment" in d.headers["Content-Disposition"]
    assert c0("/logo.png")[0] == 200 and c0("/khong-co")[0] == 404

    # ---- quyền nhân viên / quản lý
    for p in ("/sao-luu", "/dung-chung"):
        assert c0(p)[0] == 302, p
    c0("/khoa-so", {"month": "2020-01"})
    c0("/dung-chung/nguoi-dung", {"name": "hack", "role": "admin", "pw": "1234567"})
    c0("/sao-luu", {"action": "now"})
    assert not q("SELECT * FROM settings WHERE key='lock_to'") and "hack" not in open(os.path.join(D1, "congnocn_mang.json")).read()
    b = Br(LAN)
    assert b.login("boss", "matkhau2") and b("/sao-luu")[0] == 200 and b("/dung-chung")[0] == 200
    assert b("/dung-chung", {"mode": "local"})[0] == 403          # tắt máy chủ: chỉ ngay tại máy chủ
    # trang web lạ gửi lệnh vào
    assert b("/sao-luu", {"action": "now"}, Origin="http://evil.example")[0] == 403
    assert c0("/api/nop-tien", js={}, Origin="http://evil.example")[0] == 403
    assert b("/api/moi?since=0", Origin="http://evil.example")[0] == 200

    # ---- hoàn tác: nhân viên chỉ hoàn tác việc của mình; báo có thay đổi của người khác
    v0 = q("SELECT MAX(id) FROM oplog")[0][0]
    assert json.loads(c0(f"/api/moi?since={v0}")[1]) == {}
    assert dep(b, 22)["ok"]
    assert json.loads(c0(f"/api/moi?since={v0}")[1])["user"] == "boss" and json.loads(b(f"/api/moi?since={v0}")[1]) == {}
    op = q("SELECT MAX(id) FROM oplog")[0][0]
    c0("/hoan-tac", {"op": op})
    assert q("SELECT COUNT(*) FROM deposits") == [(2,)]
    b("/hoan-tac", {"op": op})
    assert q("SELECT COUNT(*) FROM deposits") == [(1,)]

    # ---- lưu cả trang nhưng chỉ sửa 1 ô: không đè thay đổi của máy khác
    con = sqlite3.connect(os.path.join(D1, "t.db"))
    con.executemany("INSERT INTO staff_map(source,staff_code,branch_code,confirmed) VALUES('PAYMENT',?,?,0)", [("S1", "BC01"), ("S2", "BC01"), ("S3", None)])
    con.commit()
    b("/mapping/PAYMENT", {"m__S1": "BC02", "m__S2": "BC01", "m__S3": "", "_chg": "m__S1"})
    c0("/mapping/PAYMENT", {"m__S1": "BC01", "m__S2": "BC03", "m__S3": "", "_chg": "m__S2"})
    assert q("SELECT branch_code, confirmed FROM staff_map WHERE staff_code LIKE 'S_' ORDER BY staff_code") == [("BC02", 1), ("BC03", 1), (None, 0)]

    # ---- nhiều máy ghi cùng lúc
    r = Br(LAN)
    assert r.login("rui", "matkhau3")
    con.execute("INSERT INTO payment_rev(pay_date,contract,subscriber,customer,amount,invoice_no,staff_code) VALUES(?,'C','S','K',100,'INV1','S1')", (T,))
    con.commit()
    ids = [dep(x_, 100, service="PAYMENT", branch_code="BC02", note=str(i), force=1)["row"]["id"] for i, x_ in enumerate((c0, r, b, h))]
    err, n0 = [], q("SELECT COUNT(*) FROM deposits")[0][0]

    def many(br, k):
        try:
            br(f"/api/pay-dep/{ids[k]}", js={"invoices": ["INV1"]})
            for i in range(25):
                o = dep(br, 1000 * (k + 1) + i, note="song song")
                if not o["ok"]:
                    err.append(o)
                if i % 5 == 0 and br("/sao-ke")[0] != 200:
                    err.append("sao-ke")
        except Exception as e:  # noqa: BLE001
            err.append(repr(e))
    th = [threading.Thread(target=many, args=(z, k)) for k, z in enumerate((c0, r, b, h))]
    [t_.start() for t_ in th]
    [t_.join() for t_ in th]
    assert not err, err[:3]
    assert q("SELECT COUNT(*) FROM deposits")[0][0] == n0 + 100
    assert q("SELECT COUNT(*), SUM(amount) FROM pay_match WHERE invoice_no='INV1'") == [(1, 100.0)], q("SELECT * FROM pay_match")
    assert dict(q("SELECT user, COUNT(*) FROM oplog WHERE action LIKE 'Lưu khoản nộp%' GROUP BY user"))["rui"] == 26
    assert q("PRAGMA integrity_check") == [("ok",)]

    # ---- đổi mật khẩu / xóa người dùng: phiên cũ hết hiệu lực
    r2 = Br(LAN)
    assert r2.login("rui", "matkhau3")
    r("/doi-mat-khau", {"old": "matkhau3", "new": "matkhau4", "new2": "matkhau4"})
    assert r("/nop-tien")[0] == 200 and r2("/nop-tien")[0] == 302
    h("/dung-chung/nguoi-dung", {"action": "del", "name": "rui"})
    assert r("/nop-tien")[0] == 302
    y = Br(LAN)
    for _ in range(5):
        y.login("ana", "doan")
    assert not y.login("ana", "matkhau1")           # đoán sai 5 lần: khóa 1 phút

    # ---- tắt máy chủ: máy trạm báo rõ, không ghi vào dữ liệu riêng
    h("/dung-chung", {"mode": "local"})
    o = dep(c0, 77)
    assert not o["ok"] and "Mất kết nối" in o["error"], o
    s, t = c0("/nop-tien")
    assert s == 302 and c0.head["Location"] == "/ket-noi"
    s, t = c0("/ket-noi")
    assert s == 200 and 'class="e"' in t and str(LAN) in t
    h("/dung-chung", {"mode": "host", "port": LAN})
    assert c0("/nop-tien")[0] == 200                 # bật lại: phiên cũ dùng tiếp
    # khởi động lại máy chủ: tự bật cổng mạng, người dùng còn nguyên
    procs[0].kill()
    procs[0].wait()
    procs[0] = run(D1, HOST)
    time.sleep(0.5)
    assert c0("/nop-tien")[0] == 200
    c0("/ket-noi", {"action": "local"})
    assert c0("/dung-chung")[0] == 200 and "Kết nối tới máy chủ" in c0("/dung-chung")[1] or "Connect" in c0("/dung-chung")[1]
    print("OK")
finally:
    for p_ in procs:
        p_.kill()
