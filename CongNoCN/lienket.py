"""Tra cứu dữ liệu liên kết khi người dùng nhấn đúp vào một ô trong bảng.
Nhận diện giá trị: ngày, số tiền, mã chi nhánh / ERP, mã nhân viên, số hóa đơn, tài khoản KH, nội dung chữ."""
import re
from datetime import date, datetime
from urllib.parse import urlencode

LIM = 15


def _u(path, **kw):
    return path + ("?" + urlencode({k: v for k, v in kw.items() if v not in (None, "")}) if kw else "")


def _date(v):
    for f in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(v[:10], f).date().isoformat()
        except ValueError:
            pass
    return None


def _num(v):
    s = v.replace(",", "").replace("$", "").strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", s):
        return float(s)
    return None


def lookup(con, raw):
    v = " ".join((raw or "").split())
    res = _lookup(con, v)
    if not res and v:     # ô dạng "MÃ - Tên" / "MÃ Tên": thử phần mã
        for part in (v.split(" - ")[0], v.split(" ")[0]):
            part = part.strip()
            if part and part != v:
                res = _lookup(con, part)
                if res:
                    break
    return res


def search(con, raw):
    """Ô tìm nhanh: tra đúng giá trị trước, sau đó tìm gần đúng theo tên chi nhánh / khách hàng / account / hợp đồng."""
    v = " ".join((raw or "").split())
    if len(v) < 2:
        return []
    out = lookup(con, v)
    if out and not out[0]["title"].startswith(("Tiền nộp có", "Sao kê có")):
        return out
    like = "%" + v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    more = []
    m1, td = date.today().replace(day=1).isoformat(), date.today().isoformat()
    for b in con.execute("SELECT code, name, erp_code FROM branches WHERE (code LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\' OR erp_code LIKE ? ESCAPE '\\') "
                         "AND code NOT LIKE '\\_\\_%' ESCAPE '\\' ORDER BY active DESC, code LIMIT 5", (like, like, like)):
        more.append({"title": f"Chi nhánh {b['code']} – {b['name']}", "rows": [],
                     "links": [["Tiền nộp", _u("/nop-tien", d1=m1, d2=td, f_branch=b["erp_code"] or b["code"])],
                               ["Sổ chi tiết BCCS", _u("/so-chi-tiet", service="BCCS", branch=b["code"])],
                               ["Payment theo hóa đơn", _u("/cuoc-ton", branch=b["code"])]]})
    rs = con.execute("SELECT subscriber, customer, contract, COUNT(*) n, SUM(amount) a FROM payment_rev WHERE subscriber LIKE ? ESCAPE '\\' OR customer LIKE ? ESCAPE '\\' "
                     "OR contract LIKE ? ESCAPE '\\' OR invoice_no LIKE ? ESCAPE '\\' GROUP BY subscriber, customer, contract ORDER BY n DESC LIMIT ?", (like,) * 4 + (LIM,)).fetchall()
    if rs:
        more.append({"title": "Khách hàng Payment", "head": ["Tài khoản", "Khách hàng", "Hợp đồng", "Số HĐ", "Tổng tiền"],
                     "rows": [[r["subscriber"], r["customer"], r["contract"], str(r["n"]), f"{r['a']:,.2f}"] for r in rs],
                     "links": [["Mở danh sách hóa đơn còn nợ", _u("/hd-chua-gach", q=v)]]})
    return more + out


def _lookup(con, v):
    out = []
    if not v or len(v) > 200:
        return out
    m1 = date.today().replace(day=1).isoformat()
    td = date.today().isoformat()

    d = _date(v)
    if d:
        dep = con.execute("SELECT COUNT(*), COALESCE(SUM(amount),0) FROM deposits WHERE dep_date=?", (d,)).fetchone()
        tx = con.execute("SELECT COUNT(*), COALESCE(SUM(credit),0) FROM bank_tx WHERE tx_date=? AND credit>0", (d,)).fetchone()
        bc = con.execute("SELECT COALESCE(SUM(amount),0) FROM bccs_check WHERE rev_date=?", (d,)).fetchone()[0] or \
            con.execute("SELECT COALESCE(SUM(amount),0) FROM bccs_rev WHERE rev_date=?", (d,)).fetchone()[0]
        py = con.execute("SELECT COUNT(*), COALESCE(SUM(amount),0) FROM payment_rev WHERE pay_date=?", (d,)).fetchone()
        out.append({"title": f"Ngày {d[8:10]}/{d[5:7]}/{d[:4]}",
                    "rows": [["Doanh thu BCCS", f"{bc:,.2f}"], ["Payment gạch nợ", f"{py[1]:,.2f} ({py[0]} HĐ)"],
                             ["Tiền nộp nhập tay", f"{dep[1]:,.2f} ({dep[0]} khoản)"], ["Sao kê tiền vào", f"{tx[1]:,.2f} ({tx[0]} GD)"]],
                    "links": [["Tiền nộp ngày này", _u("/nop-tien", d1=d, d2=d)], ["Sao kê ngày này", _u("/sao-ke", d1=d, d2=d, matched=1)],
                              ["Nhắc nộp BCCS", _u("/nhac-no", d1=d, d2=d)], ["Báo cáo BCCS", _u("/bao-cao", service="BCCS", d1=d, d2=d)]]})
        return out

    n = _num(v)
    if n is not None and abs(n) >= 0.01 and not re.fullmatch(r"\d{6,}", v.replace(",", "")):
        deps = con.execute("SELECT d.dep_date, d.branch_code, d.bank, d.service, d.amount, d.note FROM deposits d "
                           "WHERE abs(d.amount-?)<0.005 ORDER BY d.dep_date DESC LIMIT ?", (n, LIM)).fetchall()
        txs = con.execute("SELECT t.tx_date, a.bank, t.account_no, t.credit, t.debit, t.description FROM bank_tx t "
                          "JOIN bank_accounts a ON a.account_no=t.account_no WHERE abs(t.credit-?)<0.005 OR abs(t.debit-?)<0.005 "
                          "ORDER BY t.tx_date DESC LIMIT ?", (n, n, LIM)).fetchall()
        invs = con.execute("SELECT pay_date, invoice_no, subscriber, customer, amount FROM payment_rev WHERE abs(amount-?)<0.005 "
                           "ORDER BY pay_date DESC LIMIT ?", (n, LIM)).fetchall()
        if deps:
            out.append({"title": f"Khoản nộp số tiền {n:,.2f}", "head": ["Ngày", "Đơn vị", "NH", "DV", "Ghi chú"],
                        "rows": [[r[0], r[1], r[2], r[3], r[5] or ""] for r in deps],
                        "links": [["Mở danh sách tiền nộp", _u("/nop-tien", d1="2000-01-01", d2="2100-01-01", q=f"{n:g}")]]})
        if txs:
            out.append({"title": f"Giao dịch sao kê {n:,.2f}", "head": ["Ngày", "NH", "TK", "Vào", "Ra", "Diễn giải"],
                        "rows": [[r[0], r[1], r[2], f"{r[3]:,.2f}", f"{r[4]:,.2f}", (r[5] or "")[:80]] for r in txs],
                        "links": [["Đối chiếu tiền nộp – sao kê", "/doi-chieu"]]})
        if invs:
            out.append({"title": f"Hóa đơn Payment {n:,.2f}", "head": ["Ngày gạch nợ", "Số HĐ", "Tài khoản", "Khách hàng"],
                        "rows": [[r[0], r[1], r[2], r[3]] for r in invs], "links": []})
        if out:
            return out

    # chi nhánh / ERP
    for b in con.execute("SELECT * FROM branches WHERE code=? OR erp_code=? OR name=?", (v, v, v)).fetchall():
        code = b["code"]
        dep = con.execute("SELECT COUNT(*), COALESCE(SUM(amount),0), MAX(dep_date) FROM deposits WHERE branch_code=? AND dep_date>=?", (code, m1)).fetchone()
        nst = con.execute("SELECT COUNT(*) FROM staff_map WHERE branch_code=?", (code,)).fetchone()[0]
        out.append({"title": f"Chi nhánh {code} – {b['name']}",
                    "rows": [["Mã ERP", b["erp_code"] or ""], ["Nộp tiền từ đầu tháng", f"{dep[1]:,.2f} ({dep[0]} khoản, gần nhất {dep[2] or '-'})"],
                             ["Số nhân viên đã map", str(nst)]],
                    "links": [["Sổ chi tiết BCCS", _u("/so-chi-tiet", service="BCCS", branch=code)],
                              ["Sổ chi tiết Payment", _u("/so-chi-tiet", service="PAYMENT", branch=code)],
                              ["Tiền nộp", _u("/nop-tien", d1=m1, d2=td, f_branch=b["erp_code"] or code)],
                              ["Nhắc nộp BCCS", _u("/nhac-no", d1=m1, d2=td, unit=code)],
                              ["Payment theo hóa đơn", _u("/cuoc-ton", branch=code)],
                              ["Nhắc lập HĐ", _u("/chua-lap-hd", branch=code)]]})
    if out:
        return out
    e = con.execute("SELECT * FROM erp_objects WHERE code=?", (v,)).fetchone()
    if e:
        out.append({"title": f"Mã ERP {e['code']} – {e['name']}", "rows": [],
                    "links": [["Tiền nộp", _u("/nop-tien", d1=m1, d2=td, f_branch=e["code"])], ["Báo cáo ERP", "/bao-cao-erp"]]})
        return out

    # nhân viên
    for s in con.execute("SELECT * FROM staff_map WHERE staff_code=?", (v,)).fetchall():
        br = s["branch_code"] or ""
        rows = [["Nguồn", s["source"]], ["Tên", s["staff_name"] or ""], ["Chi nhánh", br or "Chưa map"]]
        links = [["Mapping nhân viên", f"/mapping/{s['source']}"]]
        if s["source"] == "BCCS":
            a = con.execute("SELECT COALESCE(SUM(amount),0), COUNT(DISTINCT rev_date) FROM bccs_rev WHERE staff_code=? AND rev_date>=?", (v, m1)).fetchone()
            rows.append(["Doanh thu BCCS từ đầu tháng", f"{a[0]:,.2f} ({a[1]} ngày)"])
        else:
            a = con.execute("SELECT COALESCE(SUM(amount),0), COUNT(*) FROM payment_rev WHERE staff_code=? AND pay_date>=?", (v, m1)).fetchone()
            rows.append(["Payment gạch nợ từ đầu tháng", f"{a[0]:,.2f} ({a[1]} HĐ)"])
            if br:
                links.append(["HĐ của nhân viên", _u("/cuoc-ton", branch=br, staff=v, paid=1)])
        if br:
            links.append(["Sổ chi tiết chi nhánh", _u("/so-chi-tiet", service=s["source"], branch=br)])
        out.append({"title": f"Nhân viên {v}", "rows": rows, "links": links})
    if out:
        return out

    # hóa đơn / tài khoản khách hàng
    for r in con.execute("SELECT * FROM payment_rev WHERE invoice_no=? LIMIT 3", (v,)).fetchall():
        alloc = con.execute("SELECT pm.amount, pm.src, d.dep_date, d.bank, d.branch_code, pm.by_user, pm.at FROM pay_match pm JOIN deposits d ON d.id=pm.deposit_id "
                            "WHERE pm.invoice_no=?", (v,)).fetchall()
        brc = con.execute("SELECT branch_code FROM staff_map WHERE source='PAYMENT' AND staff_code=?", (r["staff_code"],)).fetchone()
        out.append({"title": f"Hóa đơn {v}",
                    "rows": [["Ngày gạch nợ", r["pay_date"]], ["Tài khoản", r["subscriber"] or ""], ["Hợp đồng", r["contract"] or ""],
                             ["Khách hàng", r["customer"] or ""], ["Dịch vụ", r["service"] or ""], ["Nhân viên", f"{r['staff_code']} {r['staff_name'] or ''}"],
                             ["Số tiền", f"{r['amount']:,.2f}"],
                             ["Đã thanh toán", f"{sum(x[0] for x in alloc):,.2f}"]] +
                            [[f"↳ Khoản nộp {x[2]}", f"{x[0]:,.2f} · {x[3]} · {x[4]} · " + ("Tự động" if x[1] == "auto" else "Gạch tay") + (f" · {x[5]} {x[6][:16]}" if x[6] else "")] for x in alloc],
                    "links": [["Mở trong Payment theo hóa đơn", _u("/cuoc-ton", branch=brc[0] if brc else "", q=v, paid=1)]]})
    if out:
        return out
    rs = con.execute("SELECT * FROM payment_rev WHERE contract=? OR subscriber=? ORDER BY pay_date DESC", (v, v)).fetchall()
    if rs:
        brc = con.execute("SELECT branch_code FROM staff_map WHERE source='PAYMENT' AND staff_code=?", (rs[0]["staff_code"],)).fetchone()
        out.append({"title": f"Tài khoản / hợp đồng {v} – {rs[0]['customer'] or ''}", "head": ["Ngày gạch nợ", "Số HĐ", "DV", "NV", "Số tiền"],
                    "rows": [[r["pay_date"], r["invoice_no"], r["service"], r["staff_code"], f"{r['amount']:,.2f}"] for r in rs[:LIM]],
                    "foot": f"{len(rs)} hóa đơn · tổng {sum(r['amount'] for r in rs):,.2f}",
                    "links": [["Mở trong Payment theo hóa đơn", _u("/cuoc-ton", branch=brc[0] if brc else "", q=v, paid=1)]]})
        return out

    # chữ tự do: tìm trong ghi chú tiền nộp & diễn giải sao kê
    if len(v) >= 3:
        like = f"%{v}%"
        deps = con.execute("SELECT dep_date, branch_code, amount, bank, note FROM deposits WHERE note LIKE ? ORDER BY dep_date DESC LIMIT ?", (like, LIM)).fetchall()
        txs = con.execute("SELECT tx_date, account_no, credit, debit, description FROM bank_tx WHERE description LIKE ? OR ref LIKE ? "
                          "ORDER BY tx_date DESC LIMIT ?", (like, like, LIM)).fetchall()
        if deps:
            out.append({"title": f"Tiền nộp có ghi chú chứa “{v}”", "head": ["Ngày", "Đơn vị", "Số tiền", "NH", "Ghi chú"],
                        "rows": [[r[0], r[1], f"{r[2]:,.2f}", r[3], r[4]] for r in deps], "links": []})
        if txs:
            out.append({"title": f"Sao kê có diễn giải chứa “{v}”", "head": ["Ngày", "TK", "Vào", "Ra", "Diễn giải"],
                        "rows": [[r[0], r[1], f"{r[2]:,.2f}", f"{r[3]:,.2f}", (r[4] or "")[:80]] for r in txs], "links": []})
    return out
