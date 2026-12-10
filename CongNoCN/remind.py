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


# ------------------------------------------------------------------ vẽ ảnh theo TLM Design System
# Màu TLM: Brand-500 #FA4700 chỉ để nhấn (vạch đầu trang, số tiền phải nộp); nền xám nhạt Gray-50; chữ Gray-900/600;
# tiêu đề mục Brand-50 + Brand-700; quá hạn Error-600; đã nộp Success-700; cảnh báo Warning-700. Logo Telemor #FF5000.
TLM = {"brand": "#FA4700", "brand50": "#FFF4ED", "brand100": "#FFE6D6", "brand700": "#A62900", "navy": "#001A79",
       "g25": "#FDFDFD", "g50": "#FAFAFA", "g100": "#F5F5F5", "g200": "#E9EAEB", "g300": "#D5D7DA",
       "g500": "#717680", "g600": "#535862", "g700": "#414651", "g900": "#181D27",
       "err": "#D92D20", "err50": "#FEF3F2", "ok": "#067647", "ok50": "#ECFDF3", "warn": "#A15C07", "warn50": "#FFFAEB"}


def _fonts():
    from PIL import ImageFont
    fd = os.path.join(BASE, "fonts")
    # Museo Sans (font TLM) nếu máy có; không có thì DejaVu kèm app (đủ dấu tiếng Việt)
    for name in ("MuseoSans-500.otf", "MuseoSans_500.otf", "MuseoSans-500.ttf"):
        for d in (fd, "C:/Windows/Fonts", os.path.expanduser("~/Library/Fonts"), "/Library/Fonts"):
            p = os.path.join(d, name)
            if os.path.exists(p):
                return lambda sz, b=False, p=p: ImageFont.truetype(p, sz)
    return lambda sz, b=False: ImageFont.truetype(os.path.join(fd, "DejaVuSans-Bold.ttf" if b else "DejaVuSans.ttf"), sz)


def render(kicker, title, subtitle, kpis, sections, footer, lang="vi"):
    """kpis: [(nhãn, giá trị, kiểu)] ; sections: [{"title", "right", "rows": [(trái, phụ, phải, kiểu)]}]"""
    from PIL import Image, ImageDraw
    F = _fonts()
    W, P = 960, 32
    col = {"bad": TLM["err"], "good": TLM["ok"], "warn": TLM["warn"], "muted": TLM["g500"], None: TLM["g900"]}
    bgc = {"bad": TLM["err50"], "good": TLM["ok50"], "warn": TLM["warn50"], None: TLM["g50"], "brand": TLM["brand50"]}
    H = 132 + (96 if kpis else 0)
    for s in sections:
        H += 56 + sum(46 if r[1] else 34 for r in s["rows"]) + 14
    H += 120
    img = Image.new("RGB", (W, H), TLM["g50"])
    g = ImageDraw.Draw(img)
    g.rectangle([0, 0, W, 6], fill=TLM["brand"])                         # vạch Brand-500
    g.rectangle([0, 6, W, 118], fill="white")
    g.line([0, 118, W, 118], fill=TLM["g200"])
    try:
        logo = Image.open(os.path.join(BASE, "fonts", "telemor_logo.png")).convert("RGBA")
        logo = logo.resize((int(logo.width * 52 / logo.height), 52))
        img.paste(logo, (W - P - logo.width, 30), logo)
    except OSError:
        pass
    g.text((P, 22), kicker.upper(), font=F(14, True), fill=TLM["brand"])
    g.text((P, 44), title, font=F(26, True), fill=TLM["g900"])
    g.text((P, 84), subtitle, font=F(15), fill=TLM["g600"])
    y = 134
    if kpis:
        n = len(kpis)
        w = (W - 2 * P - (n - 1) * 12) / n
        for i, (lab, val, st) in enumerate(kpis):
            x = P + i * (w + 12)
            g.rounded_rectangle([x, y, x + w, y + 80], radius=10, fill="white", outline=TLM["g200"])
            g.rounded_rectangle([x, y, x + 5, y + 80], radius=2, fill=col.get(st, TLM["g300"]) if st else TLM["g300"])
            g.text((x + 18, y + 14), lab, font=F(14), fill=TLM["g600"])
            g.text((x + 18, y + 40), val, font=F(24, True), fill=col.get(st, TLM["g900"]))
        y += 96
    for s in sections:
        g.rounded_rectangle([P, y, W - P, y + 42], radius=8, fill=TLM["brand50"])
        g.text((P + 16, y + 11), s["title"], font=F(17, True), fill=TLM["brand700"])
        if s.get("right"):
            rt = s["right"]
            g.text((W - P - 16 - g.textlength(rt, font=F(19, True)), y + 9), rt, font=F(19, True), fill=TLM["brand700"])
        y += 52
        for lt, sub, rt, st in s["rows"]:
            h = 46 if sub else 34
            g.rectangle([P, y, W - P, y + h], fill="white")
            if st in ("bad", "warn", "good"):
                g.rectangle([P, y, P + 4, y + h], fill=col[st])
            f = F(16, st == "bold")
            lt = lt if g.textlength(lt, font=f) < W - 2 * P - 230 else lt[:64] + "…"
            g.text((P + 16, y + 6), lt, font=f, fill=TLM["g500"] if st == "muted" else TLM["g900"])   # chữ giữ Gray-900, màu chỉ ở vạch + số tiền
            if sub:
                sub = sub if g.textlength(sub, font=F(13)) < W - 2 * P - 230 else sub[:80] + "…"
                g.text((P + 16, y + 26), sub, font=F(13), fill=TLM["g500"])
            g.text((W - P - 16 - g.textlength(rt, font=F(16, True)), y + 6), rt, font=F(16, True),
                   fill=col.get(st if st != "bold" else None, TLM["g900"]))
            g.line([P, y + h, W - P, y + h], fill=TLM["g200"])
            y += h + 1
        y += 14
    g.text((P, y + 8), footer, font=F(16, True), fill=TLM["navy"])
    g.text((P, y + 38), f"CongNoCN · Telemor · {date.today().strftime('%d/%m/%Y')} · USD", font=F(12), fill=TLM["g500"])
    img = img.crop((0, 0, W, min(H, y + 70)))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def png(card, lang="vi"):
    T = (lambda vi, en: en) if lang == "en" else (lambda vi, en: vi)
    wd = (WD_EN if lang == "en" else WD_VI)[date.fromisoformat(card["day"]).weekday()]
    s1 = {"title": T(f"1. Doanh thu ngày {_dmy(card['day'])}", f"1. Sales on {_dmy(card['day'])}"), "right": money(card["sales"]),
          "rows": [(s["code"], s["name"], money(s["amt"]), None) for s in card["staff"]]
          or [(T("(không có chi tiết nhân viên)", "(no staff detail)"), "", "", "muted")]}
    rows2 = []
    if card["opening_left"]:
        rows2.append((T("Số dư đầu kỳ", "Opening balance"), "", money(card["opening_left"]), "bad"))
    for x in card["unpaid"]:
        st = (T(f"quá hạn {x['late']} ngày", f"overdue {x['late']} days") if x["late"] > 0
              else T(f"hạn nộp {_dmy(x['due'])}", f"due {_dmy(x['due'])}"))
        rows2.append((T(f"Bán ngày {_dmy(x['day'])}", f"Sold {_dmy(x['day'])}"), st, money(x["left"]), "bad" if x["late"] > 0 else None))
    if card["dep_today"] > 0.005:
        rows2.append((T(f"Đã nộp trong ngày {_dmy(card['day'])}", f"Deposited on {_dmy(card['day'])}"), "", money(card["dep_today"]), "good"))
    s2 = {"title": T(f"2. Công nợ còn tồn đến hết {_dmy(card['day'])}", f"2. Outstanding as of {_dmy(card['day'])}"),
          "right": money(card["closing"]), "rows": rows2 or [(T("Không còn nợ", "Nothing outstanding"), "", "", "good")]}
    kpis = [(T("Doanh thu ngày N", "Sales of day D"), money(card["sales"]), None),
            (T("Công nợ còn tồn", "Outstanding"), money(card["closing"]), "bad" if card["closing"] > 0.005 else "good"),
            (T("Trong đó quá hạn", "of which overdue"), money(card["overdue"]), "bad" if card["overdue"] > 0.005 else "good")]
    return render(T("Nhắc nộp tiền bán hàng · BCCS", "Sales deposit reminder · BCCS"), f"{card['code']} – {card['name']}",
                  T(f"Ngày bán: {wd} {_dmy(card['day'])}  ·  Hạn nộp: trước {card['cutoff']} {_dmy(card['due'])}",
                    f"Sales day: {wd} {_dmy(card['day'])}  ·  Due: before {card['cutoff']} {_dmy(card['due'])}"),
                  kpis, [s1, s2], T("Đề nghị trung tâm nộp đủ tiền đúng hạn. Xin cảm ơn!", "Please deposit in full on time. Thank you!"), lang)


# ------------------------------------------------------------------ Phiếu nhắc PAYMENT (hóa đơn gạch 1 phần / chưa gạch)
def build_payment(con, asof, unit=None, max_rows=20):
    units = [u for u in ledger.erp_options(con) if not unit or u["code"] == unit]
    expr = ledger.branch_expr("PAYMENT", "r")
    have = {r[0] for r in con.execute(f"SELECT DISTINCT {expr} FROM payment_rev r WHERE pay_date<=?", (asof,))}
    cards = []
    for u in units:
        inv = []
        for b in u["branches"]:
            if b in have:
                rows, _ = ledger.payment_alloc(con, b, asof)
                inv += [r for r in rows if r["left"] > 0.005]
        if not inv:
            continue
        part = sorted([r for r in inv if r["paid"] > 0.005], key=lambda r: -r["days"])
        none = sorted([r for r in inv if r["paid"] <= 0.005], key=lambda r: -r["days"])
        cards.append({"code": u["code"], "name": u["name"], "asof": asof, "part": part, "none": none, "max": max_rows,
                      "part_left": sum(r["left"] for r in part), "none_left": sum(r["left"] for r in none),
                      "over30": sum(r["left"] for r in inv if r["days"] > 30), "n": len(inv)})
    cards.sort(key=lambda c: -(c["part_left"] + c["none_left"]))
    return cards


def _inv_line(r, lang):
    T = (lambda vi, en: en) if lang == "en" else (lambda vi, en: vi)
    left = f"{r['subscriber'] or r['contract']} · {r['customer'] or ''}"
    sub = (f"{T('HĐ', 'Inv')} {r['invoice_no']} · {T('gạch nợ', 'collected')} {_dmy(r['pay_date'])} ({r['days']} {T('ngày', 'days')})"
           + (f" · {T('đã CK', 'paid')} {money(r['paid'])}/{money(r['amount'])}" if r["paid"] > 0.005 else f" · {r['staff_code']}"))
    return left, sub


def text_payment(c, lang="vi"):
    T = (lambda vi, en: en) if lang == "en" else (lambda vi, en: vi)
    L = [T("NHẮC THU TIỀN CƯỚC (PAYMENT)", "BILL COLLECTION REMINDER (PAYMENT)") + f" – {c['code']} {c['name']}",
         T(f"Tính đến {_dmy(c['asof'])}: còn {money(c['part_left'] + c['none_left'])} USD / {c['n']} hóa đơn",
           f"As of {_dmy(c['asof'])}: {money(c['part_left'] + c['none_left'])} USD outstanding / {c['n']} invoices"), ""]
    for title, lst, tot in ((T("1. Hóa đơn khách mới chuyển 1 phần", "1. Partly paid invoices"), c["part"], c["part_left"]),
                            (T("2. Hóa đơn khách chưa chuyển khoản", "2. Unpaid invoices"), c["none"], c["none_left"])):
        L.append(f"{title}: {len(lst)} – {money(tot)}")
        for r in lst[:c["max"]]:
            a, b = _inv_line(r, lang)
            L.append(f"   - {a}: {money(r['left'])} ({b})")
        if len(lst) > c["max"]:
            L.append(T(f"   … và {len(lst) - c['max']} hóa đơn khác", f"   … and {len(lst) - c['max']} more"))
        L.append("")
    L.append(T("Đề nghị trung tâm đôn đốc khách hàng chuyển khoản. Xin cảm ơn!", "Please follow up with customers for payment. Thank you!"))
    return "\n".join(L)


def png_payment(c, lang="vi"):
    T = (lambda vi, en: en) if lang == "en" else (lambda vi, en: vi)
    secs = []
    for title, lst, tot, st in ((T("1. Hóa đơn khách mới chuyển 1 phần", "1. Partly paid invoices"), c["part"], c["part_left"], "warn"),
                                (T("2. Hóa đơn khách chưa chuyển khoản", "2. Unpaid invoices"), c["none"], c["none_left"], "bad")):
        rows = []
        for r in lst[:c["max"]]:
            a, b = _inv_line(r, lang)
            rows.append((a, b, money(r["left"]), st if r["days"] > 30 or st == "warn" else None))
        if len(lst) > c["max"]:
            rows.append((T(f"… và {len(lst) - c['max']} hóa đơn khác (xem file Excel / bản chữ)",
                           f"… and {len(lst) - c['max']} more (see Excel / text)"), "", money(sum(r["left"] for r in lst[c["max"]:])), "muted"))
        if not rows:
            rows = [(T("Không có", "None"), "", "", "good")]
        secs.append({"title": f"{title} ({len(lst)})", "right": money(tot), "rows": rows})
    kpis = [(T("Gạch 1 phần", "Partly paid"), money(c["part_left"]), "warn" if c["part_left"] > 0.005 else "good"),
            (T("Chưa chuyển khoản", "Unpaid"), money(c["none_left"]), "bad" if c["none_left"] > 0.005 else "good"),
            (T("Quá 30 ngày", "Over 30 days"), money(c["over30"]), "bad" if c["over30"] > 0.005 else "good")]
    return render(T("Nhắc thu tiền cước · Payment", "Bill collection reminder · Payment"), f"{c['code']} – {c['name']}",
                  T(f"Tính đến {_dmy(c['asof'])}  ·  {c['n']} hóa đơn còn nợ  ·  tổng {money(c['part_left'] + c['none_left'])}",
                    f"As of {_dmy(c['asof'])}  ·  {c['n']} outstanding invoices  ·  total {money(c['part_left'] + c['none_left'])}"),
                  kpis, secs, T("Đề nghị trung tâm đôn đốc khách hàng chuyển khoản. Xin cảm ơn!",
                                "Please follow up with customers for payment. Thank you!"), lang)
