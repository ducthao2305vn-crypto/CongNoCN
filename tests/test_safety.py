"""Kiểm tra: số tiền, chặn sửa sai, hoàn tác mọi thao tác, khóa sổ, HĐ hủy, sao lưu/khôi phục. Dữ liệu giả.
Chạy:  python tests/test_safety.py"""
import io
import os
import re
import sqlite3
import sys
import tempfile
from datetime import date, timedelta

D = tempfile.mkdtemp()
os.environ["CONGNO_DB"] = os.path.join(D, "t.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "CongNoCN"))
import app as A  # noqa: E402
import db  # noqa: E402
import ledger  # noqa: E402
import safety  # noqa: E402

c = A.app.test_client()
db.set_setting("lang", "vi")
T = date.today()
iso = lambda n: (T - timedelta(days=n)).isoformat()
SK = {"oplog", "undo_log", "remind_log", "sqlite_sequence"}


def dump():
    con = sqlite3.connect(db.DB_PATH)
    ts = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'") if r[0] not in SK]
    return {t: sorted(map(repr, con.execute(f"SELECT * FROM {t} WHERE " + ("key<>'backup_err'" if t == "settings" else "1")))) for t in ts}


def last():
    with db.connect() as con:
        r = safety.last_op(con)
        return r["id"] if r else None


def undo():
    return c.post("/hoan-tac", data={"op": last()})


def dep(**k):
    it = dict(dep_date=iso(1), dep_time="", branch_code="BC01", amount=5, bank="BNU", service="BCCS", note="")
    it.update(k)
    return c.post("/api/nop-tien", json=it).json["results"][0]


# ---- số tiền
for s, v in {"1,234": 1234, "1.234": 1234, "1.250": 1250, "1,234.5": 1234.5, "1.234,50": 1234.5, "1234,5": 1234.5, "12,5": 12.5, "0.5": .5,
             ".5": .5, "1.234.567": 1234567, "-1.250": -1250, "1250": 1250, "$1,250.00": 1250, 12.345: 12.35 if round(12.345, 2) == 12.35 else 12.35 - .01, "12.5000": 12.5}.items():
    assert abs(A._parse_amount(s) - v) < 1e-9, (s, A._parse_amount(s))
for s in ("1,234,5", "0.125", "abc", "1.2.3", "", "1,25,000"):
    try:
        A._parse_amount(s)
    except ValueError:
        continue
    raise AssertionError(s)

# ---- nhập tay: trùng, ngày
assert dep()["ok"]
r = dep()
assert not r["ok"] and r["ask"] and "TRÙNG" in r["error"], r
assert dep(force=1)["ok"]
assert not dep(dep_date="2062-01-01")["ok"]
assert dep(dep_date=iso(90))["ask"]
i = dep(amount="1.250")["row"]["id"]
assert dep(id=i, amount=1250, note="x")["ok"]        # chỉ sửa ghi chú: không hỏi trùng

# ---- HĐ Payment
with db.connect() as con:
    con.execute("INSERT INTO staff_map(source,staff_code,branch_code,confirmed) VALUES('PAYMENT','U1','BC01',1)")
    for n, a in (("I1", 100), ("I2", 60)):
        con.execute("INSERT INTO payment_rev(pay_date,amount,invoice_no,staff_code,subscriber,contract) VALUES(?,?,?,?,?,?)", (iso(3), a, n, "U1", "s" + n, "c" + n))
d = dep(service="PAYMENT", amount=160)["row"]["id"]
assert len(c.post(f"/api/pay-dep/{d}", json={"invoices": ["I1", "I2"]}).json["done"]) == 2
assert "đã gạch" in dep(id=d, service="PAYMENT", amount=1)["error"]
assert "bỏ gạch" in dep(id=d, service="PAYMENT", amount=160, branch_code="BC02")["error"]

# ---- hoàn tác: sau mỗi thao tác, hoàn tác phải trả dữ liệu về đúng như cũ
OPS = [
    lambda: dep(amount=77), lambda: dep(id=i, amount=99), lambda: c.delete(f"/api/nop-tien/{d}"),
    lambda: c.delete(f"/api/pay-dep/{d}/I1"), lambda: c.post(f"/api/pay-dep/{d}/note", json={"note": "it's \"ghi chú\"\nxuống dòng"}),
    lambda: c.post("/cuoc-ton/bo-ck", data={"inv": "I1"}),
    lambda: c.post("/nap-doanh-thu/xoa-khoang", data={"kind": "ALL", "d1": iso(30), "d2": iso(0)}),
    lambda: c.post("/chi-nhanh", data={"action": "opening", "service": "BCCS", "branch_code": "BC01", "as_of": iso(40), "amount": "1.234,50"}),
    lambda: c.post("/chi-nhanh", data={"action": "dep_toggle", "service": "BCCS", "code": "BC03"}),
    lambda: c.post("/ngay-le", data={"action": "cutoff", "cutoff": "11:00"}),
    lambda: c.post("/mapping/PAYMENT", data={"m__U1": "BC02"}),
    lambda: c.post("/khoa-so", data={"month": (T.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")}),
]
for k, op in enumerate(OPS):
    a, l0 = dump(), last()
    op()
    b, l1 = dump(), last()
    assert a != b and l1 != l0, f"thao tác {k} không ghi gì / không có nhật ký"
    undo()
    z = dump()
    assert z == a, (k, {t: (set(a[t]) ^ set(z[t])) for t in a if a[t] != z[t]})
for op in OPS[:5]:                                   # hoàn tác nhiều bước liên tiếp
    op()
while last():
    undo()
assert not dump()["deposits"] and not dump()["pay_match"]
assert "gần nhất" in c.post("/hoan-tac", data={"op": 1}, follow_redirects=True).get_data(as_text=True)

# ---- HĐ hủy / giảm tiền còn giữ tiền
d = dep(service="PAYMENT", amount=160)["row"]["id"]
c.post(f"/api/pay-dep/{d}", json={"invoices": ["I1", "I2"]})
with db.connect() as con:
    con.execute("DELETE FROM payment_rev WHERE invoice_no='I1'")
    con.execute("UPDATE payment_rev SET amount=40 WHERE invoice_no='I2'")
    ov = ledger.pay_over(con)
assert sorted((x["invoice_no"], x["kind"], x["excess"]) for x in ov) == [("I1", "GONE", 100), ("I2", "LESS", 20)], ov
assert c.get("/hd-huy").status_code == 200
c.post("/hd-huy", data={"k": [f"{d}|I1", f"{d}|I2"]})
assert abs(c.get(f"/api/pay-dep/{d}").json["dep"]["remain"] - 120) < 1e-6
with db.connect() as con:
    assert not ledger.pay_over(con)

# ---- khóa sổ
end = (T.replace(day=1) - timedelta(days=1))
assert dep(dep_date=end.isoformat(), amount=11, force=1)["ok"]
with db.connect() as con:
    old = con.execute("SELECT id FROM deposits WHERE dep_date=?", (end.isoformat(),)).fetchone()[0]
c.post("/khoa-so", data={"month": end.strftime("%Y-%m")})
a = dump()
assert "khóa sổ" in str(dep(dep_date=end.isoformat(), amount=12, force=1))
assert "khóa sổ" in str(dep(id=old, dep_date=T.isoformat(), amount=11, force=1))
assert "khóa sổ" in c.delete(f"/api/nop-tien/{old}").get_data(as_text=True)
c.post("/nap-doanh-thu/xoa-khoang", data={"kind": "PAYMENT", "d1": "2000-01-01", "d2": end.isoformat()})
assert dump() == a
assert dep(id=old, dep_date=end.isoformat(), amount=11, note="chỉ ghi chú", force=1)["ok"]
c.post("/khoa-so", data={"month": T.strftime("%Y-%m")})
with db.connect() as con:
    assert safety.lock_to(con) == end.isoformat()       # không khóa được tháng đang chạy
c.post("/khoa-so", data={"action": "unlock"})
assert dep(dep_date=end.isoformat(), amount=12, force=1)["ok"]

# ---- sao lưu / khôi phục
name = safety.backup("tay")
a = dump()
c.post("/nap-doanh-thu/xoa-khoang", data={"kind": "ALL", "d1": "2000-01-01", "d2": T.isoformat()})
c.delete(f"/api/nop-tien/{old}")
assert dump() != a
c.post("/sao-luu", data={"action": "restore", "name": name})
assert dump() == a
c.post("/sao-luu", data={"action": "restore_file", "file": (io.BytesIO(b"rac" * 999), "x.db")}, content_type="multipart/form-data")
c.post("/sao-luu", data={"action": "restore", "name": "../../t.db"})
assert dump() == a
assert c.get("/sao-luu/tai/" + name).data[:2] == b"PK"
d2 = os.path.join(D, "usb")
os.mkdir(d2)
c.post("/sao-luu", data={"action": "dir2", "dir2": d2})
assert len(os.listdir(d2)) == 1
for _ in range(3):
    c.post("/sao-luu", data={"action": "dir2", "dir2": os.path.join(D, "khong-co")})
assert db.get_setting("backup_dir2") == d2
assert {b["kind"] for b in safety.list_backups()} == {"ngay", "truoc", "tay"}

# ---- phiếu đã nhắc: không lẫn vào nhật ký hoàn tác
l0 = last()
c.post("/api/da-nhac", json={"kind": "BCCS", "units": ["BC01"], "channel": "WhatsApp"})
assert last() == l0 and A._reminded("BCCS", "BC01")["today"]
print("OK")
