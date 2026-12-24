"""Đối chiếu file lũy kế (xuất lại từ hệ thống) với dữ liệu đã import hàng ngày — CHỈ ĐỌC, không sửa dữ liệu.
Phát hiện: giao dịch bị hủy sau khi import, import thiếu ngày/file, số tiền thay đổi."""
from collections import defaultdict

import bank
import importers as I

EPS = 0.005


def _d(a, b):
    return round((a or 0) - (b or 0), 2)


# ------------------------------------------------------------------ BCCS
def bccs(con, path):
    p = I.parse_bccs(path)
    d1, d2 = p["from"], p["to"]
    if not d1:
        raise ValueError("không đọc được kỳ trong file (dòng 'From date ... to date')")
    db_staff = defaultdict(lambda: {"amount": 0.0, "name": "", "days": {}})
    for r in con.execute("SELECT rev_date, staff_code, staff_name, SUM(amount) a FROM bccs_rev "
                         "WHERE rev_date BETWEEN ? AND ? GROUP BY rev_date, staff_code", (d1, d2)):
        s = db_staff[r["staff_code"]]
        s["amount"] += r["a"]
        s["name"] = s["name"] or (r["staff_name"] or "")
        s["days"][r["rev_date"]] = r["a"]
    rows = []
    for code in sorted(set(p["staff"]) | set(db_staff)):
        f = p["staff"].get(code, {}).get("amount", 0.0)
        d = db_staff[code]["amount"] if code in db_staff else 0.0
        diff = _d(f, d)
        if abs(diff) > EPS:
            kind = "MISS_DB" if code not in db_staff else ("MISS_FILE" if code not in p["staff"] else "DIFF")
            rows.append({"code": code, "name": p["staff"].get(code, {}).get("name") or db_staff[code]["name"],
                         "file": f, "db": d, "diff": diff, "kind": kind,
                         "days": sorted(db_staff[code]["days"].items()) if code in db_staff else []})
    rows.sort(key=lambda x: -abs(x["diff"]))
    # chi nhánh (nếu file có TH_CN)
    br = []
    if p["branches"]:
        dbb = {r["branch_code"]: r["a"] for r in con.execute(
            "SELECT branch_code, SUM(amount) a FROM bccs_check WHERE rev_date BETWEEN ? AND ? GROUP BY branch_code", (d1, d2))}
        fb = {c: a for c, _, a in p["branches"]}
        for c in sorted(set(fb) | set(dbb)):
            diff = _d(fb.get(c, 0), dbb.get(c, 0))
            if abs(diff) > EPS:
                br.append({"code": c, "file": fb.get(c, 0), "db": dbb.get(c, 0), "diff": diff})
    # ngày chưa import
    have = {r[0] for r in con.execute("SELECT rev_date FROM bccs_days WHERE rev_date BETWEEN ? AND ?", (d1, d2))}
    days = [x for x in _days(d1, d2) if x not in have]
    db_total = sum(s["amount"] for s in db_staff.values())
    return {"kind": "BCCS", "d1": d1, "d2": d2, "file_total": p["total"], "db_total": db_total,
            "diff": _d(p["total"], db_total), "staff": rows, "branches": br, "missing_days": days,
            "n_file": sum(1 for s in p["staff"].values() if abs(s["amount"]) > EPS), "n_db": len(db_staff), "checks": p["checks"]}


def _days(d1, d2):
    from datetime import date, timedelta
    a, b = date.fromisoformat(d1), date.fromisoformat(d2)
    return [(a + timedelta(i)).isoformat() for i in range((b - a).days + 1)]


# ------------------------------------------------------------------ PAYMENT
FIELDS = [("pay_date", "Ngày gạch nợ"), ("subscriber", "Tài khoản"), ("contract", "Hợp đồng"), ("staff_code", "Nhân viên"), ("amount", "Số tiền")]


def _pkey(i):
    return i["invoice_no"] or f"{i['contract']}|{i['pay_date']}|{i['amount']:.2f}|{i['staff_code']}"


def payment(con, path):
    p = I.parse_payment(path)
    d1, d2 = p["from"], p["to"]
    if not d1:
        raise ValueError("file không có giao dịch")
    fmap = defaultdict(list)
    for i in p["items"]:
        fmap[_pkey(i)].append(i)
    dmap = defaultdict(list)
    for r in con.execute("SELECT * FROM payment_rev WHERE pay_date BETWEEN ? AND ?", (d1, d2)):
        dmap[_pkey(dict(r))].append(dict(r))
    inv = []
    for k in sorted(set(fmap) | set(dmap)):
        fa, da = fmap.get(k, []), dmap.get(k, [])
        f, d = (fa[0] if fa else None), (da[0] if da else None)
        fs, ds = sum(x["amount"] for x in fa), sum(x["amount"] for x in da)
        base = f or d
        rec = {"invoice_no": base["invoice_no"], "account": base["subscriber"] or base["contract"], "contract": base["contract"], "customer": base["customer"],
               "pay_date": base["pay_date"], "staff_code": base["staff_code"], "service": base["service"],
               "file": fs, "db": ds, "diff": _d(fs, ds), "note": ""}
        if not da:
            rec["kind"] = "MISS_DB"
            rec["note"] = "Có trong file, chưa import"
        elif not fa:
            rec["kind"] = "MISS_FILE"
            rec["note"] = "Đã import nhưng không còn trong file (có thể đã hủy)"
        else:
            ch = [f"{lbl}: {d[k2]} → {f[k2]}" for k2, lbl in FIELDS
                  if (abs((f[k2] or 0) - (d[k2] or 0)) > EPS if k2 == "amount" else str(f[k2] or "") != str(d[k2] or ""))]
            if len(fa) != len(da):
                ch.append(f"số dòng {len(da)} → {len(fa)}")
            if not ch:
                continue
            rec["kind"] = "DIFF"
            rec["note"] = "; ".join(ch)
        inv.append(rec)
    acc = defaultdict(lambda: {"file": 0.0, "db": 0.0, "n_file": 0, "n_db": 0, "customer": ""})
    for i in p["items"]:
        a = acc[i["subscriber"] or i["contract"]]
        a["file"] += i["amount"]
        a["n_file"] += 1
        a["customer"] = a["customer"] or i["customer"]
    for ls in dmap.values():
        for r in ls:
            a = acc[r["subscriber"] or r["contract"]]
            a["db"] += r["amount"]
            a["n_db"] += 1
            a["customer"] = a["customer"] or (r["customer"] or "")
    accs = sorted(({"account": c, **v, "diff": _d(v["file"], v["db"])} for c, v in acc.items()
                   if abs(v["file"] - v["db"]) > EPS or v["n_file"] != v["n_db"]), key=lambda x: -abs(x["diff"]))
    db_total = sum(x["amount"] for ls in dmap.values() for x in ls)
    inv.sort(key=lambda x: ({"MISS_FILE": 0, "MISS_DB": 1, "DIFF": 2}[x["kind"]], x["pay_date"]))
    return {"kind": "PAYMENT", "d1": d1, "d2": d2, "file_total": p["total"], "db_total": db_total,
            "diff": _d(p["total"], db_total), "invoices": inv, "accounts": accs,
            "n_file": len(p["items"]), "n_db": sum(len(v) for v in dmap.values()), "checks": p["checks"]}


# ------------------------------------------------------------------ SAO KÊ
def statement(con, raw, filename):
    p = bank.parse(raw, filename)
    acc, rows = p["account"], p["rows"]
    if not rows:
        raise ValueError("file sao kê không có giao dịch")
    d1, d2 = min(r["date"] for r in rows), max(r["date"] for r in rows)
    fk = defaultdict(list)
    for r in rows:
        fk[bank.tx_key(acc, r["date"], r["credit"], r["debit"], r["balance"], r["desc"], r["ref"])].append(
            {"date": r["date"], "desc": r["desc"], "ref": r["ref"], "credit": r["credit"], "debit": r["debit"], "balance": r["balance"]})
    dk = defaultdict(list)
    for r in con.execute("SELECT * FROM bank_tx WHERE account_no=? AND tx_date BETWEEN ? AND ?", (acc, d1, d2)):
        dk[bank.tx_key(acc, r["tx_date"], r["credit"], r["debit"], r["balance"], r["description"], r["ref"])].append(
            {"date": r["tx_date"], "desc": r["description"], "ref": r["ref"], "credit": r["credit"], "debit": r["debit"],
             "balance": r["balance"], "id": r["id"], "cls": r["cls"]})
    only_f, only_d = [], []
    for k in set(fk) | set(dk):
        a, b = fk.get(k, []), dk.get(k, [])
        only_f += a[len(b):]
        only_d += b[len(a):]
    days = defaultdict(lambda: {"fn": 0, "dn": 0, "fc": 0.0, "dc": 0.0, "fd": 0.0, "dd": 0.0})
    for ls in fk.values():
        for r in ls:
            x = days[r["date"]]
            x["fn"] += 1; x["fc"] += r["credit"]; x["fd"] += r["debit"]
    for ls in dk.values():
        for r in ls:
            x = days[r["date"]]
            x["dn"] += 1; x["dc"] += r["credit"] or 0; x["dd"] += r["debit"] or 0
    bad_days = [{"date": k, **v, "diff_c": _d(v["fc"], v["dc"]), "diff_d": _d(v["fd"], v["dd"])}
                for k, v in sorted(days.items()) if v["fn"] != v["dn"] or abs(v["fc"] - v["dc"]) > EPS or abs(v["fd"] - v["dd"]) > EPS]
    a = con.execute("SELECT bank FROM bank_accounts WHERE account_no=?", (acc,)).fetchone()
    fc, dc = sum(r["credit"] for r in rows), sum(r["credit"] or 0 for ls in dk.values() for r in ls)
    return {"kind": "SAOKE", "account": acc, "bank": a["bank"] if a else p.get("bank_guess", ""), "known": bool(a),
            "d1": d1, "d2": d2, "file_total": fc, "db_total": dc, "diff": _d(fc, dc),
            "n_file": len(rows), "n_db": sum(len(v) for v in dk.values()),
            "days": bad_days, "only_file": sorted(only_f, key=lambda r: r["date"]), "only_db": sorted(only_d, key=lambda r: r["date"])}


KIND_VI = {"MISS_DB": "Thiếu trong app (chưa import)", "MISS_FILE": "Có trong app, file không còn (đã hủy?)", "DIFF": "Lệch số tiền / thông tin"}


def xlsx_rows(r):
    """[(tên sheet, tiêu đề cột, dòng)] để xuất Excel."""
    out = []
    if r["kind"] == "BCCS":
        out.append(("Nhan vien", ["Mã NV", "Tên NV", "Loại lệch", "Theo file", "Trong app", "Chênh lệch", "Các ngày đã import"],
                    [[s["code"], s["name"], KIND_VI[s["kind"]], s["file"], s["db"], s["diff"],
                      ", ".join(f"{d[8:10]}/{d[5:7]}: {a:,.2f}" for d, a in s["days"])] for s in r["staff"]]))
        if r["branches"]:
            out.append(("Chi nhanh", ["Chi nhánh", "Theo file", "Trong app", "Chênh lệch"],
                        [[b["code"], b["file"], b["db"], b["diff"]] for b in r["branches"]]))
        out.append(("Ngay chua import", ["Ngày"], [[d] for d in r["missing_days"]]))
    elif r["kind"] == "PAYMENT":
        out.append(("Hoa don", ["Số HĐ", "Tài khoản", "Hợp đồng", "Khách hàng", "Ngày gạch nợ", "NV", "DV", "Loại lệch", "Theo file", "Trong app", "Chênh lệch", "Chi tiết"],
                    [[i["invoice_no"], i["account"], i["contract"], i["customer"], i["pay_date"], i["staff_code"], i["service"], KIND_VI[i["kind"]],
                      i["file"], i["db"], i["diff"], i["note"]] for i in r["invoices"]]))
        out.append(("Tai khoan", ["Tài khoản", "Khách hàng", "Số HĐ file", "Số HĐ app", "Theo file", "Trong app", "Chênh lệch"],
                    [[a["account"], a["customer"], a["n_file"], a["n_db"], a["file"], a["db"], a["diff"]] for a in r["accounts"]]))
    else:
        out.append(("Theo ngay", ["Ngày", "Số GD file", "Số GD app", "Tiền vào file", "Tiền vào app", "Lệch tiền vào", "Tiền ra file", "Tiền ra app", "Lệch tiền ra"],
                    [[d["date"], d["fn"], d["dn"], d["fc"], d["dc"], d["diff_c"], d["fd"], d["dd"], d["diff_d"]] for d in r["days"]]))
        hd = ["Ngày", "Diễn giải", "Tham chiếu", "Tiền vào", "Tiền ra", "Số dư"]
        out.append(("Chi co trong file", hd, [[t["date"], t["desc"], t["ref"], t["credit"], t["debit"], t["balance"]] for t in r["only_file"]]))
        out.append(("Chi co trong app", hd, [[t["date"], t["desc"], t["ref"], t["credit"], t["debit"], t["balance"]] for t in r["only_db"]]))
    return out
