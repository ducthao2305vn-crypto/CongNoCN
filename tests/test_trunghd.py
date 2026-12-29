"""Hóa đơn Payment nghi xuất trùng: xếp loại, ghi kết quả, hoàn tác, HĐ mới, hủy.  Chạy: python tests/test_trunghd.py"""
import io
import os
import sys
import tempfile
from datetime import date

os.environ["CONGNO_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "CongNoCN"))
import app as A  # noqa: E402
import db  # noqa: E402
import importers  # noqa: E402
import openpyxl  # noqa: E402
import trunghd  # noqa: E402

c = A.app.test_client()
c.get("/lang/vi")
Y = date.today().year - 1
RNG = {"d1": f"{Y}-01-01", "d2": f"{Y}-12-31"}
F = []


def inv(no, sub, day, amt, staff="NV1", service="FTTH"):
    F.append({"pay_date": f"{Y}-{day}", "contract": "HD-" + sub, "subscriber": sub, "customer": "KH " + sub, "address": "", "amount": float(amt),
              "invoice_no": no, "staff_code": staff, "staff_name": "Ten " + staff, "service": service, "bc_name": "", "branch_name": ""})


def load():
    importers.parse_payment = lambda p: {"from": f"{Y}-01-01", "to": f"{Y}-12-31", "items": list(F), "total": 0, "checks": [], "ok": True}
    with db.connect() as con:
        return importers.import_payment(con, "x", "p.xls")["checks"]


def G():
    with db.connect() as con:
        return {g["sub"].lower(): g for g in trunghd.groups(con, RNG["d1"], RNG["d2"])}


inv("A1", "hai", "03-10", 50); inv("A2", "HAI", "03-12", 50, "NV2")                    # 2 NV, account viết hoa/thường
inv("B1", "gan", "04-05", 60); inv("B2", "gan", "04-05", 60); inv("B3", "gan", "04-06", 60)
inv("C1", "xa", "05-02", 30); inv("C2", "xa", "05-28", 30, "NV2")
inv("D1", "khac", "06-01", 30); inv("D2", "khac", "06-02", 45)
inv("E1", "qua", "06-29", 70); inv("E2", "qua", "07-02", 70)
inv("F1", "deu", "01-15", 20); inv("F2", "deu", "02-15", 20); inv("F3", "deu", "03-15", 20)    # mỗi tháng 1 HĐ: không nghi
inv("G1", "", "03-10", 50); inv("G2", "", "03-10", 50)                                        # thiếu account: không gộp bừa
ck = load()
g = G()
assert {k: v["type"] for k, v in g.items()} == {"hai": "HAI_NV", "gan": "GAN", "xa": "XA", "khac": "KHAC_TIEN", "qua": "QUA_THANG"}, g
assert {k: v["extra"] for k, v in g.items()} == {"hai": 50, "gan": 120, "xa": 30, "khac": 0, "qua": 70}
assert (g["gan"]["n_acc"], g["gan"]["span"]) == (3, 4) and any("2 account có hóa đơn mới nghi" in x for x in ck), ck
assert not any("nghi xuất trùng" in x for x in load())                     # nạp lại đúng file cũ: không cảnh báo lại

n0 = db.connect
total = lambda: [tuple(r) for r in _q("SELECT invoice_no, amount FROM payment_rev ORDER BY 1")]


def _q(s, *a):
    with db.connect() as con:
        return con.execute(s, a).fetchall()


before = total()
r = c.post("/hd-trung", data={"acc": "hai", "inv": ["A1", "A2"], "dup": ["A2"], "note": "NV2 xuất nhầm", "back": "?state=ALL"})
assert r.status_code == 302 and r.headers["Location"].endswith("/hd-trung?state=ALL")
assert {x["invoice_no"]: x["st"] for x in G()["hai"]["inv"]} == {"A1": "OK", "A2": "DUP"} and G()["hai"]["state"] == "DUP" and total() == before
op = _q("SELECT MAX(id) FROM oplog")[0][0]
c.post("/hoan-tac", data={"op": op})
assert G()["hai"]["state"] == "NEW"
c.post("/hd-trung", data={"acc": "hai", "inv": ["A1", "A2"], "dup": ["A2"], "note": "", "back": "//evil"})
c.post("/hd-trung", data={"acc": "gan", "inv": ["B1", "B2", "B3"], "back": ""})
assert G()["gan"]["state"] == "OK"
page = lambda **k: c.get("/hd-trung", query_string={**RNG, **k}).get_data(as_text=True)
assert ">A2<" not in page() and ">A2<" in page(state="DUP") and ">B1<" in page(state="OK") and ">C1<" in page() and ">C1<" not in page(type="GAN", state="ALL")
assert ">C1<" in page(staff="NV2") and ">D1<" not in page(staff="NV2") and ">C1<" in page(q="kh xa")
# có thêm hóa đơn mới cho account đã kiểm tra: phải kiểm tra lại
inv("B4", "gan", "04-07", 60, "NV2")
assert any("1 account có hóa đơn mới" in x for x in load()) and G()["gan"]["state"] == "NEW"
# hủy trên hệ thống rồi nạp lại file: hết nghi trùng, đếm là đã hủy
F[:] = [x for x in F if x["invoice_no"] != "A2"]
load()
assert "hai" not in G()
with db.connect() as con:
    assert trunghd.cancelled(con) == 1
wb = openpyxl.load_workbook(io.BytesIO(c.get("/hd-trung", query_string={**RNG, "state": "ALL", "xlsx": 1}).data))
assert wb.sheetnames == ["Nghi trùng", "Theo nhân viên"] and wb["Nghi trùng"].max_row == 3 + sum(len(x["inv"]) for x in G().values())
print("OK")
