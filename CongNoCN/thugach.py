"""Báo cáo thu và gạch nợ Payment: mỗi khoản thu đã gạch vào hóa đơn nào, app tự gạch hay nhân viên gạch tay, còn lại bao nhiêu.

Đẳng thức luôn đúng cho từng khoản nộp / đơn vị / tổng: Tiền thu = Tự gạch + Gạch tay + Chờ HĐ + Chưa gạch.
"""
import ledger

KEYS = ("amount", "auto", "tay", "wait", "rest")


def migrate(con):
    """Cách gạch (src: auto | tay), lúc gạch, người gạch. Dòng cũ không biết ai / lúc nào thì để trống."""
    cols = [r[1] for r in con.execute("PRAGMA table_info(pay_match)")]
    if "src" in cols:
        return
    for c in ("src", "at", "by_user"):
        con.execute(f"ALTER TABLE pay_match ADD COLUMN {c} TEXT")
    # v1.46 đã tự gạch nhưng chưa ghi dấu: nhận ra qua account chờ của khoản nộp
    con.execute("UPDATE pay_match SET src=CASE WHEN mode='alloc' AND EXISTS(SELECT 1 FROM dep_wait w JOIN payment_rev p ON p.invoice_no=pay_match.invoice_no "
                "WHERE w.deposit_id=pay_match.deposit_id AND w.account IN (TRIM(p.subscriber),TRIM(p.contract))) THEN 'auto' ELSE 'tay' END")


def add(con, inv, dep_id, amount, mode, src):
    """Ghi 1 lần gạch. Gạch thêm vào cặp hóa đơn – khoản nộp đã có: cộng tiền, giữ cách gạch ban đầu."""
    import safety
    con.execute("INSERT INTO pay_match(invoice_no,deposit_id,amount,mode,src,at,by_user) VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(invoice_no,deposit_id) DO UPDATE SET amount=amount+excluded.amount",
                (inv, dep_id, amount, mode, src, safety.now(), safety.user()))


def deposits(con, d1, d2, unit=""):
    """Từng khoản thu Payment trong kỳ, tách theo cách gạch."""
    units = {b: u for u in ledger.erp_options(con) for b in u["branches"]}
    out = []
    for r in con.execute(
            "SELECT d.id, d.dep_date, d.branch_code, d.bank, d.amount, d.note, d.pend_note, "
            "COALESCE((SELECT SUM(m.amount) FROM pay_match m WHERE m.deposit_id=d.id AND m.src='auto'),0) auto, "
            "COALESCE((SELECT SUM(m.amount) FROM pay_match m WHERE m.deposit_id=d.id AND COALESCE(m.src,'tay')<>'auto'),0) tay, "
            "(SELECT COUNT(*) FROM pay_match m WHERE m.deposit_id=d.id AND m.src='auto') n_auto, "
            "(SELECT COUNT(*) FROM pay_match m WHERE m.deposit_id=d.id AND COALESCE(m.src,'tay')<>'auto') n_tay, "
            "(SELECT GROUP_CONCAT(w.account,', ') FROM dep_wait w WHERE w.deposit_id=d.id) accs "
            "FROM deposits d WHERE d.service='PAYMENT' AND d.dep_date BETWEEN ? AND ? ORDER BY d.dep_date, d.id", (d1, d2)):
        x = dict(r)
        u = units.get(x["branch_code"])
        x["unit"], x["uname"] = (u["code"], u["name"]) if u else (x["branch_code"], x["branch_code"])
        if unit and unit not in (x["unit"], x["branch_code"]):
            continue
        left = round(x["amount"] - x["auto"] - x["tay"], 2)
        x["wait"], x["rest"] = (left, 0.0) if x["accs"] and left > 0.005 else (0.0, left)
        out.append(x)
    return out


def group(rows, key, name=None):
    g = {}
    for r in rows:
        x = g.setdefault(r[key], {"key": r[key], "name": r[name] if name else "", "n": 0, "n_auto": 0, "n_tay": 0, **{k: 0.0 for k in KEYS}})
        x["n"] += 1
        for k in KEYS + ("n_auto", "n_tay"):
            x[k] += r[k]
    return [g[k] for k in sorted(g)]


def total(rows):
    t = {k: sum(r[k] for r in rows) for k in KEYS + ("n_auto", "n_tay")}
    t["n"] = len(rows)
    return t


def invoices(con, d1, d2, unit="", src="", by="dep", q=""):
    """Từng lần gạch: hóa đơn ← khoản nộp. by='dep' lọc theo ngày thu, 'at' lọc theo ngày gạch."""
    units = {b: u for u in ledger.erp_options(con) for b in u["branches"]}
    col = "substr(m.at,1,10)" if by == "at" else "d.dep_date"
    out = []
    for r in con.execute(
            "SELECT m.invoice_no, m.amount, COALESCE(m.src,'tay') src, m.at, m.by_user, d.id dep_id, d.dep_date, d.bank, d.amount dep_amount, d.branch_code, "
            "COALESCE(p.pay_date,g.pay_date) pay_date, COALESCE(p.subscriber,g.subscriber,'') subscriber, COALESCE(p.contract,g.contract,'') contract, "
            "COALESCE(p.customer,g.customer,'') customer, p.amount inv_amount, p.staff_code "
            "FROM pay_match m JOIN deposits d ON d.id=m.deposit_id LEFT JOIN payment_rev p ON p.invoice_no=m.invoice_no "
            f"LEFT JOIN pay_gone g ON g.invoice_no=m.invoice_no WHERE d.service='PAYMENT' AND {col} BETWEEN ? AND ? "
            "ORDER BY d.dep_date, d.id, pay_date, m.invoice_no", (d1, d2)):
        x = dict(r)
        u = units.get(x["branch_code"])
        x["unit"] = u["code"] if u else x["branch_code"]
        if unit and unit not in (x["unit"], x["branch_code"]) or src and x["src"] != src:
            continue
        if q and q.lower() not in " ".join(str(x[k] or "") for k in ("invoice_no", "subscriber", "contract", "customer", "by_user")).lower():
            continue
        out.append(x)
    return out
