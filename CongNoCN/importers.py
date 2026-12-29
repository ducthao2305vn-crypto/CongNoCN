"""Đọc file doanh thu xuất từ hệ thống (BCCS, PAYMENT) và ghi vào SQLite."""
import re
from datetime import datetime

from db import UNMAPPED

DATE_RANGE_RE = re.compile(r"from\s*date\s*:\s*(\d{1,2}/\d{1,2}/\d{4}).*?to\s*date\s*:\s*(\d{1,2}/\d{1,2}/\d{4})", re.I)


# ---------------------------------------------------------------- đọc excel
def read_workbook(path):
    """Trả về dict {tên sheet: [list giá trị từng dòng]} cho .xls và .xlsx."""
    if path.lower().endswith(".xls"):
        import xlrd
        wb = xlrd.open_workbook(path)
        return {s.name: [s.row_values(r) for r in range(s.nrows)] for s in wb.sheets()}
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        out = {}
        for ws in wb.worksheets:
            out[ws.title] = [["" if v is None else v for v in row] for row in ws.iter_rows(values_only=True)]
        return out
    finally:
        wb.close()      # read_only giữ file mở; trên Windows không đóng thì không xóa được file tạm → lỗi 500


def cell(row, i):
    return row[i] if i < len(row) else ""


def num(v):
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def to_iso(s):
    if isinstance(s, datetime):
        return s.strftime("%Y-%m-%d")
    return datetime.strptime(str(s).strip(), "%d/%m/%Y").strftime("%Y-%m-%d")


def find_date_range(rows, max_rows=12):
    for row in rows[:max_rows]:
        for v in row:
            m = DATE_RANGE_RE.search(str(v))
            if m:
                return to_iso(m.group(1)), to_iso(m.group(2))
    return None, None


def is_group_header(v):
    """Dòng tiêu đề nhóm của báo cáo BCCS: chuỗi không thụt đầu dòng, dạng 'MÃ - Tên'."""
    return isinstance(v, str) and v.strip() and not v.startswith(" ") and v.strip() != "Total"


def total_row(rows):
    for row in reversed(rows):
        if str(cell(row, 0)).strip() == "Total":
            return num(cell(row, 10))
    return None


def split_code(text):
    code, _, name = text.partition(" - ")
    return code.strip(), name.strip()


# ---------------------------------------------------------------- BCCS
def _staff_sheet(wb):
    """Sheet chi tiết theo nhân viên: tên CT_NV, hoặc file chỉ có 1 sheet (xuất riêng báo cáo NV)."""
    if "CT_NV" in wb:
        return wb["CT_NV"]
    others = [n for n in wb if n not in ("TH_CN", "TH_CTY")]
    if len(others) == 1:
        return wb[others[0]]
    raise ValueError("File BCCS không có sheet CT_NV")


def parse_bccs(path):
    wb = read_workbook(path)
    ct = _staff_sheet(wb)
    d_from, d_to = find_date_range(ct)
    staff = {}
    cur = None
    recomputed = 0.0
    for row in ct[9:]:
        v = cell(row, 0)
        if is_group_header(v):
            code, name = split_code(v)
            cur = staff.setdefault(code, {"name": name, "amount": 0.0})
        elif cur is not None and isinstance(v, (int, float)) and v != "":
            # dòng chi tiết hàng hóa: cột K (Tổng tiền) ; nếu hệ thống xuất K = 0 mà có Sub Total
            # thì tính lại = Sub Total (F) - Chiết khấu (G), cộng thuế IVA (I %) nếu có
            k = num(cell(row, 10))
            if abs(k) < 1e-9:
                sub, disc, vat = num(cell(row, 5)), num(cell(row, 6)), num(cell(row, 8))
                k2 = (sub - disc) * (1 + (vat / 100 if vat > 1 else vat))
                if abs(k2) > 1e-9:
                    recomputed += k2
                    k = k2
            cur["amount"] += k
    ct_total = total_row(ct)

    branches = []
    cn_total = cty_total = None
    if "TH_CN" in wb:
        for row in wb["TH_CN"][9:]:
            v = cell(row, 0)
            if is_group_header(v):
                code, name = split_code(v)
                branches.append((code, name or code, num(cell(row, 10))))
        cn_total = total_row(wb["TH_CN"])
    if "TH_CTY" in wb:
        cty_total = total_row(wb["TH_CTY"])

    staff_sum = sum(s["amount"] for s in staff.values())
    checks = []
    def chk(label, a, b):
        if a is None or b is None:
            checks.append(f"{label}: không có dữ liệu")
        else:
            ok = abs(a - b) < 0.01
            checks.append(f"{label}: {a:,.2f} vs {b:,.2f} {'KHỚP' if ok else 'LỆCH ' + format(a - b, ',.2f')}")
    if recomputed:
        checks.append(f"CẢNH BÁO: file xuất cột 'Tổng tiền' (K) = 0 nhưng có Sub Total. Đã tính lại "
                      f"{recomputed:,.2f} = Sub Total - Chiết khấu. Nên xuất lại file từ hệ thống để đối chiếu.")
    else:
        chk("Tổng NV vs dòng Total", staff_sum, ct_total)
    if branches:
        chk("CT_NV vs TH_CN", ct_total, cn_total)
        chk("TH_CN vs TH_CTY", cn_total, cty_total)
        chk("Tổng CN (TH_CN) vs Total TH_CN", sum(b[2] for b in branches), cn_total)
    else:
        checks.append("File không có sheet TH_CN: doanh thu chi nhánh được tính theo mapping nhân viên "
                      "(menu NV BCCS) - kiểm tra NV chưa map.")
    return {"from": d_from, "to": d_to, "staff": staff, "branches": branches,
            "total": staff_sum, "checks": checks, "recomputed": recomputed,
            "ok": all("KHỚP" in c for c in checks)}


def import_bccs(con, path, filename, rev_date=None):
    """Nạp doanh thu BCCS cho ngày rev_date (ghi đè dữ liệu cũ cùng ngày).

    - Có sheet TH_CN: công nợ lấy thẳng doanh thu theo chi nhánh của TH_CN.
    - Không có TH_CN: tính doanh thu chi nhánh = tổng NV theo mapping NV -> chi nhánh.
    """
    p = parse_bccs(path)
    import db
    if db.in_review():                   # Sổ rà soát: nhận cả file gộp nhiều ngày
        import rasoat
        rev_date = rasoat.bccs_span(con, p, rev_date)
    before = con.execute("SELECT COUNT(*) FROM staff_map WHERE source='BCCS'").fetchone()[0]
    if not rev_date:
        if not p["from"]:
            raise ValueError("không đọc được ngày trong file (dòng 'From date ... to date')")
        if p["from"] != p["to"]:
            raise ValueError(f"file có khoảng ngày {p['from']} → {p['to']}; hãy chọn 'Ngày doanh thu' và nạp riêng file này")
        rev_date = p["to"]
    p["date"] = rev_date
    import safety
    lk = safety.lock_to(con)
    if lk and rev_date <= lk:
        raise ValueError(safety.lock_msg(lk))
    src = "TH_CN" if p["branches"] else "CT_NV"
    if p["branches"]:
        p["total"] = sum(b[2] for b in p["branches"])
    for code, name, _ in p["branches"]:
        con.execute("INSERT OR IGNORE INTO branches(code,name) VALUES(?,?)", (code, name))
    cur = con.execute("INSERT INTO import_batches(kind,filename,date_from,date_to,rows,total,check_msg) "
                      "VALUES('BCCS',?,?,?,?,?,?)",
                      (filename, rev_date, rev_date, len(p["staff"]), p["total"], "\n".join(p["checks"])))
    bid = cur.lastrowid
    con.execute("DELETE FROM bccs_rev WHERE rev_date=?", (rev_date,))
    con.execute("DELETE FROM bccs_check WHERE rev_date=?", (rev_date,))
    con.execute("INSERT OR REPLACE INTO bccs_days(rev_date, src) VALUES(?,?)", (rev_date, src))
    for code, s in p["staff"].items():
        if abs(s["amount"]) < 1e-9:
            continue
        con.execute("INSERT INTO bccs_rev(rev_date,staff_code,staff_name,amount,batch_id) VALUES(?,?,?,?,?)",
                    (rev_date, code, s["name"], s["amount"], bid))
        con.execute("INSERT OR IGNORE INTO staff_map(source,staff_code,staff_name,first_seen) "
                    "VALUES('BCCS',?,?,date('now','localtime'))", (code, s["name"]))
    for code, _, amt in p["branches"]:
        con.execute("INSERT OR REPLACE INTO bccs_check(rev_date,branch_code,amount) VALUES(?,?,?)",
                    (rev_date, code, amt))
    p["new_staff"] = con.execute("SELECT COUNT(*) FROM staff_map WHERE source='BCCS'").fetchone()[0] - before
    import automap
    p["auto"] = automap.auto_map_bccs(con)
    rebuild_bccs_from_staff(con)
    auto_map_erp(con)
    return p


def rebuild_bccs_from_staff(con, dates=None):
    """Ngày không có TH_CN: doanh thu chi nhánh = tổng doanh thu NV theo mapping hiện tại."""
    from ledger import branch_expr
    q = "SELECT rev_date FROM bccs_days WHERE src='CT_NV'"
    days = [r[0] for r in con.execute(q)] if dates is None else dates
    import safety
    lk = safety.lock_to(con)
    days = [x for x in days if not lk or x > lk]       # kỳ đã khóa sổ: giữ nguyên số đã chốt
    for d in days:
        con.execute("DELETE FROM bccs_check WHERE rev_date=?", (d,))
        con.execute(f"INSERT INTO bccs_check(rev_date,branch_code,amount) SELECT rev_date, {branch_expr('BCCS','r')}, "
                    "SUM(amount) FROM bccs_rev r WHERE rev_date=? GROUP BY 2", (d,))


# ---------------------------------------------------------------- PAYMENT
def parse_payment(path):
    wb = read_workbook(path)
    rows = next(iter(wb.values()))
    d_from, d_to = find_date_range(rows)
    branch = bc = ""
    items = []
    for idx, row in enumerate(rows):
        v = cell(row, 0)
        if isinstance(v, str) and v.strip():
            t = v.strip()
            nxt = cell(rows[idx + 1], 0) if idx + 1 < len(rows) else ""
            if t.startswith(".") and t.endswith("."):
                branch = t.strip(".").strip()
            elif v.startswith("         ") and isinstance(nxt, str) and nxt.startswith("         "):
                bc = t        # dòng business center (ngay sau là dòng nhân viên, không phải chi tiết)
            continue
        if not isinstance(v, (int, float)) or v == "":
            continue
        staff_raw = str(cell(row, 13))
        staff_code = str(cell(row, 12)).strip()            # cột M
        staff_name = staff_raw.split("-", 1)[1].strip() if "-" in staff_raw else staff_raw
        items.append({
            "pay_date": to_iso(cell(row, 1)),                # cột B
            "contract": str(cell(row, 2)).strip(),           # cột C
            "subscriber": str(cell(row, 3)).strip(),         # cột D
            "customer": str(cell(row, 4)).strip(),           # cột E
            "address": str(cell(row, 5)).strip(),            # cột F
            "amount": num(cell(row, 10)),                    # cột K
            "invoice_no": str(cell(row, 11)).strip(),
            "staff_code": staff_code,
            "staff_name": staff_name,
            "service": str(cell(row, 15)).strip(),           # cột P
            "bc_name": bc, "branch_name": branch,
        })
    # kiểm tra với dòng tổng công ty
    head_total = None
    for row in rows[:15]:
        if str(cell(row, 0)).strip() and isinstance(cell(row, 10), (int, float)) and not isinstance(cell(row, 0), (int, float)):
            head_total = num(cell(row, 10))
            break
    total = sum(i["amount"] for i in items)
    if not d_from and items:
        d_from, d_to = min(i["pay_date"] for i in items), max(i["pay_date"] for i in items)
    ok = head_total is None or abs(head_total - total) < 0.01
    msg = f"Tổng chi tiết {total:,.2f} vs dòng tổng {head_total if head_total is None else format(head_total, ',.2f')}: {'KHỚP' if ok else 'LỆCH'}"
    return {"from": d_from, "to": d_to, "items": items, "total": total, "checks": [msg], "ok": ok}


def suggest_branch(con, staff_code, bc_name):
    """Gợi ý chi nhánh cho user gạch nợ: mã BCxx trong mã NV, hoặc tên business center."""
    codes = {r["code"]: r["name"] for r in con.execute("SELECT code,name FROM branches WHERE code<>?", (UNMAPPED,))}
    m = re.search(r"(BC\d{2})", staff_code.upper())
    if m and m.group(1) in codes:
        return m.group(1)
    if bc_name:
        for c, n in codes.items():
            if n.strip().lower() == bc_name.strip().lower():
                return c
    return None


def import_payment(con, path, filename):
    """Nạp gạch nợ cước; ghi đè toàn bộ dữ liệu trong khoảng ngày của file."""
    p = parse_payment(path)
    if not p["from"]:
        raise ValueError("file không có giao dịch hoặc không đúng mẫu báo cáo gạch nợ Payment")
    import safety
    lk = safety.lock_to(con)
    if lk and p["to"] <= lk:
        raise ValueError(safety.lock_msg(lk))
    p["locked"] = 0
    # HĐ đang có trong kỳ của file: để phát hiện HĐ biến mất (bị hủy, hoặc file xuất thiếu)
    old = {r["invoice_no"]: dict(r) for r in con.execute(
        "SELECT * FROM payment_rev WHERE pay_date BETWEEN ? AND ? AND pay_date>? AND invoice_no<>''", (p["from"], p["to"], lk))}
    before = con.execute("SELECT COUNT(*) FROM staff_map WHERE source='PAYMENT'").fetchone()[0]
    cur = con.execute("INSERT INTO import_batches(kind,filename,date_from,date_to,rows,total,check_msg) "
                      "VALUES('PAYMENT',?,?,?,?,?,?)",
                      (filename, p["from"], p["to"], len(p["items"]), p["total"], "\n".join(p["checks"])))
    bid = cur.lastrowid
    # Chống trùng hóa đơn: 1 số hóa đơn chỉ tồn tại 1 dòng. Nạp lại / file chồng ngày → thay dòng cũ, không cộng thêm.
    con.execute("DELETE FROM payment_rev WHERE pay_date BETWEEN ? AND ? AND pay_date>?", (p["from"], p["to"], lk))
    in_lock = {r[0] for r in con.execute("SELECT invoice_no FROM payment_rev WHERE pay_date<=? AND invoice_no<>''", (lk,))}
    seen, p["dup_in_file"], p["replaced"] = set(), 0, 0
    for i in p["items"]:
        if lk and (i["pay_date"] <= lk or i["invoice_no"] in in_lock):
            p["locked"] += 1                            # kỳ đã khóa sổ: giữ nguyên, không nạp đè
            continue
        key = i["invoice_no"] or f"{i['contract']}|{i['pay_date']}|{i['amount']}|{i['staff_code']}"
        if key in seen:
            p["dup_in_file"] += 1
            continue
        seen.add(key)
        if i["invoice_no"]:
            p["replaced"] += con.execute("DELETE FROM payment_rev WHERE invoice_no=?", (i["invoice_no"],)).rowcount
        con.execute("INSERT INTO payment_rev(pay_date,contract,subscriber,customer,address,amount,invoice_no,"
                    "staff_code,staff_name,service,bc_name,batch_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (i["pay_date"], i["contract"], i["subscriber"], i["customer"], i["address"], i["amount"],
                     i["invoice_no"], i["staff_code"], i["staff_name"], i["service"], i["bc_name"], bid))
        con.execute("INSERT OR IGNORE INTO staff_map(source,staff_code,staff_name,first_seen) "
                    "VALUES('PAYMENT',?,?,date('now','localtime'))", (i["staff_code"], i["staff_name"]))
    # gợi ý chi nhánh cho user chưa map: mã BCxx trong user, hoặc user chỉ gạch nợ trong 1 business center
    bcs = {}
    for i in p["items"]:
        bcs.setdefault(i["staff_code"], set()).add(i["bc_name"])
    for code, names in bcs.items():
        row = con.execute("SELECT branch_code FROM staff_map WHERE source='PAYMENT' AND staff_code=?",
                          (code,)).fetchone()
        if row and not row["branch_code"]:
            sug = suggest_branch(con, code, next(iter(names)) if len(names) == 1 else "")
            if sug:
                con.execute("UPDATE staff_map SET branch_code=? WHERE source='PAYMENT' AND staff_code=?",
                            (sug, code))
    p["new_staff"] = con.execute("SELECT COUNT(*) FROM staff_map WHERE source='PAYMENT'").fetchone()[0] - before
    if p["locked"]:
        p["checks"].append(f"Bỏ qua {p['locked']} hóa đơn thuộc kỳ đã khóa sổ (đến {lk}).")
    gone = [r for k, r in old.items() if k not in seen]
    if gone:
        p["checks"].append(f"CẢNH BÁO: {len(gone)} hóa đơn đã nạp trước đây (tổng {sum(r['amount'] for r in gone):,.2f}) không còn trong file này. "
                           "Nếu file xuất thiếu/lọc, hãy hoàn tác và nạp lại file đủ.")
    n_paid = 0
    for r in gone:
        if con.execute("SELECT 1 FROM pay_match WHERE invoice_no=?", (r["invoice_no"],)).fetchone():
            n_paid += 1
            con.execute("INSERT OR REPLACE INTO pay_gone(invoice_no,pay_date,contract,subscriber,customer,amount,seen) VALUES(?,?,?,?,?,?,?)",
                        (r["invoice_no"], r["pay_date"], r["contract"], r["subscriber"], r["customer"], r["amount"], safety.now()))
    if n_paid:
        p["checks"].append(f"CẢNH BÁO: {n_paid} hóa đơn trong số đó đã được gạch tiền → xem Báo cáo → HĐ hủy còn giữ tiền.")
    import trunghd
    fresh = {k for k in seen if k not in old}
    nd = sum(g["type"] in trunghd.STRONG and g["state"] == "NEW" and any(r["invoice_no"] in fresh for r in g["inv"]) for g in trunghd.groups(con, p["from"], p["to"]))
    if nd:
        p["checks"].append(f"CẢNH BÁO: {nd} account có hóa đơn mới nghi xuất trùng → xem Báo cáo → HĐ nghi xuất trùng.")
    if p["dup_in_file"] or p["replaced"]:
        p["checks"].append(f"Chống trùng: bỏ {p['dup_in_file']} hóa đơn lặp trong file, thay {p['replaced']} hóa đơn "
                           "đã có từ lần nạp trước (không cộng đôi).")
    return p


# ---------------------------------------------------------------- Danh mục ERP
def parse_erp(path):
    """Đọc danh mục đối tượng ERP: cột A = mã (Account), cột B = tên (Account Name)."""
    out = []
    for rows in read_workbook(path).values():
        for row in rows:
            code, name = str(cell(row, 0)).strip(), str(cell(row, 1)).strip()
            if code and name and code.lower() != "account":
                out.append((code, name))
    return out


def auto_map_erp(con):
    """Tự gán mã ERP cho chi nhánh chưa gán: trùng mã (BC01=BC01), BRANCH0n -> VTL_Branch_000n."""
    erp = {r["code"].upper(): r["code"] for r in con.execute("SELECT code FROM erp_objects")}
    n = 0
    for b in con.execute("SELECT code FROM branches WHERE (erp_code IS NULL OR erp_code='') AND code<>?",
                         (UNMAPPED,)).fetchall():
        c = b["code"].upper()
        cand = erp.get(c)
        m = re.fullmatch(r"BRANCH0*(\d+)", c)
        if not cand and m:
            cand = erp.get(f"VTL_BRANCH_{int(m.group(1)):04d}")
        if not cand:
            from automap import ERP_DEFAULTS
            d = ERP_DEFAULTS.get(c)
            cand = erp.get(d.upper()) if d else None
        if cand:
            con.execute("UPDATE branches SET erp_code=? WHERE code=?", (cand, b["code"]))
            n += 1
    return n


# ---------------------------------------------------------------- Số dư đầu kỳ
def _to_date(v):
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, str) and v.strip().isdigit() and 20000 < int(v.strip()) < 80000:
        v = float(v.strip())
    if isinstance(v, (int, float)):                 # số ngày kiểu Excel (file .xls)
        import xlrd
        return xlrd.xldate.xldate_as_datetime(v, 0).strftime("%Y-%m-%d")
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    raise ValueError(f"ngày không hợp lệ '{s}'")


def import_openings(con, path):
    """Nạp số dư đầu kỳ. Nhận dạng cột theo tiêu đề: Dịch vụ | Mã chi nhánh (hoặc Mã ERP) | Ngày | Số dư.

    Mã có thể là mã chi nhánh, hoặc mã ERP nếu ERP đó chỉ gắn với đúng 1 chi nhánh.
    """
    rows = next(iter(read_workbook(path).values()))
    hdr_i, cols = None, {}
    for idx, row in enumerate(rows[:10]):
        names = [str(c).strip().lower() for c in row]
        if any("dịch vụ" in n or n == "service" for n in names):
            hdr_i = idx
            for j, n in enumerate(names):
                if "dịch vụ" in n or n == "service":
                    cols["svc"] = j
                elif "mã chi nhánh" in n or n in ("branch", "mã cn"):
                    cols["br"] = j
                elif "mã erp" in n or n == "erp":
                    cols["erp"] = j
                elif "ngày" in n or n == "date":
                    cols["date"] = j
                elif "số dư" in n or n == "amount":
                    cols["amt"] = j
            break
    if hdr_i is None or "svc" not in cols or "amt" not in cols or "date" not in cols or not ({"br", "erp"} & set(cols)):
        raise ValueError("Không thấy tiêu đề cột: Dịch vụ, Mã chi nhánh (hoặc Mã ERP), Ngày chốt, Số dư")
    branches = {r["code"].upper(): r["code"] for r in con.execute("SELECT code FROM branches")}
    by_erp = {}
    for r in con.execute("SELECT code, erp_code FROM branches WHERE erp_code IS NOT NULL AND erp_code<>''"):
        by_erp.setdefault(r["erp_code"].upper(), []).append(r["code"])
    ok, errs = 0, []
    for k, row in enumerate(rows[hdr_i + 1:], start=hdr_i + 2):
        amt_raw = cell(row, cols["amt"])
        if str(amt_raw).strip() == "":
            continue
        svc = str(cell(row, cols["svc"])).strip().upper()
        if svc not in ("BCCS", "PAYMENT"):
            errs.append(f"Dòng {k}: dịch vụ '{svc}' phải là BCCS hoặc PAYMENT")
            continue
        code = None
        br = str(cell(row, cols["br"])).strip().upper() if "br" in cols else ""
        er = str(cell(row, cols["erp"])).strip().upper() if "erp" in cols else ""
        if br and br in branches:
            code = branches[br]
        elif er:
            lst = by_erp.get(er, [])
            if len(lst) == 1:
                code = lst[0]
            elif len(lst) > 1:
                errs.append(f"Dòng {k}: mã ERP {er} gắn với nhiều chi nhánh ({', '.join(lst)}), hãy ghi Mã chi nhánh")
                continue
        if not code:
            errs.append(f"Dòng {k}: không tìm thấy chi nhánh '{br or er}'")
            continue
        try:
            dt = _to_date(cell(row, cols["date"]))
        except ValueError as e:
            errs.append(f"Dòng {k}: {e}")
            continue
        con.execute("INSERT OR REPLACE INTO openings(service,branch_code,as_of,amount) VALUES(?,?,?,?)",
                    (svc, code, dt, num(amt_raw)))
        ok += 1
    return ok, errs
