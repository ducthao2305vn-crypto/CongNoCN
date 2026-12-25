"""Kiểm tra phân biệt tự gạch / gạch tay, báo cáo thu và gạch nợ, nâng cấp từ bản cũ. Dữ liệu giả.
Chạy:  python tests/test_thugach.py"""
import io
import os
import sqlite3
import sys
import tempfile
from datetime import date

os.environ["CONGNO_DB"] = P = os.path.join(tempfile.mkdtemp(), "t.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "CongNoCN"))
import app as A  # noqa: E402
import db  # noqa: E402
import openpyxl  # noqa: E402
import thugach  # noqa: E402

T = date.today().isoformat()
db.set_setting("lang", "vi")
q = lambda s: sqlite3.connect(P).execute(s).fetchall()
# ---- giả lập dữ liệu bản 1.46 (chưa có cột src): dòng tự gạch nhận ra qua account chờ
con = sqlite3.connect(P)
con.executescript("""DROP TABLE pay_match; CREATE TABLE pay_match(invoice_no TEXT NOT NULL, deposit_id INTEGER NOT NULL, amount REAL NOT NULL, mode TEXT NOT NULL DEFAULT 'new', PRIMARY KEY(invoice_no, deposit_id));
INSERT INTO staff_map(source,staff_code,branch_code,confirmed) VALUES('PAYMENT','U1','BC01',1);""")
for n, acc, a in (("I1", "k1", 60), ("I2", "k2", 30), ("I3", "k3", 25), ("I4", "k4", 40), ("I5", "k5", 15)):
    con.execute("INSERT INTO payment_rev(pay_date,contract,subscriber,customer,amount,invoice_no,staff_code) VALUES(?,?,?,?,?,?,'U1')", (T, "H" + acc, acc, "Khach " + acc, a, n))
con.execute("INSERT INTO deposits(id,dep_date,branch_code,amount,bank,service,reserved) VALUES(1,?,'BC01',100,'BNU','PAYMENT',1)", (T,))
con.execute("INSERT INTO dep_wait VALUES(1,'K1',NULL)")
con.executemany("INSERT INTO pay_match VALUES(?,1,?,'alloc')", [("I1", 60), ("I2", 30)])
con.commit()
con.close()
db.init_db()
db.init_db()
assert q("SELECT invoice_no,src,at FROM pay_match ORDER BY 1") == [("I1", "auto", None), ("I2", "tay", None)]

c = A.app.test_client()


def dep(**k):
    return c.post("/api/nop-tien", json=dict(dict(dep_date=T, branch_code="BC01", bank="BNU", service="PAYMENT", note="", force=1), **k)).get_json()["results"][0]["row"]


a = dep(amount=50, wait="k3; moi")                       # tự gạch 25, chờ 25
assert (a["n_inv"], a["n_auto"]) == (1, 1)
b = dep(amount=70)                                       # gạch tay 40, còn 30
r = c.post(f"/api/pay-dep/{b['id']}", json={"invoices": ["I4"]}).get_json()
assert r["done"][0]["src"] == "tay" and r["done"][0]["at"] and r["done"][0]["by_user"] is not None
c.post("/cuoc-ton/ck", data={"inv": "I5", "branch": "BC01", "dep_date": T, "bank": "BNU"})       # ghi nhận khách CK: gạch tay
dep(amount=99, service="BCCS")
with db.connect() as con:
    ds = thugach.deposits(con, T, T)
    t = thugach.total(ds)
    assert (t["n"], t["amount"], t["auto"], t["tay"], t["wait"], t["rest"]) == (4, 235, 85, 85, 35, 30), t
    for x in ds + thugach.group(ds, "unit") + thugach.group(ds, "dep_date"):
        assert abs(x["amount"] - x["auto"] - x["tay"] - x["wait"] - x["rest"]) < 0.005
    f = lambda **k: [x["invoice_no"] for x in thugach.invoices(con, T, T, **k)]
    assert f(src="auto") == ["I1", "I3"] and f(src="tay") == ["I2", "I4", "I5"] and f(q="khach k4") == ["I4"]
    assert f(by="at") == ["I3", "I4", "I5"] and f(unit="BC02") == [] and thugach.deposits(con, T, T, "BC02") == []
for u, s in (("", "235.00"), ("?view=day", "85.00"), ("?view=dep", "chờ HĐ: k3, moi"), ("?view=inv&src=auto", "Tự động")):
    h = c.get("/thu-gach-no" + u)
    assert h.status_code == 200 and s in h.get_data(as_text=True), u
assert "(tự gạch)" in c.get("/cuoc-ton?branch=BC01&paid=1").get_data(as_text=True)
assert "Gạch tay" in c.get("/api/lien-ket?v=I4").get_json().__repr__()
for lg in ("en", "vi"):
    c.get("/lang/" + lg)
    wb = openpyxl.load_workbook(io.BytesIO(c.get("/thu-gach-no?xlsx=1").data))
    assert len(wb.sheetnames) == 4 and [wb.worksheets[0].cell(5, k).value for k in (4, 5, 7, 9, 10)] == [235, 85, 85, 35, 30], wb.sheetnames
    assert wb.worksheets[3].max_row == 3 + 5
assert openpyxl.load_workbook(io.BytesIO(c.get("/nop-tien/mau").data)).worksheets[0]["A3"].value == "Ngày nộp"
# hoàn tác giữ nguyên thông tin cách gạch
c.delete(f"/api/pay-dep/{b['id']}/I4")
c.post("/hoan-tac", data={"op": q("SELECT MAX(id) FROM oplog")[0][0]})
assert q("SELECT src, at IS NOT NULL FROM pay_match WHERE invoice_no='I4'") == [("tay", 1)]
print("OK")
