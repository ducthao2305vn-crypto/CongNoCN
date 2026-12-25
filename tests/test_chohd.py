"""Kiểm tra khách Payment nộp trước, có hóa đơn sau: ghi account → nạp file → tự gạch. Dữ liệu giả.
Chạy:  python tests/test_chohd.py"""
import os
import re
import sqlite3
import sys
import tempfile
from datetime import date, timedelta

os.environ["CONGNO_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "CongNoCN"))
import app as A  # noqa: E402
import chohd  # noqa: E402
import db  # noqa: E402
import importers  # noqa: E402
import ledger  # noqa: E402

c = A.app.test_client()
db.set_setting("lang", "vi")
T = date.today()
iso = lambda n: (T - timedelta(days=n)).isoformat()
q = lambda s, *a: sqlite3.connect(db.DB_PATH).execute(s, a).fetchall()
P = A._parse_amount

# ---- đọc ô account
assert chohd.parse("dil0049", P) == [("dil0049", None)]
assert chohd.parse("a1; b2=50, 06_x\nc3 = 1,250.50", P) == [("a1", None), ("b2", 50.0), ("06_x", None), ("c3", 1250.5)]
assert chohd.parse("a=50,06_x", P) == [("a", 50.0), ("06_x", None)] and chohd.parse(" ; ", P) == []
for bad in ("a;A", "=5", "a=0", "a=x"):
    try:
        chohd.parse(bad, P)
        raise SystemExit("phải báo lỗi: " + bad)
    except ValueError:
        pass


def dep(**k):
    r = c.post("/api/nop-tien", json=dict(dict(dep_date=iso(5), branch_code="BC01", bank="BNU", service="PAYMENT", note="", force=1), **k)).get_json()
    return r["results"][0]


def wait(i, w):
    return c.post(f"/api/pay-dep/{i}/cho-hd", json={"wait": w}).get_json()


INV = []
importers.parse_payment = lambda path: {"from": iso(30), "to": iso(0), "items": [dict(x) for x in INV], "total": sum(x["amount"] for x in INV), "checks": []}


def inv(no, acc, amt, staff="U1", day=1, contract=None):
    INV.append(dict(pay_date=iso(day), contract=contract or "HD" + acc, subscriber=acc, customer="K " + acc, address="", amount=amt, invoice_no=no,
                    staff_code=staff, staff_name=staff, service="FTTH", bc_name=""))


def load():
    with A.app.test_request_context("/nap-doanh-thu/nap-tat-ca", method="POST"):
        A.gate()
        A.op_start()
        r = A._import_one("PAYMENT", "x", "x.xls")
        A.op_finish(A.app.make_response("ok"))
        A.ungate()
    assert r["ok"], r
    return " | ".join(r["checks"])


m = lambda: q("SELECT deposit_id, invoice_no, amount FROM pay_match ORDER BY invoice_no, deposit_id")
with db.connect() as con:
    con.executemany("INSERT INTO staff_map(source,staff_code,branch_code,confirmed) VALUES('PAYMENT',?,?,1)", [("U1", "BC01"), ("U2", "BC02")])

# ---- nộp trước, chưa có HĐ: tiền được giữ, không trừ vào hóa đơn khác của chi nhánh
inv("I0", "cu01", 30, day=20)
load()
a = dep(amount=100, wait="Moi01")
assert a["ok"] and a["row"]["wait"] == "Moi01", a
a = a["row"]["id"]
with db.connect() as con:
    rows, _ = ledger.payment_alloc(con, "BC01", iso(0))
    assert [r["left"] for r in rows] == [30] and [w["status"] for w in chohd.waiting(con)] == ["WAIT"]
assert not m() and "Moi01" in c.get("/cho-hoa-don").get_data(as_text=True)
assert "lớn hơn số tiền nộp" in dep(amount=10, wait="x=20")["error"]

# ---- vài ngày sau có HĐ: tự gạch, không phân biệt hoa thường; nạp lại không gạch đôi
inv("I1", "MOI01", 60)
assert "Tự gạch 1 hóa đơn – 60.00" in load() and m() == [(a, "I1", 60.0)]
assert "Tự gạch" not in load() and m() == [(a, "I1", 60.0)]
# tháng sau có HĐ lớn hơn số còn lại (40): không gạch 1 phần, báo để xem
inv("I2", "moi01", 45, day=0)
t = load()
assert "Tự gạch" not in t and "không tự gạch được" in t and len(m()) == 1
assert "Hóa đơn lớn hơn" in c.get("/cho-hoa-don").get_data(as_text=True) and "/cho-hoa-don" in c.get("/").get_data(as_text=True)
INV.pop()
inv("I2", "moi01", 40, day=0)
load()
assert m() == [(a, "I1", 60.0), (a, "I2", 40.0)]
with db.connect() as con:
    assert not chohd.waiting(con)

# ---- hoàn tác lần nạp: phần tự gạch cũng trả lại
snap = m()
b = dep(amount=50, wait="moi02")["row"]["id"]
inv("I3", "moi02", 50)
load()
assert len(m()) == 3
c.post("/hoan-tac", data={"op": q("SELECT MAX(id) FROM oplog")[0][0]})
assert m() == snap and not q("SELECT 1 FROM payment_rev WHERE invoice_no='I3'") and q("SELECT account FROM dep_wait WHERE deposit_id=?", b) == [("moi02",)]
load()
assert (b, "I3", 50.0) in m()

# ---- bỏ gạch tay: app không tự gạch lại
r = c.delete(f"/api/pay-dep/{b}/I3").get_json()
assert "moi02" in r["msg"] and r["dep"]["wait"] == ""
load()
assert (b, "I3", 50.0) not in m()
# ghi lại account khi HĐ đã có sẵn: gạch luôn
assert "gạch luôn 1" in wait(b, "moi02")["msg"] and (b, "I3", 50.0) in m()

# ---- nhiều account có giới hạn tiền; tìm theo số hợp đồng; HĐ ở chi nhánh khác
d = dep(amount=100, wait="k1=30; k2; 00012/BC01/2026")["row"]["id"]
inv("K1", "k1", 35)
inv("K2", "k2", 20)
inv("K3", "zz", 25, contract="00012/BC01/2026")
load()
assert [x[1:] for x in m() if x[0] == d] == [("K2", 20.0), ("K3", 25.0)]
e = dep(amount=10, wait="khac")["row"]["id"]
inv("X1", "khac", 10, staff="U2")
load()
assert "chi nhánh khác" in c.get("/cho-hoa-don").get_data(as_text=True)
c.post("/mapping/PAYMENT", data={"m__U2": "BC01"})          # sửa mapping: gạch luôn
assert (e, "X1", 10.0) in m()
# 2 khoản nộp cùng account: khoản cũ trước, không gạch quá giá trị HĐ
f1, f2 = dep(amount=50, wait="hai", dep_date=iso(4))["row"]["id"], dep(amount=50, wait="hai", dep_date=iso(6))["row"]["id"]
inv("H1", "hai", 50)
load()
assert [x for x in m() if x[1] == "H1"] == [(f2, "H1", 50.0)]

# ---- sửa / xóa khoản nộp, nhập nhiều dòng
r = dep(id=f1, amount=50, wait="ba", dep_date=iso(4))
assert r["row"]["wait"] == "ba"
assert dep(id=f1, amount=55, dep_date=iso(4))["row"]["wait"] == "ba"             # không gửi ô account: giữ nguyên
dep(id=f1, amount=55, dep_date=iso(4), service="BCCS")
assert not q("SELECT 1 FROM dep_wait WHERE deposit_id=?", f1)
g = dep(amount=5, wait="xoa")["row"]["id"]
c.delete(f"/api/nop-tien/{g}")
assert not q("SELECT 1 FROM dep_wait WHERE deposit_id=?", g)
assert dep(amount=7, wait="nn", _bulk=1)["row"]["wait"] == "nn"
import io  # noqa: E402
csv = f"Ngày nộp;Giờ nộp;Đơn vị (mã ERP);Số tiền;Ngân hàng;Dịch vụ;Ghi chú;Account chờ HĐ\n{iso(2)};;BC01;8;BNU;PAYMENT;gc;tufile\n{iso(2)};;BC01;9;BNU;BCCS;gc;\n"
c.post("/nop-tien/import", data={"file": (io.BytesIO(csv.encode()), "a.csv")}, content_type="multipart/form-data")
assert q("SELECT d.amount, w.account, d.note FROM dep_wait w JOIN deposits d ON d.id=w.deposit_id WHERE w.account='tufile'") == [(8.0, "tufile", "gc")]
assert q("SELECT COUNT(*) FROM deposits WHERE amount=9") == [(1,)]
assert not q("SELECT invoice_no FROM pay_match GROUP BY invoice_no HAVING SUM(amount)>(SELECT amount FROM payment_rev p WHERE p.invoice_no=pay_match.invoice_no)+0.01")
print("OK")
