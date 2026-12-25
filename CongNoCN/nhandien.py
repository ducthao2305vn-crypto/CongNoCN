"""Tự nhận loại file nạp vào: BCCS, PAYMENT, SAOKE (sao kê ngân hàng), CLHD (doanh thu chưa lập HĐ). Chỉ đọc."""
import os
import re

import bank
import db
import importers as I

KINDS = {"BCCS": "BCCS – doanh thu ngày", "PAYMENT": "Payment – gạch nợ cước", "SAOKE": "Sao kê ngân hàng", "CLHD": "Doanh thu chưa lập HĐ"}


def guess(path, filename):
    """Trả về (loại hoặc '', ghi chú)."""
    ext = os.path.splitext(filename)[1].lower()
    if ext in (".csv", ".txt"):
        return "SAOKE", ""
    wb = I.read_workbook(path)
    if "CT_NV" in wb or "TH_CN" in wb:
        return "BCCS", ""
    rows = next(iter(wb.values()), [])
    head = " ".join(str(c) for r in rows[:12] for c in r if str(c).strip()).lower()
    if "payment by invoice" in head:
        return "PAYMENT", ""
    if "receita por tipo" in head or "báo cáo doanh thu" in head:
        # file BCCS theo nhân viên và file chưa lập HĐ xuất ra cùng 1 mẫu: phân biệt bằng tên file / kỳ
        low = filename.lower()
        if "clhd" in low or re.search(r"ch[uư]a[ _-]*l[aâậ]p", low):
            return "CLHD", ""
        d1, d2 = I.find_date_range(rows)
        if d1 and d1 == d2:
            return "BCCS", "File này cùng mẫu với file chưa lập HĐ — hãy chắc chắn đây là doanh thu BCCS."
        return "", "File gộp nhiều ngày, không rõ là BCCS hay chưa lập HĐ — hãy chọn loại."
    if "mẫu nhập tiền nộp" in head:
        return "", "Đây là file tiền nộp — nạp ở trang Nhập tiền nộp."
    try:
        with open(path, "rb") as f:
            if bank.parse(f.read(), filename)["rows"]:
                return "SAOKE", ""
    except ValueError:
        pass
    return "", "Không nhận ra loại file — hãy chọn loại."


def preview(con, path, filename, kind):
    """Đọc thử: kỳ, tổng tiền, số dòng và cảnh báo sẽ ghi đè gì."""
    import uninv
    w = []
    if kind == "BCCS":
        p = I.parse_bccs(path)
        d1, d2, n = p["from"], p["to"], len(p["staff"])
        tot = sum(b[2] for b in p["branches"]) if p["branches"] else p["total"]
        if d1 != d2 and db.in_review():
            w.append(f"File gộp {d1} → {d2}: ghi vào ngày {d2}, so sánh theo tổng cả khoảng.")
        elif d1 != d2:
            w.append(f"File có khoảng ngày {d1} → {d2}: BCCS phải nạp từng ngày. Muốn đối chiếu lũy kế, dùng Kiểm tra sai lệch import.")
        else:
            old = con.execute("SELECT SUM(amount) FROM bccs_check WHERE rev_date=?", (d1,)).fetchone()[0]
            if old is not None:
                w.append("Đã nạp ngày này rồi, số tiền không đổi." if abs(old - tot) < 0.01 else
                         f"Đã có doanh thu ngày này: {old:,.2f} → sẽ bị thay bằng số mới.")
    elif kind == "PAYMENT":
        p = I.parse_payment(path)
        d1, d2, n, tot = p["from"], p["to"], len(p["items"]), p["total"]
        if d1:
            old = con.execute("SELECT COUNT(*), COALESCE(SUM(amount),0) FROM payment_rev WHERE pay_date BETWEEN ? AND ?", (d1, d2)).fetchone()
            nos = {i["invoice_no"] for i in p["items"]}
            miss = [r for r in con.execute("SELECT invoice_no, amount FROM payment_rev WHERE pay_date BETWEEN ? AND ?", (d1, d2))
                    if r["invoice_no"] and r["invoice_no"] not in nos]
            if old[0]:
                w.append(f"Kỳ này đang có {old[0]} hóa đơn, tổng {old[1]:,.2f} → sẽ thay bằng file mới.")
            if miss:
                w.append(f"CẢNH BÁO: {len(miss)} hóa đơn đang có (tổng {sum(r['amount'] for r in miss):,.2f}) không nằm trong file → sẽ bị xóa. "
                         "Kiểm tra file có xuất đủ không.")
    elif kind == "SAOKE":
        with open(path, "rb") as f:
            p = bank.parse(f.read(), filename)
        ds = [r["date"] for r in p["rows"]]
        d1, d2, n, tot = min(ds, default=""), max(ds, default=""), len(ds), sum(r["credit"] for r in p["rows"])
        a = con.execute("SELECT bank FROM bank_accounts WHERE account_no=?", (p["account"],)).fetchone()
        w.append(f"TK {p['account']} · " + (a["bank"] if a else f"{p['bank_guess']} (tài khoản mới)"))
        if not n:
            w.append("CẢNH BÁO: không đọc được giao dịch nào")
    elif kind == "CLHD":
        d1, d2, rs = uninv.parse(path)
        n, tot = len(rs), sum(r["amount"] for r in rs)
        old = con.execute("SELECT COUNT(*) FROM uninv WHERE NOT (d2 < ? OR d1 > ?)", (d1 or "", d2 or "")).fetchone()[0]
        if old:
            w.append(f"Đang có {old} dòng kỳ trùng → sẽ bị thay.")
    else:
        return {"d1": "", "d2": "", "n": None, "total": None, "warn": []}
    return {"d1": d1 or "", "d2": d2 or "", "n": n, "total": tot, "warn": w}
