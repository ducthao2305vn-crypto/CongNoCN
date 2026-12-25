"""Tính công nợ.

Công nợ chi nhánh = Doanh thu ghi nhận (Nợ) - Tiền nộp (Có).
- BCCS: doanh thu bán ngày N phải nộp trước 10h ngày N+1 -> hạn nộp = N+1.
  Cuối ngày D: Nợ quá hạn = (số dư đầu kỳ + DT đến hết ngày D-1) - Tiền nộp đến hết ngày D.
- PAYMENT: tiền cước gạch nợ, chỉ giảm khi khách chuyển khoản (nhân viên nhập tiền nộp dịch vụ PAYMENT).
  Không có hạn N+1, theo dõi tuổi nợ kể từ ngày gạch nợ.
Tiền nộp được phân bổ FIFO (trả cho khoản phát sinh cũ nhất trước) để tính tuổi nợ.
"""
import re
from collections import defaultdict
from datetime import date, timedelta

from db import UNMAPPED

AGING_BUCKETS = [("Chưa đến hạn", None, 0), ("1-3 ngày", 1, 3), ("4-7 ngày", 4, 7),
                 ("8-30 ngày", 8, 30), ("> 30 ngày", 31, None)]


def d(s):
    return date.fromisoformat(s)


def alloc_mode(con):
    """Cách trừ tiền nộp BCCS: 'due' (mặc định) = nộp ngày N+1 trả cho doanh thu ngày N trước, phần dư trả nợ cũ;
    'fifo' = luôn trả nợ cũ nhất trước."""
    r = con.execute("SELECT value FROM settings WHERE key='alloc_mode'").fetchone()
    return r[0] if r and r[0] in ("due", "fifo") else "due"


class Calendar(set):
    """Tập ngày lễ + các thứ nghỉ trong tuần (0=Thứ Hai ... 5=Thứ Bảy, 6=Chủ nhật)."""
    off = {5, 6}

    def is_off(self, day):
        return d(day).weekday() in self.off or day in self


def holidays(con):
    cal = Calendar(r[0] for r in con.execute("SELECT day FROM holidays"))
    r = con.execute("SELECT value FROM settings WHERE key='off_weekdays'").fetchone()
    cal.off = {int(x) for x in r[0].split(",") if x.strip()} if r else {5, 6}   # mặc định nghỉ Thứ Bảy + Chủ nhật
    return cal


def bccs_due(sale_day, hol):
    """Hạn nộp doanh thu BCCS: ngày làm việc kế tiếp sau ngày bán (bỏ qua ngày nghỉ trong tuần và ngày lễ).
    Doanh thu bán trong ngày nghỉ (Thứ 7, Chủ nhật, lễ) cũng dồn về ngày làm việc kế tiếp."""
    off = getattr(hol, "off", {6})
    x = d(sale_day) + timedelta(days=1)
    while x.weekday() in off or x.isoformat() in hol:
        x += timedelta(days=1)
    return x.isoformat()


def prev_day(s):
    return (d(s) - timedelta(days=1)).isoformat()


def branch_expr(source, alias):
    """Biểu thức SQL xác định chi nhánh cho dòng doanh thu: map riêng NV > quy tắc tiền tố > chưa map."""
    return (f"COALESCE((SELECT sm.branch_code FROM staff_map sm WHERE sm.source='{source}' "
            f"AND sm.staff_code={alias}.staff_code AND sm.branch_code IS NOT NULL AND sm.branch_code<>''),"
            f"(SELECT pr.branch_code FROM prefix_rules pr WHERE pr.source='{source}' "
            f"AND {alias}.staff_code LIKE pr.prefix||'%' ORDER BY length(pr.prefix) DESC LIMIT 1),"
            f"'{UNMAPPED}')")


def revenue_rows(con, service, upto=None):
    """[(ngày, chi nhánh, số tiền)] gộp theo ngày & chi nhánh."""
    if service == "BCCS":
        # BCCS: chi nhánh lấy thẳng từ sheet TH_CN (bảng bccs_check), không qua mapping nhân viên
        sql = "SELECT rev_date dt, branch_code br, SUM(amount) amt FROM bccs_check r"
        col = "rev_date"
    else:
        sql = f"SELECT pay_date dt, {branch_expr('PAYMENT','r')} br, SUM(amount) amt FROM payment_rev r"
        col = "pay_date"
    args = []
    if upto:
        sql += f" WHERE {col}<=?"
        args.append(upto)
    sql += " GROUP BY dt, br"
    return [(r["dt"], r["br"], r["amt"]) for r in con.execute(sql, args)]


def load(con, service, upto):
    """Trả về items[branch] = [(ngày phát sinh, hạn nộp, số tiền)], dep[branch][ngày] = tiền nộp."""
    items = defaultdict(list)
    for o in con.execute("SELECT branch_code, as_of, amount FROM openings WHERE service=? AND as_of<=?",
                         (service, upto)):
        items[o["branch_code"]].append((o["as_of"], o["as_of"], o["amount"]))
    hol = holidays(con)
    for dt, br, amt in revenue_rows(con, service, upto):
        due = bccs_due(dt, hol) if service == "BCCS" else dt
        items[br].append((dt, due, amt))
    for v in items.values():
        v.sort()
    dep = defaultdict(lambda: defaultdict(float))
    for r in con.execute("SELECT branch_code, dep_date, SUM(amount) amt FROM deposits "
                         "WHERE service=? AND dep_date<=? GROUP BY branch_code, dep_date", (service, upto)):
        dep[r["branch_code"]][r["dep_date"]] += r["amt"]
    return items, dep


def branch_names(con):
    return {r["code"]: r["name"] for r in con.execute("SELECT code,name FROM branches")}


def erp_of(con):
    """chi nhánh -> (mã ERP, tên ERP)"""
    return {r["code"]: (r["erp_code"] or "", r["ename"] or "") for r in con.execute(
        "SELECT b.code, b.erp_code, e.name ename FROM branches b LEFT JOIN erp_objects e ON e.code=b.erp_code")}


def erp_tree(con, services, d1, d2):
    """Cây công nợ: Đối tượng ERP (tổng) -> chi nhánh BCCS / chi nhánh PAYMENT.

    services: danh sách dịch vụ cần gộp (["BCCS"], ["PAYMENT"] hoặc cả hai).
    """
    emap = erp_of(con)
    nodes = {}
    keys = ("opening", "rev", "dep", "closing", "overdue")
    grand = {k: 0.0 for k in keys}
    for svc in services:
        rows, _ = summary(con, svc, d1, d2)
        for r in rows:
            code, name = emap.get(r["branch"], ("", ""))
            key = code or "(CHƯA MAP ERP)"
            n = nodes.setdefault(key, {"erp": key, "name": name, "children": [], **{k: 0.0 for k in keys}})
            n["children"].append({"service": svc, **r})
            for k in keys:
                n[k] += r[k] or 0.0
                grand[k] += r[k] or 0.0
    for n in nodes.values():
        n["children"].sort(key=lambda c: (c["service"], c["branch"]))
    return sorted(nodes.values(), key=lambda x: (x["erp"].startswith("("), x["erp"])), grand


def summary(con, service, d1, d2):
    """Báo cáo công nợ kỳ [d1, d2] theo chi nhánh."""
    items, dep = load(con, service, d2)
    names = branch_names(con)
    emap = erp_of(con)
    rows = []
    for br in sorted(set(items) | set(dep)):
        it, dp = items.get(br, []), dep.get(br, {})
        rev_before = sum(a for dt, _, a in it if dt < d1)
        dep_before = sum(a for dt, a in dp.items() if dt < d1)
        rev_in = sum(a for dt, _, a in it if d1 <= dt <= d2)
        dep_in = sum(a for dt, a in dp.items() if d1 <= dt <= d2)
        opening = rev_before - dep_before
        closing = opening + rev_in - dep_in
        dep_total = dep_before + dep_in
        # nợ đã đến hạn tại cuối ngày d2
        due_total = sum(a for _, due, a in it if due <= d2)
        overdue = max(0.0, due_total - dep_total) if service == "BCCS" else None
        # tuổi nợ FIFO
        aging, oldest = fifo_aging(it, dep_total, d2)
        if all(abs(x) < 0.005 for x in (opening, rev_in, dep_in, closing)):
            continue
        rows.append({"branch": br, "name": names.get(br, br), "erp": emap.get(br, ("", ""))[0], "opening": opening, "rev": rev_in,
                     "dep": dep_in, "closing": closing, "overdue": overdue, "aging": aging,
                     "oldest": oldest, "oldest_days": (d(d2) - d(oldest)).days if oldest else None})
    tot = {k: sum((r[k] or 0) for r in rows) for k in ("opening", "rev", "dep", "closing", "overdue")}
    tot["aging"] = [sum(r["aging"][i] for r in rows) for i in range(len(AGING_BUCKETS))]
    return rows, tot


def fifo_aging(it, paid, asof):
    """Phân bổ tiền đã nộp vào khoản cũ nhất trước; trả về (số dư theo nhóm tuổi, ngày phát sinh cũ nhất còn nợ)."""
    buckets = [0.0] * len(AGING_BUCKETS)
    oldest = None
    remain_paid = paid
    for dt, due, amt in it:
        take = min(max(remain_paid, 0.0), amt) if amt > 0 else amt
        remain_paid -= take
        left = amt - take
        if left <= 0.005:
            continue
        if oldest is None:
            oldest = dt
        late = (d(asof) - d(due)).days + 1   # cuối ngày hạn nộp mà chưa nộp = quá hạn 1 ngày
        for i, (_, lo, hi) in enumerate(AGING_BUCKETS):
            if (lo is None and late < 1) or (lo is not None and late >= lo and (hi is None or late <= hi)):
                buckets[i] += left
                break
    if remain_paid > 0.005:       # nộp thừa
        buckets[0] -= remain_paid
    return buckets, oldest


def daily(con, service, day):
    rows, tot = summary(con, service, day, day)
    return rows, tot


def statement(con, service, branch, d1, d2):
    """Sổ chi tiết công nợ 1 chi nhánh theo ngày, có số dư lũy kế."""
    items, dep = load(con, service, d2)
    it, dp = items.get(branch, []), dep.get(branch, {})
    opening = sum(a for dt, _, a in it if dt < d1) - sum(a for dt, a in dp.items() if dt < d1)
    days = sorted({dt for dt, _, _ in it if d1 <= dt <= d2} | {dt for dt in dp if d1 <= dt <= d2})
    rev_by = defaultdict(float)
    for dt, _, a in it:
        rev_by[dt] += a
    out, bal = [], opening
    for day in days:
        r, p = rev_by.get(day, 0.0), dp.get(day, 0.0)
        bal += r - p
        out.append({"date": day, "rev": r, "dep": p, "balance": bal})
    deps = con.execute("SELECT * FROM deposits WHERE service=? AND branch_code=? AND dep_date BETWEEN ? AND ? "
                       "ORDER BY dep_date, id", (service, branch, d1, d2)).fetchall()
    return opening, out, deps


def payment_alloc(con, branch, asof):
    """Phân bổ tiền khách chuyển khoản vào từng hóa đơn cước của 1 chi nhánh, tính đến hết ngày asof.

    1. Tiền nộp được GHI NHẬN THEO HÓA ĐƠN (bảng pay_match) trả đúng hóa đơn đó.
    2. Tiền nộp nhập chung cho chi nhánh (không gắn hóa đơn) trả số dư đầu kỳ trước, rồi FIFO hóa đơn cũ nhất.
    """
    expr = branch_expr("PAYMENT", "r")
    inv = [dict(r) for r in con.execute(
        f"SELECT r.*, (SELECT SUM(m.amount) FROM pay_match m JOIN deposits d ON d.id=m.deposit_id "
        "  WHERE m.invoice_no=r.invoice_no AND d.dep_date<=?) m_amt, "
        "(SELECT GROUP_CONCAT('CK '||d.dep_date||' '||d.bank||' '||printf('%.2f',m.amount)||CASE WHEN m.src='auto' THEN ' (tự gạch)' ELSE ' (gạch tay)' END, '; ') FROM pay_match m "
        "  JOIN deposits d ON d.id=m.deposit_id WHERE m.invoice_no=r.invoice_no AND d.dep_date<=?) m_info, "
        "(SELECT COUNT(*) FROM pay_match m WHERE m.invoice_no=r.invoice_no) m_dep "
        f"FROM payment_rev r WHERE r.pay_date<=? AND {expr}=? ORDER BY r.pay_date, r.id", (asof, asof, asof, branch))]
    # tiền nộp chung (FIFO) = khoản nộp không "giữ để phân bổ tay" trừ phần đã gắn hóa đơn
    total_dep = con.execute("SELECT COALESCE(SUM(amount),0) FROM deposits WHERE service='PAYMENT' AND branch_code=? "
                            "AND dep_date<=? AND reserved=0", (branch, asof)).fetchone()[0]
    matched = con.execute("SELECT COALESCE(SUM(m.amount),0) FROM pay_match m JOIN deposits d ON d.id=m.deposit_id "
                          "WHERE d.branch_code=? AND d.service='PAYMENT' AND d.dep_date<=? AND d.reserved=0",
                          (branch, asof)).fetchone()[0]
    reserved_left = con.execute(
        "SELECT COALESCE(SUM(d.amount - COALESCE((SELECT SUM(m.amount) FROM pay_match m WHERE m.deposit_id=d.id),0)),0) "
        "FROM deposits d WHERE d.service='PAYMENT' AND d.branch_code=? AND d.dep_date<=? AND d.reserved=1",
        (branch, asof)).fetchone()[0]
    free = total_dep - matched
    op = con.execute("SELECT amount FROM openings WHERE service='PAYMENT' AND branch_code=? AND as_of<=?",
                     (branch, asof)).fetchone()
    opening = op["amount"] if op else 0.0
    op_paid = min(max(free, 0.0), max(opening, 0.0))
    free -= op_paid
    for r in inv:
        paid = min(r["m_amt"] or 0.0, r["amount"])          # tiền ghi nhận đúng hóa đơn (có thể từ nhiều khoản nộp)
        r["how"] = r["m_info"] or ""
        rest = r["amount"] - paid
        if rest > 0.005 and r["amount"] > 0:                # phần còn lại: trả bằng tiền nộp chung (FIFO)
            x = min(max(free, 0.0), rest)
            free -= x
            paid += x
            if x > 0.005:
                r["how"] = (r["how"] + "; " if r["how"] else "") + "phân bổ tiền nộp chung"
        r["paid"] = paid
        r["left"] = r["amount"] - paid
        r["days"] = (d(asof) - d(r["pay_date"])).days
    return inv, {"opening": opening, "opening_left": opening - op_paid,
                 "unallocated": max(free, 0.0) + max(reserved_left, 0.0), "reserved_left": max(reserved_left, 0.0)}


def pay_over(con):
    """Tiền đã gạch vào hóa đơn không còn tồn tại (bị hủy: GONE) hoặc nhiều hơn giá trị HĐ (bị giảm tiền: LESS).
    Mỗi dòng = 1 cặp hóa đơn – khoản nộp, `excess` = phần tiền cần trả lại khoản nộp."""
    rows = [dict(r) for r in con.execute(
        "SELECT m.invoice_no, m.deposit_id, m.amount, r.amount inv, r.id rid, r.pay_date, r.subscriber, r.customer, "
        "g.pay_date g_date, g.subscriber g_sub, g.customer g_cus, d.dep_date, d.branch_code, d.bank, d.amount dep_amount, d.note "
        "FROM pay_match m JOIN deposits d ON d.id=m.deposit_id LEFT JOIN payment_rev r ON r.invoice_no=m.invoice_no "
        "LEFT JOIN pay_gone g ON g.invoice_no=m.invoice_no ORDER BY m.invoice_no, d.dep_date DESC, d.id DESC")]
    tot = {}
    for r in rows:
        tot[r["invoice_no"]] = tot.get(r["invoice_no"], 0) + r["amount"]
    out, over = [], {}
    for r in rows:
        k = r["invoice_no"]
        if r["rid"] is None:
            r.update(kind="GONE", excess=r["amount"], pay_date=r["g_date"], subscriber=r["g_sub"], customer=r["g_cus"])
        else:                                          # trả lại từ khoản nộp mới nhất trước
            left = over.setdefault(k, tot[k] - max(r["inv"], 0))
            if left <= 0.005:
                continue
            x = round(min(left, r["amount"]), 2)
            over[k] = left - x
            r.update(kind="LESS", excess=x)
        out.append(r)
    return out


def payment_outstanding(con, branch, asof, include_paid=False):
    """Hóa đơn cước còn chờ khách chuyển khoản của 1 chi nhánh."""
    inv, _ = payment_alloc(con, branch, asof)
    return inv if include_paid else [r for r in inv if r["left"] > 0.005]


def mapping_check(con, day):
    """Đối chiếu DT BCCS theo chi nhánh (từ CT_NV + mapping) với sheet TH_CN của cùng ngày."""
    expr = branch_expr("BCCS", "r")
    mine = {r["br"]: r["amt"] for r in con.execute(
        f"SELECT {expr} br, SUM(amount) amt FROM bccs_rev r WHERE rev_date=? GROUP BY br", (day,))}
    ref = {r["branch_code"]: r["amount"] for r in con.execute(
        "SELECT branch_code, amount FROM bccs_check WHERE rev_date=?", (day,))}
    names = branch_names(con)
    rows = []
    for br in sorted(set(mine) | set(ref)):
        a, b = mine.get(br, 0.0), ref.get(br, 0.0)
        if abs(a) < 0.005 and abs(b) < 0.005:
            continue
        rows.append({"branch": br, "name": names.get(br, br), "mapped": a, "th_cn": b, "diff": a - b})
    return rows


def staff_breakdown(con, service, d1, d2, branch_rows):
    """Công nợ theo nhân viên trong từng chi nhánh.

    Tiền nộp được ghi theo chi nhánh, nên phần nộp của từng NV là PHÂN BỔ: tiền nộp của chi nhánh
    trả cho khoản doanh thu cũ nhất trước (FIFO theo ngày, cùng ngày thì NV nợ nhiều trước).
    BCCS: doanh thu NV lấy từ CT_NV theo mapping NV; nếu chi nhánh lấy số từ TH_CN thì phần chênh
    giữa TH_CN và tổng NV hiện thành dòng "Chênh lệch TH_CN / không có NV".
    """
    if service == "PAYMENT":
        return _staff_payment(con, d1, d2, branch_rows)
    lag = 1 if service == "BCCS" else 0
    hol = holidays(con)
    if service == "BCCS":
        q = (f"SELECT rev_date dt, {branch_expr('BCCS','r')} br, staff_code sc, MAX(staff_name) sn, SUM(amount) amt "
             "FROM bccs_rev r WHERE rev_date<=? GROUP BY dt, br, sc")
    else:
        q = (f"SELECT pay_date dt, {branch_expr('PAYMENT','r')} br, staff_code sc, MAX(staff_name) sn, SUM(amount) amt "
             "FROM payment_rev r WHERE pay_date<=? GROUP BY dt, br, sc")
    items = defaultdict(list)
    names = {}
    for r in con.execute(q, (d2,)):
        items[r["br"]].append([r["dt"], r["sc"], r["amt"]])
        names[r["sc"]] = r["sn"] or ""
    # dòng chênh lệch: doanh thu chi nhánh (TH_CN / số dư đầu kỳ) không có trong chi tiết NV
    full, _ = load(con, service, d2)
    OTHER = "(Chênh lệch TH_CN / số dư đầu / không có NV)"
    for br, its in full.items():
        by_day = defaultdict(float)
        for dt, _, a in its:
            by_day[dt] += a
        for x in items.get(br, []):
            by_day[x[0]] -= x[2]
        for dt, a in by_day.items():
            if abs(a) > 0.005:
                items[br].append([dt, OTHER, a])
    dep = defaultdict(lambda: [0.0, 0.0])        # branch -> [nộp trước d1, nộp đến hết d2]
    for r in con.execute("SELECT branch_code, dep_date, amount FROM deposits WHERE service=? AND dep_date<=?",
                         (service, d2)):
        dep[r["branch_code"]][1] += r["amount"]
        if r["dep_date"] < d1:
            dep[r["branch_code"]][0] += r["amount"]
    out = {}
    for row in branch_rows:
        br = row["branch"]
        its = sorted(items.get(br, []), key=lambda x: (x[0], -x[2]))
        paid_before, paid_all = dep[br]
        st = {}
        for dt, sc, amt in its:
            pb = min(max(paid_before, 0.0), amt) if amt > 0 else 0.0
            paid_before -= pb
            pa = min(max(paid_all, 0.0), amt) if amt > 0 else 0.0
            paid_all -= pa
            s = st.setdefault(sc, {"code": sc, "name": names.get(sc, ""), "opening": 0.0, "rev": 0.0, "dep": 0.0,
                                   "closing": 0.0, "overdue": 0.0, "oldest": None})
            due = bccs_due(dt, hol) if lag else dt
            if dt < d1:
                s["opening"] += amt - pb
            else:
                s["rev"] += amt
            s["dep"] += pa - pb
            left = amt - pa
            s["closing"] += left
            if due <= d2:
                s["overdue"] += left
            if left > 0.005 and (s["oldest"] is None or dt < s["oldest"]):
                s["oldest"] = dt
        lst = [s for s in st.values() if any(abs(s[k]) > 0.005 for k in ("opening", "rev", "dep", "closing"))]
        lst.sort(key=lambda s: (s["code"] == OTHER, -s["closing"]))
        for s in lst:
            if service != "BCCS":
                s["overdue"] = None
            s["oldest_days"] = (d(d2) - d(s["oldest"])).days if s["oldest"] else None
        out[br] = lst
    return out



def _staff_payment(con, d1, d2, branch_rows):
    """Công nợ Payment theo user gạch nợ, cộng từ từng hóa đơn (đã ghi nhận CK hoặc phân bổ)."""
    prev = (d(d1) - timedelta(days=1)).isoformat()
    out = {}
    for row in branch_rows:
        br = row["branch"]
        now, info = payment_alloc(con, br, d2)
        before = {r["id"]: r["paid"] for r in payment_alloc(con, br, prev)[0]}
        _, info_b = payment_alloc(con, br, prev)
        st = {}
        for r in now:
            s = st.setdefault(r["staff_code"], {"code": r["staff_code"], "name": r["staff_name"] or "",
                                                "opening": 0.0, "rev": 0.0, "dep": 0.0, "closing": 0.0,
                                                "overdue": None, "oldest": None, "n_open": 0})
            pb = before.get(r["id"], 0.0)
            if r["pay_date"] < d1:
                s["opening"] += r["amount"] - pb
            else:
                s["rev"] += r["amount"]
            s["dep"] += r["paid"] - pb
            s["closing"] += r["left"]
            if r["left"] > 0.005:
                s["n_open"] += 1
                if s["oldest"] is None or r["pay_date"] < s["oldest"]:
                    s["oldest"] = r["pay_date"]
        if abs(info["opening"]) > 0.005:
            st["(Số dư đầu kỳ)"] = {"code": "(Số dư đầu kỳ)", "name": "", "opening": info_b["opening_left"],
                                    "rev": 0.0, "dep": info_b["opening_left"] - info["opening_left"],
                                    "closing": info["opening_left"], "overdue": None, "oldest": None, "n_open": 0}
        if info["unallocated"] > 0.005:
            st["(Tiền nộp thừa chưa phân bổ)"] = {"code": "(Tiền nộp thừa chưa phân bổ)", "name": "", "opening": 0.0,
                                                  "rev": 0.0, "dep": info["unallocated"],
                                                  "closing": -info["unallocated"], "overdue": None, "oldest": None,
                                                  "n_open": 0}
        lst = [s for s in st.values() if any(abs(s[k]) > 0.005 for k in ("opening", "rev", "dep", "closing"))]
        lst.sort(key=lambda s: (s["code"].startswith("("), -s["closing"]))
        for s in lst:
            s["oldest_days"] = (d(d2) - d(s["oldest"])).days if s["oldest"] else None
        out[br] = lst
    return out


def bccs_staff_revenue(con, d1, d2, branch_rows):
    """Doanh thu BCCS từng nhân viên trong kỳ (chỉ để xem; công nợ BCCS theo dõi cấp đơn vị)."""
    expr = branch_expr("BCCS", "r")
    by = defaultdict(list)
    for r in con.execute(f"SELECT {expr} br, staff_code, MAX(staff_name) sn, SUM(amount) amt, COUNT(DISTINCT rev_date) nd "
                         "FROM bccs_rev r WHERE rev_date BETWEEN ? AND ? GROUP BY br, staff_code ORDER BY amt DESC",
                         (d1, d2)):
        by[r["br"]].append({"code": r["staff_code"], "name": r["sn"] or "", "rev": r["amt"], "days": r["nd"]})
    out = {}
    for row in branch_rows:
        lst = [s for s in by.get(row["branch"], []) if abs(s["rev"]) > 0.005]
        diff = row["rev"] - sum(s["rev"] for s in lst)
        if abs(diff) > 0.005:
            lst.append({"code": "(Chênh lệch TH_CN / không có chi tiết NV)", "name": "", "rev": diff, "days": None})
        out[row["branch"]] = lst
    return out



def compliance(con, d1, d2, asof=None):
    """Tuân thủ nộp doanh thu BCCS: mỗi ngày bán N phải nộp trước 10h ngày làm việc kế tiếp.

    Tiền nộp của chi nhánh trả FIFO: số dư đầu kỳ trước, rồi doanh thu ngày bán cũ nhất.
    Mỗi ngày bán được xếp: OK (nộp đủ trong hạn) / LATE (nộp đủ nhưng sau hạn) / OVERDUE (quá hạn chưa nộp đủ)
    / PENDING (chưa đến hạn) .  (Tiền nộp chỉ có ngày, không có giờ: nộp trong ngày hạn được coi là đúng hạn.)
    """
    asof = asof or max(d2, date.today().isoformat())
    hol = holidays(con)
    names = branch_names(con)
    emap = erp_of(con)
    revs = defaultdict(list)
    for dt, br, amt in revenue_rows(con, "BCCS", asof):
        if amt > 0.005:
            revs[br].append([dt, amt])
    ops = {r["branch_code"]: (r["as_of"], r["amount"]) for r in con.execute(
        "SELECT * FROM openings WHERE service='BCCS'")}
    cutoff = (con.execute("SELECT value FROM settings WHERE key='cutoff'").fetchone() or ["10:00"])[0]
    deps = defaultdict(list)
    # [ngày, số tiền, giờ] — sắp theo ngày rồi giờ (khoản không có giờ coi như đầu ngày)
    for r in con.execute("SELECT branch_code, dep_date, COALESCE(dep_time,'') t, amount a FROM deposits "
                         "WHERE service='BCCS' AND dep_date<=? ORDER BY dep_date, COALESCE(dep_time,''), id", (asof,)):
        deps[r["branch_code"]].append([r["dep_date"], r["a"], r["t"]])
    out = []
    for br in sorted(set(revs) | set(deps) | set(ops)):
        items = []
        if br in ops and ops[br][1] > 0.005:
            items.append({"day": ops[br][0], "due": ops[br][0], "amount": ops[br][1], "opening": True})
        for dt, amt in sorted(revs.get(br, [])):
            items.append({"day": dt, "due": bccs_due(dt, hol), "amount": amt, "opening": False})
        for it in items:
            it.update(paid=0.0, paid_by_due=0.0, full_date=None, full_time="", after_cut=0.0, no_time=0.0)
        mode = alloc_mode(con)
        for dd_, amt_, tt_ in deps.get(br, []):            # từng khoản nộp theo thứ tự ngày/giờ
            rest = amt_
            # "due": khoản nộp trả trước cho doanh thu có hạn = ngày nộp (nộp N+1 cho DT ngày N), rồi mới nợ cũ nhất
            # "fifo": luôn trả nợ cũ nhất trước (số dư đầu kỳ rồi ngày bán cũ nhất)
            order = ([it for it in items if not it["opening"] and it["due"] == dd_ and it["day"] <= dd_] if mode == "due" else []) + items
            for it in order:
                if rest <= 0.005:
                    break
                need = it["amount"] - it["paid"]
                if need <= 0.005 or (not it["opening"] and it["day"] > dd_):
                    continue
                take = min(need, rest)
                rest -= take
                it["paid"] += take
                if dd_ < it["due"] or (dd_ == it["due"] and (not tt_ or tt_[:5] <= cutoff)):
                    it["paid_by_due"] += take          # nộp trước ngày hạn, hoặc ngày hạn trước mốc giờ (10h)
                    if dd_ == it["due"] and not tt_:
                        it["no_time"] += take          # ngày hạn nhưng chưa nhập giờ → tạm coi đúng hạn
                elif dd_ == it["due"]:
                    it["after_cut"] += take            # đúng ngày hạn nhưng sau 10h → trễ giờ
                if it["amount"] - it["paid"] <= 0.005:
                    it["full_date"], it["full_time"] = dd_, tt_
        days = []
        op_left = sum(it["amount"] - it["paid"] for it in items if it["opening"])
        for it in items:
            if it["opening"] or not (d1 <= it["day"] <= d2):
                continue
            short = it["amount"] - it["paid_by_due"]
            if short <= 0.005:
                st = "OK"
            elif it["due"] >= asof and it["full_date"] is None:
                st = "PENDING"
            elif it["full_date"]:
                st = "LATE"
            else:
                st = "OVERDUE"
            late_days = None
            if st == "LATE":
                late_days = (d(it["full_date"]) - d(it["due"])).days     # 0 = cùng ngày hạn nhưng sau 10h
            elif st == "OVERDUE":
                late_days = (d(asof) - d(it["due"])).days
            days.append({**it, "status": st, "short": short, "late_days": late_days,
                         "left": it["amount"] - it["paid"]})
        if not days and op_left <= 0.005:
            continue
        judged = [x for x in days if x["status"] != "PENDING"]
        n_ok = sum(1 for x in judged if x["status"] == "OK")
        amt_j = sum(x["amount"] for x in judged)
        out.append({
            "branch": br, "name": names.get(br, br), "erp": emap.get(br, ("", ""))[0], "days": days, "opening_left": op_left,
            "n": len(judged), "n_ok": n_ok, "n_late": sum(1 for x in judged if x["status"] == "LATE"),
            "n_over": sum(1 for x in judged if x["status"] == "OVERDUE"),
            "n_after": sum(1 for x in judged if x["status"] == "LATE" and x["late_days"] == 0),
            "n_notime": sum(1 for x in judged if x["no_time"] > 0.005), "cutoff": cutoff,
            "rate": (n_ok / len(judged) * 100) if judged else None,
            "rate_amt": (sum(x["paid_by_due"] for x in judged) / amt_j * 100) if amt_j > 0.005 else None,
            "revenue": sum(x["amount"] for x in days),
            "late_amt": sum(x["short"] for x in judged if x["status"] in ("LATE", "OVERDUE")),
            "overdue_now": sum(x["left"] for x in judged if x["status"] == "OVERDUE"),
            "max_late": max([x["late_days"] or 0 for x in judged] or [0]),
            "avg_late": (sum(x["late_days"] for x in judged if x["late_days"]) /
                         max(1, sum(1 for x in judged if x["late_days"]))),
        })
    out.sort(key=lambda r: (r["rate"] is None, r["rate"] if r["rate"] is not None else 0, -r["overdue_now"]))
    return out


def daily_series(con, service, d1, d2):
    """Theo từng ngày trong kỳ: doanh thu, tiền nộp, dư nợ cuối ngày (toàn công ty) — cho biểu đồ."""
    items, dep = load(con, service, d2)
    rev, pay = defaultdict(float), defaultdict(float)
    for its in items.values():
        for dt, _, a in its:
            rev[dt] += a
    for dp in dep.values():
        for dt, a in dp.items():
            pay[dt] += a
    bal = sum(a for dt, a in rev.items() if dt < d1) - sum(a for dt, a in pay.items() if dt < d1)
    out, x = [], d(d1)
    while x <= d(d2):
        k = x.isoformat()
        bal += rev.get(k, 0.0) - pay.get(k, 0.0)
        out.append({"day": k, "rev": round(rev.get(k, 0.0), 2), "dep": round(pay.get(k, 0.0), 2), "bal": round(bal, 2)})
        x += timedelta(days=1)
    return out



def erp_options(con):
    """Danh sách lựa chọn theo mã ERP (kèm tên) cho các màn hình nhập tay.

    Mỗi mã ERP gắn với 1 chi nhánh "chính" để ghi sổ: chi nhánh trùng mã ERP, rồi BRANCHnn của VTL_Branch_00nn,
    rồi chi nhánh có doanh thu nhiều nhất. Chi nhánh chưa gán ERP hiện bằng mã chi nhánh.
    Trả về [{code, name, branch, branches, dep_bccs, dep_payment}].
    """
    rows = con.execute(
        "SELECT b.code, b.name, b.erp_code, e.name ename, b.dep_bccs, b.dep_payment, b.active, "
        "(SELECT COALESCE(SUM(amount),0) FROM bccs_check c WHERE c.branch_code=b.code) rv "
        "FROM branches b LEFT JOIN erp_objects e ON e.code=b.erp_code WHERE b.code NOT LIKE '\\_\\_%' ESCAPE '\\'").fetchall()
    groups = {}
    for r in rows:
        key = r["erp_code"] or r["code"]
        groups.setdefault(key, []).append(r)
    out = []
    for key, lst in sorted(groups.items()):
        def rank(r):
            m = re.fullmatch(r"VTL_BRANCH_0*(\d+)", key.upper())
            return (r["code"].upper() != key.upper(),
                    not (m and r["code"].upper() == f"BRANCH{int(m.group(1)):02d}"), -r["rv"], r["code"])
        lst = sorted(lst, key=rank)
        p = lst[0]
        out.append({"code": key, "name": (p["ename"] or p["name"]) if p["erp_code"] else p["name"],
                    "branch": p["code"], "branches": [x["code"] for x in lst], "is_erp": bool(p["erp_code"]),
                    "dep_bccs": int(any(x["dep_bccs"] and x["active"] for x in lst)),
                    "dep_payment": int(any(x["dep_payment"] and x["active"] for x in lst))})
    return out


def resolve_unit(con, code):
    """Mã nhập tay (mã ERP hoặc mã chi nhánh) -> mã chi nhánh ghi sổ."""
    code = (code or "").strip().split(" ")[0].upper()
    if not code:
        return None
    for o in erp_options(con):
        if o["code"].upper() == code:
            return o["branch"]
    r = con.execute("SELECT code FROM branches WHERE upper(code)=?", (code,)).fetchone()
    return r[0] if r else None



def today_check(con, day):
    """Kiểm tra nộp tiền BCCS của ngày `day`: mỗi đơn vị (mã ERP) phải nộp hết doanh thu có hạn = `day`
    (ngày làm việc trước + các ngày nghỉ dồn lại) trước mốc giờ; kèm nợ cũ quá hạn chưa nộp."""
    hol = holidays(con)
    comp = {r["branch"]: r for r in compliance(con, "2000-01-01", day, asof=day)}
    cutoff = (con.execute("SELECT value FROM settings WHERE key='cutoff'").fetchone() or ["10:00"])[0]
    out = []
    for u in erp_options(con):
        due_items, old = [], []
        for b in u["branches"]:
            for x in comp.get(b, {}).get("days", []):
                if x["due"] == day:
                    due_items.append(x)
                elif x["due"] < day and x["left"] > 0.005:
                    old.append(x)
        need = sum(x["amount"] for x in due_items)
        if need < 0.005 and not old:
            continue
        on_time = sum(x["paid_by_due"] for x in due_items)
        paid = sum(x["paid"] for x in due_items)
        left = need - paid
        old_left = sum(x["left"] for x in old)
        if need < 0.005:
            st = "NONE"
        elif need - on_time <= 0.005:
            st = "OK"
        elif left <= 0.005:
            st = "LATE"          # nộp đủ nhưng sau mốc giờ
        elif paid > 0.005:
            st = "PART"
        else:
            st = "NOPAY"
        out.append({"code": u["code"], "name": u["name"], "days": sorted(x["day"] for x in due_items),
                    "need": need, "on_time": on_time, "paid": paid, "left": left, "status": st,
                    "old_left": old_left, "old_days": sorted(x["day"] for x in old),
                    "no_time": sum(x["no_time"] for x in due_items)})
    order = {"NOPAY": 0, "PART": 1, "LATE": 2, "NONE": 3, "OK": 4}
    out.sort(key=lambda r: (order[r["status"]], -(r["left"] + r["old_left"])))
    return out, {"cutoff": cutoff, "is_off": hol.is_off(day), "off": hol.off}
