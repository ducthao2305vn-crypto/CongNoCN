"""Nhập nhiều khoản từ sao kê, gợi ý đơn vị, tìm nhanh, cảnh báo thiếu BCCS.  Chạy: python tests/test_dedung.py"""
import os
import sys
import tempfile
from datetime import date, timedelta

os.environ["CONGNO_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "CongNoCN"))
import app as A  # noqa: E402
import db  # noqa: E402
import viec  # noqa: E402

c = A.app.test_client()
c.get("/lang/vi")
D = lambda n: (date.today() - timedelta(days=n)).isoformat()  # noqa: E731
with db.connect() as con:
    con.executemany("INSERT OR REPLACE INTO branches(code,name,active,dep_bccs,dep_payment) VALUES(?,?,1,1,1)", [("ZZ01", "Chi nhanh Mot", ), ("ZZ02", "Chi nhanh Hai")])
    con.execute("INSERT INTO bank_accounts(account_no,bank,purpose) VALUES('999','BNU','THU')")
    cols = {r[1] for r in con.execute("PRAGMA table_info(bank_tx)")}
    for i, (amt, desc) in enumerate([(100, "DEP MARIA 01"), (100, "DEP MARIA 01"), (55, "DEP MARIA 77"), (70, "CASH X"), (30, "CASH X"), (20, "CASH X"), (80, "DEP MARIA 90")], 1):
        v = {"id": i, "account_no": "999", "tx_date": D(2), "credit": amt, "debit": 0, "description": desc, "cls": "DT", "hash": f"h{i}", "uid": f"u{i}", "tx_key": f"k{i}"}
        v = {k: x for k, x in v.items() if k in cols}
        con.execute(f"INSERT INTO bank_tx({','.join(v)}) VALUES({','.join('?' * len(v))})", list(v.values()))


def bulk(*x):
    return c.post("/api/nop-tien", json=[{"_bulk": 1, "tx_id": t, "dep_date": D(2), "branch_code": b, "amount": a, "bank": "BNU", "service": "BCCS", "note": "n"} for t, b, a in x]).get_json()["results"]


def n(sql, *a):
    with db.connect() as con:
        return con.execute(sql, a).fetchone()[0]


# hai giao dịch giống hệt nhau vẫn là hai khoản nộp, mỗi khoản ghép đúng giao dịch của nó
r = bulk((1, "ZZ01", 100), (2, "ZZ01", 100))
assert all(x["ok"] for x in r), r
assert n("SELECT COUNT(*) FROM dep_match WHERE tx_id IN (1,2)") == 2 and n("SELECT COUNT(*) FROM deposits") == 2
# bấm lưu lần nữa (máy khác vừa nhập): không tạo khoản thứ ba
r = bulk((1, "ZZ02", 100))
assert not r[0]["ok"] and "đã có khoản nộp" in r[0]["error"] and n("SELECT COUNT(*) FROM deposits") == 2
# khoản đã gõ tay nhưng chưa ghép: không nhập trùng; dòng khác trong cùng lần lưu vẫn vào
with db.connect() as con:
    i = con.execute("INSERT INTO deposits(dep_date,branch_code,amount,bank,service) VALUES(?,?,?,?,?)", (D(3), "ZZ02", 70, "BNU", "BCCS")).lastrowid
    con.execute("INSERT INTO dep_nomatch(deposit_id) VALUES(?)", (i,))
r = bulk((4, "ZZ02", 70), (5, "ZZ02", 30))
assert [x["ok"] for x in r] == [False, True] and "chưa ghép" in r[0]["error"], r
# gợi ý: cùng người nộp ≥ 2 lần vào một đơn vị; mới 1 lần thì không gợi ý
import bank  # noqa: E402
import ledger  # noqa: E402
with db.connect() as con:
    tx = [{"description": "DEP MARIA 77", "erp_code": None}, {"description": "CASH X", "erp_code": None}]
    bank.suggest(con, tx, ledger.erp_options(con))
assert [t["sug"] for t in tx] == ["ZZ01", None], tx
bulk((3, "ZZ02", 55))                 # cùng diễn giải nhưng khác đơn vị: hết gợi ý
with db.connect() as con:
    tx = [{"description": "DEP MARIA 90", "erp_code": None}]
    bank.suggest(con, tx, ledger.erp_options(con))
assert tx[0]["sug"] is None
# hoàn tác cả lần nhập
r = c.post("/api/nop-tien", json=[{"_bulk": 1, "tx_id": t, "dep_date": D(2), "branch_code": "ZZ01", "amount": a, "bank": "BNU", "service": "BCCS"} for t, a in ((6, 20), (7, 80))])
k = n("SELECT COUNT(*) FROM deposits")
c.post("/hoan-tac", data={"op": r.headers["X-Op"].split("|")[0]})
assert n("SELECT COUNT(*) FROM deposits") == k - 2 and n("SELECT COUNT(*) FROM dep_match WHERE tx_id IN (6,7)") == 0

# thiếu BCCS
with db.connect() as con:
    con.executemany("INSERT INTO bccs_days(rev_date,source) VALUES(?,?)" if "source" in {x[1] for x in con.execute("PRAGMA table_info(bccs_days)")} else "INSERT INTO bccs_days VALUES(?,?)",
                    [(D(k), "TH_CN") for k in range(4, 12)])
    assert viec.missing_days(con, D(30), D(0)) == [D(3), D(2), D(1)]
    assert viec.missing_days(con, D(8), D(5)) == []
assert "Chưa nạp file BCCS" in c.get("/nhac-no").get_data(as_text=True)
assert "Chưa nạp file BCCS" not in c.get(f"/nhac-no?d1={D(6)}&d2={D(5)}").get_data(as_text=True)
assert "Chưa nạp file BCCS" in c.get("/nop-hom-nay").get_data(as_text=True)

# tìm nhanh: đúng mã, gần đúng theo tên, ký tự đặc biệt không phải ký tự đại diện
s = lambda q: c.get("/api/tim", query_string={"q": q}).get_json()["sections"]  # noqa: E731
assert "ZZ01" in s("ZZ01")[0]["title"] and "ZZ02" in s("nhanh hai")[0]["title"]
assert s("%%") == [] and s("__") == [] and s("\\'") == []
print("OK")
