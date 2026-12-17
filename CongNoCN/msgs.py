"""Mẫu câu nhắc ngắn để copy dán vào nhóm WhatsApp hoặc email (tránh nhân viên gõ tay).
WhatsApp: *đậm*, gọn, có emoji. Email: có dòng Tiêu đề + thân thư lịch sự."""
from remind import _dmy, money


def _T(lang):
    return (lambda vi, en: en) if lang == "en" else (lambda vi, en: vi)


# ---------------------------------------------------------------- BCCS: nhắc nộp tiền bán hàng
def bccs(c, lang="vi", view="period"):
    T = _T(lang)
    pr = f"{_dmy(c['d1'])}" + (f" → {_dmy(c['d2'])}" if c.get("d2") and c["d2"] != c["d1"] else "")
    if view == "period":
        due, days = c["p_left"], [(x["day"], x["left"]) for x in c["p_days"] if x["left"] > 0.005]
    else:
        due, days = c["closing"], [(x["day"], x["left"]) for x in c.get("unpaid", [])]
    lines_wa = "\n".join(f"• {_dmy(d)}: *{money(a)}*" for d, a in days[:15])
    lines_m = "\n".join(f"  - {T('Doanh thu ngày', 'Sales of')} {_dmy(d)}: {money(a)} USD" for d, a in days[:31])
    over = min(c.get("overdue", 0) or 0, due)
    due_s = T(f"trước {c.get('cutoff', '10:00')} ngày {_dmy(c['due'])}", f"before {c.get('cutoff', '10:00')} on {_dmy(c['due'])}") if c.get("due") else ""
    wa = "\n".join(x for x in [
        T(f"🔔 *NHẮC NỘP TIỀN BÁN HÀNG – {c['code']}*", f"🔔 *SALES DEPOSIT REMINDER – {c['code']}*"),
        T(f"Kính gửi anh/chị {c['name']},", f"Dear {c['name']} team,"),
        T(f"Doanh thu bán hàng kỳ {pr} còn *{money(due)} USD* chưa nộp", f"Sales for {pr}: *{money(due)} USD* not yet deposited")
        + (T(f" (trong đó *quá hạn {money(over)}*)", f" (of which *{money(over)} overdue*)") if over > 0.005 else "") + ":",
        lines_wa,
        (T(f"⏰ Hạn nộp: {due_s}", f"⏰ Due: {due_s}") if due_s else ""),
        T("Đề nghị chi nhánh nộp đủ tiền đúng hạn và gửi giấy nộp tiền vào nhóm. Xin cảm ơn! 🙏",
          "Please deposit in full on time and post the deposit slip in this group. Thank you! 🙏")] if x)
    mail = "\n".join([
        T(f"Tiêu đề: [Nhắc nộp tiền] {c['code']} – còn {money(due)} USD chưa nộp (kỳ {pr})",
          f"Subject: [Deposit reminder] {c['code']} – {money(due)} USD not yet deposited ({pr})"), "",
        T(f"Kính gửi: Chi nhánh {c['code']} – {c['name']},", f"Dear {c['code']} – {c['name']},"), "",
        T(f"Phòng Kế toán xin thông báo: đến {_dmy(c['asof'])}, doanh thu bán hàng kỳ {pr} của chi nhánh còn {money(due)} USD chưa nộp"
          + (f", trong đó quá hạn {money(over)} USD" if over > 0.005 else "") + ". Chi tiết:",
          f"As of {_dmy(c['asof'])}, sales for {pr} still have {money(due)} USD not deposited"
          + (f", of which {money(over)} USD overdue" if over > 0.005 else "") + ". Details:"),
        lines_m, "",
        (T(f"Hạn nộp: {due_s}.", f"Due: {due_s}.") if due_s else ""),
        T("Đề nghị chi nhánh nộp đủ số tiền trên và gửi lại chứng từ nộp tiền để Kế toán đối chiếu. "
          "Nếu đã nộp, vui lòng phản hồi kèm giấy nộp tiền.",
          "Please deposit the amount above and send the deposit slip back to Accounting for reconciliation. "
          "If already deposited, please reply with the slip."), "",
        T("Trân trọng,", "Best regards,"), T("Phòng Kế toán – Telemor", "Accounting Department – Telemor")])
    return wa, mail


# ---------------------------------------------------------------- PAYMENT: nhắc thu cước
def payment(c, lang="vi"):
    T = _T(lang)
    tot = c["part_left"] + c["none_left"]
    pr = _dmy(c["d1"]) + (f" → {_dmy(c['d2'])}" if c["d2"] != c["d1"] else "")
    top = sorted(c["part"] + c["none"], key=lambda r: -r["left"])
    wa_l = "\n".join(f"• {r['customer'] or r['contract']} ({r['invoice_no']}): *{money(r['left'])}*" for r in top[:10])
    more = len(top) - 10
    wa = "\n".join(x for x in [
        T(f"🔔 *NHẮC THU TIỀN CƯỚC – {c['code']}*", f"🔔 *BILL COLLECTION REMINDER – {c['code']}*"),
        T(f"Kính gửi anh/chị {c['name']},", f"Dear {c['name']} team,"),
        T(f"Hóa đơn gạch nợ kỳ {pr} còn *{money(tot)} USD* / {c['n']} hóa đơn khách chưa chuyển khoản đủ:",
          f"Invoices collected {pr}: *{money(tot)} USD* / {c['n']} invoices not fully paid by customers:"),
        wa_l, (T(f"… và {more} hóa đơn khác (xem file đính kèm)", f"… and {more} more (see attachment)") if more > 0 else ""),
        T("Đề nghị chi nhánh đôn đốc khách hàng chuyển khoản. Xin cảm ơn! 🙏", "Please follow up with customers for payment. Thank you! 🙏")] if x)
    mail_l = "\n".join(f"  - {r['invoice_no']} · {r['contract']} · {r['customer'] or ''}: {money(r['left'])} USD" for r in top[:50])
    mail = "\n".join([
        T(f"Tiêu đề: [Nhắc thu cước] {c['code']} – {c['n']} hóa đơn còn {money(tot)} USD", f"Subject: [Collection reminder] {c['code']} – {c['n']} invoices, {money(tot)} USD outstanding"), "",
        T(f"Kính gửi: Chi nhánh {c['code']} – {c['name']},", f"Dear {c['code']} – {c['name']},"), "",
        T(f"Đến {_dmy(c['asof'])}, các hóa đơn gạch nợ kỳ {pr} còn {money(tot)} USD ({c['n']} hóa đơn) khách hàng chưa chuyển khoản đủ:",
          f"As of {_dmy(c['asof'])}, invoices collected {pr} still have {money(tot)} USD ({c['n']} invoices) not fully paid:"),
        mail_l, (T(f"  … và {len(top) - 50} hóa đơn khác (xem file Excel đính kèm)", f"  … and {len(top) - 50} more (see attached Excel)") if len(top) > 50 else ""), "",
        T("Đề nghị chi nhánh đôn đốc khách hàng chuyển khoản và phản hồi tình hình cho Kế toán.", "Please follow up with customers and update Accounting on the status."), "",
        T("Trân trọng,", "Best regards,"), T("Phòng Kế toán – Telemor", "Accounting Department – Telemor")])
    return wa, mail


# ---------------------------------------------------------------- Doanh thu chưa lập hóa đơn
def uninv(branch, name, rows, lang="vi"):
    T = _T(lang)
    d1, d2 = min(r["d1"] for r in rows), max(r["d2"] for r in rows)
    tot = sum(r["amount"] for r in rows)
    st = {}
    for r in rows:
        s = st.setdefault(r["staff_code"], [r["staff_name"], 0.0])
        s[1] += r["amount"]
    sts = sorted(st.items(), key=lambda kv: -kv[1][1])
    wa = "\n".join(x for x in [
        T(f"🧾 *NHẮC LẬP HÓA ĐƠN – {branch}*", f"🧾 *INVOICE REMINDER – {branch}*"),
        T(f"Kính gửi anh/chị {name},", f"Dear {name} team,"),
        T(f"Doanh thu bán hàng {_dmy(d1)} → {_dmy(d2)} còn *{money(tot)} USD* chưa lập hóa đơn:",
          f"Sales {_dmy(d1)} → {_dmy(d2)}: *{money(tot)} USD* not yet invoiced:"),
        "\n".join(f"• {k} {v[0]}: *{money(v[1])}*" for k, v in sts[:15]),
        (T(f"… và {len(sts) - 15} nhân viên khác", f"… and {len(sts) - 15} more staff") if len(sts) > 15 else ""),
        T("Đề nghị các nhân viên trên lập hóa đơn ngay trong hôm nay. Xin cảm ơn! 🙏", "Please issue the invoices today. Thank you! 🙏")] if x)
    mail = "\n".join([
        T(f"Tiêu đề: [Nhắc lập hóa đơn] {branch} – {money(tot)} USD doanh thu chưa lập HĐ ({_dmy(d1)} → {_dmy(d2)})",
          f"Subject: [Invoice reminder] {branch} – {money(tot)} USD sales not invoiced ({_dmy(d1)} → {_dmy(d2)})"), "",
        T(f"Kính gửi: Chi nhánh {branch} – {name},", f"Dear {branch} – {name},"), "",
        T(f"Theo báo cáo hệ thống, doanh thu bán hàng từ {_dmy(d1)} đến {_dmy(d2)} của chi nhánh còn {money(tot)} USD chưa lập hóa đơn, chi tiết theo nhân viên:",
          f"According to the system report, sales from {_dmy(d1)} to {_dmy(d2)} still have {money(tot)} USD not invoiced, by staff:"),
        "\n".join(f"  - {k} {v[0]}: {money(v[1])} USD" for k, v in sts), "",
        T("Đề nghị chi nhánh nhắc nhân viên lập hóa đơn đầy đủ cho các giao dịch trên. Chi tiết từng mặt hàng xem file đính kèm.",
          "Please make sure invoices are issued for the transactions above. Item details are in the attachment."), "",
        T("Trân trọng,", "Best regards,"), T("Phòng Kế toán – Telemor", "Accounting Department – Telemor")])
    return wa, mail
