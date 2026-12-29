"""Hóa đơn Payment nghi xuất trùng: một account có nhiều số hóa đơn trong cùng tháng.

File Payment không có kỳ cước nên không kết luận được chắc chắn: app xếp theo mức nghi ngờ, người dùng xác nhận.
"""
from collections import Counter, defaultdict
from datetime import date

import ledger

NEAR = 7          # số ngày coi là "sát nhau"
TYPES = {"HAI_NV": "Hai nhân viên cùng xuất", "GAN": "Một nhân viên xuất nhiều lần sát nhau", "XA": "Cùng số tiền, cách xa trong tháng",
         "QUA_THANG": "Cùng số tiền, sát nhau qua 2 tháng", "KHAC_TIEN": "Khác số tiền"}
STRONG = ("HAI_NV", "GAN")
SCHEMA = """
CREATE TABLE IF NOT EXISTS dup_mark(invoice_no TEXT PRIMARY KEY, st TEXT NOT NULL, note TEXT, by_user TEXT, at TEXT);
"""


def _days(a, b):
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def _near(v):
    """Các cặp cùng số tiền, sát ngày nhau trong danh sách hóa đơn."""
    return [(a, b) for i, a in enumerate(v) for b in v[i + 1:]
            if abs(a["amount"] - b["amount"]) < 0.005 and _days(a["pay_date"], b["pay_date"]) <= NEAR]


def groups(con, d1="0000", d2="9999"):
    """Danh sách nhóm nghi trùng có ít nhất 1 hóa đơn trong [d1, d2]; mỗi nhóm: type, sub, month, inv, extra (tiền có thể thừa)."""
    acc = defaultdict(list)
    for r in con.execute("SELECT r.*, m.st, m.note mnote, m.by_user, m.at FROM payment_rev r LEFT JOIN dup_mark m ON m.invoice_no=r.invoice_no "
                         "WHERE COALESCE(r.subscriber,'')<>'' AND r.invoice_no<>'' AND r.amount>0 ORDER BY r.pay_date, r.invoice_no"):
        acc[r["subscriber"].strip().lower()].append(dict(r))
    end = con.execute("SELECT MAX(pay_date) FROM payment_rev").fetchone()[0] or ""
    out = []
    for inv in acc.values():
        if len(inv) < 2:
            continue
        months = defaultdict(list)
        for r in inv:
            months[r["pay_date"][:7]].append(r)
        a, b = inv[0]["pay_date"], end
        span = (int(b[:4]) - int(a[:4])) * 12 + int(b[5:7]) - int(a[5:7]) + 1
        same = set()                                       # hóa đơn đã nằm trong nhóm cùng tháng, cùng số tiền

        def add(t, v, extra):
            if any(d1 <= r["pay_date"] <= d2 for r in v):
                out.append({"type": t, "sub": v[0]["subscriber"], "customer": v[0]["customer"], "month": v[-1]["pay_date"][:7], "inv": v,
                            "extra": round(extra, 2), "n_acc": len(inv), "span": span, "note": next((r["mnote"] for r in v if r["mnote"]), ""),
                            "state": "NEW" if any(not r["st"] for r in v) else ("DUP" if any(r["st"] == "DUP" for r in v) else "OK")})

        for v in months.values():
            if len(v) < 2:
                continue
            cnt = Counter(round(r["amount"], 2) for r in v)
            if max(cnt.values()) < 2:
                add("KHAC_TIEN", v, 0)
                continue
            same.update(r["invoice_no"] for r in v if cnt[round(r["amount"], 2)] > 1)
            near = _near(v)
            t = "HAI_NV" if any(x["staff_code"] != y["staff_code"] for x, y in near) else ("GAN" if near else "XA")
            add(t, v, sum(k * (n - 1) for k, n in cnt.items()))
        used = set()
        for x, y in _near(inv):
            ids = {x["invoice_no"], y["invoice_no"]}
            if x["pay_date"][:7] != y["pay_date"][:7] and not ids & (same | used):
                used |= ids
                add("QUA_THANG", [x, y], x["amount"])
    order = list(TYPES)
    out.sort(key=lambda g: (order.index(g["type"]), -g["extra"], g["sub"]))
    return out


def paid(con, gs, asof):
    """Điền chi nhánh, đã chuyển khoản, còn nợ cho từng hóa đơn (theo đúng cách tính công nợ Payment)."""
    want = {r["invoice_no"] for g in gs for r in g["inv"]}
    emap = {b: u for u in ledger.erp_options(con) for b in u["branches"]}
    expr, got = ledger.branch_expr("PAYMENT", "r"), {}
    if want:
        for (br,) in con.execute(f"SELECT DISTINCT {expr} FROM payment_rev r").fetchall():
            for r in ledger.payment_alloc(con, br, asof)[0]:
                if r["invoice_no"] in want:
                    got[r["invoice_no"]] = (emap[br]["code"] if br in emap else br, r["paid"], r["left"])
    for g in gs:
        for r in g["inv"]:
            r["unit"], r["paid"], r["left"] = got.get(r["invoice_no"], ("", 0, r["amount"]))


def by_staff(gs):
    """Theo nhân viên: số account nghi trùng có hóa đơn của họ, hóa đơn đã được xác nhận trùng."""
    out = {}
    for g in gs:
        seen = set()
        for r in g["inv"]:
            s = out.setdefault(r["staff_code"], {"code": r["staff_code"], "name": r["staff_name"], "acc": 0, "strong": 0, "inv": 0, "dup": 0, "amt": 0.0, "_d": set()})
            s["inv"] += 1
            if r["staff_code"] not in seen:
                seen.add(r["staff_code"])
                s["acc"] += 1
                s["strong"] += g["type"] in STRONG
            if r["st"] == "DUP" and r["invoice_no"] not in s["_d"]:
                s["_d"].add(r["invoice_no"])
                s["dup"] += 1
                s["amt"] += r["amount"]
    return sorted(out.values(), key=lambda s: (-s["dup"], -s["strong"], -s["acc"], s["code"]))


def cancelled(con):
    """Hóa đơn đã xác nhận trùng và không còn trong file Payment (đã hủy trên hệ thống)."""
    return con.execute("SELECT COUNT(*) FROM dup_mark WHERE st='DUP' AND invoice_no NOT IN (SELECT invoice_no FROM payment_rev WHERE invoice_no IS NOT NULL)").fetchone()[0]


def mark(con, invs, dups, note, user, at):
    """Ghi kết quả 1 nhóm: hóa đơn được tích = trùng, còn lại = giữ."""
    for no in invs:
        con.execute("INSERT INTO dup_mark(invoice_no,st,note,by_user,at) VALUES(?,?,?,?,?) ON CONFLICT(invoice_no) DO UPDATE SET "
                    "st=excluded.st, note=excluded.note, by_user=excluded.by_user, at=excluded.at", (no, "DUP" if no in dups else "OK", note, user, at))
