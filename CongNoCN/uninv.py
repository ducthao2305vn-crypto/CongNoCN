"""Doanh thu chưa lập hóa đơn (file CLHD từ BCCS): import & nhắc chi nhánh lập hóa đơn.
Không liên quan công nợ — chỉ để nhắc. Chi nhánh xác định theo mapping nhân viên BCCS."""
import db
import importers as I
import ledger

SCHEMA = """
CREATE TABLE IF NOT EXISTS uninv(
    id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id INTEGER, d1 TEXT, d2 TEXT,
    staff_code TEXT, staff_name TEXT, grp TEXT, product_code TEXT, product_name TEXT,
    qty REAL, price REAL, sub REAL, disc REAL, amount REAL);
CREATE INDEX IF NOT EXISTS ix_uninv_staff ON uninv(staff_code);
"""


def ensure(con):
    con.executescript(SCHEMA)


def parse(path):
    wb = I.read_workbook(path)
    rows = next(iter(wb.values()))
    d1, d2 = I.find_date_range(rows)
    out, cur, grp = [], None, ""
    for row in rows[9:]:
        v = I.cell(row, 0)
        if I.is_group_header(v):
            cur = I.split_code(v)
            grp = ""
        elif isinstance(v, str):
            if v.strip() and v.strip() != "Total":
                grp = v.strip()
        elif cur and isinstance(v, (int, float)) and str(I.cell(row, 1)).strip():
            sub, disc, vat = I.num(I.cell(row, 5)), I.num(I.cell(row, 6)), I.num(I.cell(row, 8))
            k = I.num(I.cell(row, 10))
            if abs(k) < 1e-9:   # như BCCS: K = 0 thì tính lại (F - G) x (1 + IVA)
                k = (sub - disc) * (1 + (vat / 100 if vat > 1 else vat))
            out.append({"staff_code": cur[0], "staff_name": cur[1], "grp": grp,
                        "product_code": str(I.cell(row, 1)).strip(), "product_name": str(I.cell(row, 2)).strip(),
                        "qty": I.num(I.cell(row, 3)), "price": I.num(I.cell(row, 4)), "sub": sub, "disc": disc,
                        "amount": round(k, 6)})
    if not out:
        raise ValueError("không đọc được dòng giao dịch nào (file không đúng mẫu báo cáo doanh thu theo mặt hàng?)")
    return d1, d2, out


def import_file(con, path, filename):
    ensure(con)
    d1, d2, rows = parse(path)
    if not d1:
        raise ValueError("không đọc được kỳ trong file (dòng 'From date ... to date')")
    total = sum(r["amount"] for r in rows)
    bid = con.execute("INSERT INTO import_batches(kind,filename,date_from,date_to,rows,total,check_msg) "
                      "VALUES('CLHD',?,?,?,?,?,'')", (filename, d1, d2, len(rows), total)).lastrowid
    # file mới thay thế dữ liệu cũ có kỳ giao nhau (file CLHD thường xuất lũy kế từ đầu tháng)
    con.execute("DELETE FROM uninv WHERE NOT (d2 < ? OR d1 > ?)", (d1, d2))
    for r in rows:
        con.execute("INSERT INTO uninv(batch_id,d1,d2,staff_code,staff_name,grp,product_code,product_name,qty,price,sub,disc,amount) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (bid, d1, d2, r["staff_code"], r["staff_name"], r["grp"],
                                                        r["product_code"], r["product_name"], r["qty"], r["price"],
                                                        r["sub"], r["disc"], r["amount"]))
        con.execute("INSERT OR IGNORE INTO staff_map(source,staff_code,staff_name,first_seen) "
                    "VALUES('BCCS',?,?,date('now','localtime'))", (r["staff_code"], r["staff_name"]))
    try:
        import automap
        automap.auto_map_bccs(con)
    except Exception:  # noqa: BLE001
        pass
    return {"d1": d1, "d2": d2, "rows": len(rows), "total": total,
            "staff": len({r["staff_code"] for r in rows})}


def rows(con, branch=None, zero=False):
    ensure(con)
    sql = ("SELECT u.*, " + ledger.branch_expr("BCCS", "u") + " br, b.name br_name FROM uninv u "
           "LEFT JOIN branches b ON b.code=" + ledger.branch_expr("BCCS", "u"))
    out = [dict(r) for r in con.execute(sql + " ORDER BY u.d1, u.staff_code, u.id").fetchall()]
    if not zero:   # dòng giá trị 0 (hàng tặng, miễn phí) mặc định không nhắc
        out = [r for r in out if abs(r["amount"]) > 1e-9]
    if branch:
        out = [r for r in out if r["br"] == branch]
    return out


def summary(rs):
    by = {}
    for r in rs:
        b = by.setdefault(r["br"], {"br": r["br"], "name": r["br_name"] or "", "staff": set(), "lines": 0, "qty": 0, "amount": 0.0})
        b["staff"].add(r["staff_code"])
        b["lines"] += 1
        b["qty"] += r["qty"]
        b["amount"] += r["amount"]
    out = sorted(by.values(), key=lambda x: -x["amount"])
    for b in out:
        b["staff"] = len(b["staff"])
    return out


def by_staff(rs):
    st = {}
    for r in rs:
        s = st.setdefault(r["staff_code"], {"code": r["staff_code"], "name": r["staff_name"], "items": [], "amount": 0.0, "qty": 0})
        s["items"].append(r)
        s["amount"] += r["amount"]
        s["qty"] += r["qty"]
    return sorted(st.values(), key=lambda x: -x["amount"])


def _q(v):
    return f"{v:,.0f}" if abs(v - round(v)) < 1e-9 else f"{v:,.2f}"


def png(con, branch, lang="vi"):
    import remind
    rs = rows(con, branch)
    if not rs:
        return []
    en = lang == "en"
    d1, d2 = min(r["d1"] for r in rs), max(r["d2"] for r in rs)
    sts = by_staff(rs)
    tot = sum(r["amount"] for r in rs)
    secs = []
    for s in sts:
        secs.append({"title": f"{s['code']} - {s['name']}", "right": remind.money(s["amount"]),
                     "rows": [(f"{x['product_name'] or x['product_code']}",
                               (f"{x['grp']} · {x['product_code']} · " + ("Qty " if en else "SL ") + _q(x["qty"]) +
                                (" × " + remind.money(x["price"]) if x["price"] else "")),
                               remind.money(x["amount"]), None) for x in s["items"]]})
    name = rs[0]["br_name"] or branch
    kpis = [(("Amount not invoiced" if en else "Giá trị chưa lập HĐ"), remind.money(tot), "bad"),
            (("Staff" if en else "Nhân viên"), str(len(sts)), None),
            (("Transactions" if en else "Số dòng giao dịch"), str(len(rs)), None)]
    title = (f"Invoice reminder — {branch}" if en else f"Nhắc lập hóa đơn — {branch}")
    sub = f"{name} · " + (f"Sales period {remind._dmy(d1)} → {remind._dmy(d2)}" if en else f"Doanh thu kỳ {remind._dmy(d1)} → {remind._dmy(d2)}")
    foot = ("Please issue invoices for the sales above as soon as possible." if en
            else "Đề nghị chi nhánh lập hóa đơn cho các giao dịch bán hàng trên trong thời gian sớm nhất.")
    return remind.render("TELEMOR · " + ("UNINVOICED SALES" if en else "DOANH THU CHƯA LẬP HÓA ĐƠN"), title, sub, kpis, secs, foot, lang)


def text(con, branch, lang="vi"):
    import remind
    rs = rows(con, branch)
    if not rs:
        return ""
    en = lang == "en"
    d1, d2 = min(r["d1"] for r in rs), max(r["d2"] for r in rs)
    L = [("[INVOICE REMINDER] " if en else "[NHẮC LẬP HÓA ĐƠN] ") + f"{branch} - {rs[0]['br_name'] or ''}",
         (f"Sales {remind._dmy(d1)} → {remind._dmy(d2)} not yet invoiced: " if en else
          f"Doanh thu {remind._dmy(d1)} → {remind._dmy(d2)} chưa lập hóa đơn: ") + remind.money(sum(r["amount"] for r in rs)), ""]
    for s in by_staff(rs):
        L.append(f"• {s['code']} - {s['name']}: {remind.money(s['amount'])}")
        for x in s["items"]:
            L.append(f"   - {x['product_name'] or x['product_code']}: " + ("qty " if en else "SL ") + f"{_q(x['qty'])} = {remind.money(x['amount'])}")
    L += ["", "Please issue invoices as soon as possible." if en else "Đề nghị chi nhánh lập hóa đơn sớm cho các giao dịch trên."]
    return "\n".join(L)
