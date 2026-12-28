"""Sao kê ngân hàng: nạp file, phân loại giao dịch, đối chiếu với tiền nộp nhập tay.

Chỉ dùng để ĐỐI CHIẾU, không làm giảm công nợ.

Định dạng hỗ trợ (tự nhận dạng):
  A. "account-<số TK>-statement-....csv" (dấu phẩy): Date,Beneficiary,Transaction ID,Description,Credit,Debit,Balance
  B. "..._CMOV.csv" (dấu chấm phẩy, tiếng Bồ Đào Nha): Movement date;Value date;Movement description;;Amount;Balance
  C. File Excel/CSV bất kỳ có các cột ngày / diễn giải / ghi có (credit) / ghi nợ (debit) (dự phòng cho MANDIRI...)

Phân loại tiền vào (credit):
  DT   = doanh thu chi nhánh nộp  → dùng để đối chiếu
  NB   = nội bộ / không phải doanh thu (chuyển quỹ, lãi, hoàn tiền...) → bỏ qua
  CHO  = chờ xác nhận: tiền vào TÀI KHOẢN CHUYÊN CHI (có thể nhân viên nộp nhầm) → người dùng chọn DT hoặc NB
"""
import csv
import hashlib
import io
import re
from datetime import datetime

CLASSES = {"DT": "Doanh thu", "VTL": "Đối tác trả VTL", "NB": "Nội bộ / không tính", "CHO": "Chờ xác nhận"}
# diễn giải có các từ này coi là nội bộ / không phải doanh thu
INTERNAL_KW = ["fund transfer", "interest", "juro", "charges", "comiss", "fee", "reversal", "estorno",
               "account transfer"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS bank_accounts(
    account_no TEXT PRIMARY KEY,
    bank TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT 'THU',      -- THU: chuyên thu | CHI: chuyên chi
    name TEXT
);
CREATE TABLE IF NOT EXISTS bank_tx(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT UNIQUE,                           -- chống trùng khi nạp lại sao kê chồng ngày
    account_no TEXT NOT NULL,
    tx_date TEXT NOT NULL,
    ref TEXT, description TEXT,
    credit REAL NOT NULL DEFAULT 0,
    debit REAL NOT NULL DEFAULT 0,
    balance REAL,
    cls TEXT,                                  -- DT / NB / CHO (chỉ với credit)
    cls_manual INTEGER NOT NULL DEFAULT 0,
    branch_code TEXT,                          -- chi nhánh nộp (không bắt buộc, giúp đối chiếu)
    note TEXT
);
CREATE INDEX IF NOT EXISTS ix_btx ON bank_tx(tx_date, account_no);
-- Ghép khoản nộp nhập tay <-> giao dịch sao kê doanh thu (1-1). manual=1: người dùng tự ghép (không tự gỡ)
CREATE TABLE IF NOT EXISTS dep_match(
    deposit_id INTEGER PRIMARY KEY,
    tx_id INTEGER NOT NULL UNIQUE,
    manual INTEGER NOT NULL DEFAULT 0
);
-- khoản nộp người dùng đã "bỏ ghép": không tự ghép lại
CREATE TABLE IF NOT EXISTS dep_nomatch(deposit_id INTEGER PRIMARY KEY);
"""


def init(con):
    con.executescript(SCHEMA)
    if not con.execute("SELECT 1 FROM settings WHERE key='bank_uid_v2'").fetchone():
        dedupe_existing(con)          # 1 lần khi nâng cấp: dọn trùng cũ + đổi khóa chống trùng
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('bank_uid_v2','1')")
    if "erp_code" not in [r[1] for r in con.execute("PRAGMA table_info(bank_tx)")]:
        con.execute("ALTER TABLE bank_tx ADD COLUMN erp_code TEXT")


# ------------------------------------------------------------------ đọc file
def _num(s):
    s = str(s or "").replace("USD", "").replace(",", "").replace(" ", "").strip()
    try:
        return float(s) if s else 0.0
    except ValueError:
        return 0.0


def _date(s):
    s = str(s).strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%Y %H:%M", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    raise ValueError(f"ngày không hợp lệ '{s}'")


def _text(raw):
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1", errors="replace")


def parse(raw, filename=""):
    """Trả về {account, bank_guess, rows:[{date, ref, desc, credit, debit, balance}]}"""
    if filename.lower().endswith((".xls", ".xlsx")):
        return _parse_excel(raw, filename)
    text = _text(raw)
    first = text.splitlines()[0] if text else ""
    if first.startswith("Name,Account"):
        return _parse_a(text)
    if first.startswith("Movements") or "Movement date" in text:
        return _parse_b(text)
    return _parse_generic(list(csv.reader(io.StringIO(text), delimiter=";" if text.count(";") > text.count(",") else ",")))


def _parse_a(text):
    lines = list(csv.reader(io.StringIO(text)))
    account = lines[1][1].strip()
    rows, in_tx = [], False
    for ln in lines:
        if ln[:2] == ["Date", "Beneficiary"]:
            in_tx = True
            continue
        if in_tx and ln and re.match(r"\d{4}-\d{2}-\d{2}", ln[0]):
            rows.append({"date": _date(ln[0][:10]), "ref": ln[2], "desc": f"{ln[3]} | {ln[1]}",
                         "credit": _num(ln[4]), "debit": abs(_num(ln[5])), "balance": _num(ln[6])})
    # định dạng này (số TK 2100...) là sao kê BNCTL
    return {"account": account, "bank_guess": "BNCTL", "rows": rows}


def _parse_b(text):
    lines = list(csv.reader(io.StringIO(text), delimiter=";"))
    account = next((ln[3].strip() for ln in lines if ln and ln[0].strip() == "Source account"), "")
    rows, in_tx = [], False
    for ln in lines:
        if ln and ln[0].strip() == "Movement date":
            in_tx = True
            continue
        if in_tx and ln and re.match(r"\d{2}/\d{2}/\d{4}", ln[0]):
            amt = _num(ln[4])
            rows.append({"date": _date(ln[0]), "ref": "", "desc": ln[2].strip(),
                         "credit": amt if amt > 0 else 0.0, "debit": -amt if amt < 0 else 0.0,
                         "balance": _num(ln[5])})
    # sao kê "Movements / Depósitos à Ordem" là định dạng của BNU
    return {"account": account, "bank_guess": "BNU", "rows": rows}


def _parse_excel(raw, filename):
    import os
    import tempfile
    from importers import read_workbook
    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(filename)[1]) as t:
        t.write(raw)
        p = t.name
    try:
        rows = next(iter(read_workbook(p).values()))
    finally:
        os.unlink(p)
    return _parse_generic([[str(c) for c in r] for r in rows])


def _parse_generic(lines):
    """Tìm dòng tiêu đề có cột ngày + credit/debit (hoặc amount)."""
    hdr, cols = None, {}
    for i, ln in enumerate(lines[:40]):
        low = [c.strip().lower() for c in ln]
        if any("date" in c or "tanggal" in c or "ngày" in c for c in low) and \
                any(k in c for c in low for k in ("credit", "kredit", "amount", "ghi có", "debit")):
            hdr = i
            for j, c in enumerate(low):
                if "date" in c or "tanggal" in c or "ngày" in c:
                    cols.setdefault("date", j)
                elif any(k in c for k in ("desc", "remark", "keterangan", "diễn giải", "narrative")):
                    cols.setdefault("desc", j)
                elif any(k in c for k in ("credit", "kredit", "ghi có")):
                    cols.setdefault("credit", j)
                elif any(k in c for k in ("debit", "ghi nợ")):
                    cols.setdefault("debit", j)
                elif "amount" in c or "jumlah" in c:
                    cols.setdefault("amount", j)
                elif "balance" in c or "saldo" in c:
                    cols.setdefault("balance", j)
                elif "ref" in c or "id" == c:
                    cols.setdefault("ref", j)
            break
    if hdr is None:
        raise ValueError("Không nhận dạng được định dạng sao kê (cần cột ngày và credit/debit)")
    acc = ""
    for ln in lines[:hdr]:
        for c in ln:
            m = re.search(r"\b\d{8,16}\b", c)
            if m:
                acc = m.group(0)
                break
        if acc:
            break
    g = lambda ln, k: ln[cols[k]] if k in cols and cols[k] < len(ln) else ""
    rows = []
    for ln in lines[hdr + 1:]:
        try:
            dt = _date(g(ln, "date").strip().split(" ")[0])
        except ValueError:
            continue
        if "amount" in cols and "credit" not in cols:
            a = _num(g(ln, "amount"))
            cr, db = (a, 0.0) if a > 0 else (0.0, -a)
        else:
            cr, db = _num(g(ln, "credit")), abs(_num(g(ln, "debit")))
        rows.append({"date": dt, "ref": g(ln, "ref"), "desc": g(ln, "desc"), "credit": cr, "debit": db,
                     "balance": _num(g(ln, "balance")) if "balance" in cols else None})
    return {"account": acc or "KHONG_RO", "bank_guess": "MANDIRI", "rows": rows}


# ------------------------------------------------------------------ nạp
def import_statement(con, raw, filename, bank_override=None):
    p = parse(raw, filename)
    acc = p["account"]
    a = con.execute("SELECT * FROM bank_accounts WHERE account_no=?", (acc,)).fetchone()
    if not a:
        cr = sum(1 for r in p["rows"] if r["credit"] > 0)
        dr = sum(1 for r in p["rows"] if r["debit"] > 0)
        purpose = "CHI" if dr > cr else "THU"           # đoán: TK nhiều giao dịch chi hơn thu = chuyên chi
        con.execute("INSERT INTO bank_accounts(account_no,bank,purpose) VALUES(?,?,?)",
                    (acc, bank_override or p["bank_guess"], purpose))
        a = con.execute("SELECT * FROM bank_accounts WHERE account_no=?", (acc,)).fetchone()
    new = dup = locked = 0
    import safety
    lk = safety.lock_to(con)
    seen = {}
    for r in p["rows"]:
        key = tx_key(acc, r["date"], r["credit"], r["debit"], r["balance"], r["desc"], r["ref"])
        seen[key] = seen.get(key, 0) + 1          # 2 dòng giống hệt trong cùng file vẫn giữ cả 2
        uid = hashlib.sha1(f"{key}|{seen[key]}".encode()).hexdigest()
        cls = classify(r, a["purpose"]) if r["credit"] > 0 else None
        if lk and r["date"] <= lk:                 # kỳ đã khóa sổ: không thêm giao dịch mới
            if con.execute("SELECT 1 FROM bank_tx WHERE uid=?", (uid,)).fetchone():
                dup += 1
            else:
                locked += 1
            continue
        cur = con.execute("INSERT OR IGNORE INTO bank_tx(uid,account_no,tx_date,ref,description,credit,debit,balance,cls) "
                          "VALUES(?,?,?,?,?,?,?,?,?)",
                          (uid, acc, r["date"], r["ref"], r["desc"], r["credit"], r["debit"], r["balance"], cls))
        if cur.rowcount:
            new += 1
        else:
            dup += 1
    return {"account": acc, "bank": a["bank"], "purpose": a["purpose"], "new": new, "dup": dup, "locked": locked,
            "d1": min((r["date"] for r in p["rows"]), default=""), "d2": max((r["date"] for r in p["rows"]), default=""),
            "credit": sum(r["credit"] for r in p["rows"]), "n": len(p["rows"])}


def tx_key(acc, dt, credit, debit, balance, desc, ref):
    """Khóa chống trùng giao dịch sao kê. Có số dư sau giao dịch thì dùng (TK, ngày, ghi có, ghi nợ, số dư) —
    không phụ thuộc diễn giải (ngân hàng hay đổi khoảng trắng / cắt chữ giữa các lần xuất)."""
    norm = lambda s: " ".join(str(s or "").split()).lower()
    base = f"{acc}|{dt}|{round(credit or 0, 2):.2f}|{round(debit or 0, 2):.2f}"
    if balance is not None and abs(balance) > 0.0001:
        return f"{base}|{round(balance, 2):.2f}"
    return f"{base}|{norm(desc)}|{norm(ref)}"


def dedupe_existing(con):
    """Dọn giao dịch trùng đã có trong CSDL (do nạp lại sao kê ở bản cũ): giao dịch có số dư sau giao dịch
    mà trùng TK + ngày + ghi có + ghi nợ + số dư là 1 giao dịch. Giữ dòng cũ nhất, chuyển ghép/phân loại tay sang."""
    keep, removed = {}, 0
    for r in con.execute("SELECT * FROM bank_tx ORDER BY id").fetchall():
        if r["balance"] is None or abs(r["balance"]) < 0.0001:
            continue
        k = tx_key(r["account_no"], r["tx_date"], r["credit"], r["debit"], r["balance"], r["description"], r["ref"])
        if k not in keep:
            keep[k] = r
            continue
        orig = keep[k]
        if not con.execute("SELECT 1 FROM dep_match WHERE tx_id=?", (orig["id"],)).fetchone():
            con.execute("UPDATE dep_match SET tx_id=? WHERE tx_id=?", (orig["id"], r["id"]))
        con.execute("DELETE FROM dep_match WHERE tx_id=?", (r["id"],))
        if r["cls_manual"] and not orig["cls_manual"]:
            con.execute("UPDATE bank_tx SET cls=?, cls_manual=1, erp_code=?, branch_code=?, note=? WHERE id=?",
                        (r["cls"], r["erp_code"], r["branch_code"], r["note"], orig["id"]))
        con.execute("DELETE FROM bank_tx WHERE id=?", (r["id"],))
        removed += 1
    occ = {}
    for r in con.execute("SELECT * FROM bank_tx ORDER BY id").fetchall():   # uid theo khóa mới
        k = tx_key(r["account_no"], r["tx_date"], r["credit"], r["debit"], r["balance"], r["description"], r["ref"])
        occ[k] = occ.get(k, 0) + 1
        con.execute("UPDATE bank_tx SET uid=? WHERE id=?", ("tmp" + str(r["id"]), r["id"]))
    for r in con.execute("SELECT * FROM bank_tx ORDER BY id").fetchall():
        k = tx_key(r["account_no"], r["tx_date"], r["credit"], r["debit"], r["balance"], r["description"], r["ref"])
        occ[k] = occ.get(k + "#", 0) + 1
        occ[k + "#"] = occ[k]
        con.execute("UPDATE bank_tx SET uid=? WHERE id=?", (hashlib.sha1(f"{k}|{occ[k]}".encode()).hexdigest(), r["id"]))
    return removed


def classify(r, purpose):
    d = (r["desc"] or "").lower()
    if any(k in d for k in INTERNAL_KW):
        return "NB"
    return "DT" if purpose == "THU" else "CHO"


def reclassify_account(con, acc):
    """Đổi THU/CHI của TK: phân loại lại các giao dịch chưa được người dùng chọn tay."""
    a = con.execute("SELECT purpose FROM bank_accounts WHERE account_no=?", (acc,)).fetchone()
    for t in con.execute("SELECT id, description FROM bank_tx WHERE account_no=? AND credit>0 AND cls_manual=0",
                         (acc,)).fetchall():
        con.execute("UPDATE bank_tx SET cls=? WHERE id=?", (classify({"desc": t["description"]}, a["purpose"]), t["id"]))


# ------------------------------------------------------------------ đối chiếu
def reconcile(con, d1, d2, tol_days=3):
    """So sánh tiền nộp nhập tay (deposits) với tiền vào sao kê phân loại DT, theo ngân hàng.

    Ghép từng dòng: cùng ngân hàng, cùng số tiền (±0.01), lệch ngày ≤ tol_days (ưu tiên gần ngày nhất).
    """
    auto_match(con, tol_days)
    deps = [dict(r) for r in con.execute(
        "SELECT d.*, b.name bname, m.tx_id FROM deposits d LEFT JOIN branches b ON b.code=d.branch_code "
        "LEFT JOIN dep_match m ON m.deposit_id=d.id WHERE dep_date BETWEEN ? AND ? ORDER BY dep_date, id", (d1, d2))]
    txs = [dict(r) for r in con.execute(
        "SELECT t.*, a.bank, a.purpose FROM bank_tx t JOIN bank_accounts a ON a.account_no=t.account_no "
        "WHERE t.credit>0 AND t.tx_date BETWEEN ? AND ? ORDER BY t.tx_date, t.id", (d1, d2))]
    dt_tx = [t for t in txs if t["cls"] == "DT"]
    used = {r[0] for r in con.execute("SELECT tx_id FROM dep_match")}
    tx_by_id = {r["id"]: dict(r) for r in con.execute(
        "SELECT t.*, a.bank FROM bank_tx t JOIN bank_accounts a ON a.account_no=t.account_no WHERE t.id IN "
        "(SELECT tx_id FROM dep_match)")}
    for dp in deps:
        dp["match"] = tx_by_id.get(dp["tx_id"])
    unmatched_tx = [t for t in dt_tx if t["id"] not in used]
    banks = sorted({d["bank"] for d in deps} | {t["bank"] for t in txs})
    by_bank = []
    for b in banks:
        md = [d for d in deps if d["bank"] == b]
        mt = [t for t in dt_tx if t["bank"] == b]
        by_bank.append({"bank": b, "manual": sum(d["amount"] for d in md), "stmt": sum(t["credit"] for t in mt),
                        "n_manual": len(md), "n_stmt": len(mt),
                        "matched": sum(1 for d in md if d["match"]),
                        "cho": sum(t["credit"] for t in txs if t["bank"] == b and t["cls"] == "CHO"),
                        "has_stmt": con.execute("SELECT 1 FROM bank_accounts WHERE bank=? LIMIT 1", (b,)).fetchone()
                        is not None})
    days = {}
    for d in deps:
        days.setdefault((d["dep_date"], d["bank"]), [0.0, 0.0])[0] += d["amount"]
    for t in dt_tx:
        days.setdefault((t["tx_date"], t["bank"]), [0.0, 0.0])[1] += t["credit"]
    day_rows = [{"date": k[0], "bank": k[1], "manual": v[0], "stmt": v[1], "diff": v[0] - v[1]}
                for k, v in sorted(days.items())]
    pending = [t for t in txs if t["cls"] == "CHO"]
    for x in by_bank:
        x["vtl"] = sum(t["credit"] for t in txs if t["bank"] == x["bank"] and t["cls"] == "VTL")
    return {"by_bank": by_bank, "days": day_rows, "unmatched_dep": [d for d in deps if not d["match"]],
            "unmatched_tx": unmatched_tx, "pending": pending, "matched": [d for d in deps if d["match"]]}



# ------------------------------------------------------------------ ghép nộp tay <-> sao kê
def auto_match(con, tol_days=3):
    """Tự ghép khoản nộp chưa ghép với giao dịch sao kê DOANH THU chưa ghép:
    cùng ngân hàng, cùng số tiền (±0.01), lệch ngày ≤ tol_days, ưu tiên gần ngày nhất. Chỉ tiền về loại Doanh thu."""
    from datetime import date as _d
    # gỡ ghép tự động không còn hợp lệ (giao dịch đổi phân loại khỏi Doanh thu / khoản nộp bị sửa)
    con.execute("DELETE FROM dep_match WHERE tx_id IN (SELECT id FROM bank_tx WHERE cls IS NOT 'DT') "
                "OR deposit_id NOT IN (SELECT id FROM deposits)")
    con.execute("DELETE FROM dep_match WHERE manual=0 AND deposit_id IN (SELECT m.deposit_id FROM dep_match m "
                "JOIN deposits d ON d.id=m.deposit_id JOIN bank_tx t ON t.id=m.tx_id "
                "JOIN bank_accounts a ON a.account_no=t.account_no WHERE a.bank<>d.bank OR ABS(t.credit-d.amount)>0.01)")
    deps = con.execute("SELECT * FROM deposits WHERE id NOT IN (SELECT deposit_id FROM dep_match) "
                       "AND id NOT IN (SELECT deposit_id FROM dep_nomatch) "
                       "ORDER BY dep_date, id").fetchall()
    txs = [dict(r) for r in con.execute(
        "SELECT t.id, t.tx_date, t.credit, a.bank FROM bank_tx t JOIN bank_accounts a ON a.account_no=t.account_no "
        "WHERE t.cls='DT' AND t.credit>0 AND t.id NOT IN (SELECT tx_id FROM dep_match)")]
    n = 0
    for dp in deps:
        best = None
        for t in txs:
            if t.get("used") or t["bank"] != dp["bank"] or abs(t["credit"] - dp["amount"]) > 0.01:
                continue
            gap = abs((_d.fromisoformat(t["tx_date"]) - _d.fromisoformat(dp["dep_date"])).days)
            if gap <= tol_days and (best is None or gap < best[0]):
                best = (gap, t)
        if best:
            best[1]["used"] = True
            con.execute("INSERT INTO dep_match(deposit_id, tx_id, manual) VALUES(?,?,0)", (dp["id"], best[1]["id"]))
            n += 1
    return n


def candidates(con, dep_id, days=10):
    """Giao dịch sao kê doanh thu chưa ghép, cùng ngân hàng, gần ngày khoản nộp — để ghép tay."""
    d = con.execute("SELECT * FROM deposits WHERE id=?", (dep_id,)).fetchone()
    if not d:
        return []
    rows = con.execute(
        "SELECT t.id, t.tx_date, t.credit, t.description, t.note, t.account_no, a.bank FROM bank_tx t "
        "JOIN bank_accounts a ON a.account_no=t.account_no WHERE t.cls='DT' AND t.credit>0 AND a.bank=? "
        "AND t.id NOT IN (SELECT tx_id FROM dep_match) AND julianday(t.tx_date) BETWEEN julianday(?)-? AND julianday(?)+? "
        "ORDER BY ABS(t.credit-?), ABS(julianday(t.tx_date)-julianday(?))",
        (d["bank"], d["dep_date"], days, d["dep_date"], days, d["amount"], d["dep_date"])).fetchall()
    return [dict(r) for r in rows][:30]


def _payer(desc):
    """Phần chữ của diễn giải (bỏ số, ngày, ký hiệu) để nhận ra cùng một người nộp."""
    return " ".join(re.sub(r"[\W\d_]+", " ", desc or "").lower().split())


def suggest(con, txs, units):
    """Gợi ý đơn vị cho giao dịch chưa nhập: đơn vị đã chọn khi phân loại, hoặc đơn vị duy nhất của ≥ 2 lần nộp trước cùng diễn giải."""
    u_of = {b: u["code"] for u in units for b in u["branches"]}
    seen = {}
    for r in con.execute("SELECT t.description, d.branch_code, d.service FROM dep_match m JOIN bank_tx t ON t.id=m.tx_id JOIN deposits d ON d.id=m.deposit_id"):
        seen.setdefault(_payer(r[0]), []).append((u_of.get(r[1]), r[2]))
    for t in txs:
        h = seen.get(_payer(t["description"]), []) if len(_payer(t["description"])) >= 6 else []
        us, sv = {x[0] for x in h}, {x[1] for x in h}
        t["sug"] = t["erp_code"] or (h[0][0] if len(h) >= 2 and len(us) == 1 else None)
        t["sug_svc"] = h[0][1] if t["sug"] and len(sv) == 1 else None
