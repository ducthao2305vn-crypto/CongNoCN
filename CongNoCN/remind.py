"""Phiếu nhắc nộp tiền BCCS theo đơn vị (mã ERP): doanh thu ngày N (chi tiết nhân viên bán) + công nợ còn tồn đến hết ngày N.
Xuất ảnh PNG để nhân viên gửi cho trung tâm (thay cho chụp màn hình)."""
import io
import os
import sys
from datetime import date

import ledger
from db import UNMAPPED

BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def build(con, d1, d2=None, unit=None, with_opening=True, asof=None):
    """Phiếu nhắc BCCS cho kỳ bán [d1, d2] (mặc định 1 ngày). Tình trạng nộp tính đến `asof` (mặc định hôm nay).
    with_opening=True: nhắc cả nợ cũ (ngày bán trước kỳ + số dư đầu kỳ); False: chỉ nhắc phần phát sinh trong kỳ."""
    d2 = d2 or d1
    asof = max(asof or date.today().isoformat(), d2)
    hol = ledger.holidays(con)
    due = ledger.bccs_due(d2, hol)
    cutoff = (con.execute("SELECT value FROM settings WHERE key='cutoff'").fetchone() or ["10:00"])[0]
    units = [u for u in ledger.erp_options(con) if not unit or u["code"] == unit]
    comp = {r["branch"]: r for r in ledger.compliance(con, "2000-01-01", d2, asof=asof)}
    sm = {r["branch"]: r for r in ledger.summary(con, "BCCS", d1, d2)[0]}      # dư nợ đầu kỳ (trước d1) + DT kỳ
    depall = {r[0]: r[1] for r in con.execute("SELECT branch_code, SUM(amount) FROM deposits WHERE service='BCCS' "
                                               "AND dep_date BETWEEN ? AND ? GROUP BY branch_code", (d1, asof))}
    rev = {}
    for dt, br, amt in ledger.revenue_rows(con, "BCCS", d2):
        if dt >= d1:
            rev[br] = rev.get(br, 0.0) + amt
    expr = ledger.branch_expr("BCCS", "r")
    cards = []
    for u in units:
        brs = u["branches"]
        sales = sum(rev.get(b, 0.0) for b in brs)
        unpaid, opening_left = [], 0.0
        for b in brs:
            c = comp.get(b, {})
            if with_opening:
                opening_left += c.get("opening_left", 0.0)
            for x in c.get("days", []):
                if x["left"] > 0.005 and (with_opening or x["day"] >= d1):
                    late = max(0, (date.fromisoformat(asof) - date.fromisoformat(x["due"])).days + (1 if asof > x["due"] else 0))
                    unpaid.append({"day": x["day"], "due": x["due"], "amount": x["amount"], "left": x["left"], "late": late,
                                   "old": x["day"] < d1})
        unpaid.sort(key=lambda x: x["day"])
        # (1) doanh thu kỳ đã nộp chưa: tiền nộp phân bổ FIFO cho từng ngày bán trong kỳ
        pdays = [x for b in brs for x in comp.get(b, {}).get("days", []) if d1 <= x["day"] <= d2]
        p_paid = sum(x["paid"] for x in pdays)
        p_ontime = sum(x["paid_by_due"] for x in pdays)
        p_left = sum(x["left"] for x in pdays)
        p_sales = sum(x["amount"] for x in pdays)
        if p_sales <= 0.005:
            pst = "NONE"
        elif p_left <= 0.005:
            pst = "OK" if p_sales - p_ontime <= 0.005 else "LATE"
        elif p_paid > 0.005:
            pst = "PART"
        else:
            pst = "NOPAY"
        # (2) số dư: đầu kỳ (trước d1) + doanh thu kỳ − đã nộp (từ d1 đến asof) = còn lại
        ob = sum((sm[b]["opening"] if b in sm else 0.0) for b in brs)
        dep_all = sum(depall.get(b, 0.0) for b in brs)
        bal = {"opening": ob, "sales": sales, "dep": dep_all, "closing": ob + sales - dep_all}
        tl = timeline(con, brs, d1, d2, asof, ob, hol)
        closing = sum(x["left"] for x in unpaid) + opening_left
        overdue = sum(x["left"] for x in unpaid if x["late"] > 0) + opening_left
        if abs(sales) < 0.005 and closing < 0.005 and abs(bal["closing"]) < 0.005 and not unit:
            continue
        ph = ",".join("?" * len(brs))
        staff = [dict(r) for r in con.execute(
            f"SELECT staff_code code, MAX(staff_name) name, SUM(amount) amt FROM bccs_rev r WHERE rev_date BETWEEN ? AND ? "
            f"AND {expr} IN ({ph}) GROUP BY staff_code HAVING ABS(SUM(amount))>0.005 ORDER BY amt DESC",
            [d1, d2] + brs)]
        diff = sales - sum(s["amt"] for s in staff)
        if staff and abs(diff) > 0.005:
            staff.append({"code": "(Chênh lệch TH_CN / không có chi tiết NV)", "name": "", "amt": diff})
        dep = con.execute(f"SELECT COALESCE(SUM(amount),0) FROM deposits WHERE service='BCCS' AND dep_date BETWEEN ? AND ? "
                          f"AND branch_code IN ({ph})", [d1, asof] + brs).fetchone()[0]
        cards.append({"cutoff": cutoff, "code": u["code"], "name": u["name"], "day": d2, "d1": d1, "d2": d2, "asof": asof,
                      "due": due, "sales": sales, "staff": staff, "closing": closing, "overdue": overdue,
                      "dep_today": dep, "unpaid": unpaid, "opening_left": opening_left if abs(opening_left) > 0.005 else 0.0,
                      "with_opening": with_opening, "p_paid": p_paid, "p_ontime": p_ontime, "p_left": p_left,
                      "p_sales": p_sales, "p_status": pst, "bal": bal, "tl": tl, "p_days": sorted(pdays, key=lambda x: x["day"])})
    cards.sort(key=lambda c: -c["closing"])
    return cards


def timeline(con, brs, d1, d2, asof, opening, hol):
    """Sổ theo ngày: đầu kỳ → doanh thu ngày N → tiền nộp (trả cho đầu kỳ / ngày bán nào) → số dư, đến ngày báo cáo.
    Tiền nộp trả FIFO: số dư đầu kỳ trước, rồi ngày bán cũ nhất."""
    from datetime import timedelta as _td
    ph = ",".join("?" * len(brs))
    rev = {}
    for r in con.execute(f"SELECT rev_date, SUM(amount) FROM bccs_check WHERE rev_date BETWEEN ? AND ? AND branch_code IN ({ph}) "
                         "GROUP BY rev_date", [d1, d2] + brs):
        rev[r[0]] = r[1]
    deps = {}
    for r in con.execute(f"SELECT dep_date, SUM(amount), GROUP_CONCAT(COALESCE(dep_time,''),' ') FROM deposits WHERE service='BCCS' "
                         f"AND dep_date BETWEEN ? AND ? AND branch_code IN ({ph}) GROUP BY dep_date", [d1, asof] + brs):
        deps[r[0]] = (r[1], " ".join(t for t in r[2].split() if t))
    mode = ledger.alloc_mode(con)
    queue = []                                   # [nhãn, ngày bán, hạn, còn nợ]
    if opening > 0.005:
        queue.append(["OPEN", None, None, opening])
    rows, bal = [], opening
    x = date.fromisoformat(d1)
    end = date.fromisoformat(asof)
    paid_detail = {}                             # ngày bán -> [(ngày nộp, số tiền)]
    while x <= end:
        k = x.isoformat()
        rv = rev.get(k, 0.0)
        if rv > 0.005:
            queue.append(["DAY", k, ledger.bccs_due(k, hol), rv])
        dep, tm = deps.get(k, (0.0, ""))
        alloc, rest = [], dep
        order = ([q for q in queue if q[0] == "DAY" and q[2] == k] if mode == "due" else []) + queue
        for q in order:
            if rest <= 0.005:
                break
            if q[3] <= 0.005:
                continue
            take = min(rest, q[3])
            q[3] -= take
            rest -= take
            alloc.append((q[1], take, q[2]))
            if q[1]:
                paid_detail.setdefault(q[1], []).append((k, take))
        bal += rv - dep
        if rv > 0.005 or dep > 0.005:
            rows.append({"day": k, "rev": rv, "dep": dep, "time": tm, "alloc": alloc, "over": rest if rest > 0.005 else 0.0,
                         "bal": bal, "off": hol.is_off(k)})
        x += _td(days=1)
    days = []
    for q in queue:
        if q[0] != "DAY":
            continue
        pays = paid_detail.get(q[1], [])
        last = max((p[0] for p in pays), default=None)
        days.append({"day": q[1], "due": q[2], "amount": rev.get(q[1], 0.0), "left": q[3], "last_pay": last,
                     "late": bool(last and last > q[2]) or (q[3] > 0.005 and asof > q[2])})
    return {"rows": rows, "opening": opening, "open_left": queue[0][3] if queue and queue[0][0] == "OPEN" else 0.0,
            "days": days, "closing": bal}


def _period(c, T):
    return _dmy(c["d1"]) if c["d1"] == c["d2"] else f"{_dmy(c['d1'])} → {_dmy(c['d2'])}"


WD_VI = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ nhật"]
WD_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _dmy(s):
    return f"{s[8:10]}/{s[5:7]}/{s[:4]}"


def money(v):
    return f"{v:,.2f}"


def text(card, lang="vi", view="period"):
    """Nội dung dạng chữ (dán vào tin nhắn)."""
    T = (lambda vi, en: en) if lang == "en" else (lambda vi, en: vi)
    if view == "timeline":
        tl = card["tl"]
        L = [T("DIỄN BIẾN CÔNG NỢ BÁN HÀNG", "SALES RECEIVABLE DAY BY DAY") + f" – {card['code']} {card['name']}",
             T(f"Số dư đầu kỳ: {money(tl['opening'])}", f"Opening balance: {money(tl['opening'])}")]
        for x in tl["rows"]:
            seg = []
            if x["rev"] > 0.005:
                seg.append(T(f"DT bán +{money(x['rev'])}", f"sales +{money(x['rev'])}"))
            if x["dep"] > 0.005:
                seg.append(T("nộp ", "deposit ") + f"−{money(x['dep'])} (" + ", ".join(
                    (T("đầu kỳ", "opening") if a[0] is None else _dmy(a[0])[:5]) + f" {money(a[1])}" for a in x["alloc"]) + ")")
            L.append(f"{_dmy(x['day'])}: " + "; ".join(seg) + T(f" → số dư {money(x['bal'])}", f" → balance {money(x['bal'])}"))
        L.append(T(f"= Còn lại: {money(tl['closing'])}", f"= Remaining: {money(tl['closing'])}"))
        bad = [d for d in tl["days"] if d["left"] > 0.005]
        if bad or tl["open_left"] > 0.005:
            L.append(T("Ngày nộp không hết:", "Days not fully paid:"))
            if tl["open_left"] > 0.005:
                L.append(T(f"   - Số dư đầu kỳ còn {money(tl['open_left'])}", f"   - Opening left {money(tl['open_left'])}"))
            L += [T(f"   - Bán {_dmy(d['day'])}: còn {money(d['left'])}", f"   - Sold {_dmy(d['day'])}: {money(d['left'])} left") for d in bad]
        return "\n".join(L)
    if view in ("period", "balance"):
        pr = _period(card, T)
        stn = (ST_EN if lang == "en" else ST_VI)[card["p_status"]]
        L = [T("NHẮC NỘP TIỀN BÁN HÀNG", "SALES DEPOSIT REMINDER") + f" – {card['code']} {card['name']}",
             T(f"Kỳ bán {pr} · tình trạng đến {_dmy(card['asof'])}", f"Sales {pr} · as of {_dmy(card['asof'])}"), ""]
        if view == "period":
            L.append(T(f"Doanh thu {money(card['p_sales'])} · đã nộp {money(card['p_paid'])} · còn thiếu {money(card['p_left'])} → {stn}",
                       f"Sales {money(card['p_sales'])} · paid {money(card['p_paid'])} · short {money(card['p_left'])} → {stn}"))
            for x in card["p_days"]:
                L.append(T(f"   - Bán {_dmy(x['day'])}: DT {money(x['amount'])}, đã nộp {money(x['paid'])}, còn {money(x['left'])}",
                           f"   - Sold {_dmy(x['day'])}: sales {money(x['amount'])}, paid {money(x['paid'])}, left {money(x['left'])}"))
            L.append(T("Nhân viên bán:", "Salespeople:"))
            L += [f"   - {s['code']} {s['name']}: {money(s['amt'])}" for s in card["staff"]]
        else:
            b = card["bal"]
            L += [T(f"Dư nợ đầu kỳ: {money(b['opening'])}", f"Opening balance: {money(b['opening'])}"),
                  T(f"+ Doanh thu kỳ: {money(b['sales'])}", f"+ Period sales: {money(b['sales'])}"),
                  T(f"− Đã nộp ({_dmy(card['d1'])} → {_dmy(card['asof'])}): {money(b['dep'])}", f"− Deposited ({_dmy(card['d1'])} → {_dmy(card['asof'])}): {money(b['dep'])}"),
                  T(f"= Còn lại phải nộp: {money(b['closing'])}", f"= Remaining due: {money(b['closing'])}")]
        L += ["", T("Đề nghị trung tâm nộp đủ tiền đúng hạn. Xin cảm ơn!", "Please deposit in full on time. Thank you!")]
        return "\n".join(L)
    pr = _period(card, T)
    L = [T("NHẮC NỘP TIỀN BÁN HÀNG", "SALES DEPOSIT REMINDER") + f" – {card['code']} {card['name']}",
         T(f"Kỳ bán: {pr}", f"Sales period: {pr}") +
         T(f" · Hạn nộp: trước {card['cutoff']} {_dmy(card['due'])}", f" · Due: before {card['cutoff']} {_dmy(card['due'])}") +
         T(f" · Tình trạng đến {_dmy(card['asof'])}", f" · Status as of {_dmy(card['asof'])}"),
         "",
         T(f"1. Doanh thu kỳ {pr}: {money(card['sales'])} USD", f"1. Sales {pr}: {money(card['sales'])} USD")]
    for s in card["staff"]:
        L.append(f"   - {s['code']}{(' ' + s['name']) if s['name'] else ''}: {money(s['amt'])}")
    L += ["", T(f"2. Công nợ còn phải nộp ({'gồm nợ cũ' if card['with_opening'] else 'chỉ phát sinh trong kỳ'}): {money(card['closing'])} USD",
               f"2. Amount still due ({'incl. earlier debt' if card['with_opening'] else 'period only'}): {money(card['closing'])} USD")]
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
        L.append(T(f"   (Đã nộp từ {_dmy(card['d1'])} đến {_dmy(card['asof'])}: {money(card['dep_today'])})",
                   f"   (Deposited {_dmy(card['d1'])} → {_dmy(card['asof'])}: {money(card['dep_today'])})"))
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


ROWS_PER_PAGE = 26


def render(kicker, title, subtitle, kpis, sections, footer, lang="vi"):
    """Chia phiếu dài thành nhiều trang ảnh (mỗi trang tối đa ROWS_PER_PAGE dòng). Trả về [png, png, ...]."""
    flat = [(si, row) for si, s in enumerate(sections) for row in s["rows"]]
    if len(flat) <= ROWS_PER_PAGE + 4:
        return [_render_page(kicker, title, subtitle, kpis, sections, footer, lang)]
    chunks = [flat[i:i + ROWS_PER_PAGE] for i in range(0, len(flat), ROWS_PER_PAGE)]
    n, out = len(chunks), []
    for pi, ch in enumerate(chunks, 1):
        secs = []
        for si, s in enumerate(sections):
            rows = [row for sj, row in ch if sj == si]
            if rows:
                cont = any(sj == si for sj, _ in flat[:flat.index(ch[0])]) if ch else False
                secs.append({"title": s["title"] + ((" " + ("(tiếp)" if lang != "en" else "(cont.)")) if cont else ""),
                             "right": s.get("right"), "rows": rows})
        pg = (f" · Trang {pi}/{n}" if lang != "en" else f" · Page {pi}/{n}")
        out.append(_render_page(kicker + pg, title, subtitle, kpis if pi == 1 else [], secs,
                                footer if pi == n else (("Xem tiếp trang sau →" if lang != "en" else "Continued on next page →")), lang))
    return out


def _render_page(kicker, title, subtitle, kpis, sections, footer, lang="vi"):
    """kpis: [(nhãn, giá trị, kiểu)] ; sections: [{"title", "right", "rows": [(trái, phụ, phải, kiểu)]}]"""
    from PIL import Image, ImageDraw
    F = _fonts()
    W, P = 960, 32
    col = {"bad": TLM["err"], "good": TLM["ok"], "warn": TLM["warn"], "muted": TLM["g500"], None: TLM["g900"]}
    bgc = {"bad": TLM["err50"], "good": TLM["ok50"], "warn": TLM["warn50"], None: TLM["g50"], "brand": TLM["brand50"]}
    H = 132 + (96 if kpis else 0)
    for s in sections:
        H += 56 + sum((46 + 16 * (len(r[1]) // 95)) if r[1] else 34 for r in s["rows"]) + 14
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
            subs = []
            if sub:                                            # xuống dòng phần chữ phụ nếu dài
                words, cur = sub.split(" "), ""
                for w_ in words:
                    if g.textlength(cur + " " + w_, font=F(13)) > W - 2 * P - 200 and cur:
                        subs.append(cur)
                        cur = w_
                    else:
                        cur = (cur + " " + w_).strip()
                subs.append(cur)
            h = (30 + 16 * len(subs)) if subs else 34
            g.rectangle([P, y, W - P, y + h], fill="white")
            if st in ("bad", "warn", "good"):
                g.rectangle([P, y, P + 4, y + h], fill=col[st])
            f = F(16, st == "bold")
            lt = lt if g.textlength(lt, font=f) < W - 2 * P - 230 else lt[:64] + "…"
            g.text((P + 16, y + 6), lt, font=f, fill=TLM["g500"] if st == "muted" else TLM["g900"])   # chữ giữ Gray-900, màu chỉ ở vạch + số tiền
            for j_, sl in enumerate(subs):
                g.text((P + 16, y + 26 + 16 * j_), sl, font=F(13), fill=TLM["g500"])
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


ST_VI = {"OK": "Đã nộp đủ đúng hạn", "LATE": "Đã nộp đủ (trễ)", "PART": "Nộp thiếu", "NOPAY": "Chưa nộp", "NONE": "Không có DT"}
ST_EN = {"OK": "Paid in full on time", "LATE": "Paid in full (late)", "PART": "Short", "NOPAY": "Not paid", "NONE": "No sales"}


def png(card, lang="vi", view="period"):
    """view: period = doanh thu kỳ đã nộp chưa · balance = đầu kỳ / đã nộp / còn lại · full = như cũ."""
    T = (lambda vi, en: en) if lang == "en" else (lambda vi, en: vi)
    pr = _period(card, T)
    stn = (ST_EN if lang == "en" else ST_VI)[card["p_status"]]
    stc = {"OK": "good", "LATE": "warn", "PART": "warn", "NOPAY": "bad", "NONE": None}[card["p_status"]]
    head = T(f"Kỳ bán: {pr}  ·  Hạn nộp: trước {card['cutoff']} {_dmy(card['due'])}  ·  Tình trạng đến {_dmy(card['asof'])}",
             f"Sales: {pr}  ·  Due: before {card['cutoff']} {_dmy(card['due'])}  ·  Status as of {_dmy(card['asof'])}")
    if view == "period":
        rows = []
        for x in card["p_days"]:
            st = ("good" if x["left"] <= 0.005 else ("warn" if x["paid"] > 0.005 else "bad"))
            rows.append((T(f"Bán ngày {_dmy(x['day'])}", f"Sold {_dmy(x['day'])}"),
                         T(f"doanh thu {money(x['amount'])} · đã nộp {money(x['paid'])} · hạn {_dmy(x['due'])}",
                           f"sales {money(x['amount'])} · paid {money(x['paid'])} · due {_dmy(x['due'])}"),
                         T("còn ", "left ") + money(x["left"]) if x["left"] > 0.005 else T("đủ", "paid"), st))
        s1 = {"title": T(f"Doanh thu bán {pr} – đã nộp chưa?", f"Sales {pr} – paid?"), "right": stn, "rows": rows or [(T("Không có doanh thu", "No sales"), "", "", "muted")]}
        s2 = {"title": T("Nhân viên bán trong kỳ", "Salespeople in the period"), "right": money(card["sales"]),
              "rows": [(s["code"], s["name"], money(s["amt"]), None) for s in card["staff"]] or [(T("(không có chi tiết)", "(no detail)"), "", "", "muted")]}
        kpis = [(T("Doanh thu kỳ", "Period sales"), money(card["p_sales"]), None),
                (T("Đã nộp", "Paid"), money(card["p_paid"]), "good" if card["p_paid"] > 0.005 else None),
                (T("Còn thiếu", "Shortfall"), money(card["p_left"]), "bad" if card["p_left"] > 0.005 else "good")]
        return render(T("Nhắc nộp tiền · doanh thu kỳ", "Deposit reminder · period sales") + f" · {stn}", f"{card['code']} – {card['name']}", head,
                      kpis, [s1, s2], T("Đề nghị trung tâm nộp đủ doanh thu kỳ này. Xin cảm ơn!", "Please deposit this period’s sales in full. Thank you!"), lang)
    if view == "timeline":
        tl = card["tl"]
        rows = [(T(f"Số dư đầu kỳ (đến hết {_dmy(ledger.prev_day(card['d1']))})", f"Opening balance (to {_dmy(ledger.prev_day(card['d1']))})"), "",
                 money(tl["opening"]), "bad" if tl["opening"] > 0.005 else None)]
        for x in tl["rows"]:
            lt = _dmy(x["day"]) + (T(" (nghỉ)", " (off)") if x["off"] else "")
            if x["rev"] > 0.005:
                lt += T(f"  ·  DT bán +{money(x['rev'])}", f"  ·  sales +{money(x['rev'])}")
            sub = ""
            if x["dep"] > 0.005:
                lt += T(f"  ·  Nộp −{money(x['dep'])}", f"  ·  deposit −{money(x['dep'])}") + (f" {x['time']}" if x["time"] else "")
                parts = [(T("đầu kỳ", "opening") if a[0] is None else T(f"DT {_dmy(a[0])[:5]}", f"sales {_dmy(a[0])[:5]}")) + f" {money(a[1])}"
                         + ((" " + T("(trễ)", "(late)")) if a[0] and a[2] and x["day"] > a[2] else "") for a in x["alloc"]]
                if x["over"] > 0.005:
                    parts.append(T(f"nộp thừa {money(x['over'])}", f"overpaid {money(x['over'])}"))
                sub = T("trả cho: ", "applied to: ") + " · ".join(parts)
            rows.append((lt, sub, T("dư ", "bal ") + money(x["bal"]), "good" if x["dep"] > 0.005 else None))
        rows.append((T(f"= Còn lại đến {_dmy(card['asof'])}", f"= Remaining as of {_dmy(card['asof'])}"), "", money(tl["closing"]),
                     "bad" if tl["closing"] > 0.005 else "good"))
        if False:
            rows = rows[:1] + [(T(f"… {len(rows) - 69} ngày đầu (xem bản chữ / Excel)", f"… first {len(rows) - 69} days (see text / Excel)"), "", "", "muted")] + rows[-68:]
        bad = [d for d in tl["days"] if d["left"] > 0.005]
        rows2 = [(T(f"Bán ngày {_dmy(d['day'])}", f"Sold {_dmy(d['day'])}"),
                  T(f"DT {money(d['amount'])} · hạn {_dmy(d['due'])}", f"sales {money(d['amount'])} · due {_dmy(d['due'])}"),
                  T("còn ", "left ") + money(d["left"]), "bad") for d in bad]
        if tl["open_left"] > 0.005:
            rows2.insert(0, (T("Số dư đầu kỳ chưa nộp hết", "Opening not fully paid"), "", money(tl["open_left"]), "bad"))
        late = [d for d in tl["days"] if d["left"] <= 0.005 and d["late"]]
        rows2 += [(T(f"Bán ngày {_dmy(d['day'])}", f"Sold {_dmy(d['day'])}"),
                   T(f"nộp đủ ngày {_dmy(d['last_pay'])} – sau hạn {_dmy(d['due'])}", f"paid {_dmy(d['last_pay'])} – after due {_dmy(d['due'])}"), T("trễ", "late"), "warn") for d in late]
        s1 = {"title": T("Diễn biến theo ngày", "Day by day"), "right": money(tl["closing"]), "rows": rows}
        s2 = {"title": T("Những ngày nộp không hết / nộp trễ", "Days not fully paid / paid late"), "right": str(len(bad) + len(late)),
              "rows": rows2 or [(T("Tất cả ngày bán đã nộp đủ đúng hạn", "All sales days paid in full on time"), "", "", "good")]}
        kpis = [(T("Đầu kỳ", "Opening"), money(tl["opening"]), "bad" if tl["opening"] > 0.005 else None),
                (T("Doanh thu kỳ", "Period sales"), money(sum(x["rev"] for x in tl["rows"])), None),
                (T("Còn lại", "Remaining"), money(tl["closing"]), "bad" if tl["closing"] > 0.005 else "good")]
        return render(T("Nhắc nộp tiền · diễn biến theo ngày", "Deposit reminder · day by day"), f"{card['code']} – {card['name']}", head,
                      kpis, [s1, s2], T("Đề nghị trung tâm nộp đủ số còn lại. Xin cảm ơn!", "Please deposit the remaining amount. Thank you!"), lang)
    if view == "balance":
        b = card["bal"]
        rows = [(T(f"Dư nợ đầu kỳ (đến hết {_dmy(ledger.prev_day(card['d1']))})", f"Opening balance (to {_dmy(ledger.prev_day(card['d1']))})"), "", money(b["opening"]), "bad" if b["opening"] > 0.005 else None),
                (T(f"+ Doanh thu bán {pr}", f"+ Sales {pr}"), "", money(b["sales"]), None),
                (T(f"− Đã nộp {_dmy(card['d1'])} → {_dmy(card['asof'])}", f"− Deposited {_dmy(card['d1'])} → {_dmy(card['asof'])}"), "", money(b["dep"]), "good"),
                (T("= Còn lại phải nộp", "= Remaining due"), "", money(b["closing"]), "bad" if b["closing"] > 0.005 else "good")]
        s1 = {"title": T("Đối chiếu công nợ", "Balance reconciliation"), "right": money(b["closing"]), "rows": rows}
        s2 = {"title": T("Chi tiết còn nợ theo ngày bán", "Outstanding by sales day"), "right": money(card["closing"]),
              "rows": ([(T("Số dư đầu kỳ chưa nộp", "Unpaid opening balance"), "", money(card["opening_left"]), "bad")] if card["opening_left"] else []) +
                      [(T(f"Bán ngày {_dmy(x['day'])}", f"Sold {_dmy(x['day'])}"), T(f"quá hạn {x['late']} ngày", f"overdue {x['late']} days") if x["late"] else T(f"hạn {_dmy(x['due'])}", f"due {_dmy(x['due'])}"),
                        money(x["left"]), "bad" if x["late"] else None) for x in card["unpaid"]] or [(T("Không còn nợ", "Nothing outstanding"), "", "", "good")]}
        kpis = [(T("Đầu kỳ", "Opening"), money(b["opening"]), "bad" if b["opening"] > 0.005 else None),
                (T("Đã nộp", "Deposited"), money(b["dep"]), "good"),
                (T("Còn lại", "Remaining"), money(b["closing"]), "bad" if b["closing"] > 0.005 else "good")]
        return render(T("Nhắc nộp tiền · số dư công nợ", "Deposit reminder · balance"), f"{card['code']} – {card['name']}", head,
                      kpis, [s1, s2], T("Đề nghị trung tâm nộp đủ số còn lại. Xin cảm ơn!", "Please deposit the remaining amount. Thank you!"), lang)
    pr = _period(card, T)
    s1 = {"title": T(f"1. Doanh thu kỳ {pr}", f"1. Sales {pr}"), "right": money(card["sales"]),
          "rows": [(s["code"], s["name"], money(s["amt"]), None) for s in card["staff"]]
          or [(T("(không có chi tiết nhân viên)", "(no staff detail)"), "", "", "muted")]}
    rows2 = []
    if card["opening_left"]:
        rows2.append((T("Số dư đầu kỳ", "Opening balance"), "", money(card["opening_left"]), "bad"))
    for x in card["unpaid"]:
        st = (T(f"quá hạn {x['late']} ngày", f"overdue {x['late']} days") if x["late"] > 0
              else T(f"hạn nộp {_dmy(x['due'])}", f"due {_dmy(x['due'])}"))
        rows2.append((T(f"Bán ngày {_dmy(x['day'])}", f"Sold {_dmy(x['day'])}") + (T("  (nợ cũ)", "  (earlier)") if x.get("old") else ""),
                      st, money(x["left"]), "bad" if x["late"] > 0 else None))
    if card["dep_today"] > 0.005:
        rows2.append((T(f"Đã nộp {_dmy(card['d1'])} → {_dmy(card['asof'])}", f"Deposited {_dmy(card['d1'])} → {_dmy(card['asof'])}"), "", money(card["dep_today"]), "good"))
    s2 = {"title": T("2. Còn phải nộp" + (" (gồm nợ cũ)" if card["with_opening"] else " (phát sinh trong kỳ)"),
                     "2. Still due" + (" (incl. earlier debt)" if card["with_opening"] else " (period only)")),
          "right": money(card["closing"]), "rows": rows2 or [(T("Không còn nợ", "Nothing outstanding"), "", "", "good")]}
    kpis = [(T("Doanh thu kỳ", "Period sales"), money(card["sales"]), None),
            (T("Còn phải nộp", "Still due"), money(card["closing"]), "bad" if card["closing"] > 0.005 else "good"),
            (T("Trong đó quá hạn", "of which overdue"), money(card["overdue"]), "bad" if card["overdue"] > 0.005 else "good")]
    return render(T("Nhắc nộp tiền bán hàng · BCCS", "Sales deposit reminder · BCCS"), f"{card['code']} – {card['name']}",
                  T(f"Kỳ bán: {pr}  ·  Hạn nộp: trước {card['cutoff']} {_dmy(card['due'])}  ·  Tình trạng đến {_dmy(card['asof'])}",
                    f"Sales: {pr}  ·  Due: before {card['cutoff']} {_dmy(card['due'])}  ·  Status as of {_dmy(card['asof'])}"),
                  kpis, [s1, s2], T("Đề nghị trung tâm nộp đủ tiền đúng hạn. Xin cảm ơn!", "Please deposit in full on time. Thank you!"), lang)


# ------------------------------------------------------------------ Phiếu nhắc PAYMENT (hóa đơn gạch 1 phần / chưa gạch)
def build_payment(con, d1, d2=None, unit=None, with_opening=True, max_rows=10 ** 6):
    """HĐ Payment còn nợ (gạch 1 phần / chưa CK) có ngày gạch nợ trong kỳ [d1, d2]; with_opening: thêm HĐ trước kỳ còn nợ."""
    d2 = d2 or d1
    asof = max(date.today().isoformat(), d2)
    units = [u for u in ledger.erp_options(con) if not unit or u["code"] == unit]
    expr = ledger.branch_expr("PAYMENT", "r")
    have = {r[0] for r in con.execute(f"SELECT DISTINCT {expr} FROM payment_rev r WHERE pay_date<=?", (asof,))}
    cards = []
    for u in units:
        inv = []
        for b in u["branches"]:
            if b in have:
                rows, _ = ledger.payment_alloc(con, b, asof)
                inv += [dict(r, old=r["pay_date"] < d1) for r in rows if r["left"] > 0.005 and r["pay_date"] <= d2
                        and (with_opening or r["pay_date"] >= d1)]
        if not inv:
            continue
        part = sorted([r for r in inv if r["paid"] > 0.005], key=lambda r: -r["days"])
        none = sorted([r for r in inv if r["paid"] <= 0.005], key=lambda r: -r["days"])
        cards.append({"code": u["code"], "name": u["name"], "asof": asof, "d1": d1, "d2": d2, "with_opening": with_opening,
                      "old_left": sum(r["left"] for r in inv if r["old"]), "part": part, "none": none, "max": max_rows,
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
         T(f"Hóa đơn gạch nợ {_period(c, T)}{' + nợ cũ trước kỳ' if c['with_opening'] else ''} · tình trạng đến {_dmy(c['asof'])}: còn {money(c['part_left'] + c['none_left'])} USD / {c['n']} hóa đơn",
           f"Invoices collected {_period(c, T)}{' + earlier' if c['with_opening'] else ''} · as of {_dmy(c['asof'])}: {money(c['part_left'] + c['none_left'])} USD / {c['n']} invoices"), ""]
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


def pay_by_day(c):
    """Còn nợ theo từng ngày gạch nợ."""
    g = {}
    for r in c["part"] + c["none"]:
        x = g.setdefault(r["pay_date"], {"day": r["pay_date"], "n": 0, "amount": 0.0, "paid": 0.0, "left": 0.0, "days": r["days"]})
        x["n"] += 1
        x["amount"] += r["amount"]
        x["paid"] += r["paid"]
        x["left"] += r["left"]
    return sorted(g.values(), key=lambda x: x["day"])


def pay_by_acc(c):
    """Còn nợ theo từng tài khoản (mã KH)."""
    g = {}
    for r in c["part"] + c["none"]:
        k = r["subscriber"] or r["contract"] or "?"
        x = g.setdefault(k, {"acc": k, "customer": r["customer"], "n": 0, "left": 0.0, "paid": 0.0, "oldest": r["pay_date"],
                              "days": r["days"], "staff": r["staff_code"]})
        x["n"] += 1
        x["left"] += r["left"]
        x["paid"] += r["paid"]
        if r["pay_date"] < x["oldest"]:
            x["oldest"], x["days"] = r["pay_date"], r["days"]
    return sorted(g.values(), key=lambda x: -x["left"])


def _pay_kpis(c, T):
    return [(T("Gạch 1 phần", "Partly paid"), money(c["part_left"]), "warn" if c["part_left"] > 0.005 else "good"),
            (T("Chưa chuyển khoản", "Unpaid"), money(c["none_left"]), "bad" if c["none_left"] > 0.005 else "good"),
            ((T("Nợ cũ trước kỳ", "Earlier than period"), money(c["old_left"]), "bad" if c["old_left"] > 0.005 else "good") if c["with_opening"]
             else (T("Quá 30 ngày", "Over 30 days"), money(c["over30"]), "bad" if c["over30"] > 0.005 else "good"))]


def png_payment(c, lang="vi", view="inv"):
    """view: inv = từng hóa đơn (như cũ) · day = còn nợ theo từng ngày · acc = theo từng tài khoản."""
    T = (lambda vi, en: en) if lang == "en" else (lambda vi, en: vi)
    sub = T(f"Kỳ gạch nợ {_period(c, T)}{' + nợ cũ' if c['with_opening'] else ''}  ·  đến {_dmy(c['asof'])}  ·  {c['n']} HĐ  ·  {money(c['part_left'] + c['none_left'])}",
            f"Collected {_period(c, T)}{' + earlier' if c['with_opening'] else ''}  ·  as of {_dmy(c['asof'])}  ·  {c['n']} inv.  ·  {money(c['part_left'] + c['none_left'])}")
    foot = T("Đề nghị trung tâm đôn đốc khách hàng chuyển khoản. Xin cảm ơn!", "Please follow up with customers for payment. Thank you!")
    if view == "day":
        days = pay_by_day(c)
        rows = [(T(f"Ngày gạch nợ {_dmy(x['day'])}", f"Collected {_dmy(x['day'])}"),
                 T(f"{x['n']} HĐ · giá trị {money(x['amount'])} · đã CK {money(x['paid'])} · {x['days']} ngày",
                   f"{x['n']} inv. · amount {money(x['amount'])} · paid {money(x['paid'])} · {x['days']} days"),
                 money(x["left"]), "bad" if x["days"] > 30 else ("warn" if x["paid"] > 0.005 else None)) for x in days]
        if len(days) > 45:
            rows.append((T(f"… và {len(days) - 45} ngày khác", f"… and {len(days) - 45} more days"), "", money(sum(x["left"] for x in days[45:])), "muted"))
        secs = [{"title": T(f"Còn nợ theo từng ngày gạch nợ ({len(days)} ngày)", f"Outstanding by collection day ({len(days)} days)"),
                 "right": money(c["part_left"] + c["none_left"]), "rows": rows or [(T("Không có", "None"), "", "", "good")]}]
        return render(T("Nhắc thu tiền cước · theo ngày", "Bill collection · by day"), f"{c['code']} – {c['name']}", sub,
                      _pay_kpis(c, T), secs, foot, lang)
    if view == "acc":
        accs = pay_by_acc(c)
        rows = [(f"{x['acc']} · {x['customer'] or ''}",
                 T(f"{x['n']} HĐ · nợ từ {_dmy(x['oldest'])} ({x['days']} ngày) · {x['staff']}" + (f" · đã CK {money(x['paid'])}" if x["paid"] > 0.005 else ""),
                   f"{x['n']} inv. · since {_dmy(x['oldest'])} ({x['days']} days) · {x['staff']}" + (f" · paid {money(x['paid'])}" if x["paid"] > 0.005 else "")),
                 money(x["left"]), "bad" if x["days"] > 30 else ("warn" if x["paid"] > 0.005 else None)) for x in accs[:c["max"] * 2]]
        if len(accs) > c["max"] * 2:
            rows.append((T(f"… và {len(accs) - c['max'] * 2} tài khoản khác (xem Excel)", f"… and {len(accs) - c['max'] * 2} more accounts (see Excel)"),
                         "", money(sum(x["left"] for x in accs[c["max"] * 2:])), "muted"))
        secs = [{"title": T(f"Còn nợ theo tài khoản ({len(accs)} tài khoản)", f"Outstanding by account ({len(accs)} accounts)"),
                 "right": money(c["part_left"] + c["none_left"]), "rows": rows or [(T("Không có", "None"), "", "", "good")]}]
        return render(T("Nhắc thu tiền cước · theo tài khoản", "Bill collection · by account"), f"{c['code']} – {c['name']}", sub,
                      _pay_kpis(c, T), secs, foot, lang)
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
    kpis = _pay_kpis(c, T)
    return render(T("Nhắc thu tiền cước · Payment", "Bill collection reminder · Payment"), f"{c['code']} – {c['name']}",
                  T(f"Kỳ gạch nợ {_period(c, T)}{' + nợ cũ' if c['with_opening'] else ''}  ·  đến {_dmy(c['asof'])}  ·  {c['n']} HĐ  ·  {money(c['part_left'] + c['none_left'])}",
                    f"Collected {_period(c, T)}{' + earlier' if c['with_opening'] else ''}  ·  as of {_dmy(c['asof'])}  ·  {c['n']} inv.  ·  {money(c['part_left'] + c['none_left'])}"),
                  kpis, secs, T("Đề nghị trung tâm đôn đốc khách hàng chuyển khoản. Xin cảm ơn!",
                                "Please follow up with customers for payment. Thank you!"), lang)


# ------------------------------------------------------------------ xuất Excel danh sách nhắc nợ (để đôn đốc nhân viên)
def xlsx_export(cards, kind, lang="vi", summary_only=False):
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    T = (lambda vi, en: en) if lang == "en" else (lambda vi, en: vi)
    wb = openpyxl.Workbook()
    head_fill, head_font = PatternFill("solid", fgColor="FFF4ED"), Font(bold=True, color="A62900")
    def sheet(ws, title, head, rows):
        ws.append([title])
        ws["A1"].font = Font(bold=True, size=13, color="181D27")
        ws.append([])
        ws.append(head)
        for c in ws[3]:
            c.fill, c.font = head_fill, head_font
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for r in rows:
            ws.append(r)
        for row in ws.iter_rows(min_row=4):
            for c in row:
                if isinstance(c.value, float):
                    c.number_format = "#,##0.00"
        for i, h in enumerate(head, 1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = max(12, min(40, len(str(h)) + 6))
        ws.freeze_panes = "A4"
    c0 = cards[0] if cards else {}
    pr = (_period(c0, T) if c0 else "")
    if kind == "PAYMENT":
        ws = wb.active
        ws.title = T("Tong hop", "Summary")
        sheet(ws, T(f"NHẮC THU TIỀN CƯỚC – HĐ gạch nợ {pr}", f"BILL COLLECTION REMINDER – collected {pr}"),
              [T("Mã ERP", "ERP code"), T("Đơn vị", "Unit"), T("Số HĐ còn nợ", "Outstanding inv."), T("Gạch 1 phần – còn nợ", "Partly paid – left"),
               T("Chưa CK", "Unpaid"), T("Nợ cũ trước kỳ", "Earlier than period"), T("Tổng còn nợ", "Total outstanding")],
              [[c["code"], c["name"], c["n"], c["part_left"], c["none_left"], c["old_left"], c["part_left"] + c["none_left"]] for c in cards])
        if summary_only:
            buf = io.BytesIO()
            wb.save(buf)
            buf.seek(0)
            return buf
        ws2 = wb.create_sheet(T("Chi tiet HD", "Invoices"))
        sheet(ws2, T(f"CHI TIẾT HÓA ĐƠN CẦN ĐÔN ĐỐC – {pr}", f"INVOICES TO FOLLOW UP – {pr}"),
              [T("Mã ERP", "ERP code"), T("NV gạch nợ", "Collector"), T("Ngày gạch nợ", "Collection date"), T("Số ngày", "Days"),
               T("Tài khoản (Mã KH)", "Account"), T("Khách hàng", "Customer"), T("Địa chỉ", "Address"), T("Hợp đồng", "Contract"),
               T("DV", "Service"), T("Số HĐ", "Invoice no"), T("Giá trị HĐ", "Amount"), T("Đã CK", "Paid"), T("Còn nợ", "Outstanding"),
               T("Trạng thái", "Status"), T("Trước kỳ", "Earlier")],
              [[c["code"], r["staff_code"], r["pay_date"], r["days"], r["subscriber"], r["customer"], r["address"], r["contract"],
                r["service"], r["invoice_no"], r["amount"], r["paid"], r["left"],
                T("Gạch 1 phần", "Partly paid") if r["paid"] > 0.005 else T("Chưa CK", "Unpaid"), T("x", "x") if r["old"] else ""]
               for c in cards for r in sorted(c["part"] + c["none"], key=lambda r: (r["staff_code"], r["pay_date"]))])
        ws3 = wb.create_sheet(T("Theo ngay", "By day"))
        sheet(ws3, T("CÒN NỢ THEO TỪNG NGÀY GẠCH NỢ", "OUTSTANDING BY COLLECTION DAY"),
              [T("Mã ERP", "ERP code"), T("Ngày gạch nợ", "Collection date"), T("Số ngày", "Days"), T("Số HĐ", "Invoices"),
               T("Giá trị", "Amount"), T("Đã CK", "Paid"), T("Còn nợ", "Outstanding")],
              [[c["code"], x["day"], x["days"], x["n"], x["amount"], x["paid"], x["left"]] for c in cards for x in pay_by_day(c)])
        ws4 = wb.create_sheet(T("Theo account", "By account"))
        sheet(ws4, T("CÒN NỢ THEO TÀI KHOẢN", "OUTSTANDING BY ACCOUNT"),
              [T("Mã ERP", "ERP code"), T("Tài khoản (Mã KH)", "Account"), T("Khách hàng", "Customer"), T("NV gạch nợ", "Collector"),
               T("Số HĐ", "Invoices"), T("Nợ từ ngày", "Since"), T("Số ngày", "Days"), T("Đã CK", "Paid"), T("Còn nợ", "Outstanding")],
              [[c["code"], x["acc"], x["customer"], x["staff"], x["n"], x["oldest"], x["days"], x["paid"], x["left"]]
               for c in cards for x in pay_by_acc(c)])
    else:
        ws = wb.active
        ws.title = T("Tong hop", "Summary")
        sheet(ws, T(f"NHẮC NỘP TIỀN BÁN HÀNG BCCS – kỳ bán {pr}", f"BCCS SALES DEPOSIT REMINDER – {pr}"),
              [T("Mã ERP", "ERP code"), T("Đơn vị", "Unit"), T("Doanh thu kỳ", "Period sales"), T("DT kỳ đã nộp", "Period paid"),
               T("DT kỳ còn thiếu", "Period shortfall"), T("Trạng thái kỳ", "Period status"),
               T("Dư nợ đầu kỳ", "Opening balance"), T("Đã nộp (từ đầu kỳ)", "Deposited (since start)"), T("Còn lại", "Remaining"),
               T("Trong đó quá hạn", "Overdue"), T("Hạn nộp", "Due")],
              [[c["code"], c["name"], c["p_sales"], c["p_paid"], c["p_left"], (ST_EN if lang == "en" else ST_VI)[c["p_status"]],
                c["bal"]["opening"], c["bal"]["dep"], c["bal"]["closing"], c["overdue"], f"{c['due']} {c['cutoff']}"]
               for c in sorted(cards, key=lambda c: ({"NOPAY": 0, "PART": 1, "LATE": 2, "OK": 3, "NONE": 4}[c["p_status"]], -c["p_left"]))])
        if summary_only:
            buf = io.BytesIO()
            wb.save(buf)
            buf.seek(0)
            return buf
        ws2 = wb.create_sheet(T("Ngay chua nop", "Unpaid days"))
        sheet(ws2, T("CHI TIẾT NGÀY BÁN CHƯA NỘP ĐỦ", "UNPAID SALES DAYS"),
              [T("Mã ERP", "ERP code"), T("Đơn vị", "Unit"), T("Ngày bán", "Sales day"), T("Hạn nộp", "Due"), T("Doanh thu", "Sales"),
               T("Còn nợ", "Outstanding"), T("Quá hạn (ngày)", "Days overdue"), T("Nợ cũ trước kỳ", "Earlier")],
              [[c["code"], c["name"], x["day"], x["due"], x["amount"], x["left"], x["late"], "x" if x.get("old") else ""]
               for c in cards for x in c["unpaid"]])
        wst = wb.create_sheet(T("Dien bien theo ngay", "Day by day"))
        tl_rows = []
        for c in cards:
            tl = c["tl"]
            tl_rows.append([c["code"], ledger.prev_day(c["d1"]), T("Số dư đầu kỳ", "Opening balance"), None, None, "", tl["opening"]])
            for x in tl["rows"]:
                tl_rows.append([c["code"], x["day"], T("Ngày nghỉ", "Day off") if x["off"] else "", x["rev"] or None, x["dep"] or None,
                                "; ".join((T("đầu kỳ", "opening") if a[0] is None else a[0]) + f" {a[1]:,.2f}" for a in x["alloc"]), x["bal"]])
            tl_rows.append([c["code"], c["asof"], T("Còn lại", "Remaining"), None, None,
                            "; ".join(f"{d['day']} {d['left']:,.2f}" for d in tl["days"] if d["left"] > 0.005), tl["closing"]])
        sheet(wst, T("DIỄN BIẾN: ĐẦU KỲ → DOANH THU NGÀY N → NỘP TIỀN → CÒN LẠI", "DAY BY DAY: OPENING → SALES → DEPOSITS → REMAINING"),
              [T("Mã ERP", "ERP code"), T("Ngày", "Date"), T("Ghi chú", "Note"), T("Doanh thu", "Sales"), T("Nộp tiền", "Deposit"),
               T("Tiền nộp trả cho / ngày còn nợ", "Applied to / days outstanding"), T("Số dư", "Balance")], tl_rows)
        ws3 = wb.create_sheet(T("Doanh thu NV", "Staff sales"))
        sheet(ws3, T(f"DOANH THU THEO NHÂN VIÊN – {pr}", f"SALES BY STAFF – {pr}"),
              [T("Mã ERP", "ERP code"), T("Mã NV", "Staff code"), T("Tên NV", "Staff name"), T("Doanh thu", "Sales")],
              [[c["code"], s["code"], s["name"], s["amt"]] for c in cards for s in c["staff"]])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
