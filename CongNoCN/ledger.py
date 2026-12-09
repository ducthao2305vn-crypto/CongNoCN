"""Tính công nợ.

Công nợ chi nhánh = Doanh thu ghi nhận (Nợ) - Tiền nộp (Có).
- BCCS: doanh thu bán ngày N phải nộp trước 10h ngày N+1 -> hạn nộp = N+1.
  Cuối ngày D: Nợ quá hạn = (số dư đầu kỳ + DT đến hết ngày D-1) - Tiền nộp đến hết ngày D.
- PAYMENT: tiền cước gạch nợ, chỉ giảm khi khách chuyển khoản (nhân viên nhập tiền nộp dịch vụ PAYMENT).
  Không có hạn N+1, theo dõi tuổi nợ kể từ ngày gạch nợ.
Tiền nộp được phân bổ FIFO (trả cho khoản phát sinh cũ nhất trước) để tính tuổi nợ.
"""
from collections import defaultdict
from datetime import date, timedelta

from db import UNMAPPED

AGING_BUCKETS = [("Chưa đến hạn", None, 0), ("1-3 ngày", 1, 3), ("4-7 ngày", 4, 7),
                 ("8-30 ngày", 8, 30), ("> 30 ngày", 31, None)]


def d(s):
    return date.fromisoformat(s)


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
    lag = 1 if service == "BCCS" else 0
    for dt, br, amt in revenue_rows(con, service, upto):
        due = (d(dt) + timedelta(days=lag)).isoformat()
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


def payment_outstanding(con, branch, asof):
    """Danh sách hóa đơn cước còn chờ khách chuyển khoản (FIFO) của 1 chi nhánh."""
    expr = branch_expr("PAYMENT", "r")
    inv = con.execute(f"SELECT * FROM payment_rev r WHERE pay_date<=? AND {expr}=? ORDER BY pay_date, id",
                      (asof, branch)).fetchall()
    paid = con.execute("SELECT COALESCE(SUM(amount),0) FROM deposits WHERE service='PAYMENT' AND branch_code=? "
                       "AND dep_date<=?", (branch, asof)).fetchone()[0]
    op = con.execute("SELECT amount FROM openings WHERE service='PAYMENT' AND branch_code=? AND as_of<=?",
                     (branch, asof)).fetchone()
    if op:
        paid -= op["amount"]
    out = []
    for r in inv:
        take = min(max(paid, 0.0), r["amount"])
        paid -= take
        left = r["amount"] - take
        if left > 0.005:
            out.append({**dict(r), "left": left, "days": (d(asof) - d(r["pay_date"])).days})
    return out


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
