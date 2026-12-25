"""Kiểm tra Sổ rà soát: tách hẳn sổ hàng ngày, đọc file nhân viên, phân loại chỗ lệch, sửa, hoàn tác, chốt số dư. Dữ liệu giả.
Chạy:  python tests/test_rasoat.py"""
import html
import io
import os
import re
import sqlite3
import sys
import tempfile
from collections import Counter
from datetime import datetime

os.environ["CONGNO_DB"] = P = os.path.join(tempfile.mkdtemp(), "t.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "CongNoCN"))
import app as A  # noqa: E402
import db  # noqa: E402
import openpyxl  # noqa: E402
import rasoat  # noqa: E402

c = A.app.test_client()
db.set_setting("lang", "vi")
R = db.review_path()


def dump(p):
    con = sqlite3.connect(p)
    ts = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY 1")]
    return {t: con.execute(f"SELECT rowid,* FROM {t} ORDER BY 1").fetchall() for t in ts}


def q(p, s, *a):
    con = sqlite3.connect(p)
    r = con.execute(s, a).fetchall()
    con.commit()
    con.close()
    return r


T = lambda r: html.unescape(r.get_data(as_text=True))
d = lambda n: f"2026-10-{n:02d}"

# ---- sổ hàng ngày có sẵn dữ liệu
q(P, "INSERT INTO staff_map(source,staff_code,branch_code,confirmed) VALUES('PAYMENT','U1','BC01',1),('PAYMENT','U2','BC02',1)")
for b, a in (("BC01", 40), ("BC02", 7)):
    q(P, "INSERT INTO bccs_check VALUES(?,?,?)", d(31), b, a)
q(P, "INSERT INTO deposits(dep_date,branch_code,amount,bank,service) VALUES(?,'BC01',15,'BNU','BCCS')", d(31))
assert "Mở Sổ rà soát trước" in T(c.post("/ra-soat/sua", follow_redirects=True))
assert not os.path.exists(R) and "Tạo Sổ rà soát" in T(c.get("/ra-soat"))
before = dump(P)
c.post("/ra-soat/mo")
assert os.path.exists(R) and "ĐANG Ở SỔ RÀ SOÁT" in T(c.get("/"))
assert q(R, "SELECT COUNT(*) FROM deposits") == [(0,)] and q(R, "SELECT COUNT(*) FROM bccs_check") == [(0,)] and len(q(R, "SELECT * FROM staff_map")) == 2

# ---- số đúng: hệ thống + sao kê (ngày 1–30/10)
for b, n, a in (("BC01", 1, 100), ("BC01", 2, 200), ("BC01", 3, 300), ("BC01", 5, 55), ("BC02", 1, 80), ("BC02", 2, 90), ("BC02", 3, 70), ("BC02", 5, 65), ("BC01", 6, 10), ("BC02", 6, 10)):
    q(R, "INSERT INTO bccs_check VALUES(?,?,?)", d(n), b, a)
q(R, "INSERT INTO bccs_days SELECT DISTINCT rev_date,'TH_CN' FROM bccs_check")
q(R, "INSERT INTO import_batches(kind,date_from,date_to) VALUES('PAYMENT',?,?)", d(1), d(30))
for no, u, a, n in (("H1", "U1", 30, 2), ("H2", "U1", 40, 2), ("H3", "U2", 25, 3)):
    q(R, "INSERT INTO payment_rev(pay_date,contract,subscriber,customer,amount,invoice_no,staff_code) VALUES(?,?,?,?,?,?,?)", d(n), "C" + no, "s" + no, "K", a, no, u)
q(R, "INSERT INTO bank_accounts(account_no,bank,purpose) VALUES('T1','BNU','THU'),('T2','BNCTL','THU')")
for i, (acc, n, a) in enumerate([("T1", 1, 1), ("T1", 30, 2), ("T2", 1, 3), ("T2", 30, 4), ("T1", 2, 100), ("T1", 20, 201), ("T2", 4, 302), ("T1", 7, 132), ("T1", 8, 70), ("T1", 9, 444), ("T1", 12, 60)]):
    q(R, "INSERT INTO bank_tx(uid,account_no,tx_date,description,credit,cls) VALUES(?,?,?,?,?,'DT')", str(i), acc, d(n), f"GD{i}", a)

# ---- file nhân viên: 2 dòng đầu là tên báo cáo, ngày Excel, ô gộp, dòng tổng
wb = openpyxl.Workbook()
ws = wb.active
ws.title = "BCCS"
ws.append(["THEO DÕI CÔNG NỢ"])
ws.append([])
ws.append(["Ngày", "Chi nhánh", "Doanh thu", "Tiền nộp", "Ngân hàng", "Còn nợ", "Ghi chú"])
D = lambda n: datetime(2026, 10, n)
for r in ([D(1), "BC01", 100, None, None, 100, ""],
          [D(2), "BC01", 200, 100, "BNU", 200, ""],                  # nộp 100: khớp
          [D(3), "BC01", 200, 100, "BNU", 300, "nop trung"],         # DT 300 ghi 200; nộp ghi trùng
          [D(5), "BC01", None, 201, "BNU", 100, ""],                 # thiếu DT 55; nộp sai ngày (sao kê 20/10); cộng sai (đúng 99)
          [D(4), "BC02", 302, 302, "BNU", None, ""],                 # DT không có ngày trong file hệ thống; nộp sai ngân hàng
          [D(1), "Dili hai", 80, None, None, None, ""],
          [None, None, 80, 123, "BNU", None, ""],                    # ô gộp: vẫn 1/10 → DT ghi trùng; nộp 123 không thấy
          [D(2), "BC02", None, None, None, None, ""],
          [D(3), "BC02", 160, None, None, None, ""],                 # 90 của ngày 2 ghi sang ngày 3
          [D(5), "BC02", 65, 123, "BNU", None, "sai so"],            # nộp 132 ghi 123 (đảo số)
          [D(6), "BC01", 5, None, None, None, ""],
          [D(6), "BC02", 15, None, None, None, ""],                  # 5 của BC01 ghi vào BC02
          ["Tổng", None, 9999, 9999, None, None, ""]):
    ws.append(r)
w2 = wb.create_sheet("PAYMENT")
w2.append(["Ngày nộp", "Đơn vị", "Số HĐ", "Số tiền", "Ngân hàng"])
for r in ([D(8), "BC01", "H1", 30, "BNU"], [D(8), "BC01", "H2", 40, "BNU"], [D(12), "BC01", "H1", 30, "BNU"], [D(12), "BC01", "H9", 30, "BNU"], [D(13), "BC01", "H3", 25, "MOSAN"]):
    w2.append(r)
buf = io.BytesIO()
wb.save(buf)
raw = buf.getvalue()


def upload(raw, name="theo doi 2026-10.xlsx"):
    h = T(c.post("/ra-soat/file", data={"file": (io.BytesIO(raw), name)}, content_type="multipart/form-data", follow_redirects=True))
    return h, form(h)


def form(h):
    f = {}
    h = h[h.find("/ra-soat/file/nap"):]
    for t in re.findall(r"<input[^>]*>", h):
        n, v = re.search(r'name="([^"]*)"', t), re.search(r'value="([^"]*)"', t)
        if n and ("checkbox" not in t or "checked" in t):
            f[n[1]] = v[1] if v else ""
    for n, b in re.findall(r'<select name="([^"]*)"[^>]*>(.*?)</select>', h, re.S):
        s = re.search(r'<option(?: value="([^"]*)")? selected>([^<]*)', b)
        f[n] = (s[1] if s[1] is not None else s[2]) if s else ""
    return f


h, f = upload(raw)
assert [f[f"r_0_{j}"] for j in range(7)] == ["day", "unit", "rev", "dep", "bank", "bal", "note"] and f["hdr_0"] == "3" and f["svc_0"] == "BCCS", f
assert [f[f"r_1_{j}"] for j in range(5)] == ["day", "unit", "inv", "dep", "bank"] and f["svc_1"] == "PAYMENT", f
h = T(c.post("/ra-soat/file/nap", data=f))
assert "Dili hai" in h and not q(R, "SELECT * FROM rs_row")          # chưa biết đơn vị: hỏi, chưa ghi gì
f = form(h)
f["al_1"] = "BC02"
h = T(c.post("/ra-soat/file/nap", data=f, follow_redirects=True))
assert "Đã nạp" in h, re.findall(r'class="flash[^<]*', h)
assert not q(R, "SELECT * FROM rs_row WHERE amount=9999")


def iss():
    with db.connect(path=R) as con:
        return {x["key"]: x for x in rasoat.issues(con, d(1), d(30))}


I = iss()
got = Counter((x["type"], x["unit"], x["day"][8:]) for x in I.values())
want = [("DT_SAI", "BC01", "03"), ("DT_THIEU", "BC01", "05"), ("DT_NOFILE", "BC02", "04"), ("DT_TRUNG", "BC02", "01"), ("DT_NGAY", "BC02", "03"), ("DT_CN", "BC02", "06"),
        ("NOP_TRUNG", "BC01", "03"), ("NOP_NGAY", "BC01", "05"), ("NOP_NH", "BC02", "04"), ("NOP_KHONG", "BC02", "01"), ("NOP_NOFILE", "BC01", "13"),
        ("HD_KHONG", "BC01", "12"), ("HD_LAP", "BC01", "12"), ("HD_CN", "BC01", "13"), ("DU_SAI", "BC01", "05")]
for w in want:
    assert got[w] == 1, (w, sorted(got))
assert got[("NOP_SAI", "BC02", "05")] == 1 or got[("NOP_KHONG", "BC02", "05")] == 1, sorted(got)
assert Counter(x["type"] for x in I.values())["NH_CHUA"] == 5, [x for x in I.values() if x["type"] == "NH_CHUA"]     # 1,2,3,4 và 444
one = lambda t, **k: next(x for x in iss().values() if x["type"] == t and all(x[a] == b for a, b in k.items()))

# ---- so sánh: chênh lệch dư nợ
with db.connect(path=R) as con:
    x = next(r for r in rasoat.compare(con, d(1), d(30)) if (r["unit"], r["service"]) == ("BC01", "BCCS"))
    assert (x["o_rev"], x["rev"], x["o_dep"], x["dep"], x["o_closing"], x["closing"], x["unver"]) == (505, 665, 401, 401, 100, 264, 301), x

# ---- sửa theo sao kê, hoàn tác, ghi kết quả
base = {"d1": d(1), "d2": d(30), "_book": "rs"}
snap = q(R, "SELECT * FROM deposits")
k = one("NOP_NGAY")
c.post("/ra-soat/sua", data={**base, "one": k["key"]})
assert q(R, "SELECT dep_date,amount FROM deposits WHERE id=?", k["dep"]) == [(d(20), 201.0)] and k["key"] not in iss()
c.post("/hoan-tac", data={"op": q(R, "SELECT MAX(id) FROM oplog")[0][0]})
assert q(R, "SELECT * FROM deposits") == snap and k["key"] in iss()
ks = [one(t)["key"] for t in ("NOP_NGAY", "NOP_NH", "NOP_TRUNG")]
assert "Đã sửa 3 dòng" in T(c.post("/ra-soat/sua", data={**base, "k": ks}, follow_redirects=True))
assert not set(ks) & set(iss()) and q(R, "SELECT bank FROM deposits WHERE amount=302") == [("BNCTL",)]
n = one("NH_CHUA", new=444)
assert "Chọn đơn vị" in T(c.post("/ra-soat/sua", data={**base, "one": n["key"]}, follow_redirects=True))
c.post("/ra-soat/sua", data={**base, "one": n["key"], "u_" + n["key"]: "BC01", "s_" + n["key"]: "BCCS"})
assert q(R, "SELECT branch_code,service,dep_date FROM deposits WHERE amount=444") == [("BC01", "BCCS", d(9))]
z = one("NOP_KHONG")
c.post("/ra-soat/ghi-chu", data={"k": z["key"], "status": "xong", "reason": "phieu huy", "_book": "rs"})
assert iss()[z["key"]]["reason"] == "phieu huy"
for v in ("lech", "sosanh", "sua", "file", "lech&st=all", "lech&type=NH_CHUA"):
    r = c.get("/ra-soat?view=" + v)
    assert r.status_code == 200, v
assert "Đã xóa khoản nộp" in T(c.get("/ra-soat?view=sua")) and "BNU → BNCTL" in T(c.get("/ra-soat?view=sua"))
w = openpyxl.load_workbook(io.BytesIO(c.get(f"/ra-soat?xlsx=1&d1={d(1)}&d2={d(30)}").data))
assert w.sheetnames == ["So sánh", "Chỗ lệch", "Khoản nộp đã sửa"]

# ---- nạp lại đúng file: từ chối; file khác chứa dòng cũ: bỏ qua dòng trùng; xóa file: sạch
h, f = upload(raw)
assert "đã nạp lúc" in T(c.post("/ra-soat/file/nap", data=f, follow_redirects=True))
wb.create_sheet("trong")
buf = io.BytesIO()
ws.append([D(9), "BC01", 11, None, None, None, ""])
wb.save(buf)
h, f = upload(buf.getvalue())
assert "bỏ qua" in T(c.post("/ra-soat/file/nap", data=f, follow_redirects=True)) and q(R, "SELECT n FROM rs_file ORDER BY id") [1] == (1,)
c.post("/ra-soat/file/xoa", data={"id": 2})
assert len(q(R, "SELECT * FROM rs_file")) == 1

# ---- file dạng ngang (mỗi ngày 1 cột), tên sheet là chi nhánh, mỗi ngân hàng 1 cột
with A.app.test_request_context():
    p = tempfile.mktemp(suffix=".csv")
    open(p, "w", encoding="utf-8").write("Chi nhánh;01/10;02/10;03/10;04/10;05/10\nBC01;1;2;;4;5\nTổng;1;2;0;4;5\n")
    with db.connect(path=R) as con:
        g = rasoat.detect(con, p, "BCCS 10-2026.csv")
        assert g[0]["roles"] == ["unit"] + ["mx"] * 5 and g[0]["month"] == "2026-10", g
        r = rasoat.parse(con, p, "a.csv", g, A._parse_amount)
        assert [(x["day"], x["amount"], x["kind"]) for x in r[0]] == [(d(1), 1, "dep"), (d(2), 2, "dep"), (d(4), 4, "dep"), (d(5), 5, "dep")], r
        open(p, "w", encoding="utf-8").write("Ngày;Phải nộp;BNU;BNCTL;Còn nợ\n1;100;40;50;10\n2;1.250,50;;60;1200\n")
        g = rasoat.detect(con, p, "BCCS 2026-10.csv")
        assert g[0]["roles"] == ["day", "rev", "dep", "dep", "bal"], g
        g[0]["unit"] = "BC01"
        r = rasoat.parse(con, p, "a.csv", g, A._parse_amount)
        assert [(x["day"][8:], x["kind"], x["amount"], x["bank"]) for x in r[0]] == [
            ("01", "rev", 100, ""), ("01", "dep", 40, "BNU"), ("01", "dep", 50, "BNCTL"), ("01", "bal", 10, ""), ("02", "rev", 1250.5, ""), ("02", "dep", 60, "BNCTL"), ("02", "bal", 1200, "")], r

# ---- file BCCS gộp nhiều ngày: so theo tổng, chặn tính hai lần
import importers  # noqa: E402
snapR = open(R, "rb").read()
with A.app.test_request_context():
    A.g.book = "rs"
    F = {"from": d(10), "to": d(20), "branches": [("BC01", "x", 500)], "staff": {}, "total": 500, "checks": []}
    importers.parse_bccs = lambda p: {**F, "checks": []}
    with db.connect() as con:
        assert importers.import_bccs(con, "x", "gop.xls")["date"] == d(20) == importers.import_bccs(con, "x", "gop.xls")["date"]
        for bad in ({"from": d(12), "to": d(12)}, {"from": d(1), "to": d(9)}, {"from": d(15), "to": d(25)}):
            F.update(bad)
            try:
                importers.import_bccs(con, "x", "b.xls")
                raise SystemExit(f"phải chặn {bad}")
            except ValueError as e:
                assert "tính hai lần" in str(e)
        con.executemany("INSERT INTO rs_row(file_id,kind,service,day,branch_code,amount) VALUES(1,'rev','BCCS',?,'BC01',?)", [(d(11), 200), (d(18), 250)])
        x = [y for y in rasoat.issues(con, d(1), d(30)) if y["day"] == d(20) and y["type"].startswith("DT")]
        assert [(y["type"], y["old"], y["new"]) for y in x] == [("DT_SAI", 450, 500)], x
        con.execute("UPDATE rs_row SET day=? WHERE day=?", (d(13), d(18)))           # nhân viên chỉ ghi đến 13: không kết luận sai
        assert [y["type"] for y in rasoat.issues(con, d(1), d(30)) if y["day"] == d(20) and y["type"].startswith("DT")] == ["DT_NOFILE"]
        assert rasoat.coverage(con, d(1), d(30))[0]["bccs"] >= 11
open(R, "wb").write(snapR)

# ---- tới đây sổ hàng ngày KHÔNG đổi một dòng nào; trang của sổ này không ghi được vào sổ kia
assert dump(P) == before
c.post("/ra-soat/ve")
assert "ĐANG Ở SỔ RÀ SOÁT" not in T(c.get("/"))
r = c.post("/api/nop-tien", json={"dep_date": d(9), "branch_code": "BC01", "amount": 5, "bank": "BNU", "service": "BCCS", "force": 1}, headers={"X-Book": "rs"})
assert r.status_code == 409
assert "Tải lại trang" in T(c.post("/nop-tien/1/xoa", data={"_book": "rs"}, follow_redirects=True)) and dump(P)["deposits"] == before["deposits"]
bk = [x for x in os.listdir(os.path.join(os.path.dirname(P), "saoluu_rasoat")) if x.endswith(".zip")]
assert bk
with open(os.path.join(os.path.dirname(P), "saoluu_rasoat", bk[-1]), "rb") as fh:      # bản sao lưu sổ rà soát không đè được lên sổ hàng ngày
    assert "của Sổ rà soát" in T(c.post("/sao-luu", data={"action": "restore_file", "file": (fh, "a.zip")}, content_type="multipart/form-data", follow_redirects=True))
assert dump(P)["bccs_check"] == before["bccs_check"]

# ---- chốt: dư nợ sổ hàng ngày cuối ngày chốt = dư đúng, kể cả khi sổ hàng ngày đã có phát sinh trong kỳ
c.post("/ra-soat/mo")
rev2 = dump(R)
assert "Tích đơn vị" in T(c.post("/ra-soat/chot", data={"day": d(31), "k": "BCCS|BC01"}, follow_redirects=True)) and not q(P, "SELECT * FROM openings")
assert "vào sổ hàng ngày" in T(c.post("/ra-soat/chot", data={"day": d(31), "k": ["BCCS|BC01", "BCCS|BC02"], "sure": "1"}, follow_redirects=True))
assert q(R, "SELECT * FROM deposits") == [x[1:] for x in rev2["deposits"]]
import ledger  # noqa: E402
bal = lambda p: {r["branch"]: round(r["closing"], 2) for con in [db.connect(path=p)] for r in ledger.summary(con, "BCCS", d(31), d(31))[0]}
assert bal(P)["BC01"] == bal(R)["BC01"] and bal(P)["BC02"] == bal(R)["BC02"], (bal(P), bal(R))
c.post("/ra-soat/ve")
c.post("/hoan-tac", data={"op": q(P, "SELECT MAX(id) FROM oplog")[0][0]})
a, b = dump(P), before
bad = {t: (a[t], b[t]) for t in b if a[t] != b[t] and t not in ("oplog", "undo_log", "sqlite_sequence", "settings")}
assert not bad, bad
q(P, "INSERT INTO settings VALUES('lock_to',?)", d(31))
c.post("/ra-soat/mo")
assert "đã khóa đến" in T(c.post("/ra-soat/chot", data={"day": d(31), "k": "BCCS|BC01", "sure": "1"}, follow_redirects=True)) and not q(P, "SELECT * FROM openings")
print("OK")
