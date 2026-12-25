"""Sổ rà soát: tính lại công nợ giai đoạn trước trong một file dữ liệu RIÊNG, không đụng sổ hàng ngày.

- Số đúng = file hệ thống (BCCS, Payment) + sao kê ngân hàng nạp vào sổ rà soát.
- Số cũ   = file Excel nhân viên theo dõi (rs_row giữ nguyên bản gốc; tiền nộp được chép thành khoản nộp của sổ rà soát để đối chiếu và sửa).
- issues(): liệt kê chỗ lệch theo nguyên nhân. fix(): sửa khoản nộp theo sao kê. transfer(): đưa số dư đã chốt sang sổ hàng ngày.
"""
import hashlib
import json
import os
import re
import sqlite3
import uuid
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import bank
import db
import importers
import ledger

SCHEMA = """
CREATE TABLE IF NOT EXISTS rs_file(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, sha TEXT, ts TEXT, n INTEGER);
-- từng ô số của file nhân viên. kind: rev doanh thu | dep tiền nộp | bal dư nợ cuối ngày
CREATE TABLE IF NOT EXISTS rs_row(
    id INTEGER PRIMARY KEY AUTOINCREMENT, file_id INTEGER NOT NULL, sheet TEXT, row_no INTEGER,
    kind TEXT NOT NULL, service TEXT NOT NULL, day TEXT NOT NULL, branch_code TEXT NOT NULL, amount REAL NOT NULL,
    bank TEXT, invoice_no TEXT, note TEXT, deposit_id INTEGER);
CREATE INDEX IF NOT EXISTS ix_rs ON rs_row(kind, service, day);
-- khoản nộp lấy từ file nhân viên: bản gốc trước khi sửa
CREATE TABLE IF NOT EXISTS rs_dep(deposit_id INTEGER PRIMARY KEY, file_id INTEGER, day TEXT, branch_code TEXT, amount REAL, bank TEXT, service TEXT);
CREATE TABLE IF NOT EXISTS rs_note(key TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT '', reason TEXT, user TEXT, ts TEXT);
-- file BCCS gộp nhiều ngày: doanh thu ghi vào ngày cuối d2, so sánh theo tổng d1–d2
CREATE TABLE IF NOT EXISTS rs_span(d2 TEXT PRIMARY KEY, d1 TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rs_alias(raw TEXT PRIMARY KEY COLLATE NOCASE, branch_code TEXT NOT NULL);
"""
COPY = ("erp_objects", "branches", "staff_map", "prefix_rules", "holidays", "bank_accounts")
ROLES = [("", "(bỏ qua)"), ("day", "Ngày"), ("unit", "Đơn vị"), ("svc", "Dịch vụ"), ("rev", "Doanh thu"), ("dep", "Tiền nộp"), ("bal", "Dư nợ cuối ngày"),
         ("bank", "Ngân hàng"), ("inv", "Số HĐ"), ("note", "Ghi chú"), ("mx", "Số tiền theo ngày ở tiêu đề")]
KEYS = [("bank", ("ngân hàng", "bank")), ("inv", ("số hđ", "số hd", "hóa đơn", "hoá đơn", "invoice")), ("note", ("ghi chú", "note", "diễn giải", "nội dung", "remark")),
        ("day", ("ngày", "date", "thời gian")), ("unit", ("đơn vị", "chi nhánh", "branch", "mã cn", "unit", "erp", "trung tâm", "center")),
        ("svc", ("dịch vụ", "service")), ("bal", ("còn nợ", "còn lại", "còn phải", "dư nợ", "tồn", "balance", "số dư", "công nợ", "cuối kỳ", "outstanding")),
        ("rev", ("phải nộp", "phải thu")),
        ("dep", ("đã nộp", "tiền nộp", "số nộp", "nộp", "đã thu", "deposit", "paid", "chuyển khoản")),
        ("rev", ("doanh thu", "phải nộp", "phải thu", "revenue", "phát sinh", "bán hàng", "sales"))]
TYPES = {
    "DT_NOFILE": "Chưa nạp file doanh thu", "DT_THIEU": "Ghi thiếu doanh thu", "DT_THUA": "Doanh thu không có trong file hệ thống", "DT_SAI": "Sai số tiền doanh thu",
    "DT_NGAY": "Doanh thu ghi sai ngày", "DT_CN": "Doanh thu ghi nhầm chi nhánh", "DT_DV": "Lẫn BCCS và Payment", "DT_TRUNG": "Doanh thu ghi trùng",
    "NOP_NOFILE": "Chưa có sao kê để kiểm tra", "NOP_KHONG": "Ghi đã nộp nhưng không thấy trên sao kê", "NOP_TRUNG": "Khoản nộp ghi trùng", "NOP_SAI": "Sai số tiền nộp",
    "NOP_NGAY": "Khoản nộp ghi sai ngày", "NOP_NH": "Sai hoặc thiếu ngân hàng", "NH_CHUA": "Tiền đã vào ngân hàng nhưng chưa ghi",
    "HD_KHONG": "Hóa đơn không có trong file Payment (đã hủy hoặc ghi sai số)", "HD_LAP": "Hóa đơn gạch hai lần hoặc quá số tiền", "HD_CN": "Hóa đơn thuộc chi nhánh khác",
    "DU_SAI": "Cộng dồn dư nợ sai"}
STATUS = {"": "Chưa xử lý", "xong": "Đã xử lý", "ko": "Không phải lỗi"}
NODATA = ("DT_NOFILE", "NOP_NOFILE")
FILES = {}
D = date.fromisoformat


# ------------------------------------------------------------------ tạo sổ
def create():
    """Tạo file sổ rà soát, chép danh mục (chi nhánh, mapping, tài khoản NH, ngày lễ). Không chép số liệu."""
    db.init_db(db.review_path())
    copy_catalog()


def copy_catalog():
    with db.connect(path=db.review_path()) as con, db.connect(path=db.DB_PATH) as m:
        for t in COPY:
            rows = m.execute(f"SELECT * FROM {t}").fetchall()
            if rows:
                cols = rows[0].keys()
                con.executemany(f"INSERT OR REPLACE INTO {t}({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [tuple(r) for r in rows])
        for k in ("cutoff", "alloc_mode", "off_weekdays"):
            r = m.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
            if r:
                con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, r[0]))
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('book','rs')")


def bccs_span(con, p, rev_date):
    """Nạp file BCCS vào Sổ rà soát: kiểm tra không chồng ngày với dữ liệu đã nạp, trả về ngày ghi doanh thu."""
    if not p["from"]:
        return rev_date
    a, b = p["from"], p["to"]
    if a == b:
        a = b = rev_date or b
    for r in con.execute("SELECT s.d1, s.d2 FROM rs_span s JOIN bccs_days x ON x.rev_date=s.d2 WHERE s.d1<=? AND s.d2>=?", (b, a)):
        if (r["d1"], r["d2"]) != (a, b):
            raise ValueError(f"khoảng {a} → {b} chồng với file gộp {r['d1']} → {r['d2']} đã nạp, sẽ bị tính hai lần. Xóa doanh thu ngày {r['d2']} trước.")
    if a != b:
        n = con.execute("SELECT COUNT(*) FROM bccs_days WHERE rev_date BETWEEN ? AND ? AND rev_date NOT IN (SELECT d2 FROM rs_span)", (a, b)).fetchone()[0]
        if n:
            raise ValueError(f"trong khoảng {a} → {b} đã nạp file của {n} ngày, nạp thêm file gộp sẽ bị tính hai lần")
        p["checks"].append(f"File gộp {a} → {b}: ghi vào ngày {b}, so sánh theo tổng cả khoảng")
    con.execute("DELETE FROM rs_span WHERE d2=?", (b,))
    if a != b:
        con.execute("INSERT INTO rs_span(d2,d1) VALUES(?,?)", (b, a))
    return b


def spans(con):
    return [(r[0], r[1]) for r in con.execute("SELECT s.d1, s.d2 FROM rs_span s JOIN bccs_days x ON x.rev_date=s.d2")]


def units(con):
    """chi nhánh → (mã đơn vị, tên)"""
    out = {b: (u["code"], u["name"]) for u in ledger.erp_options(con) for b in u["branches"]}
    out[db.UNMAPPED] = ("(chưa mapping)", "")
    return out


# ------------------------------------------------------------------ đọc file nhân viên
def _day(v, month=""):
    """Ô ngày: ngày Excel, 'dd/mm/yyyy', 'dd/mm' hoặc chỉ số ngày (cần tháng của file)."""
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if 36000 < v < 60000:
            return (datetime(1899, 12, 30) + timedelta(days=int(v))).strftime("%Y-%m-%d")
        s = str(int(v)) if v == int(v) else ""
    else:
        s = str(v or "").strip().split(" ")[0]
    for p, f in ((r"\d{4}-\d{1,2}-\d{1,2}", "%Y-%m-%d"), (r"\d{1,2}[/.-]\d{1,2}[/.-]\d{4}", "%d/%m/%Y"), (r"\d{1,2}[/.-]\d{1,2}[/.-]\d{2}", "%d/%m/%y")):
        if re.fullmatch(p, s):
            try:
                return datetime.strptime(s if f[1] == "Y" else re.sub(r"[.-]", "/", s), f).strftime("%Y-%m-%d")
            except ValueError:
                return None
    m = re.fullmatch(r"(\d{1,2})(?:[/.-](\d{1,2}))?", s)
    if m and month:
        try:
            return date(int(month[:4]), int(m.group(2) or month[5:7]), int(m.group(1))).isoformat()
        except ValueError:
            pass
    return None


def _hdr_day(v):
    """Tiêu đề cột có phải là ngày không (kể cả chỉ ghi 1..31)."""
    return _day(v, "2024-01") is not None


def read_file(path, name):
    if name.lower().endswith(".csv"):
        import csv
        txt = bank._text(open(path, "rb").read())
        wb = {"CSV": list(csv.reader(txt.splitlines(), delimiter=";" if txt.count(";") > txt.count(",") else ","))}
    else:
        wb = importers.read_workbook(path)
    out = {}
    for s, rows in wb.items():
        w = max((max((j + 1 for j, c in enumerate(r) if str(c).strip()), default=0) for r in rows), default=0)
        if w and sum(any(str(c).strip() for c in r) for r in rows) > 1:
            out[s] = [(list(r) + [""] * w)[:w] for r in rows]
    if not out:
        raise ValueError("File không có dữ liệu")
    return out


def _guess(rows):
    """(dòng tiêu đề, vai trò từng cột)."""
    best = (0, 0, [])
    for i, r in enumerate(rows[:20]):
        roles, nd = [], sum(_hdr_day(c) for c in r)
        for c in r:
            low = " ".join(str(c).lower().split())
            role = next((k for k, ws in KEYS if low and len(low) < 60 and any(w in low for w in ws)), "")
            if nd >= 5 and _hdr_day(c):
                role = "mx"
            elif not role and any(b.lower() in low.split() for b in db.BANKS):
                role = "dep"                                   # mỗi ngân hàng 1 cột tiền
            if role in ("day", "unit", "svc", "bank", "inv", "note") and role in roles:
                role = ""
            roles.append(role)
        n = len({x for x in roles if x}) + (2 if nd >= 5 else 0)
        if n > best[0]:
            best = (n, i, roles)
    _, i, roles = best
    roles = roles or [""] * len(rows[0])
    if not {"rev", "dep", "bal", "mx"} & set(roles):
        for j, c in enumerate(rows[i]):
            if any(w in str(c).lower() for w in ("số tiền", "amount", "tiền")):
                roles[j] = "dep"
                break
    return i, roles


def detect(con, path, name):
    """Gom các sheet cùng tiêu đề thành 1 nhóm để người dùng chỉ phải kiểm tra cột 1 lần."""
    wb, groups = read_file(path, name), {}
    m = re.search(r"(20\d\d)[-_. ]?(0[1-9]|1[0-2])(?!\d)|(?<!\d)(0?[1-9]|1[0-2])[-_. ](20\d\d)", name)
    month = "" if not m else f"{m.group(1)}-{m.group(2)}" if m.group(1) else f"{m.group(4)}-{int(m.group(3)):02d}"
    for s, rows in wb.items():
        h, roles = _guess(rows)
        sig = hashlib.sha1("|".join(" ".join(str(c).lower().split()) for c in rows[h]).encode()).hexdigest()[:16]
        g = groups.get(sig)
        if g:
            g["sheets"].append(s)
            continue
        low = (name + " " + s).lower()
        svc = "PAYMENT" if "payment" in low or "cước" in low or "inv" in roles else "BCCS" if "bccs" in low else ""
        g = groups[sig] = {"sig": sig, "sheets": [s], "hdr": h + 1, "roles": roles, "svc": svc, "month": month, "mxkind": "dep", "use": 1,
                           "head": rows[h], "sample": [(i + 1, r) for i, r in enumerate(rows[:h + 7]) if any(str(c).strip() for c in r)][-9:]}
        sv = con.execute("SELECT value FROM settings WHERE key=?", ("rs_map_" + sig,)).fetchone()
        if sv:
            old = json.loads(sv[0])
            if len(old["roles"]) == len(roles):
                g.update({k: old[k] for k in ("hdr", "roles", "svc", "mxkind", "use")})
    return list(groups.values())


def stash(path, name, groups):
    for t in list(FILES)[:-8]:
        try:
            os.unlink(FILES.pop(t)["path"])
        except OSError:
            pass
    tok = uuid.uuid4().hex[:12]
    FILES[tok] = {"path": path, "name": name, "groups": groups}
    return tok


def _unit_finder(con):
    alias = {r["raw"].lower(): r["branch_code"] for r in con.execute("SELECT * FROM rs_alias")}
    names = {}
    for u in ledger.erp_options(con):
        for k in (u["code"], u["name"]):
            names.setdefault(k.strip().lower(), u["branch"])
    for r in con.execute("SELECT code,name FROM branches WHERE code<>?", (db.UNMAPPED,)):
        names[r["code"].lower()] = r["code"]
        names.setdefault((r["name"] or "").strip().lower(), r["code"])

    def find(raw):
        s = " ".join(str(raw).split()).lower()
        return next((d[k] for d, k in ((alias, s), (names, s), (names, s.split(" - ")[0].strip()), (names, s.split(" ")[0])) if k in d), None) if s else None
    return find


def parse(con, path, name, groups, amount):
    """→ (dòng số liệu, tên đơn vị không nhận ra, lỗi)."""
    find, wb = _unit_finder(con), read_file(path, name)
    out, unknown, errs = [], Counter(), []
    for g in groups:
        if not g["use"]:
            continue
        col = defaultdict(list)
        for j, r in enumerate(g["roles"]):
            if r:
                col[r].append(j)
        for s in g["sheets"]:
            rows, h = wb[s], max(g["hdr"] - 1, 0)
            if h >= len(rows):
                continue
            head = [str(c).upper() for c in rows[h]]
            one = lambda r, k: r[col[k][0]] if col[k] else ""
            s_day, s_unit = _day(s, g["month"]), find(s)
            cur_day, cur_unit = None, None
            for i, r in enumerate(rows[h + 1:], start=h + 2):
                if not any(str(c).strip() for c in r):
                    continue
                if any(re.match(r"\s*(tổng|cộng|total|sum)\b", str(c).lower()) for c in r[:6]):
                    continue
                if col["day"] and str(one(r, "day")).strip():       # ô gộp: các dòng dưới để trống thì lấy ngày / đơn vị phía trên
                    cur_day = _day(one(r, "day"), g["month"]) or "?"
                if col["unit"] and str(one(r, "unit")).strip():
                    raw = " ".join(str(one(r, "unit")).split())
                    cur_unit = find(raw)
                    if not cur_unit:
                        unknown[raw] += 1
                        cur_unit = "?"
                day, br = cur_day if col["day"] else s_day, cur_unit if col["unit"] else (g.get("unit") or s_unit)
                sv = str(one(r, "svc")).upper()
                for j in [x for k in ("rev", "dep", "bal", "mx") for x in col[k]]:
                    v = r[j]
                    if not str(v).strip() or str(v).strip() in ("-", "0"):
                        continue
                    kind = g["roles"][j]
                    dd = day
                    if kind == "mx":
                        kind, dd = g["mxkind"], _day(rows[h][j], g["month"])
                    where = f"{s} dòng {i}"
                    try:
                        a = amount(v)
                    except ValueError as e:
                        errs.append(f"{where}: {e}")
                        continue
                    if abs(a) < 0.005 and kind != "bal":
                        continue
                    svc = "PAYMENT" if "PAY" in sv or "PAYMENT" in head[j] else "BCCS" if "BCCS" in sv or "BCCS" in head[j] else g["svc"]
                    if not dd or dd == "?":
                        errs.append(f"{where}: không đọc được ngày")
                    elif not br:
                        errs.append(f"{where}: thiếu đơn vị")
                    elif not svc:
                        errs.append(f"{where}: chưa chọn dịch vụ BCCS hay Payment")
                    elif kind == "dep" and a < 0:
                        errs.append(f"{where}: tiền nộp âm {a:,.2f}")
                    elif br not in ("?", "-"):
                        inv = one(r, "inv")
                        inv = str(int(inv)) if isinstance(inv, float) and inv == int(inv) else str(inv).strip()
                        bk = next((b for b in db.BANKS if b in str(one(r, "bank")).upper() or (kind == "dep" and b in head[j])), "")
                        out.append({"sheet": s, "row_no": i, "kind": kind, "service": svc, "day": dd, "branch_code": br, "amount": round(a, 2), "bank": bk,
                                    "invoice_no": inv if kind == "dep" else "", "note": str(one(r, "note")).strip()})
    return out, unknown, errs


def import_staff(con, path, name, groups, amount):
    import safety
    import thugach
    sha = hashlib.sha1(open(path, "rb").read()).hexdigest()
    old = con.execute("SELECT name, ts FROM rs_file WHERE sha=?", (sha,)).fetchone()
    if old:
        raise ValueError(f"File này đã nạp lúc {old['ts']}. Muốn nạp lại thì xóa lần nạp cũ trước.")
    rows, _, errs = parse(con, path, name, groups, amount)
    if not rows:
        raise ValueError("Không đọc được số liệu nào. " + "; ".join(errs[:3]))
    key = lambda r: (r["kind"], r["service"], r["day"], r["branch_code"], r["amount"], r["bank"], r["invoice_no"])
    seen = {key(r) for r in con.execute("SELECT * FROM rs_row")}
    new = [r for r in rows if key(r) not in seen]                # dòng đã có ở file nạp trước (file tháng chồng nhau)
    fid = con.execute("INSERT INTO rs_file(name,sha,ts,n) VALUES(?,?,?,?)", (name, sha, safety.now(), len(new))).lastrowid
    for g in groups:
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                    ("rs_map_" + g["sig"], json.dumps({k: g[k] for k in ("hdr", "roles", "svc", "mxkind", "use")})))
    deps = {}
    for r in new:
        dep = None
        if r["kind"] == "dep":
            # có số HĐ: nhiều dòng cùng ngày, đơn vị, ngân hàng là 1 lần nộp; không có số HĐ: mỗi dòng 1 khoản
            k = (r["service"], r["day"], r["branch_code"], r["bank"]) if r["invoice_no"] else len(deps)
            if k not in deps:
                deps[k] = con.execute("INSERT INTO deposits(dep_date,branch_code,amount,bank,service,note) VALUES(?,?,0,?,?,?)",
                                      (r["day"], r["branch_code"], r["bank"], r["service"], f"{name} · {r['sheet']} dòng {r['row_no']}" + (f" · {r['note']}" if r["note"] else ""))).lastrowid
            dep = deps[k]
            con.execute("UPDATE deposits SET amount=ROUND(amount+?,2) WHERE id=?", (r["amount"], dep))
            if r["invoice_no"]:
                left = con.execute("SELECT amount-COALESCE((SELECT SUM(m.amount) FROM pay_match m WHERE m.invoice_no=p.invoice_no),0) FROM payment_rev p WHERE invoice_no=?",
                                   (r["invoice_no"],)).fetchone()
                if left and left[0] > 0.005:
                    thugach.add(con, r["invoice_no"], dep, round(min(left[0], r["amount"]), 2), "alloc", "tay")
        con.execute("INSERT INTO rs_row(file_id,sheet,row_no,kind,service,day,branch_code,amount,bank,invoice_no,note,deposit_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (fid, r["sheet"], r["row_no"], r["kind"], r["service"], r["day"], r["branch_code"], r["amount"], r["bank"], r["invoice_no"], r["note"], dep))
    con.execute("INSERT INTO rs_dep SELECT id,?,dep_date,branch_code,amount,bank,service FROM deposits WHERE id IN (SELECT deposit_id FROM rs_row WHERE file_id=?)", (fid, fid))
    bank.auto_match(con)
    c = Counter(r["kind"] for r in new)
    return {"n": len(new), "rev": c["rev"], "dep": len(deps), "bal": c["bal"], "dup": len(rows) - len(new), "errs": errs}


def delete_file(con, fid):
    ids = "(SELECT deposit_id FROM rs_dep WHERE file_id=?)"
    for t in ("pay_match", "dep_match", "dep_nomatch", "dep_wait"):
        con.execute(f"DELETE FROM {t} WHERE deposit_id IN {ids}", (fid,))
    con.execute(f"DELETE FROM deposits WHERE id IN {ids}", (fid,))
    for t, c in (("rs_dep", "file_id"), ("rs_row", "file_id"), ("rs_file", "id")):
        con.execute(f"DELETE FROM {t} WHERE {c}=?", (fid,))


# ------------------------------------------------------------------ so sánh
def period(con):
    r = con.execute("SELECT MIN(day), MAX(day) FROM rs_row").fetchone()
    if not r[0]:
        r = con.execute("SELECT MIN(a), MAX(b) FROM (SELECT MIN(rev_date) a, MAX(rev_date) b FROM bccs_check UNION SELECT MIN(pay_date), MAX(pay_date) FROM payment_rev)").fetchone()
    t = date.today()
    return (r[0], r[1]) if r[0] else (t.replace(month=1, day=1).isoformat(), t.isoformat())


def _rev_issues(con, d1, d2, U, add):
    diffs, covered = {}, {}
    for svc in db.SERVICES:
        old, vals, days = defaultdict(float), defaultdict(list), set()
        sp = spans(con) if svc == "BCCS" else []
        for r in con.execute("SELECT day, branch_code, amount FROM rs_row WHERE kind='rev' AND service=? AND day BETWEEN ? AND ?", (svc, d1, d2)):
            k = (U.get(r["branch_code"], (r["branch_code"],))[0], next((b for a, b in sp if a <= r["day"] <= b), r["day"]))
            old[k] += r["amount"]
            vals[k].append(r["amount"])
            days.add(r["day"])
        if not old:
            continue
        new, have = defaultdict(float), set()
        for dt, br, a in ledger.revenue_rows(con, svc, d2):
            have.add(dt)
            new[(U.get(br, (br,))[0], dt)] += a
        if svc == "PAYMENT" and have:                 # file Payment theo khoảng ngày: ngày không có giao dịch vẫn là đã nạp
            for b in con.execute("SELECT date_from, date_to FROM import_batches WHERE kind='PAYMENT' AND date_from<>''"):
                x = D(b[0])
                while x <= D(b[1]):
                    have.add(x.isoformat())
                    x += timedelta(days=1)
        covered[svc] = have
        us, lo, hi = {k[0] for k in old}, min(k[1] for k in old), max(k[1] for k in old)
        for k in set(old) | {k for k in new if k[0] in us and lo <= k[1] <= hi}:
            o, w = round(old.get(k, 0), 2), round(new.get(k, 0), 2)
            if abs(o - w) < 0.01:
                continue
            if k[1] not in have:
                add("DT_NOFILE", svc, k[1], k[0], o, None, "Nạp file của ngày này rồi mới so sánh được", key=f"{svc}|{k[1]}|{k[0]}")
                continue
            s = next((a for a, b in sp if b == k[1]), None)
            if s and not (days and (D(min(days)) - D(s)).days <= 3 and (D(k[1]) - D(max(days))).days <= 3 and d1 <= s):
                add("DT_NOFILE", svc, k[1], k[0], o, None, f"File BCCS gộp {s} → {k[1]} rộng hơn phần nhân viên ghi, không so được. Nạp file đúng khoảng ngày.", key=f"{svc}|{k[1]}|{k[0]}")
                continue
            diffs[(svc,) + k] = [o, w, vals.get(k, [])]
    done = set()

    def pair(t, match, text):
        for k in sorted(diffs, key=lambda x: (x[2], x)):
            if k in done:
                continue
            x = round(diffs[k][0] - diffs[k][1], 2)
            c = [q for q in diffs if q not in done and q != k and match(k, q) and abs(x + diffs[q][0] - diffs[q][1]) < 0.01]
            if c and x > 0:                           # k: chỗ ghi thừa, q: chỗ ghi thiếu
                q = min(c, key=lambda q: abs((D(q[2]) - D(k[2])).days))
                done.update((k, q))
                add(t, k[0], k[2], k[1], x, None, text(k, q), key=f"{k}|{q}", amt=x)
    pair("DT_NGAY", lambda a, b: a[0] == b[0] and a[1] == b[1] and abs((D(a[2]) - D(b[2])).days) <= 5, lambda a, b: f"Đúng phải là ngày {b[2]}")
    pair("DT_CN", lambda a, b: a[0] == b[0] and a[2] == b[2], lambda a, b: f"Đúng phải là {b[1]}")
    pair("DT_DV", lambda a, b: a[0] != b[0] and a[1:] == b[1:], lambda a, b: f"Đúng phải là {b[0]}")
    for k, (o, w, v) in diffs.items():
        if k in done:
            continue
        t = "DT_THIEU" if not v else "DT_TRUNG" if len(v) > 1 and any(abs(o - w - x) < 0.01 and v.count(x) > 1 for x in v) else "DT_THUA" if abs(w) < 0.01 else "DT_SAI"
        s = next((a for a, b in spans(con) if b == k[2]), None) if k[0] == "BCCS" else None
        if s:                                         # so theo tổng: không biết dòng nào trùng / thiếu
            t = "DT_SAI" if v else "DT_THIEU"
        add(t, k[0], k[2], k[1], o, w, f"Tổng {s} → {k[2]}" if s else "", key="|".join(k))


def _dep_issues(con, d1, d2, U, add):
    deps = [dict(r) for r in con.execute("SELECT * FROM deposits WHERE dep_date BETWEEN ? AND ? ORDER BY dep_date, id", (d1, d2))]
    ok = {r[0] for r in con.execute("SELECT deposit_id FROM dep_match")}
    span = {r[0]: (r[1], r[2]) for r in con.execute("SELECT a.bank, MIN(t.tx_date), MAX(t.tx_date) FROM bank_tx t JOIN bank_accounts a ON a.account_no=t.account_no GROUP BY 1")}
    pad = lambda s, n: (D(s) + timedelta(days=n)).isoformat()
    txs = [dict(r) for r in con.execute(
        "SELECT t.id, t.tx_date, t.credit, t.description, t.branch_code, a.bank FROM bank_tx t JOIN bank_accounts a ON a.account_no=t.account_no "
        "WHERE t.cls='DT' AND t.credit>0 AND t.id NOT IN (SELECT tx_id FROM dep_match) AND t.tx_date BETWEEN ? AND ? ORDER BY t.tx_date, t.id", (pad(d1, -31), pad(d2, 31)))]
    unit = lambda b: U.get(b, (b,))[0]
    gap = lambda x, t: abs((D(x["dep_date"]) - D(t["tx_date"])).days)
    same = lambda x, t: abs(x["amount"] - t["credit"]) < 0.01
    digits = lambda v: sorted(f"{v:.2f}")
    left, used, hit = [x for x in deps if x["id"] not in ok], set(), {}
    groups = defaultdict(list)
    for x in deps:
        groups[(unit(x["branch_code"]), x["bank"], x["amount"])].append(x)
    for x in left:                                     # cùng đơn vị, ngân hàng, số tiền, lệch ≤ 3 ngày; khoản kia đã khớp sao kê hoặc ghi trước
        o = [y for y in groups[(unit(x["branch_code"]), x["bank"], x["amount"])] if y["id"] != x["id"] and abs((D(y["dep_date"]) - D(x["dep_date"])).days) <= 3
             and (y["id"] in ok or (y["id"] < x["id"] and y["id"] not in hit))]
        if o and not any(same(x, t) and t["bank"] == x["bank"] and gap(x, t) <= 3 for t in txs):
            hit[x["id"]] = ("NOP_TRUNG", None, f"Trùng với khoản nộp ngày {o[0]['dep_date']}")
    for t, cond, text in (
            ("NOP_NH", lambda x, t: same(x, t) and not x["bank"] and gap(x, t) <= 3, lambda x, t: f"Sao kê {t['bank']} ngày {t['tx_date']}"),
            ("NOP_NGAY", lambda x, t: same(x, t) and t["bank"] == x["bank"] and gap(x, t) <= 31, lambda x, t: f"Sao kê có đúng số tiền này ngày {t['tx_date']}"),
            ("NOP_NH", lambda x, t: same(x, t) and gap(x, t) <= 5, lambda x, t: f"Sao kê {t['bank']} ngày {t['tx_date']}"),
            ("NOP_SAI", lambda x, t: x["bank"] in ("", t["bank"]) and gap(x, t) <= 3 and (digits(x["amount"]) == digits(t["credit"]) or abs(x["amount"] - t["credit"]) <= max(1, t["credit"] * .01)
                                                                       or (t["branch_code"] and unit(t["branch_code"]) == unit(x["branch_code"]))),
             lambda x, t: f"Sao kê {t['bank']} ngày {t['tx_date']} là {t['credit']:,.2f}")):
        for x in left:
            if x["id"] in hit:
                continue
            c = [y for y in txs if y["id"] not in used and cond(x, y)]
            if c:
                y = min(c, key=lambda y: (abs(x["amount"] - y["credit"]), gap(x, y)))
                used.add(y["id"])
                hit[x["id"]] = (t, y, text(x, y))
    for x in left:
        t, y, text = hit.get(x["id"]) or ("NOP_KHONG", None, "")
        if t == "NOP_KHONG":
            sp = span.get(x["bank"]) if x["bank"] else (min(s[0] for s in span.values()), max(s[1] for s in span.values())) if span else None
            if not sp or not sp[0] <= x["dep_date"] <= sp[1]:
                t, text = "NOP_NOFILE", "Nạp sao kê của ngày này rồi mới kiểm tra được"
        add(t, x["service"], x["dep_date"], unit(x["branch_code"]), x["amount"], y["credit"] if y else None, text, key=f"d{x['id']}", dep=x["id"],
            tx=y["id"] if y else None, bank=x["bank"], note=x["note"], amt=abs(x["amount"] - y["credit"]) if t == "NOP_SAI" else x["amount"])
    for y in txs:
        if y["id"] not in used and d1 <= y["tx_date"] <= d2:
            add("NH_CHUA", "", y["tx_date"], unit(y["branch_code"]) if y["branch_code"] else "", 0, y["credit"], (y["description"] or "")[:120], key=f"t{y['id']}",
                tx=y["id"], bank=y["bank"], br=y["branch_code"])


def _inv_issues(con, d1, d2, U, add):
    if not con.execute("SELECT 1 FROM payment_rev LIMIT 1").fetchone():
        return
    be = ledger.branch_expr("PAYMENT", "p")
    for r in con.execute(f"SELECT s.invoice_no, MAX(s.day) day, s.branch_code, SUM(s.amount) paid, COUNT(*) n, p.amount, {be} br, p.staff_code FROM rs_row s "
                         "LEFT JOIN payment_rev p ON p.invoice_no=s.invoice_no WHERE s.kind='dep' AND s.invoice_no<>'' AND s.day BETWEEN ? AND ? GROUP BY s.invoice_no", (d1, d2)):
        u = U.get(r["branch_code"], (r["branch_code"],))[0]
        a = ("PAYMENT", r["day"], u, r["paid"], r["amount"])
        if r["amount"] is None:
            add("HD_KHONG", *a, f"Số HĐ {r['invoice_no']}", key=r["invoice_no"])
        elif r["paid"] > r["amount"] + 0.01:
            add("HD_LAP", *a, f"Số HĐ {r['invoice_no']}, ghi {r['n']} lần", key=r["invoice_no"], amt=r["paid"] - r["amount"])
        elif r["br"] != db.UNMAPPED and U.get(r["br"], (r["br"],))[0] != u:
            add("HD_CN", *a, f"Số HĐ {r['invoice_no']} của {U.get(r['br'], (r['br'],))[0]}", key=r["invoice_no"], amt=r["paid"])


def _bal_issues(con, d1, d2, U, add):
    """Tự kiểm tra phép cộng của nhân viên: dư hôm nay = dư lần trước + doanh thu − tiền nộp (theo chính số họ ghi)."""
    s = defaultdict(lambda: defaultdict(lambda: {"rev": 0.0, "dep": 0.0, "bal": None}))
    kinds = defaultdict(set)
    for r in con.execute("SELECT kind,service,day,branch_code,amount FROM rs_row WHERE day BETWEEN ? AND ? ORDER BY id", (d1, d2)):
        k = (r["service"], U.get(r["branch_code"], (r["branch_code"],))[0])
        kinds[k].add(r["kind"])
        x = s[k][r["day"]]
        x[r["kind"]] = r["amount"] + (x[r["kind"]] or 0)
    for k, days in s.items():
        if not {"rev", "dep", "bal"} <= kinds[k]:
            continue
        prev, mv = None, 0.0
        for dd in sorted(days):
            x = days[dd]
            mv += x["rev"] - x["dep"]
            if x["bal"] is None:
                continue
            if prev is not None and abs(prev + mv - x["bal"]) >= 0.01:
                add("DU_SAI", k[0], dd, k[1], x["bal"], round(prev + mv, 2), "Theo chính số nhân viên ghi", key=f"{k}|{dd}")
            prev, mv = x["bal"], 0.0


def issues(con, d1, d2):
    bank.auto_match(con)
    U, notes, out = units(con), {r["key"]: r for r in con.execute("SELECT * FROM rs_note")}, []

    def add(t, svc, day, unit, old, new, text, key, amt=None, **kw):
        k = f"{t}|{key}"
        n = notes.get(k)
        out.append({"type": t, "label": TYPES[t], "service": svc, "day": day, "unit": unit, "old": old, "new": new, "text": text, "key": k,
                    "amt": round(abs(amt if amt is not None else (old or 0) - (new or 0)), 2), "status": n["status"] if n else "", "reason": (n["reason"] or "") if n else "",
                    "by": f"{n['user']} {n['ts'][:16]}" if n else "", "dep": None, "tx": None, "bank": "", "note": "", "br": None, **kw})
    for f in (_rev_issues, _dep_issues, _inv_issues, _bal_issues):
        f(con, d1, d2, U, add)
    order = list(TYPES)
    out.sort(key=lambda x: (x["status"] != "", order.index(x["type"]), -x["amt"]))
    return out


def compare(con, d1, d2):
    """Số cũ (nhân viên) và số tính lại, theo đơn vị × dịch vụ."""
    U, g = units(con), {}
    for svc in db.SERVICES:
        for r in ledger.summary(con, svc, d1, d2)[0]:
            u = U.get(r["branch"], (r["branch"], r["name"]))
            x = g.setdefault((u[0], svc), dict(unit=u[0], name=u[1], service=svc, opening=0.0, rev=0.0, dep=0.0, closing=0.0, unver=0.0, o_rev=None, o_dep=None, o_bal=None))
            for k in ("opening", "rev", "dep", "closing"):
                x[k] += r[k]
    for r in con.execute("SELECT branch_code, service, SUM(amount) a FROM deposits WHERE dep_date BETWEEN ? AND ? AND id NOT IN (SELECT deposit_id FROM dep_match) GROUP BY 1,2", (d1, d2)):
        x = g.get((U.get(r["branch_code"], (r["branch_code"],))[0], r["service"]))
        if x:
            x["unver"] += r["a"]
    last = {}
    for r in con.execute("SELECT kind, service, branch_code, day, SUM(amount) a FROM rs_row WHERE day BETWEEN ? AND ? GROUP BY 1,2,3,4 ORDER BY day", (d1, d2)):
        u = U.get(r["branch_code"], (r["branch_code"], ""))
        k = (u[0], r["service"])
        x = g.setdefault(k, dict(unit=u[0], name=u[1], service=r["service"], opening=0.0, rev=0.0, dep=0.0, closing=0.0, unver=0.0, o_rev=None, o_dep=None, o_bal=None))
        if r["kind"] == "bal":
            if last.get(k) != r["day"]:
                x["o_bal"] = 0.0
            last[k] = r["day"]
            x["o_bal"] += r["a"]
        else:
            x["o_" + r["kind"]] = (x["o_" + r["kind"]] or 0) + r["a"]
    out = []
    for k in sorted(g):
        x = g[k]
        x["o_closing"] = x["o_bal"] if x["o_bal"] is not None else x["opening"] + (x["o_rev"] or 0) - (x["o_dep"] or 0) if x["o_rev"] is not None and x["o_dep"] is not None else None
        x["diff"] = None if x["o_closing"] is None else round(x["closing"] - x["o_closing"], 2)
        out.append(x)
    return out


def coverage(con, d1, d2):
    """Mỗi tháng đã nạp được gì: thiếu dữ liệu nào thì chưa kết luận được phần đó."""
    sp = spans(con)
    q = lambda s, *a: {r[0]: r for r in con.execute(s, a)}
    b = q("SELECT substr(rev_date,1,7), COUNT(DISTINCT rev_date) n, SUM(amount) a FROM bccs_check GROUP BY 1")
    p = q("SELECT substr(pay_date,1,7), COUNT(*) n, SUM(amount) a FROM payment_rev GROUP BY 1")
    s = q("SELECT substr(day,1,7), COUNT(*) n FROM rs_row GROUP BY 1")
    k = defaultdict(dict)
    for r in con.execute("SELECT substr(t.tx_date,1,7) m, a.bank, MIN(t.tx_date) x, MAX(t.tx_date) y FROM bank_tx t JOIN bank_accounts a ON a.account_no=t.account_no GROUP BY 1,2"):
        k[r["m"]][r["bank"]] = f"{r['x'][8:]}–{r['y'][8:]}"
    out, x = [], D(d1).replace(day=1)
    while x <= D(d2) and len(out) < 60:
        m = x.strftime("%Y-%m")
        nx = (x + timedelta(days=32)).replace(day=1)
        out.append({"m": m, "days": (nx - x).days, "bccs": max(b[m]["n"] if m in b else 0, sum(any(a <= (x + timedelta(days=i)).isoformat() <= e for a, e in sp) for i in range((nx - x).days))), "bccs_a": b[m]["a"] if m in b else 0, "pay": p[m]["n"] if m in p else 0,
                    "pay_a": p[m]["a"] if m in p else 0, "banks": k.get(m, {}), "staff": s[m]["n"] if m in s else 0})
        x = nx
    return out


def changes(con):
    """Khoản nộp đã sửa so với bản gốc của nhân viên."""
    U, out = units(con), []
    un = lambda b: U.get(b, (b,))[0]
    for r in con.execute("SELECT s.*, d.id cur, d.dep_date, d.branch_code nb, d.amount na, d.bank nk, d.service ns FROM rs_dep s LEFT JOIN deposits d ON d.id=s.deposit_id ORDER BY s.day, s.deposit_id"):
        base = {"day": r["day"], "unit": un(r["branch_code"]), "service": r["service"], "bank": r["bank"], "old": r["amount"]}
        if r["cur"] is None:
            out.append({**base, "new": 0.0, "what": "Đã xóa khoản nộp"})
            continue
        w = [f"{t}: {a or '(trống)'} → {b}" for t, a, b in (("Ngày", r["day"], r["dep_date"]), ("Đơn vị", un(r["branch_code"]), un(r["nb"])), ("Ngân hàng", r["bank"], r["nk"]),
                                                         ("Dịch vụ", r["service"], r["ns"])) if a != b]
        if abs(r["amount"] - r["na"]) > 0.005:
            w.append(f"Số tiền: {r['amount']:,.2f} → {r['na']:,.2f}")
        if w:
            out.append({**base, "new": r["na"], "what": "; ".join(w)})
    for r in con.execute("SELECT * FROM deposits WHERE id NOT IN (SELECT deposit_id FROM rs_dep) ORDER BY dep_date, id"):
        out.append({"day": r["dep_date"], "unit": un(r["branch_code"]), "service": r["service"], "bank": r["bank"], "old": 0.0, "new": r["amount"], "what": "Bổ sung khoản nộp"})
    return out


def fix(con, it, unit="", service=""):
    """Sửa 1 dòng lệch theo sao kê. Trả về mô tả. Mọi thay đổi chỉ nằm trong sổ rà soát và hoàn tác được."""
    t, dep, tx = it["type"], it["dep"], it["tx"]
    if t == "NOP_TRUNG":
        for tb in ("pay_match", "dep_match", "dep_nomatch", "dep_wait"):
            con.execute(f"DELETE FROM {tb} WHERE deposit_id=?", (dep,))
        con.execute("DELETE FROM deposits WHERE id=?", (dep,))
        return "Đã xóa khoản nộp trùng"
    y = con.execute("SELECT t.*, a.bank FROM bank_tx t JOIN bank_accounts a ON a.account_no=t.account_no WHERE t.id=?", (tx,)).fetchone() if tx else None
    if not y:
        raise ValueError("Dòng này không có sao kê để sửa theo")
    if t == "NH_CHUA":
        br = ledger.resolve_unit(con, unit)
        if not br or service not in db.SERVICES:
            raise ValueError("Chọn đơn vị và dịch vụ trước khi ghi khoản nộp")
        dep = con.execute("INSERT INTO deposits(dep_date,branch_code,amount,bank,service,note) VALUES(?,?,?,?,?,?)",
                          (y["tx_date"], br, y["credit"], y["bank"], service, "Bổ sung theo sao kê: " + (y["description"] or "")[:80])).lastrowid
        con.execute("INSERT INTO dep_match(deposit_id,tx_id,manual) VALUES(?,?,1)", (dep, tx))
        return "Đã ghi khoản nộp theo sao kê"
    if t not in ("NOP_NGAY", "NOP_NH", "NOP_SAI"):
        raise ValueError("Loại lệch này cần xử lý tay")
    paid = con.execute("SELECT COALESCE(SUM(amount),0) FROM pay_match WHERE deposit_id=?", (dep,)).fetchone()[0]
    if y["credit"] < paid - 0.005:
        raise ValueError(f"Khoản nộp đã gạch {paid:,.2f} vào hóa đơn, lớn hơn sao kê. Bỏ gạch bớt trước khi sửa.")
    con.execute("UPDATE deposits SET dep_date=?, bank=?, amount=? WHERE id=?", (y["tx_date"], y["bank"], y["credit"], dep))
    con.execute("DELETE FROM dep_nomatch WHERE deposit_id=?", (dep,))
    con.execute("INSERT OR REPLACE INTO dep_match(deposit_id,tx_id,manual) VALUES(?,?,1)", (dep, tx))
    return "Đã sửa khoản nộp theo sao kê"


# ------------------------------------------------------------------ chốt sang sổ hàng ngày
def _net(con, svc, day):
    """Phát sinh ròng đến hết ngày (doanh thu − tiền nộp, không tính số dư đầu) theo chi nhánh."""
    out = defaultdict(float)
    for _, br, a in ledger.revenue_rows(con, svc, day):
        out[br] += a
    for r in con.execute("SELECT branch_code, SUM(amount) FROM deposits WHERE service=? AND dep_date<=? GROUP BY 1", (svc, day)):
        out[r[0]] -= r[1]
    return out


def plan(rs, main, day):
    """So dư nợ cuối ngày `day` ở 2 sổ. Số dư đầu cần ghi = dư đúng − phát sinh đến ngày đó đã có sẵn trong sổ hàng ngày (tránh tính 2 lần)."""
    U, out = units(rs), []
    for svc in db.SERVICES:
        a, b = _net(rs, svc, day), _net(main, svc, day)
        ra = {r["branch_code"]: r for r in rs.execute("SELECT * FROM openings WHERE service=?", (svc,))}
        rb = {r["branch_code"]: r for r in main.execute("SELECT * FROM openings WHERE service=?", (svc,))}
        for br in sorted(set(a) | {k for k, r in ra.items() if r["as_of"] <= day}):
            right = round(a[br] + (ra[br]["amount"] if br in ra and ra[br]["as_of"] <= day else 0), 2)
            cur_op = rb[br]["amount"] if br in rb else 0.0
            cur = round(b[br] + (cur_op if br in rb and rb[br]["as_of"] <= day else 0), 2)
            out.append({"service": svc, "branch": br, "unit": U.get(br, (br, ""))[0], "name": U.get(br, ("", ""))[1], "right": right, "cur": cur, "in_main": round(b[br], 2),
                        "old_open": cur_op, "old_day": rb[br]["as_of"] if br in rb else "", "new_open": round(right - b[br], 2), "diff": round(right - cur, 2), "ok": br != db.UNMAPPED})
    return out


def transfer(rows, day):
    """Ghi số dư đầu kỳ vào sổ hàng ngày thành 1 thao tác có trong nhật ký của sổ đó. Sao lưu sổ hàng ngày trước."""
    import safety
    con = db.connect(path=db.DB_PATH)
    try:
        op = safety.begin_op(con, "Chốt số dư từ Sổ rà soát")
        safety.attach(con, op)
        for r in rows:
            con.execute("INSERT OR IGNORE INTO branches(code,name) VALUES(?,?)", (r["branch"], r["name"] or r["branch"]))
            con.execute("INSERT OR REPLACE INTO openings(service,branch_code,as_of,amount) VALUES(?,?,?,?)", (r["service"], r["branch"], day, r["new_open"]))
        safety.end_op(con, op, f"Chốt số dư đến {day} từ Sổ rà soát: {len(rows)} dòng")
        con.commit()
    except sqlite3.Error:
        con.rollback()
        raise
    finally:
        con.close()
