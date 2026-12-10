"""Phiếu nhắc nộp tiền BCCS theo đơn vị (mã ERP): doanh thu ngày N (chi tiết nhân viên bán) + công nợ còn tồn đến hết ngày N.
Xuất ảnh PNG để nhân viên gửi cho trung tâm (thay cho chụp màn hình)."""
import io
import os
import sys
from datetime import date

import ledger
from db import UNMAPPED

BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def build(con, day, unit=None):
    """Danh sách phiếu nhắc cho ngày bán `day`. unit = mã ERP (None = mọi đơn vị có doanh thu hoặc còn nợ)."""
    hol = ledger.holidays(con)
    due = ledger.bccs_due(day, hol)
    cutoff = (con.execute("SELECT value FROM settings WHERE key='cutoff'").fetchone() or ["10:00"])[0]
    units = [u for u in ledger.erp_options(con) if not unit or u["code"] == unit]
    rows, _ = ledger.summary(con, "BCCS", day, day)
    by_br = {r["branch"]: r for r in rows}
    comp = {r["branch"]: r for r in ledger.compliance(con, "2000-01-01", day, asof=day)}
    expr = ledger.branch_expr("BCCS", "r")
    cards = []
    for u in units:
        brs = u["branches"]
        sales = sum(by_br[b]["rev"] for b in brs if b in by_br)
        closing = sum(by_br[b]["closing"] for b in brs if b in by_br)
        overdue = sum(by_br[b]["overdue"] or 0 for b in brs if b in by_br)
        dep_today = sum(by_br[b]["dep"] for b in brs if b in by_br)
        if abs(sales) < 0.005 and closing < 0.005 and not unit:
            continue
        ph = ",".join("?" * len(brs))
        staff = [dict(r) for r in con.execute(
            f"SELECT staff_code code, MAX(staff_name) name, SUM(amount) amt FROM bccs_rev r WHERE rev_date=? "
            f"AND {expr} IN ({ph}) GROUP BY staff_code HAVING ABS(SUM(amount))>0.005 ORDER BY amt DESC",
            [day] + brs)]
        diff = sales - sum(s["amt"] for s in staff)
        if staff and abs(diff) > 0.005:
            staff.append({"code": "(Chênh lệch TH_CN / không có chi tiết NV)", "name": "", "amt": diff})
        unpaid = []
        for b in brs:
            for x in comp.get(b, {}).get("days", []):
                if x["left"] > 0.005:
                    unpaid.append({"day": x["day"], "due": x["due"], "amount": x["amount"], "left": x["left"],
                                   # hết ngày hạn mà chưa nộp đủ = quá hạn (đồng bộ cột Nợ quá hạn / tuổi nợ)
                                   "late": max(0, (date.fromisoformat(day) - date.fromisoformat(x["due"])).days + 1)})
        unpaid.sort(key=lambda x: x["day"])
        opening_left = closing - sum(x["left"] for x in unpaid)
        cards.append({"cutoff": cutoff, "code": u["code"], "name": u["name"], "day": day, "due": due, "sales": sales, "staff": staff,
                      "closing": closing, "overdue": overdue, "dep_today": dep_today, "unpaid": unpaid,
                      "opening_left": opening_left if abs(opening_left) > 0.005 else 0.0})
    cards.sort(key=lambda c: -c["closing"])
    return cards


WD_VI = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ nhật"]
WD_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _dmy(s):
    return f"{s[8:10]}/{s[5:7]}/{s[:4]}"


def money(v):
    return f"{v:,.2f}"


def text(card, lang="vi"):
    """Nội dung dạng chữ (dán vào tin nhắn)."""
    T = (lambda vi, en: en) if lang == "en" else (lambda vi, en: vi)
    wd = (WD_EN if lang == "en" else WD_VI)[date.fromisoformat(card["day"]).weekday()]
    L = [T("NHẮC NỘP TIỀN BÁN HÀNG", "SALES DEPOSIT REMINDER") + f" – {card['code']} {card['name']}",
         T(f"Ngày bán: {wd} {_dmy(card['day'])}", f"Sales day: {wd} {_dmy(card['day'])}") +
         T(f" · Hạn nộp: trước {card['cutoff']} {_dmy(card['due'])}", f" · Due: before {card['cutoff']} {_dmy(card['due'])}"),
         "",
         T(f"1. Doanh thu ngày {_dmy(card['day'])}: {money(card['sales'])} USD",
           f"1. Sales on {_dmy(card['day'])}: {money(card['sales'])} USD")]
    for s in card["staff"]:
        L.append(f"   - {s['code']}{(' ' + s['name']) if s['name'] else ''}: {money(s['amt'])}")
    L += ["", T(f"2. Công nợ còn tồn đến hết ngày {_dmy(card['day'])}: {money(card['closing'])} USD",
               f"2. Outstanding as of {_dmy(card['day'])}: {money(card['closing'])} USD")]
    if card["overdue"] > 0.005:
        L.append(T(f"   Trong đó QUÁ HẠN: {money(card['overdue'])} USD", f"   of which OVERDUE: {money(card['overdue'])} USD"))
    if card["opening_left"]:
        L.append(T(f"   - Số dư đầu kỳ: {money(card['opening_left'])}", f"   - Opening balance: {money(card['opening_left'])}"))
    for x in card["unpaid"]:
        st = (T(f"quá hạn {x['late']} ngày", f"overdue {x['late']} days") if x["late"] > 0
              else T(f"hạn {_dmy(x['due'])}", f"due {_dmy(x['due'])}"))
        L.append(T(f"   - Bán {_dmy(x['day'])}: còn {money(x['left'])} ({st})",
                   f"   - Sold {_dmy(x['day'])}: {money(x['left'])} left ({st})"))
    if card["dep_today"] > 0.005:
        L.append(T(f"   (Đã nộp trong ngày {_dmy(card['day'])}: {money(card['dep_today'])})",
                   f"   (Deposited on {_dmy(card['day'])}: {money(card['dep_today'])})"))
    L += ["", T("Đề nghị trung tâm nộp đủ tiền đúng hạn. Xin cảm ơn!", "Please deposit in full on time. Thank you!")]
    return "\n".join(L)


def png(card, lang="vi"):
    """Vẽ phiếu nhắc thành ảnh PNG (font DejaVu kèm theo app để hiện đủ dấu tiếng Việt)."""
    from PIL import Image, ImageDraw, ImageFont
    fd = os.path.join(BASE, "fonts")
    F = lambda sz, b=False: ImageFont.truetype(os.path.join(fd, "DejaVuSans-Bold.ttf" if b else "DejaVuSans.ttf"), sz)
    T = (lambda vi, en: en) if lang == "en" else (lambda vi, en: vi)
    W, P = 900, 28
    rows = []      # (kind, left, right, style)
    wd = (WD_EN if lang == "en" else WD_VI)[date.fromisoformat(card["day"]).weekday()]
    rows.append(("sec", T(f"1. DOANH THU NGÀY {_dmy(card['day'])}", f"1. SALES ON {_dmy(card['day'])}"), money(card["sales"]), None))
    for s in card["staff"]:
        rows.append(("row", f"{s['code']}{('  ' + s['name']) if s['name'] else ''}", money(s["amt"]), None))
    if not card["staff"]:
        rows.append(("row", T("(không có chi tiết nhân viên)", "(no staff detail)"), "", "muted"))
    rows.append(("gap", "", "", None))
    rows.append(("sec", T(f"2. CÔNG NỢ CÒN TỒN ĐẾN HẾT {_dmy(card['day'])}", f"2. OUTSTANDING AS OF {_dmy(card['day'])}"),
                 money(card["closing"]), None))
    if card["overdue"] > 0.005:
        rows.append(("row", T("Trong đó QUÁ HẠN", "of which OVERDUE"), money(card["overdue"]), "bad"))
    if card["opening_left"]:
        rows.append(("row", T("Số dư đầu kỳ", "Opening balance"), money(card["opening_left"]), None))
    for x in card["unpaid"]:
        st = (T(f"quá hạn {x['late']} ngày", f"overdue {x['late']} d") if x["late"] > 0
              else T(f"hạn {_dmy(x['due'])}", f"due {_dmy(x['due'])}"))
        rows.append(("row", T(f"Bán {_dmy(x['day'])}  ·  {st}", f"Sold {_dmy(x['day'])}  ·  {st}"), money(x["left"]),
                     "bad" if x["late"] > 0 else None))
    if card["dep_today"] > 0.005:
        rows.append(("row", T(f"Đã nộp trong ngày {_dmy(card['day'])}", f"Deposited on {_dmy(card['day'])}"),
                     money(card["dep_today"]), "good"))
    H = 150 + sum(44 if k == "sec" else 16 if k == "gap" else 30 for k, *_ in rows) + 70
    img = Image.new("RGB", (W, H), "white")
    g = ImageDraw.Draw(img)
    g.rectangle([0, 0, W, 108], fill="#1f3b57")
    g.text((P, 18), T("NHẮC NỘP TIỀN BÁN HÀNG", "SALES DEPOSIT REMINDER"), font=F(17, True), fill="#9fc3e6")
    g.text((P, 44), f"{card['code']} – {card['name']}", font=F(26, True), fill="white")
    g.text((P, 80), T(f"Ngày bán: {wd} {_dmy(card['day'])}   ·   Hạn nộp: trước {card['cutoff']} {_dmy(card['due'])}",
                      f"Sales day: {wd} {_dmy(card['day'])}   ·   Due: before {card['cutoff']} {_dmy(card['due'])}"),
           font=F(16), fill="#dfe8f1")
    y = 128
    col = {"bad": "#c0392b", "good": "#1e8449", "muted": "#888888", None: "#222222"}
    for k, lt, rt, st in rows:
        if k == "gap":
            y += 16
            continue
        if k == "sec":
            g.rectangle([P - 8, y, W - P + 8, y + 36], fill="#eef3f8")
            g.text((P, y + 8), lt, font=F(18, True), fill="#1f3b57")
            g.text((W - P - g.textlength(rt, font=F(20, True)), y + 6), rt, font=F(20, True), fill="#1f3b57")
            y += 44
        else:
            f = F(16)
            lt = lt if g.textlength(lt, font=f) < W - 2 * P - 170 else lt[:70] + "…"
            g.text((P + 14, y + 4), lt, font=f, fill=col[st])
            g.text((W - P - g.textlength(rt, font=f), y + 4), rt, font=f, fill=col[st])
            g.line([P + 14, y + 28, W - P, y + 28], fill="#edf0f2")
            y += 30
    y += 14
    g.text((P, y), T("Đề nghị trung tâm nộp đủ tiền đúng hạn. Xin cảm ơn!", "Please deposit in full on time. Thank you!"),
           font=F(16, True), fill="#1f3b57")
    g.text((P, y + 28), f"CongNoCN · {date.today().strftime('%d/%m/%Y')} · USD", font=F(12), fill="#999999")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
