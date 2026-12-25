"""Khách Payment nộp tiền trước, vài ngày sau mới có hóa đơn: ghi account vào khoản nộp, có hóa đơn thì app tự gạch.

- Tiền của khoản nộp có account chờ được GIỮ LẠI (reserved=1), không tự trừ vào hóa đơn khác của chi nhánh.
- Tự gạch khi: đúng account (Mã KH hoặc số hợp đồng), cùng chi nhánh, và số còn nợ của hóa đơn nằm trong số tiền còn lại.
  Hóa đơn lớn hơn số tiền còn lại, hoặc thuộc chi nhánh khác: không tự gạch, báo để nhân viên xem.
"""
import re
from datetime import date

import ledger

SCHEMA = """
CREATE TABLE IF NOT EXISTS dep_wait(
    deposit_id INTEGER NOT NULL,
    account TEXT NOT NULL COLLATE NOCASE,
    amount REAL,                       -- giới hạn tiền cho account này; NULL = dùng chung số tiền còn lại
    PRIMARY KEY(deposit_id, account)
);
"""
_ITEM = re.compile(r"\s*([^=;,\n]+?)\s*(?:=\s*(\d[\d.,]*\d|\d))?\s*(?:[;,\n]|$)")


def parse(text, to_amount):
    """'dil0049; bau0012=50' → [(account, tiền hoặc None)]."""
    s, i, out = str(text or "").strip(), 0, {}
    while i < len(s):
        if s[i] in " ;,\n\t\r":
            i += 1
            continue
        m = _ITEM.match(s, i)
        if not m:
            raise ValueError(f"Không đọc được account chờ HĐ: '{s[i:i + 40]}'. VD: dil0049; bau0012=50")
        acc = m.group(1).strip()
        try:
            amt = to_amount(m.group(2)) if m.group(2) else None
        except ValueError:
            raise ValueError(f"Số tiền không hợp lệ: '{m.group(2)}' (account {acc})") from None
        if amt is not None and amt <= 0:
            raise ValueError(f"Số tiền không hợp lệ: '{m.group(2)}' (account {acc})")
        if acc.lower() in (a.lower() for a in out):
            raise ValueError(f"Account {acc} bị ghi 2 lần")
        out[acc] = amt
        i = m.end()
    return list(out.items())


def text(con, dep_id):
    return "; ".join(r["account"] + (f"={r['amount']:,.2f}" if r["amount"] is not None else "")
                     for r in con.execute("SELECT * FROM dep_wait WHERE deposit_id=? ORDER BY rowid", (dep_id,)))


def check(items, amount):
    s = sum(a for _, a in items if a is not None)
    if s > amount + 0.005:
        raise ValueError(f"Tổng tiền các account chờ HĐ ({s:,.2f}) lớn hơn số tiền nộp ({amount:,.2f})")


def save(con, dep_id, items):
    """Thay danh sách account chờ của 1 khoản nộp. Trả về các account chưa từng có trong dữ liệu Payment."""
    old = {(r["account"], r["amount"]) for r in con.execute("SELECT * FROM dep_wait WHERE deposit_id=?", (dep_id,))}
    if old != set(items):
        con.execute("DELETE FROM dep_wait WHERE deposit_id=?", (dep_id,))
        con.executemany("INSERT INTO dep_wait(deposit_id,account,amount) VALUES(?,?,?)", [(dep_id, a, m) for a, m in items])
    if items:
        con.execute("UPDATE deposits SET reserved=1 WHERE id=? AND reserved=0", (dep_id,))
    return [a for a, _ in items if not con.execute(
        "SELECT 1 FROM payment_rev WHERE TRIM(subscriber)=? COLLATE NOCASE OR TRIM(contract)=? COLLATE NOCASE LIMIT 1", (a, a)).fetchone()]


def _invoices(con):
    """HĐ còn nợ (chỉ trừ tiền đã gạch đích danh, không trừ tiền nộp chung) của các account đang chờ."""
    out = {}
    accs = {r[0].lower() for r in con.execute("SELECT account FROM dep_wait")}
    if not accs:
        return out
    for r in con.execute(
            "SELECT r.id, r.invoice_no, r.pay_date, r.subscriber, r.contract, r.customer, r.amount, "
            f"{ledger.branch_expr('PAYMENT', 'r')} branch, "
            "r.amount-COALESCE((SELECT SUM(m.amount) FROM pay_match m WHERE m.invoice_no=r.invoice_no),0) AS \"left\" "
            "FROM payment_rev r WHERE r.invoice_no<>'' AND r.amount>0 ORDER BY r.pay_date, r.id"):
        if r["left"] > 0.005:
            for k in {(r["subscriber"] or "").strip().lower(), (r["contract"] or "").strip().lower()} & accs:
                out.setdefault(k, []).append(dict(r))
    return out


def waiting(con):
    """Mỗi account đang chờ trên khoản nộp còn tiền: số tiền còn dùng được + hóa đơn khớp (nếu có) và lý do chưa gạch."""
    inv = _invoices(con)
    out = []
    for r in con.execute(
            "SELECT w.deposit_id, w.account, w.amount cap, d.dep_date, d.branch_code, d.bank, d.amount, d.note, b.erp_code erp, b.name bname, "
            "d.amount-COALESCE((SELECT SUM(m.amount) FROM pay_match m WHERE m.deposit_id=d.id),0) remain, "
            "COALESCE((SELECT SUM(m.amount) FROM pay_match m LEFT JOIN payment_rev p ON p.invoice_no=m.invoice_no "
            " LEFT JOIN pay_gone g ON g.invoice_no=m.invoice_no WHERE m.deposit_id=d.id AND (TRIM(COALESCE(p.subscriber,g.subscriber))=w.account COLLATE NOCASE "
            " OR TRIM(COALESCE(p.contract,g.contract))=w.account COLLATE NOCASE)),0) used "
            "FROM dep_wait w JOIN deposits d ON d.id=w.deposit_id LEFT JOIN branches b ON b.code=d.branch_code "
            "WHERE d.service='PAYMENT' ORDER BY d.dep_date, d.id, w.rowid"):
        x = dict(r)
        x["avail"] = round(min(x["remain"], x["cap"] - x["used"]) if x["cap"] is not None else x["remain"], 2)
        if x["avail"] <= 0.005:
            continue
        x["days"] = (date.today() - date.fromisoformat(x["dep_date"])).days
        rows = inv.get(x["account"].lower(), [])
        x["inv"] = [i for i in rows if i["branch"] == x["branch_code"]]
        x["other"] = sorted({i["branch"] for i in rows if i["branch"] != x["branch_code"]})
        x["status"] = "OVER" if x["inv"] else "BRANCH" if x["other"] else "WAIT"
        out.append(x)
    return out


def auto(con):
    """Gạch mọi hóa đơn khớp. Trả về [(khoản nộp, account, số HĐ, tiền)]."""
    done = []
    while True:                                # sau mỗi lần gạch tính lại: 1 khoản nộp nhiều account, 1 account nhiều khoản nộp
        hit = next(((w, i) for w in waiting(con) for i in w["inv"] if i["left"] <= w["avail"] + 0.005), None)
        if not hit:
            return done
        w, i = hit
        con.execute("UPDATE deposits SET reserved=1 WHERE id=? AND reserved=0", (w["deposit_id"],))
        con.execute("INSERT INTO pay_match(invoice_no,deposit_id,amount,mode) VALUES(?,?,?,'alloc') "
                    "ON CONFLICT(invoice_no,deposit_id) DO UPDATE SET amount=amount+excluded.amount",
                    (i["invoice_no"], w["deposit_id"], round(min(i["left"], w["avail"]), 2)))
        done.append((w["deposit_id"], w["account"], i["invoice_no"], round(min(i["left"], w["avail"]), 2)))


def report(con, done):
    """Dòng thông báo sau khi nạp file / lưu."""
    out = []
    if done:
        out.append(f"✓ Tự gạch {len(done)} hóa đơn – {sum(x[3] for x in done):,.2f} cho khách nộp trước: "
                   + ", ".join(sorted({x[1] for x in done})[:15]))
    bad = [w for w in waiting(con) if w["status"] != "WAIT"]
    if bad:
        out.append(f"CẢNH BÁO: {len(bad)} account nộp trước đã có hóa đơn nhưng app không tự gạch được → xem Báo cáo → Khách nộp trước chờ HĐ: "
                   + ", ".join(w["account"] for w in bad[:15]))
    return out


def dropped(con, dep_id, inv):
    """Người dùng bỏ gạch tay: thôi chờ account đó ở khoản nộp này, nếu không lần nạp sau app lại tự gạch."""
    r = con.execute("SELECT subscriber, contract FROM payment_rev WHERE invoice_no=?", (inv,)).fetchone()
    if not r:
        return None
    w = con.execute("SELECT account FROM dep_wait WHERE deposit_id=? AND account IN (?,?)",
                    (dep_id, (r["subscriber"] or "").strip(), (r["contract"] or "").strip())).fetchone()
    if w:
        con.execute("DELETE FROM dep_wait WHERE deposit_id=? AND account=?", (dep_id, w["account"]))
    return w["account"] if w else None
