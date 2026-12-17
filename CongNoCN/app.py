"""Phần mềm theo dõi công nợ chi nhánh (BCCS & PAYMENT) - Flask + SQLite.

Chạy:  python app.py   rồi mở http://127.0.0.1:5000
"""
import calendar
import sys
import threading
import webbrowser
import io
import os
import tempfile
from datetime import date, datetime, timedelta

from flask import Flask, flash, redirect, render_template, request, send_file, url_for, Response

import db
import importers
import ledger

BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
app = Flask(__name__, template_folder=os.path.join(BASE, "templates"))
app.json.ensure_ascii = False      # để dịch được thông báo JSON
app.secret_key = os.environ.get("CONGNO_SECRET", "congno-local")


def _rm(path):
    try:
        os.unlink(path)
    except OSError:
        pass                      # Windows: file còn bị giữ → bỏ qua, file tạm tự dọn sau


@app.errorhandler(Exception)
def on_error(e):
    """Không hiện trang 'Internal Server Error': báo lỗi dễ hiểu và quay lại trang trước."""
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    import traceback
    traceback.print_exc()
    try:
        log = os.path.join(os.path.dirname(db.DB_PATH), "congnocn_error.log")
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"\n--- {datetime.now()} {request.method} {request.path}\n{traceback.format_exc()}")
    except OSError:
        pass
    if request.path.startswith("/api/"):
        return {"results": [{"ok": False, "error": f"Lỗi: {e}", "row": None}]}, 200
    flash(f"Lỗi: {e} (chi tiết ghi trong congnocn_error.log)", "err")
    return redirect(request.referrer or url_for("home"))


def lang():
    # lưu trong CSDL (bản desktop đổi cổng mỗi lần mở nên cookie không giữ được); mặc định tiếng Anh
    return "vi" if db.get_setting("lang", "en") == "vi" else "en"


@app.after_request
def translate_response(resp):
    """Chế độ English: dịch trang HTML / JSON trước khi gửi (giao diện gốc viết tiếng Việt)."""
    if lang() == "en" and resp.status_code < 400 and not resp.direct_passthrough and \
            (resp.mimetype in ("text/html", "application/json")):
        import i18n
        resp.set_data(i18n.tr(resp.get_data(as_text=True)))
    return resp


@app.get("/logo.png")
def logo():
    return send_file(os.path.join(BASE, "fonts", "telemor_logo.png"), mimetype="image/png", max_age=86400)


@app.get("/lang/<code>")
def set_lang(code):
    db.set_setting("lang", "vi" if code == "vi" else "en")
    return redirect(request.referrer or url_for("home"))


@app.template_filter("weekday")
def weekday(s):
    return date.fromisoformat(s).weekday()


@app.template_filter("m")
def money(v):
    if v is None:
        return ""
    if abs(v) < 0.005:
        return "-"
    return f"{v:,.2f}"


@app.context_processor
def globals_():
    return {"LANG": lang(), "BANKS": db.BANKS, "SERVICES": db.SERVICES, "AGING": [b[0] for b in ledger.AGING_BUCKETS],
            "UNMAPPED": db.UNMAPPED}


def today():
    return date.today().isoformat()


def active_branches(con):
    return con.execute("SELECT * FROM branches WHERE active=1 ORDER BY code").fetchall()


# ------------------------------------------------------------------ Tổng quan
@app.route("/")
def home():
    mode = request.args.get("mode", "ky")          # mặc định: tháng đang làm việc
    day = request.args.get("day") or (date.today() - timedelta(days=1)).isoformat()
    if mode == "ky":
        d1 = request.args.get("d1") or date.today().replace(day=1).isoformat()
        d2 = request.args.get("d2") or today()
        if d1 > d2:
            d1, d2 = d2, d1
    else:
        d1 = d2 = day
    with db.connect() as con:
        bccs = ledger.summary(con, "BCCS", d1, d2)
        pay = ledger.summary(con, "PAYMENT", d1, d2)
        for rows, _ in (bccs, pay):        # mã ERP làm mã chính: sắp xếp theo ERP
            rows.sort(key=lambda r: (not r.get("erp"), r.get("erp") or "", r["branch"]))
        new_staff = con.execute("SELECT source, COUNT(*) n FROM staff_map WHERE confirmed=0 GROUP BY source").fetchall()
        unmapped = con.execute("SELECT source, COUNT(*) n FROM staff_map WHERE (branch_code IS NULL OR branch_code='') AND source='PAYMENT' "
                               "GROUP BY source").fetchall()
        batches = con.execute("SELECT * FROM import_batches ORDER BY id DESC LIMIT 5").fetchall()
        tree, grand = ledger.erp_tree(con, db.SERVICES, d1, d2)
        comp = ledger.compliance(con, d1, d2)
        tchk, _ = ledger.today_check(con, today())
        charts = {
            "bccs": ledger.daily_series(con, "BCCS", d1, d2),
            "pay": ledger.daily_series(con, "PAYMENT", d1, d2),
            "top": sorted([{"k": n["erp"], "name": n["name"],
                            "b": round(sum(c["closing"] for c in n["children"] if c["service"] == "BCCS"), 2),
                            "p": round(sum(c["closing"] for c in n["children"] if c["service"] == "PAYMENT"), 2)}
                           for n in tree], key=lambda x: -(x["b"] + x["p"]))[:10],
            "comp": [{"k": (r["erp"] or r["branch"]), "rate": round(r["rate"], 1)} for r in comp if r["rate"] is not None],
            "aging": [{"k": k, "v": round(v, 2)} for k, v in zip(ledger.AGING_BUCKETS, pay[1]["aging"])],
        }
        charts["aging"] = [{"k": b[0], "v": x["v"]} for b, x in zip(ledger.AGING_BUCKETS, charts["aging"])]
        staff_pay = ledger.staff_breakdown(con, "PAYMENT", d1, d2, pay[0])
        staff_bccs = ledger.bccs_staff_revenue(con, d1, d2, bccs[0])
    first = date.today().replace(day=1)
    prev_end = first - timedelta(days=1)
    return render_template("home.html", tchk=tchk, today_month=first.isoformat(), today_=today(),
                           prev_m1=prev_end.replace(day=1).isoformat(), prev_m2=prev_end.isoformat(), charts=charts, staff_pay=staff_pay, staff_bccs=staff_bccs, day=day, mode=mode, d1=d1, d2=d2, bccs=bccs, pay=pay, unmapped=unmapped, new_staff=new_staff, batches=batches,
                           tree=tree, grand=grand)


# ------------------------------------------------------------------ Nhập tiền
def _parse_amount(s):
    s = str(s).strip().replace(" ", "")
    if "," in s and "." in s:                        # 1.234,50 hoặc 1,234.50
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif s.count(",") == 1 and len(s.split(",")[1]) <= 2:
        s = s.replace(",", ".")                      # 1234,5
    else:
        s = s.replace(",", "")
    return float(s)


def _save_deposit(con, f, dedupe=False):
    """Kiểm tra + lưu 1 khoản nộp. Trả về (id, lỗi). dedupe=True (import file / dán nhiều dòng):
    bỏ qua dòng trùng hệt khoản đã có (cùng ngày, giờ, đơn vị, số tiền, ngân hàng, dịch vụ, ghi chú)."""
    try:
        amount = _parse_amount(f.get("amount", ""))
    except ValueError:
        return None, f"Số tiền không hợp lệ: '{f.get('amount')}'"
    if abs(amount) < 0.005:
        return None, "Số tiền phải khác 0"
    code = str(f.get("branch_code", "")).strip().split(" ")[0]
    bc = ledger.resolve_unit(con, code)                     # nhận mã ERP (ưu tiên) hoặc mã chi nhánh
    b = con.execute("SELECT * FROM branches WHERE code=?", (bc,)).fetchone() if bc else None
    if not b:
        return None, f"Không có đơn vị '{code}'"
    svc = str(f.get("service", "")).upper()
    if svc not in db.SERVICES:
        return None, f"Dịch vụ '{svc}' phải là BCCS hoặc PAYMENT"
    bank = str(f.get("bank", "")).upper()
    if bank not in db.BANKS:
        return None, f"Ngân hàng '{bank}' không hợp lệ ({', '.join(db.BANKS)})"
    try:
        dt = importers._to_date(f.get("dep_date", ""))
    except ValueError as e:
        return None, str(e)
    opt = next((o for o in ledger.erp_options(con) if b["code"] in o["branches"]), None)
    if not f.get("id") and opt and not opt["dep_bccs" if svc == "BCCS" else "dep_payment"]:
        return None, f"Đơn vị {opt['code']} đang TẮT nhập tiền {svc}"
    tm, err = _parse_time(f.get("dep_time"))
    if err:
        return None, err
    vals = (dt, tm, b["code"], amount, bank, svc, str(f.get("note") or "").strip())
    if dedupe and not f.get("id") and con.execute(
            "SELECT 1 FROM deposits WHERE dep_date=? AND COALESCE(dep_time,'')=COALESCE(?,'') AND branch_code=? "
            "AND ABS(amount-?)<0.005 AND bank=? AND service=? AND COALESCE(note,'')=?", vals).fetchone():
        return None, "DUP"
    if f.get("id"):
        con.execute("UPDATE deposits SET dep_date=?,dep_time=?,branch_code=?,amount=?,bank=?,service=?,note=? WHERE id=?",
                    vals + (int(f["id"]),))
        return int(f["id"]), None
    return con.execute("INSERT INTO deposits(dep_date,dep_time,branch_code,amount,bank,service,note) VALUES(?,?,?,?,?,?,?)",
                       vals).lastrowid, None


def _parse_time(v):
    """Giờ nộp: '9:30', '09:30', '0930', '9h30', số Excel (0.395...) hoặc datetime/time. Trống = không có giờ."""
    if v is None or v == "":
        return None, None
    if hasattr(v, "strftime"):
        return v.strftime("%H:%M"), None
    if isinstance(v, (int, float)) and 0 <= v < 1:
        m = round(v * 24 * 60)
        return f"{m // 60:02d}:{m % 60:02d}", None
    s = str(v).strip().lower().replace("h", ":").replace(".", ":")
    if s.isdigit() and len(s) in (3, 4):
        s = s[:-2] + ":" + s[-2:]
    try:
        hh, mm = (s.split(":") + ["0"])[:2]
        hh, mm = int(hh), int(mm or 0)
        if 0 <= hh < 24 and 0 <= mm < 60:
            return f"{hh:02d}:{mm:02d}", None
    except ValueError:
        pass
    return None, f"Giờ nộp không hợp lệ: '{v}'"


def _dep_row(con, i):
    r = con.execute("SELECT d.*, (SELECT COALESCE(SUM(pm.amount),0) FROM pay_match pm WHERE pm.deposit_id=d.id) applied, (SELECT COUNT(*) FROM pay_match pm WHERE pm.deposit_id=d.id) n_inv, b.name bname, b.erp_code erp, e.name ename, m.tx_id, m.manual m_manual, "
                    "t.tx_date m_date, t.account_no m_acc, t.description m_desc FROM deposits d "
                    "LEFT JOIN branches b ON b.code=d.branch_code LEFT JOIN erp_objects e ON e.code=b.erp_code "
                    "LEFT JOIN dep_match m ON m.deposit_id=d.id LEFT JOIN bank_tx t ON t.id=m.tx_id "
                    "WHERE d.id=?", (i,)).fetchone()
    return dict(r) if r else None


@app.post("/api/nop-tien")
def api_deposit_save():
    """Lưu 1 hoặc nhiều khoản nộp (JSON). Dòng lỗi trả về lỗi, dòng đúng vẫn lưu."""
    data = request.get_json(force=True)
    items = data if isinstance(data, list) else [data]
    out = []
    with db.connect() as con:
        import bank
        for it in items:
            i, err = _save_deposit(con, it, dedupe=bool(it.get("_bulk")))
            if err == "DUP":
                err = "Trùng khoản nộp đã có (bỏ qua)"
            if i and it.get("tx_id"):                     # nhập từ giao dịch sao kê: ghép luôn
                con.execute("DELETE FROM dep_match WHERE deposit_id=? OR tx_id=?", (i, it["tx_id"]))
                con.execute("INSERT INTO dep_match(deposit_id, tx_id, manual) VALUES(?,?,1)", (i, it["tx_id"]))
            out.append({"ok": err is None, "error": err, "row": i})
        bank.auto_match(con)
        for o in out:
            o["row"] = _dep_row(con, o["row"]) if o["row"] else None
    return {"results": out}


@app.get("/api/ghep/<int:i>")
def api_match_candidates(i):
    import bank
    with db.connect() as con:
        return {"items": bank.candidates(con, i)}


@app.post("/api/ghep")
def api_match_set():
    """Ghép tay / bỏ ghép 1 khoản nộp với 1 giao dịch sao kê doanh thu."""
    j = request.get_json(force=True)
    with db.connect() as con:
        con.execute("DELETE FROM dep_match WHERE deposit_id=?", (j["deposit_id"],))
        con.execute("DELETE FROM dep_nomatch WHERE deposit_id=?", (j["deposit_id"],))
        if j.get("tx_id"):
            t = con.execute("SELECT cls FROM bank_tx WHERE id=?", (j["tx_id"],)).fetchone()
            if not t or t["cls"] != "DT":
                return {"ok": False, "error": "Chỉ ghép với giao dịch loại Doanh thu"}
            con.execute("DELETE FROM dep_match WHERE tx_id=?", (j["tx_id"],))
            con.execute("INSERT INTO dep_match(deposit_id, tx_id, manual) VALUES(?,?,1)", (j["deposit_id"], j["tx_id"]))
        else:   # bỏ ghép: đánh dấu để không tự ghép lại
            con.execute("INSERT OR IGNORE INTO dep_nomatch(deposit_id) VALUES(?)", (j["deposit_id"],))
        return {"ok": True, "row": _dep_row(con, j["deposit_id"])}


@app.delete("/api/nop-tien/<int:i>")
def api_deposit_delete(i):
    with db.connect() as con:
        con.execute("DELETE FROM deposits WHERE id=?", (i,))
        con.execute("DELETE FROM pay_match WHERE deposit_id=?", (i,))
    return {"ok": True}


@app.route("/nop-tien", methods=["GET", "POST"])
def deposits():
    with db.connect() as con:
        if request.method == "POST":                     # form cũ (không JS)
            i, err = _save_deposit(con, request.form)
            flash(err or "Đã lưu", "err" if err else "ok")
            return redirect(url_for("deposits"))
        a = request.args
        if a.get("day"):                                  # link cũ ?day=
            d1 = d2 = a["day"]
        else:
            d1 = a.get("d1") or date.today().replace(day=1).isoformat()
            d2 = a.get("d2") or today()
        import bank
        bank.auto_match(con)
        sql = ("SELECT d.*, (SELECT COALESCE(SUM(pm.amount),0) FROM pay_match pm WHERE pm.deposit_id=d.id) applied, (SELECT COUNT(*) FROM pay_match pm WHERE pm.deposit_id=d.id) n_inv, b.name bname, b.erp_code erp, e.name ename, m.tx_id, m.manual m_manual, "
               "t.tx_date m_date, t.account_no m_acc, t.description m_desc FROM deposits d "
               "LEFT JOIN branches b ON b.code=d.branch_code LEFT JOIN erp_objects e ON e.code=b.erp_code "
               "LEFT JOIN dep_match m ON m.deposit_id=d.id LEFT JOIN bank_tx t ON t.id=m.tx_id "
               "WHERE dep_date BETWEEN ? AND ?")
        args = [d1, d2]
        if a.get("f_branch"):
            sql += " AND COALESCE(b.erp_code, d.branch_code)=?"
            args.append(a["f_branch"])
        for k, col in (("f_service", "d.service"), ("f_bank", "d.bank")):
            if a.get(k):
                sql += f" AND {col}=?"
                args.append(a[k])
        if a.get("f_match") == "yes":
            sql += " AND m.tx_id IS NOT NULL"
        elif a.get("f_match") == "no":
            sql += " AND m.tx_id IS NULL"
        if a.get("q"):
            sql += " AND (d.note LIKE ? OR d.branch_code LIKE ? OR b.name LIKE ? OR CAST(d.amount AS TEXT) LIKE ?)"
            args += [f"%{a['q']}%"] * 4
        rows = [dict(r) for r in con.execute(sql + " ORDER BY dep_date DESC, id DESC", args)]
        allb = ledger.erp_options(con)
        edit = _dep_row(con, int(a["edit"])) if a.get("edit") else None
        stmt_open = [dict(r) for r in con.execute(
            "SELECT t.id, t.tx_date, t.credit, t.description, t.note, t.account_no, t.erp_code, a.bank FROM bank_tx t "
            "JOIN bank_accounts a ON a.account_no=t.account_no WHERE t.cls='DT' AND t.credit>0 AND t.tx_date BETWEEN ? AND ? "
            "AND t.id NOT IN (SELECT tx_id FROM dep_match) ORDER BY t.tx_date, t.id", (d1, d2))]
        has_stmt = con.execute("SELECT 1 FROM bank_tx LIMIT 1").fetchone() is not None
        return render_template("deposits.html", stmt_open=stmt_open, has_stmt=has_stmt, rows=rows, d1=d1, d2=d2, allb=allb, edit=edit, args=a,
                               today=today(), bank=a.get("bank", ""), service=a.get("service", ""))


@app.get("/nop-tien/mau")
def deposit_template():
    return xlsx("Mau_NhapTienNop.xlsx", "MẪU NHẬP TIỀN NỘP (từ dòng 4; Ngày dd/mm/yyyy; Chi nhánh = mã; Ngân hàng: "
                + ", ".join(db.BANKS) + "; Dịch vụ: BCCS/PAYMENT)",
                ["Ngày nộp", "Giờ nộp", "Đơn vị (mã ERP)", "Số tiền", "Ngân hàng", "Dịch vụ", "Ghi chú"],
                [["01/12/2026", "09:30", "BC01", 1250.0, "BNU", "BCCS", "ví dụ - xóa dòng này"]])


@app.post("/nop-tien/import")
def deposit_import():
    """Nạp tiền nộp từ file Excel/CSV. Nhận dạng cột theo tiêu đề, không có tiêu đề thì theo thứ tự mẫu."""
    fs = request.files.get("file")
    if not fs or not fs.filename:
        flash("Chưa chọn file", "err")
        return redirect(url_for("deposits"))
    ext = os.path.splitext(fs.filename)[1].lower()
    with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as t:
        fs.save(t.name)
        path = t.name
    try:
        if ext == ".csv":
            import csv as _csv
            txt = open(path, "rb").read().decode("utf-8-sig", errors="replace")
            rows = list(_csv.reader(txt.splitlines(), delimiter=";" if txt.count(";") > txt.count(",") else ","))
        else:
            rows = next(iter(importers.read_workbook(path).values()))
    except Exception as e:  # noqa: BLE001
        flash(f"Lỗi đọc file: {e}", "err")
        return redirect(url_for("deposits"))
    finally:
        _rm(path)
    keys = {"time": ("giờ", "time", "hour"), "date": ("ngày", "date"), "branch": ("chi nhánh", "branch", "mã cn", "đơn vị", "unit", "erp"),
            "amount": ("số tiền", "amount", "tiền"), "bank": ("ngân hàng", "bank"),
            "service": ("dịch vụ", "service"), "note": ("ghi chú", "note", "diễn giải", "description")}
    cols, start = {}, 0
    for i, r in enumerate(rows[:15]):
        low = [str(c).strip().lower() for c in r]
        found = {}
        for k, names in keys.items():
            for j, c in enumerate(low):
                if c and any(n in c for n in names) and j not in found.values():
                    found[k] = j
                    break
        if {"date", "branch", "amount"} <= set(found):
            cols, start = found, i + 1
            break
    if not cols:
        cols = {"date": 0, "time": 1, "branch": 2, "amount": 3, "bank": 4, "service": 5, "note": 6}
    g = lambda r, k: (r[cols[k]] if k in cols and cols[k] < len(r) else "")
    ok, errs, dups = 0, [], 0
    defbank, defsvc = request.form.get("bank") or "", request.form.get("service") or ""
    with db.connect() as con:
        for n, r in enumerate(rows[start:], start=start + 1):
            if not str(g(r, "amount")).strip() and not str(g(r, "branch")).strip():
                continue
            if any(x in str(g(r, "note")).lower() for x in ("xóa dòng này", "delete this row")):
                continue
            dt = g(r, "date")
            if isinstance(dt, float):                    # ngày dạng số của Excel
                import xlrd
                dt = xlrd.xldate.xldate_as_datetime(dt, 0).strftime("%Y-%m-%d")
            elif hasattr(dt, "strftime"):
                dt = dt.strftime("%Y-%m-%d")
            item = {"dep_date": dt, "dep_time": g(r, "time"), "branch_code": g(r, "branch"), "amount": g(r, "amount"),
                    "bank": str(g(r, "bank")).strip() or defbank, "service": str(g(r, "service")).strip() or defsvc,
                    "note": g(r, "note")}
            _, err = _save_deposit(con, item, dedupe=True)
            if err == "DUP":
                dups += 1
            elif err:
                errs.append(f"Dòng {n}: {err}")
            else:
                ok += 1
    flash(f"Import tiền nộp: lưu {ok} dòng, lỗi {len(errs)}" + (f", bỏ qua {dups} dòng trùng đã có" if dups else ""),
          "ok" if not errs else "err")
    for e in errs[:30]:
        flash(e, "err")
    return redirect(url_for("deposits"))


@app.post("/nop-tien/<int:i>/xoa")
def deposit_delete(i):
    with db.connect() as con:
        con.execute("DELETE FROM deposits WHERE id=?", (i,))
        con.execute("DELETE FROM pay_match WHERE deposit_id=?", (i,))
    flash("Đã xóa", "ok")
    return redirect(request.referrer or url_for("deposits"))


# ------------------------------------------------------------------ Nạp doanh thu
@app.route("/nap-doanh-thu", methods=["GET", "POST"])
def upload():
    results = []
    if request.method == "POST":
        files = [f for f in request.files.getlist("file") if f and f.filename]
        kind = request.form["kind"]
        if not files:
            flash("Chưa chọn file", "err")
            return redirect(url_for("upload"))
        rev_date = request.form.get("rev_date") or None
        if rev_date and len(files) > 1:
            flash("Đã chọn 'Ngày doanh thu' nhưng nạp nhiều file: bỏ qua ngày chọn, mỗi file lấy ngày ghi trong file.", "err")
            rev_date = None
        seen_days = {}
        for fs in sorted(files, key=lambda f: f.filename):
            suffix = os.path.splitext(fs.filename)[1].lower()
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                fs.save(tmp.name)
                path = tmp.name
            try:
                with db.connect() as con:      # mỗi file 1 giao dịch: file lỗi không ảnh hưởng file khác
                    if kind == "BCCS":
                        p = importers.import_bccs(con, path, fs.filename, rev_date)
                        if p["date"] in seen_days:
                            p["checks"].insert(0, f"CẢNH BÁO: ngày {p['date']} đã có file {seen_days[p['date']]} trong lần nạp này "
                                                  "— dữ liệu ngày này lấy theo file sau (ghi đè, không cộng dồn).")
                        seen_days[p["date"]] = fs.filename
                        results.append({"file": fs.filename, "ok": True, "date": p["date"], "total": p["total"],
                                        "checks": p["checks"], "src": "TH_CN" if p["branches"] else "CT_NV (mapping NV)",
                                        "new": p["new_staff"]})
                    else:
                        p = importers.import_payment(con, path, fs.filename)
                        results.append({"file": fs.filename, "ok": True, "date": f"{p['from']} → {p['to']}",
                                        "total": p["total"], "checks": p["checks"], "src": "", "new": p["new_staff"]})
            except Exception as ex:  # noqa: BLE001
                results.append({"file": fs.filename, "ok": False, "date": "", "total": None,
                                "checks": [f"LỖI: {ex}"], "src": "", "new": 0})
            finally:
                _rm(path)
        n_ok = sum(r["ok"] for r in results)
        flash(f"Nạp {kind}: {n_ok}/{len(results)} file thành công", "ok" if n_ok == len(results) else "err")
        n_new = sum(r["new"] for r in results)
        if n_new:
            flash(f"Có {n_new} nhân viên mới đã tự thêm vào danh mục và gợi ý chi nhánh/ERP — vào trang mapping, lọc 'NV mới' để xác nhận.", "err")
    with db.connect() as con:
        batches = con.execute("SELECT b.*, CASE kind WHEN 'BCCS' THEN (SELECT COUNT(*) FROM bccs_check r WHERE r.rev_date=b.date_from "
                              "AND b.id=(SELECT MAX(id) FROM import_batches x WHERE x.kind='BCCS' AND x.date_from=b.date_from)) "
                              "ELSE (SELECT COUNT(*) FROM payment_rev r WHERE r.batch_id=b.id) END live "
                              "FROM import_batches b ORDER BY id DESC LIMIT 50").fetchall()
    return render_template("upload.html", results=results, kind=request.form.get("kind", ""), batches=batches)


@app.post("/nap-doanh-thu/xoa-lan/<int:bid>")
def delete_batch(bid):
    """Xóa toàn bộ dòng doanh thu của 1 lần nạp."""
    with db.connect() as con:
        b = con.execute("SELECT * FROM import_batches WHERE id=?", (bid,)).fetchone()
        if not b:
            flash("Không tìm thấy lần nạp", "err")
            return redirect(url_for("upload"))
        tbl = "bccs_rev" if b["kind"] == "BCCS" else "payment_rev"
        n = con.execute(f"DELETE FROM {tbl} WHERE batch_id=?", (bid,)).rowcount
        if b["kind"] == "BCCS":
            n = con.execute("DELETE FROM bccs_check WHERE rev_date=?", (b["date_from"],)).rowcount
            con.execute("DELETE FROM bccs_rev WHERE rev_date=?", (b["date_from"],))
            con.execute("DELETE FROM bccs_days WHERE rev_date=?", (b["date_from"],))
        con.execute("DELETE FROM import_batches WHERE id=?", (bid,))
    flash(f"Đã xóa lần nạp #{bid} ({b['kind']} {b['date_from']} → {b['date_to']}): {n} dòng", "ok")
    return redirect(url_for("upload"))


@app.post("/nap-doanh-thu/xoa-khoang")
def delete_range():
    """Xóa doanh thu đã nạp theo loại và khoảng ngày."""
    kind, d1, d2 = request.form["kind"], request.form["d1"], request.form["d2"]
    if not d1 or not d2 or d1 > d2:
        flash("Khoảng ngày không hợp lệ", "err")
        return redirect(url_for("upload"))
    with db.connect() as con:
        n = 0
        if kind in ("BCCS", "ALL"):
            n += con.execute("DELETE FROM bccs_rev WHERE rev_date BETWEEN ? AND ?", (d1, d2)).rowcount
            con.execute("DELETE FROM bccs_check WHERE rev_date BETWEEN ? AND ?", (d1, d2))
            con.execute("DELETE FROM bccs_days WHERE rev_date BETWEEN ? AND ?", (d1, d2))
        if kind in ("PAYMENT", "ALL"):
            n += con.execute("DELETE FROM payment_rev WHERE pay_date BETWEEN ? AND ?", (d1, d2)).rowcount
        # xóa lịch sử nạp không còn dòng dữ liệu nào
        con.execute("DELETE FROM import_batches WHERE (kind='BCCS' AND NOT EXISTS (SELECT 1 FROM bccs_check r WHERE r.rev_date=import_batches.date_from)) "
                    "OR (kind='PAYMENT' AND NOT EXISTS (SELECT 1 FROM payment_rev r WHERE r.batch_id=import_batches.id))")
    flash(f"Đã xóa {n} dòng doanh thu {kind} từ {d1} đến {d2}", "ok")
    return redirect(url_for("upload"))


# ------------------------------------------------------------------ Mapping
@app.route("/mapping/<source>", methods=["GET", "POST"])
def mapping(source):
    source = source.upper()
    with db.connect() as con:
        if request.method == "POST":
            if request.form.get("action") == "auto":
                import automap
                n, mv = automap.auto_map_bccs(con, overwrite=bool(request.form.get("overwrite")))
                importers.rebuild_bccs_from_staff(con)
                flash(f"Tự động gán {n} nhân viên, cân đối theo TH_CN chuyển {mv} nhân viên", "ok")
                return redirect(request.full_path)
            if request.form.get("action") == "prefix":
                pre, br = request.form["prefix"].strip(), request.form["branch_code"]
                if pre and br:
                    con.execute("INSERT OR REPLACE INTO prefix_rules VALUES(?,?,?)", (source, pre, br))
            elif request.form.get("action") == "del_prefix":
                con.execute("DELETE FROM prefix_rules WHERE source=? AND prefix=?", (source, request.form["prefix"]))
            else:
                for k, v in request.form.items():
                    if k.startswith("m__"):
                        con.execute("UPDATE staff_map SET branch_code=?, confirmed=CASE WHEN ?<>'' THEN 1 ELSE confirmed END "
                                    "WHERE source=? AND staff_code=?", (v or None, v or "", source, k[3:]))
            if source == "BCCS":
                importers.rebuild_bccs_from_staff(con)
            flash("Đã lưu mapping", "ok")
            return redirect(request.full_path)
        only = request.args.get("only") or ("new" if con.execute(
            "SELECT 1 FROM staff_map WHERE source=? AND confirmed=0 LIMIT 1", (source,)).fetchone() else "unmapped")
        q = request.args.get("q", "").strip()
        tbl, col = ("bccs_rev", "rev_date") if source == "BCCS" else ("payment_rev", "pay_date")
        sql = (f"SELECT sm.*, (SELECT SUM(amount) FROM {tbl} t WHERE t.staff_code=sm.staff_code) total, "
               f"(SELECT MAX({col}) FROM {tbl} t WHERE t.staff_code=sm.staff_code) last_dt" +
               (", (SELECT GROUP_CONCAT(DISTINCT bc_name) FROM payment_rev t WHERE t.staff_code=sm.staff_code) bcs"
                if source == "PAYMENT" else "") + " "
               "FROM staff_map sm WHERE source=?")
        args = [source]
        if only == "new":
            sql += " AND confirmed=0"
        elif only == "unmapped":
            sql += " AND (branch_code IS NULL OR branch_code='')"
        if q:
            sql += " AND (staff_code LIKE ? OR staff_name LIKE ?)"
            args += [f"%{q}%", f"%{q}%"]
        rows = con.execute(sql + " ORDER BY staff_code", args).fetchall()
        rules = con.execute("SELECT * FROM prefix_rules WHERE source=? ORDER BY prefix", (source,)).fetchall()
        n_new = con.execute("SELECT COUNT(*) FROM staff_map WHERE source=? AND confirmed=0", (source,)).fetchone()[0]
        erp_by_branch = {r["code"]: (r["erp_code"] or "") + (" - " + r["ename"] if r["ename"] else "") for r in con.execute(
            "SELECT b.code, b.erp_code, e.name ename FROM branches b LEFT JOIN erp_objects e ON e.code=b.erp_code")}
        check, check_day = [], None
        if source == "BCCS":
            days = [r[0] for r in con.execute("SELECT DISTINCT rev_date FROM bccs_check ORDER BY 1 DESC LIMIT 60")]
            check_day = request.args.get("check_day") or (days[0] if days else None)
            if check_day:
                check = ledger.mapping_check(con, check_day)
        else:
            days = []
        return render_template("mapping.html", source=source, rows=rows, rules=rules, only=only, q=q,
                               branches=active_branches(con), check=check, check_day=check_day, days=days,
                               n_new=n_new, erp_by_branch=erp_by_branch)


# ------------------------------------------------------------------ Chi nhánh & số dư đầu
@app.route("/chi-nhanh", methods=["GET", "POST"])
def branches():
    with db.connect() as con:
        if request.method == "POST":
            f = request.form
            if f.get("action") == "branch":
                con.execute("INSERT INTO branches(code,name,active) VALUES(?,?,?) ON CONFLICT(code) DO UPDATE "
                            "SET name=excluded.name, active=excluded.active",
                            (f["code"].strip(), f["name"].strip(), 1 if f.get("active") else 0))
            elif f.get("action") == "dep_cfg":
                on = set(f.getlist("on"))          # giá trị dạng "BCCS|BC01", "PAYMENT|BC01"
                for b in con.execute("SELECT code FROM branches").fetchall():
                    con.execute("UPDATE branches SET dep_bccs=?, dep_payment=? WHERE code=?",
                                (int(f"BCCS|{b['code']}" in on), int(f"PAYMENT|{b['code']}" in on), b["code"]))
            elif f.get("action") == "dep_toggle":
                col = "dep_bccs" if f["service"] == "BCCS" else "dep_payment"
                con.execute(f"UPDATE branches SET {col}=1-{col} WHERE code=?", (f["code"],))
            elif f.get("action") == "del_opening":
                keys = f.getlist("op")                      # "SERVICE|BRANCH"
                for k in keys:
                    s, b = k.split("|", 1)
                    con.execute("DELETE FROM openings WHERE service=? AND branch_code=?", (s, b))
                flash(f"Đã xóa {len(keys)} số dư đầu kỳ", "ok")
                return redirect(url_for("branches") + "#op")
            elif f.get("action") == "del_opening_all":
                n = con.execute("DELETE FROM openings WHERE service=? OR ?=''", (f.get("service", ""), f.get("service", ""))).rowcount
                flash(f"Đã xóa {n} số dư đầu kỳ", "ok")
                return redirect(url_for("branches") + "#op")
            elif f.get("action") == "opening":
                if f.get("amount", "").strip():
                    con.execute("INSERT OR REPLACE INTO openings VALUES(?,?,?,?)",
                                (f["service"], f["branch_code"], f["as_of"], float(f["amount"].replace(",", ""))))
                else:
                    con.execute("DELETE FROM openings WHERE service=? AND branch_code=?",
                                (f["service"], f["branch_code"]))
            flash("Đã lưu", "ok")
            return redirect(url_for("branches"))
        rows = con.execute("SELECT * FROM branches ORDER BY active DESC, code").fetchall()
        ops = con.execute("SELECT o.*, b.name, b.erp_code FROM openings o LEFT JOIN branches b ON b.code=o.branch_code "
                          "ORDER BY service, branch_code").fetchall()
        return render_template("branches.html", rows=rows, ops=ops, branches=active_branches(con), today=today())


# ------------------------------------------------------------------ Đối tượng ERP
@app.route("/erp", methods=["GET", "POST"])
def erp():
    with db.connect() as con:
        if request.method == "POST":
            act = request.form.get("action")
            if act == "upload":
                fs = request.files.get("file")
                if not fs or not fs.filename:
                    flash("Chưa chọn file", "err")
                    return redirect(url_for("erp"))
                with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(fs.filename)[1].lower()) as t:
                    fs.save(t.name)
                    path = t.name
                try:
                    items = importers.parse_erp(path)
                finally:
                    _rm(path)
                for c, n in items:
                    con.execute("INSERT INTO erp_objects(code,name) VALUES(?,?) ON CONFLICT(code) "
                                "DO UPDATE SET name=excluded.name", (c, n))
                n = importers.auto_map_erp(con)
                flash(f"Đã nạp {len(items)} đối tượng ERP, tự gán được {n} chi nhánh. Kiểm tra lại các dòng còn trống.", "ok")
            elif act == "add":
                c, n = request.form["code"].strip(), request.form["name"].strip()
                if c and n:
                    con.execute("INSERT OR REPLACE INTO erp_objects(code,name) VALUES(?,?)", (c, n))
            elif act == "auto":
                flash(f"Tự gán được {importers.auto_map_erp(con)} chi nhánh", "ok")
            else:
                for k, v in request.form.items():
                    if k.startswith("e__"):
                        con.execute("UPDATE branches SET erp_code=? WHERE code=?", (v or None, k[3:]))
                flash("Đã lưu mapping ERP", "ok")
            return redirect(url_for("erp"))
        objs = con.execute("SELECT e.*, (SELECT GROUP_CONCAT(code, ', ') FROM branches b WHERE b.erp_code=e.code) brs "
                           "FROM erp_objects e ORDER BY code").fetchall()
        brs = con.execute("SELECT * FROM branches WHERE code<>? ORDER BY active DESC, code", (db.UNMAPPED,)).fetchall()
        return render_template("erp.html", objs=objs, brs=brs)


@app.route("/bao-cao-erp")
def report_erp():
    service = request.args.get("service", "ALL")
    services = db.SERVICES if service == "ALL" else [service]
    kind, d1, d2 = period_from_args(request.args)
    with db.connect() as con:
        tree, grand = ledger.erp_tree(con, services, d1, d2)
    if request.args.get("xlsx"):
        return erp_tree_xlsx(tree, grand, service, d1, d2)
    return render_template("report_erp.html", service=service, kind=kind, d1=d1, d2=d2, tree=tree, grand=grand)


def erp_tree_xlsx(tree, grand, service, d1, d2):
    """Xuất Excel dạng cây: dòng ERP in đậm, dòng chi nhánh được nhóm (bấm dấu +/- bên trái để mở/đóng)."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    wb = openpyxl.Workbook()
    ws = wb.active
    import i18n
    T = (lambda s: i18n.tr_cell(s)) if lang() == "en" else (lambda s: s)
    ws.append([T(f"CÔNG NỢ THEO ĐỐI TƯỢNG ERP ({service}) {d1} → {d2}")])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    ws.append([T(x) for x in ["Mã ERP / Chi nhánh", "Tên", "Dịch vụ", "Dư nợ đầu kỳ", "PS Nợ (Doanh thu)",
                              "PS Có (Đã nộp)", "Dư nợ cuối kỳ", "Nợ quá hạn (BCCS)"]])
    for c in ws[3]:
        c.font = Font(bold=True)
    fill = PatternFill("solid", fgColor="E8EEF4")
    ks = ("opening", "rev", "dep", "closing", "overdue")
    for n in tree:
        ws.append([T(n["erp"]), n["name"], T("Tổng")] + [n[k] for k in ks])
        for c in ws[ws.max_row]:
            c.font = Font(bold=True)
            c.fill = fill
        for ch in n["children"]:
            ws.append(["    " + ch["branch"], ch["name"], ch["service"]] + [ch[k] for k in ks])
            ws.row_dimensions[ws.max_row].outline_level = 1
            ws.row_dimensions[ws.max_row].hidden = True
    ws.append([T("TỔNG CỘNG"), "", ""] + [grand[k] for k in ks])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    ws.sheet_properties.outlinePr.summaryBelow = False
    for row in ws.iter_rows(min_row=4):
        for c in row:
            if isinstance(c.value, float):
                c.number_format = "#,##0.00"
    for col, w in zip("ABCDEFGH", (22, 34, 10, 16, 18, 16, 16, 16)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"CongNo_ERP_{service}_{d1}_{d2}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ------------------------------------------------------------------ Số dư đầu kỳ từ Excel
@app.post("/chi-nhanh/nap-so-du")
def import_openings():
    fs = request.files.get("file")
    if not fs or not fs.filename:
        flash("Chưa chọn file", "err")
        return redirect(url_for("branches"))
    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(fs.filename)[1].lower()) as t:
        fs.save(t.name)
        path = t.name
    try:
        with db.connect() as con:
            ok, errs = importers.import_openings(con, path)
    except Exception as e:  # noqa: BLE001
        flash(f"Lỗi đọc file: {e}", "err")
        return redirect(url_for("branches"))
    finally:
        _rm(path)
    flash(f"Đã nạp {ok} dòng số dư đầu kỳ.", "ok")
    for e in errs[:30]:
        flash(e, "err")
    return redirect(url_for("branches"))


@app.get("/chi-nhanh/mau-so-du")
def openings_template():
    """File mẫu số dư đầu kỳ, điền sẵn mọi chi nhánh x dịch vụ."""
    with db.connect() as con:
        brs = con.execute("SELECT b.code, b.name, b.erp_code FROM branches b WHERE active=1 AND code<>? ORDER BY code",
                          (db.UNMAPPED,)).fetchall()
        cur = {(o["service"], o["branch_code"]): o for o in con.execute("SELECT * FROM openings")}
    data = []
    for svc in db.SERVICES:
        for b in brs:
            o = cur.get((svc, b["code"]))
            data.append([svc, b["code"], b["name"], b["erp_code"] or "", o["as_of"] if o else "",
                         o["amount"] if o else None])
    return xlsx("Mau_SoDuDauKy.xlsx", "SỐ DƯ CÔNG NỢ ĐẦU KỲ (điền cột Ngày yyyy-mm-dd hoặc dd/mm/yyyy và Số dư; dòng trống số dư được bỏ qua)",
                ["Dịch vụ", "Mã chi nhánh", "Tên chi nhánh", "Mã ERP", "Ngày chốt", "Số dư"], data)


# ------------------------------------------------------------------ Báo cáo
def period_from_args(a):
    kind = a.get("kind", "ngay")
    if kind == "thang":
        m = a.get("month") or date.today().strftime("%Y-%m")
        y, mo = map(int, m.split("-"))
        return kind, f"{m}-01", f"{m}-{calendar.monthrange(y, mo)[1]:02d}"
    if kind == "ky":
        return kind, a.get("d1") or date.today().replace(day=1).isoformat(), a.get("d2") or today()
    day = a.get("day") or (date.today() - timedelta(days=1)).isoformat()
    return kind, day, day


@app.route("/bao-cao")
def report():
    service = request.args.get("service", "BCCS")
    kind, d1, d2 = period_from_args(request.args)
    with db.connect() as con:
        rows, tot = ledger.summary(con, service, d1, d2)
        staff = (ledger.staff_breakdown(con, service, d1, d2, rows) if service == "PAYMENT"
                 else ledger.bccs_staff_revenue(con, d1, d2, rows))
    if request.args.get("xlsx"):
        head = ["Mã CN", "Chi nhánh", "Mã ERP", "Dư nợ đầu kỳ", "Doanh thu", "Đã nộp", "Dư nợ cuối kỳ"]
        if service == "BCCS":
            head.append("Nợ quá hạn")
        head += [b[0] for b in ledger.AGING_BUCKETS] + ["Ngày nợ cũ nhất", "Số ngày"]
        data = []
        for r in rows + [dict(tot, branch="", name="TỔNG CỘNG", oldest="", oldest_days="")]:
            line = [r["branch"], r["name"], r.get("erp", ""), r["opening"], r["rev"], r["dep"], r["closing"]]
            if service == "BCCS":
                line.append(r["overdue"])
            data.append(line + list(r["aging"]) + [r["oldest"], r["oldest_days"]])
        return xlsx(f"CongNo_{service}_{d1}_{d2}.xlsx", f"CÔNG NỢ {service} {d1} → {d2}", head, data)
    return render_template("report.html", service=service, kind=kind, d1=d1, d2=d2, rows=rows, tot=tot, staff=staff,
                           args=request.args)


@app.route("/so-chi-tiet")
def ledger_view():
    service = request.args.get("service", "BCCS")
    branch = request.args.get("branch", "")
    d1 = request.args.get("d1") or date.today().replace(day=1).isoformat()
    d2 = request.args.get("d2") or today()
    with db.connect() as con:
        brs = con.execute("SELECT * FROM branches ORDER BY active DESC, code").fetchall()
        opening, lines, deps = ledger.statement(con, service, branch, d1, d2) if branch else (0, [], [])
    if request.args.get("xlsx") and branch:
        data = [["", "Số dư đầu kỳ", "", opening]] + [[l["date"], l["rev"], l["dep"], l["balance"]] for l in lines]
        return xlsx(f"SoChiTiet_{service}_{branch}_{d1}_{d2}.xlsx",
                    f"SỔ CHI TIẾT CÔNG NỢ {service} - {branch} - {d1} → {d2}",
                    ["Ngày", "Doanh thu (Nợ)", "Nộp tiền (Có)", "Số dư"], data)
    return render_template("statement.html", service=service, branch=branch, d1=d1, d2=d2, brs=brs,
                           opening=opening, lines=lines, deps=deps)


@app.route("/cuoc-ton")
def payment_open():
    """Công nợ Payment chi tiết từng hóa đơn: lọc theo chi nhánh, nhân viên gạch nợ, khách hàng."""
    branch = request.args.get("branch", "")
    staff = request.args.get("staff", "")
    q = request.args.get("q", "").strip().lower()
    asof = request.args.get("asof") or today()
    show_paid = bool(request.args.get("paid"))
    with db.connect() as con:
        brs = con.execute("SELECT * FROM branches ORDER BY active DESC, code").fetchall()
        rows, info = ledger.payment_alloc(con, branch, asof) if branch else ([], {})
        staffs = sorted({(r["staff_code"], r["staff_name"] or "") for r in rows})
    if staff:
        rows = [r for r in rows if r["staff_code"] == staff]
    if q:
        rows = [r for r in rows if q in " ".join(str(r[k] or "") for k in ("contract", "subscriber", "customer",
                                                                           "invoice_no", "address")).lower()]
    month = request.args.get("month", "")                 # lọc theo tháng gạch nợ (YYYY-MM)
    d1, d2 = request.args.get("d1", ""), request.args.get("d2", "")
    if month:
        d1, d2 = month + "-01", month + "-31"
    if d1:
        rows = [r for r in rows if r["pay_date"] >= d1]
    if d2:
        rows = [r for r in rows if r["pay_date"] <= d2]
    if not show_paid:
        rows = [r for r in rows if r["left"] > 0.005]
    view = request.args.get("view", "detail")             # detail | staff | month
    def group(keyf, label):
        g = {}
        for r in rows:
            k = keyf(r)
            x = g.setdefault(k, {"key": k, "name": label(r), "n": 0, "amount": 0.0, "paid": 0.0, "left": 0.0,
                                 "n_part": 0, "n_none": 0, "oldest": r["pay_date"], "days": r["days"]})
            x["n"] += 1
            x["amount"] += r["amount"]
            x["paid"] += r["paid"]
            x["left"] += r["left"]
            if r["left"] > 0.005:
                x["n_part" if r["paid"] > 0.005 else "n_none"] += 1
            if r["pay_date"] < x["oldest"]:
                x["oldest"], x["days"] = r["pay_date"], r["days"]
        return list(g.values())
    summ = []
    if view == "staff":
        summ = sorted(group(lambda r: r["staff_code"], lambda r: r["staff_name"] or ""), key=lambda x: -x["left"])
    elif view == "month":
        summ = sorted(group(lambda r: r["pay_date"][:7], lambda r: ""), key=lambda x: x["key"])
    if request.args.get("xlsx") and branch and view in ("staff", "month"):
        head = ["NV gạch nợ" if view == "staff" else "Tháng gạch nợ", "Tên NV" if view == "staff" else "",
                "Số HĐ", "Giá trị HĐ", "Đã CK", "Còn nợ", "HĐ gạch 1 phần", "HĐ chưa CK", "Nợ cũ nhất từ", "Số ngày"]
        return xlsx(f"CongNoPayment_{'TheoNV' if view == 'staff' else 'TheoThang'}_{branch}_{asof}.xlsx",
                    f"CÔNG NỢ PAYMENT {'THEO NHÂN VIÊN' if view == 'staff' else 'THEO THÁNG'} - {branch} - {d1 or '...'} → {d2 or asof}",
                    head, [[x["key"], x["name"], x["n"], x["amount"], x["paid"], x["left"], x["n_part"], x["n_none"],
                            x["oldest"], x["days"]] for x in summ])
    if request.args.get("xlsx") and branch:
        data = [[r["pay_date"], r["days"], r["staff_code"], r["staff_name"], r["contract"], r["subscriber"],
                 r["customer"], r["address"], r["service"], r["invoice_no"], r["amount"], r["paid"], r["left"],
                 r["how"]] for r in rows]
        return xlsx(f"CongNoPayment_HoaDon_{branch}_{asof}.xlsx", f"CÔNG NỢ PAYMENT THEO HÓA ĐƠN - {branch} - {asof}",
                    ["Ngày gạch nợ", "Số ngày", "NV gạch nợ", "Tên NV", "Hợp đồng", "Mã KH", "Tên KH", "Địa chỉ",
                     "Dịch vụ", "Số HĐ", "Số tiền", "Đã CK", "Còn nợ", "Ghi nhận"], data)
    with db.connect() as con:
        pdeps = payment_deposits(con, branch) if branch else []
    return render_template("payment_open.html", view=view, summ=summ, month=month, d1=d1 if not month else "", d2=d2 if not month else "",
                           pdeps=pdeps, branch=branch, staff=staff, q=q, asof=asof, show_paid=show_paid,
                           brs=brs, rows=rows, info=info, staffs=staffs, today=today(),
                           total=sum(r["left"] for r in rows))


def payment_deposits(con, branch):
    """Khoản nộp PAYMENT của chi nhánh còn số dư chưa gắn hóa đơn (để phân bổ cho nhiều hóa đơn)."""
    rows = con.execute(
        "SELECT d.*, d.amount - COALESCE((SELECT SUM(m.amount) FROM pay_match m WHERE m.deposit_id=d.id),0) remain "
        "FROM deposits d WHERE d.service='PAYMENT' AND d.branch_code=? ORDER BY d.dep_date DESC, d.id DESC", (branch,)).fetchall()
    return [dict(r) for r in rows if r["remain"] > 0.005]


def _alloc_deposit(con, dep, inv_nos, keep_order=True):
    """Phân bổ khoản nộp PAYMENT `dep` cho các hóa đơn theo thứ tự chọn đến khi hết tiền. Trả về (số HĐ, tiền dùng, còn dư, HĐ cuối trả 1 phần)."""
    con.execute("UPDATE deposits SET reserved=1 WHERE id=?", (dep["id"],))
    rows, _ = ledger.payment_alloc(con, dep["branch_code"], max(dep["dep_date"], today()))
    left = {r["invoice_no"]: r for r in rows if r["left"] > 0.005}
    pick = [left[i] for i in inv_nos if i in left]
    if not keep_order:
        pick.sort(key=lambda r: (r["pay_date"], r["id"]))
    remain, n, used, partial = dep["remain"], 0, 0.0, False
    for r in pick:
        if remain <= 0.005:
            break
        x = round(min(remain, r["left"]), 2)
        partial = x < r["left"] - 0.005
        con.execute("INSERT INTO pay_match(invoice_no,deposit_id,amount,mode) VALUES(?,?,?,'alloc') "
                    "ON CONFLICT(invoice_no,deposit_id) DO UPDATE SET amount=amount+excluded.amount",
                    (r["invoice_no"], dep["id"], x))
        remain -= x
        used += x
        n += 1
    return n, used, remain, partial, len(pick) - n


def _dep_state(con, dep_id):
    d = con.execute("SELECT d.*, d.amount - COALESCE((SELECT SUM(m.amount) FROM pay_match m WHERE m.deposit_id=d.id),0) remain "
                    "FROM deposits d WHERE d.id=? AND d.service='PAYMENT'", (dep_id,)).fetchone()
    if not d:
        return None
    d = dict(d)
    rows, _ = ledger.payment_alloc(con, d["branch_code"], max(d["dep_date"], today()))
    inv = [{k: r[k] for k in ("invoice_no", "pay_date", "contract", "subscriber", "customer", "staff_code", "service",
                              "address", "amount", "left")}
           for r in rows if r["left"] > 0.005]             # HĐ đã trả hết: không cho chọn lại
    done = [dict(r) for r in con.execute(
        "SELECT m.invoice_no, m.amount, p.customer, p.contract, p.pay_date, p.amount inv_amount FROM pay_match m "
        "LEFT JOIN payment_rev p ON p.invoice_no=m.invoice_no WHERE m.deposit_id=? ORDER BY p.pay_date", (dep_id,))]
    return {"dep": d, "invoices": inv, "done": done}


@app.get("/api/pay-dep/<int:dep_id>")
def api_pay_dep(dep_id):
    with db.connect() as con:
        st = _dep_state(con, dep_id)
    return st or ({"error": "Không tìm thấy khoản nộp PAYMENT"}, 404)


@app.post("/api/pay-dep/<int:dep_id>")
def api_pay_dep_alloc(dep_id):
    """Phân bổ khoản nộp cho các HĐ người dùng chọn (theo thứ tự chọn)."""
    inv_nos = request.get_json(force=True).get("invoices") or []
    with db.connect() as con:
        st = _dep_state(con, dep_id)
        if not st:
            return {"error": "Không tìm thấy khoản nộp PAYMENT"}, 404
        if st["dep"]["remain"] <= 0.005:
            return {"error": "Khoản nộp đã dùng hết", **st}
        n, used, remain, partial, skipped = _alloc_deposit(con, st["dep"], inv_nos)
        st = _dep_state(con, dep_id)
    return {"msg": f"Đã gạch {used:,.2f} → {n} hóa đơn" + (" (hóa đơn cuối trả 1 phần)" if partial else "")
            + (f"; {skipped} hóa đơn chưa trả vì hết tiền" if skipped else "")
            + (f"; còn dư {remain:,.2f}" if remain > 0.005 else "; khoản nộp đã dùng hết"), **st}


@app.post("/api/pay-dep/<int:dep_id>/note")
def api_pay_dep_note(dep_id):
    """Ghi chú phần tiền chưa gạch của khoản nộp Payment (vd: khách chưa nghiệm thu HĐ nào)."""
    note = (request.get_json(force=True).get("note") or "").strip()
    with db.connect() as con:
        con.execute("UPDATE deposits SET pend_note=? WHERE id=?", (note or None, dep_id))
        st = _dep_state(con, dep_id)
    return {"msg": "Đã lưu ghi chú", **st}


@app.delete("/api/pay-dep/<int:dep_id>/<path:inv>")
def api_pay_dep_unalloc(dep_id, inv):
    with db.connect() as con:
        con.execute("DELETE FROM pay_match WHERE deposit_id=? AND invoice_no=? AND mode='alloc'", (dep_id, inv))
        st = _dep_state(con, dep_id)
    return {"msg": "Đã bỏ gạch hóa đơn", **st}


@app.post("/cuoc-ton/ck")
def payment_mark():
    """Ghi nhận khách chuyển khoản cho các hóa đơn được tích.
    - Chọn 1 khoản nộp PAYMENT có sẵn: phân bổ lần lượt cho các HĐ (cũ trước) đến khi hết tiền; HĐ cuối có thể trả 1 phần,
      tiền còn thừa giữ lại trên khoản nộp để phân bổ tiếp.
    - Không chọn: tạo khoản nộp mới đúng bằng tổng số còn nợ của các HĐ."""
    f = request.form
    inv_nos = f.getlist("inv")
    back = f.get("back") or url_for("payment_open")
    if not inv_nos:
        flash("Chưa tích hóa đơn nào", "err")
        return redirect(back)
    with db.connect() as con:
        dep = None
        if f.get("dep_id"):
            dep = next((x for x in payment_deposits(con, f["branch"]) if str(x["id"]) == f["dep_id"]), None)
            if not dep:
                flash("Khoản nộp đã chọn không còn số dư", "err")
                return redirect(back)
        if dep:
            n, used, remain, partial, skipped = _alloc_deposit(con, dep, inv_nos, keep_order=False)
            if not n:
                flash("Các hóa đơn đã chọn không còn nợ", "err")
                return redirect(back)
            flash(f"Đã phân bổ {used:,.2f} từ khoản nộp {dep['dep_date']} {dep['bank']} cho {n} hóa đơn"
                  + (" (hóa đơn cuối mới trả 1 phần)" if partial else "")
                  + (f"; {skipped} hóa đơn chưa được trả vì hết tiền" if skipped else "")
                  + (f"; khoản nộp còn dư {remain:,.2f}" if remain > 0.005 else "; khoản nộp đã dùng hết"), "ok")
            return redirect(back)
        asof = f["dep_date"]
        rows, _ = ledger.payment_alloc(con, f["branch"], max(asof, today()))
        left = {r["invoice_no"]: r for r in rows if r["left"] > 0.005}
        pick = sorted([left[i] for i in inv_nos if i in left], key=lambda r: (r["pay_date"], r["id"]))
        if not pick:
            flash("Các hóa đơn đã chọn không còn nợ", "err")
            return redirect(back)

        amt = sum(r["left"] for r in pick)
        note = (f.get("note") or "").strip()
        note = (note + " | " if note else "") + f"CK {len(pick)} HĐ: " + ", ".join(
            (r["customer"] or r["contract"])[:25] for r in pick[:5]) + ("…" if len(pick) > 5 else "")
        cur = con.execute("INSERT INTO deposits(dep_date,branch_code,amount,bank,service,note) VALUES(?,?,?,?,'PAYMENT',?)",
                          (f["dep_date"], f["branch"], amt, f["bank"], note))
        for r in pick:
            con.execute("INSERT INTO pay_match(invoice_no,deposit_id,amount,mode) VALUES(?,?,?,'new')",
                        (r["invoice_no"], cur.lastrowid, r["left"]))
    flash(f"Đã ghi nhận khách chuyển khoản {amt:,.2f} cho {len(pick)} hóa đơn", "ok")
    return redirect(back)


@app.post("/cuoc-ton/bo-ck")
def payment_unmark():
    """Bỏ ghi nhận CK của 1 hóa đơn. Khoản nộp tạo khi ghi nhận: trừ lại số tiền; khoản nộp có sẵn: trả lại số dư để phân bổ."""
    inv = request.form["inv"]
    with db.connect() as con:
        for m in con.execute("SELECT * FROM pay_match WHERE invoice_no=?", (inv,)).fetchall():
            con.execute("DELETE FROM pay_match WHERE invoice_no=? AND deposit_id=?", (inv, m["deposit_id"]))
            if m["mode"] == "new":
                con.execute("UPDATE deposits SET amount=amount-? WHERE id=?", (m["amount"], m["deposit_id"]))
                con.execute("DELETE FROM deposits WHERE id=? AND amount<=0.005", (m["deposit_id"],))
    flash("Đã bỏ ghi nhận chuyển khoản của hóa đơn", "ok")
    return redirect(request.form.get("back") or url_for("payment_open"))


# ------------------------------------------------------------------ Phiếu nhắc nộp tiền (ảnh gửi trung tâm)
def _remind_args():
    a = request.args
    kind = a.get("kind", "BCCS")
    yday = (date.today() - timedelta(days=1)).isoformat()
    if kind == "PAYMENT":
        d1 = a.get("d1") or date.today().replace(day=1).isoformat()
        d2 = a.get("d2") or today()
    else:
        d1 = a.get("d1") or a.get("day") or yday          # mặc định ngày N-1
        d2 = a.get("d2") or a.get("day") or d1
    if d1 > d2:
        d1, d2 = d2, d1
    return kind, d1, d2, a.get("unit", "") or None, a.get("op") == "1"


def _units_param():
    """Danh sách đơn vị được chọn để xuất (?units=BC19,VTL_Branch_0001); trống = tất cả."""
    u = request.args.get("units", "").strip()
    return [x for x in u.split(",") if x] if u else None


def _remind_cards(con, kind, d1, d2, unit, op):
    import remind
    if kind == "PAYMENT":
        return remind.build_payment(con, d1, d2, unit, op), remind.png_payment, remind.text_payment
    return remind.build(con, d1, d2, unit, op), remind.png, remind.text


@app.route("/nhac-no")
def remind_view():
    import msgs
    kind, d1, d2, unit, op = _remind_args()
    with db.connect() as con:
        units = ledger.erp_options(con)
        cards, _, ftxt = _remind_cards(con, kind, d1, d2, unit, op)
    view = request.args.get("view") or ("inv" if kind == "PAYMENT" else "period")
    for c in cards:
        c["text"] = ftxt(c, lang(), view) if kind == "BCCS" else ftxt(c, lang())
        c["wa"], c["mail"] = msgs.bccs(c, lang(), view) if kind == "BCCS" else msgs.payment(c, lang())
    return render_template("remind.html", cards=cards, d1=d1, d2=d2, unit=unit or "", units=units, kind=kind, op=op,
                           view=view,
                           qs=f"kind={kind}&d1={d1}&d2={d2}&op={'1' if op else '0'}")


@app.get("/nhac-no/png")
def remind_png():
    kind, d1, d2, unit, op = _remind_args()
    with db.connect() as con:
        cards, fpng, _ = _remind_cards(con, kind, d1, d2, unit, op)
    if not cards:
        return "not found", 404
    view = request.args.get("view") or ("inv" if kind == "PAYMENT" else "period")
    pages = fpng(cards[0], lang(), view)
    p = min(max(int(request.args.get("p", 1) or 1), 1), len(pages))
    resp = send_file(io.BytesIO(pages[p - 1]), mimetype="image/png", as_attachment=bool(request.args.get("dl")),
                     download_name=f"Nhac{kind}_{unit}_{d1}_{d2}" + (f"_trang{p}" if len(pages) > 1 else "") + ".png")
    resp.headers["X-Pages"] = str(len(pages))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/nhac-no/zip")
def remind_zip():
    import zipfile
    kind, d1, d2, unit, op = _remind_args()
    with db.connect() as con:
        cards, fpng, ftxt = _remind_cards(con, kind, d1, d2, unit, op)
    buf = io.BytesIO()
    sel = _units_param()
    if sel:
        cards = [c for c in cards if c["code"] in sel]
    view = request.args.get("view") or ("inv" if kind == "PAYMENT" else "period")
    with zipfile.ZipFile(buf, "w") as z:
        for c in cards:
            pages = fpng(c, lang(), view)
            for pi, pg in enumerate(pages, 1):
                z.writestr(f"Nhac{kind}_{c['code']}_{d1}_{d2}" + (f"_trang{pi}" if len(pages) > 1 else "") + ".png", pg)
            z.writestr(f"Nhac{kind}_{c['code']}_{d1}_{d2}.txt", ftxt(c, lang(), view) if kind == "BCCS" else ftxt(c, lang()))
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"Nhac{kind}_{d1}_{d2}.zip", mimetype="application/zip")


@app.get("/nhac-no/xlsx")
def remind_xlsx():
    """File Excel để đôn đốc: tổng hợp theo đơn vị + chi tiết (HĐ Payment / ngày bán BCCS chưa nộp, doanh thu NV)."""
    import remind
    kind, d1, d2, unit, op = _remind_args()
    with db.connect() as con:
        cards, _, _ = _remind_cards(con, kind, d1, d2, unit, op)
    sel = _units_param()
    if sel:
        cards = [c for c in cards if c["code"] in sel]
    if request.args.get("summary"):              # chỉ sheet tổng hợp
        for c in cards:
            c["_summary_only"] = True
    tag = "_".join(sel) if sel and len(sel) <= 3 else ("TongHop" if not sel else f"{len(sel)}DV")
    return send_file(remind.xlsx_export(cards, kind, lang(), summary_only=bool(request.args.get("summary"))), as_attachment=True,
                     download_name=f"NhacNo_{kind}_{tag}_{d1}_{d2}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ------------------------------------------------------------------ Báo cáo HĐ Payment gạch 1 phần / chưa gạch
@app.route("/hd-chua-gach")
def unpaid_invoices():
    a = request.args
    asof = a.get("asof") or today()
    status = a.get("status", "all")             # all | part | none
    unit = a.get("unit", "")
    with db.connect() as con:
        units = ledger.erp_options(con)
        expr = ledger.branch_expr("PAYMENT", "r")
        brs = [r[0] for r in con.execute(f"SELECT DISTINCT {expr} FROM payment_rev r WHERE pay_date<=?", (asof,))]
        if unit:
            u = next((x for x in units if x["code"] == unit), None)
            brs = [b for b in brs if (u and b in u["branches"]) or b == unit]
        emap = {b: u for u in units for b in u["branches"]}
        rows = []
        for br in brs:
            inv, _ = ledger.payment_alloc(con, br, asof)
            for r in inv:
                if r["left"] <= 0.005:
                    continue
                st = "part" if r["paid"] > 0.005 else "none"
                if status != "all" and st != status:
                    continue
                u = emap.get(br)
                rows.append({**r, "st": st, "branch": br, "erp": u["code"] if u else br, "ename": u["name"] if u else br})
    d1, d2, q = a.get("d1", ""), a.get("d2", ""), a.get("q", "").strip().lower()
    staff = a.get("staff", "")
    staffs = sorted({r["staff_code"] for r in rows})
    if d1:
        rows = [r for r in rows if r["pay_date"] >= d1]
    if d2:
        rows = [r for r in rows if r["pay_date"] <= d2]
    if staff:
        rows = [r for r in rows if r["staff_code"] == staff]
    if q:
        rows = [r for r in rows if q in " ".join(str(r.get(k) or "") for k in
                ("subscriber", "customer", "contract", "invoice_no", "address")).lower()]
    rows.sort(key=lambda r: (r["erp"], r["pay_date"], r["id"]))
    summ = {}
    for r in rows:
        s = summ.setdefault(r["erp"], {"erp": r["erp"], "name": r["ename"], "n_part": 0, "part_left": 0.0, "part_paid": 0.0,
                                        "n_none": 0, "none_left": 0.0})
        if r["st"] == "part":
            s["n_part"] += 1
            s["part_left"] += r["left"]
            s["part_paid"] += r["paid"]
        else:
            s["n_none"] += 1
            s["none_left"] += r["left"]
    summ = sorted(summ.values(), key=lambda s: -(s["part_left"] + s["none_left"]))
    if a.get("xlsx"):
        data = [[r["erp"], r["branch"], r["pay_date"], r["days"], r["subscriber"], r["customer"], r["contract"], r["service"],
                 r["staff_code"], r["invoice_no"], r["amount"], r["paid"], r["left"],
                 "Gạch 1 phần" if r["st"] == "part" else "Chưa gạch", r["how"]] for r in rows]
        return xlsx(f"HD_Payment_ChuaGach_{asof}.xlsx", f"HÓA ĐƠN PAYMENT GẠCH 1 PHẦN / CHƯA GẠCH ĐẾN {asof}",
                    ["Mã ERP", "Chi nhánh", "Ngày gạch nợ", "Số ngày", "Tài khoản (Mã KH)", "Khách hàng", "Hợp đồng", "DV",
                     "NV gạch nợ", "Số HĐ", "Giá trị HĐ", "Đã CK", "Còn nợ", "Trạng thái", "Ghi nhận"], data)
    return render_template("unpaid_inv.html", rows=rows[:3000], n=len(rows), summ=summ, units=units, staffs=staffs, args=a,
                           asof=asof, status=status, unit=unit,
                           tot={"part": sum(r["left"] for r in rows if r["st"] == "part"),
                                "none": sum(r["left"] for r in rows if r["st"] == "none"),
                                "n_part": sum(1 for r in rows if r["st"] == "part"),
                                "n_none": sum(1 for r in rows if r["st"] == "none")})


# ------------------------------------------------------------------ Kiểm tra nộp tiền hôm nay (BCCS)
@app.route("/nop-hom-nay")
def today_view():
    day = request.args.get("day") or today()
    with db.connect() as con:
        rows, info = ledger.today_check(con, day)
    if request.args.get("xlsx"):
        data = [[r["code"], r["name"], ", ".join(r["days"]), r["need"], r["on_time"], r["paid"], r["left"],
                 r["status"], r["old_left"]] for r in rows]
        return xlsx(f"NopHomNay_{day}.xlsx", f"KIỂM TRA NỘP TIỀN BCCS NGÀY {day}",
                    ["Mã ERP", "Đơn vị", "Doanh thu các ngày bán", "Phải nộp hôm nay", "Đã nộp đúng giờ",
                     "Đã nộp", "Còn thiếu", "Trạng thái", "Nợ cũ quá hạn"], data)
    return render_template("today.html", rows=rows, info=info, day=day)


# ------------------------------------------------------------------ Tuân thủ nộp tiền BCCS
@app.route("/tuan-thu")
def compliance():
    d1 = request.args.get("d1") or date.today().replace(day=1).isoformat()
    d2 = request.args.get("d2") or (date.today() - timedelta(days=1)).isoformat()
    with db.connect() as con:
        rows = ledger.compliance(con, d1, d2)
        hol = ledger.holidays(con)
    if request.args.get("xlsx"):
        data = [[r["erp"], r["branch"], r["name"], r["n"], r["n_ok"], r["n_late"], r["n_over"],
                 round(r["rate"], 1) if r["rate"] is not None else "", round(r["rate_amt"], 1) if r["rate_amt"] is not None else "",
                 r["revenue"], r["late_amt"], r["overdue_now"], r["max_late"]] for r in rows]
        data.append([])
        data += [[r["erp"], r["branch"], x["day"], x["due"], x["amount"], x["paid_by_due"], x["status"],
                  x["full_date"] or "", x["late_days"] or "", x["left"]] for r in rows for x in r["days"]]
        return xlsx(f"TuanThu_BCCS_{d1}_{d2}.xlsx", f"TUÂN THỦ NỘP DOANH THU BCCS {d1} → {d2}",
                    ["Mã ERP", "Mã CN", "Chi nhánh", "Số ngày bán", "Đúng hạn", "Nộp trễ", "Quá hạn chưa nộp",
                     "Tỷ lệ đúng hạn (ngày) %", "Tỷ lệ đúng hạn (tiền) %", "Doanh thu", "Tiền nộp trễ/thiếu",
                     "Đang quá hạn", "Trễ tối đa (ngày)"], data)
    alldays = []
    x = date.fromisoformat(d1)
    while x <= date.fromisoformat(d2):
        alldays.append(x.isoformat())
        x += timedelta(days=1)
    return render_template("compliance.html", rows=rows, d1=d1, d2=d2, alldays=alldays, hol=hol)


@app.route("/ngay-le", methods=["GET", "POST"])
def holidays_view():
    with db.connect() as con:
        if request.method == "POST":
            f = request.form
            if f.get("action") == "cutoff":
                tm, err = _parse_time(f.get("cutoff"))
                if tm:
                    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('cutoff',?)", (tm,))
                flash(err or f"Mốc giờ nộp: {tm}", "err" if err else "ok")
                return redirect(url_for("holidays_view"))
            if f.get("action") == "alloc":
                con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('alloc_mode',?)",
                            ("fifo" if f.get("mode") == "fifo" else "due",))
                flash("Đã lưu cách trừ tiền nộp", "ok")
                return redirect(url_for("holidays_view", month=f.get("month")))
            if f.get("action") == "offdays":
                con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('off_weekdays',?)",
                            (",".join(sorted(f.getlist("off"))),))
                flash("Đã lưu ngày nghỉ trong tuần", "ok")
                return redirect(url_for("holidays_view", month=f.get("month")))
            if f.get("action") == "toggle":
                if con.execute("SELECT 1 FROM holidays WHERE day=?", (f["day"],)).fetchone():
                    con.execute("DELETE FROM holidays WHERE day=?", (f["day"],))
                else:
                    con.execute("INSERT INTO holidays(day,name) VALUES(?,?)", (f["day"], f.get("name", "").strip()))
                return redirect(url_for("holidays_view", month=f.get("month")))
            if f.get("action") == "del":
                con.execute("DELETE FROM holidays WHERE day=?", (f["day"],))
            else:
                for line in (f.get("days") or "").splitlines():
                    parts = line.replace(";", "\t").replace(",", "\t").split("\t")
                    if not parts[0].strip():
                        continue
                    try:
                        dd = importers._to_date(parts[0].strip())
                    except ValueError:
                        flash(f"Ngày không hợp lệ: {parts[0]}", "err")
                        continue
                    con.execute("INSERT OR REPLACE INTO holidays(day,name) VALUES(?,?)",
                                (dd, (parts[1] if len(parts) > 1 else f.get("name", "")).strip()))
                flash("Đã lưu ngày lễ", "ok")
            return redirect(url_for("holidays_view"))
        rows = con.execute("SELECT * FROM holidays ORDER BY day DESC").fetchall()
        cutoff = (con.execute("SELECT value FROM settings WHERE key='cutoff'").fetchone() or ["10:00"])[0]
        cal = ledger.holidays(con)
    month = request.args.get("month") or date.today().strftime("%Y-%m")
    y, mo = map(int, month.split("-"))
    first = date(y, mo, 1)
    weeks, x = [], first - timedelta(days=first.weekday())
    while x.month == mo or x < first or len(weeks) == 0 or (weeks and len(weeks[-1]) < 7):
        if not weeks or len(weeks[-1]) == 7:
            if x.month != mo and x > first:
                break
            weeks.append([])
        weeks[-1].append(x.isoformat())
        x += timedelta(days=1)
    prev_m = (first - timedelta(days=1)).strftime("%Y-%m")
    next_m = (first + timedelta(days=32)).strftime("%Y-%m")
    names = {r["day"]: r["name"] for r in rows}
    dues = {}
    x = date.fromisoformat(weeks[0][0]) - timedelta(days=10)      # gồm cả ngày bán cuối tháng trước
    while x.isoformat() <= weeks[-1][-1]:
        dues.setdefault(ledger.bccs_due(x.isoformat(), cal), []).append(x.isoformat())
        x += timedelta(days=1)
    # ngày làm việc phải nộp gộp nhiều ngày bán (sau cuối tuần / lễ)
    multi = {k: v for k, v in dues.items() if len(v) > 1}
    with db.connect() as con:
        amode = ledger.alloc_mode(con)
    return render_template("holidays.html", amode=amode, rows=rows, cutoff=cutoff, weeks=weeks, month=month, mo=mo, cal=cal,
                           names=names, prev_m=prev_m, next_m=next_m, off=cal.off,
                           multi={k: sorted(set(v)) for k, v in multi.items()})


# ------------------------------------------------------------------ Sao kê ngân hàng (chỉ đối chiếu)
@app.route("/sao-ke", methods=["GET", "POST"])
def statements():
    import bank
    results = []
    with db.connect() as con:
        if request.method == "POST":
            act = request.form.get("action")
            if act == "upload":
                for fs in request.files.getlist("file"):
                    if not fs or not fs.filename:
                        continue
                    try:
                        r = bank.import_statement(con, fs.read(), fs.filename)
                        results.append({"file": fs.filename, "ok": True, **r})
                        bank.auto_match(con)
                    except Exception as ex:  # noqa: BLE001
                        results.append({"file": fs.filename, "ok": False, "err": str(ex)})
            elif act == "account":
                f = request.form
                con.execute("UPDATE bank_accounts SET bank=?, purpose=?, name=? WHERE account_no=?",
                            (f["bank"], f["purpose"], f.get("name", "").strip(), f["account_no"]))
                bank.reclassify_account(con, f["account_no"])
                flash(f"Đã lưu TK {f['account_no']}", "ok")
                return redirect(url_for("statements"))
            elif act == "cls":
                for k, v in request.form.items():
                    if k.startswith("c__"):
                        tid = int(k[3:])
                        unit = request.form.get(f"b__{tid}") or None          # mã ERP
                        note = (request.form.get(f"n__{tid}") or "").strip() or None
                        br = ledger.resolve_unit(con, unit) if unit else None
                        con.execute("UPDATE bank_tx SET cls=?, cls_manual=CASE WHEN cls IS NOT ? THEN 1 ELSE cls_manual END, "
                                    "erp_code=?, branch_code=?, note=? WHERE id=?", (v, v, unit, br, note, tid))
                bank.auto_match(con)
                flash("Đã lưu phân loại", "ok")
                return redirect(request.full_path)
        accs = con.execute("SELECT a.*, COUNT(t.id) n, MIN(t.tx_date) dmin, MAX(t.tx_date) dmax, "
                           "SUM(CASE WHEN t.cls='CHO' THEN t.credit ELSE 0 END) cho FROM bank_accounts a "
                           "LEFT JOIN bank_tx t ON t.account_no=a.account_no GROUP BY a.account_no ORDER BY a.bank, a.account_no").fetchall()
        d1 = request.args.get("d1") or date.today().replace(day=1).isoformat()
        d2 = request.args.get("d2") or today()
        acc = request.args.get("acc", "")
        cls = request.args.get("cls", "")
        bank.auto_match(con)
        show_matched = bool(request.args.get("matched"))
        sql = ("SELECT t.*, a.bank, a.purpose, m.deposit_id m_dep, d.dep_date m_date, d.branch_code m_br, d.service m_svc "
               "FROM bank_tx t JOIN bank_accounts a ON a.account_no=t.account_no "
               "LEFT JOIN dep_match m ON m.tx_id=t.id LEFT JOIN deposits d ON d.id=m.deposit_id "
               "WHERE t.tx_date BETWEEN ? AND ?")
        args = [d1, d2]
        if acc:
            sql += " AND t.account_no=?"
            args.append(acc)
        if cls == "OUT":
            sql += " AND t.debit>0"
        elif cls:
            sql += " AND t.cls=?"
            args.append(cls)
        else:
            sql += " AND t.credit>0"
        n_matched = con.execute("SELECT COUNT(*) FROM (" + sql + ") WHERE m_dep IS NOT NULL", args).fetchone()[0]
        if not show_matched:          # mặc định ẩn giao dịch đã ghép với khoản nộp nhập tay
            sql += " AND m.deposit_id IS NULL"
        total = con.execute("SELECT COUNT(*), COALESCE(SUM(credit),0), COALESCE(SUM(debit),0) FROM (" + sql + ")", args).fetchone()
        try:
            ps = int(request.args.get("ps") or 100)
        except ValueError:
            ps = 100
        ps = ps if ps in (50, 100, 200, 0) else 100
        pages = max(1, -(-total[0] // ps)) if ps else 1
        try:
            pg = min(max(1, int(request.args.get("p") or 1)), pages)
        except ValueError:
            pg = 1
        lim = f" LIMIT {ps} OFFSET {(pg - 1) * ps}" if ps else ""
        txs = con.execute(sql + " ORDER BY t.tx_date DESC, t.id" + lim, args).fetchall()
        qs = {k: v for k, v in request.args.items() if k not in ("p",)}
        pager = {"pg": pg, "pages": pages, "ps": ps, "total": total[0], "credit": total[1], "debit": total[2],
                 "from": (pg - 1) * ps + 1 if total[0] else 0, "to": min(pg * ps, total[0]) if ps else total[0],
                 "url": lambda p: url_for("statements", **qs, p=p)}
        return render_template("statements.html", pager=pager, show_matched=show_matched, n_matched=n_matched, accs=accs, txs=txs, results=results, d1=d1, d2=d2, acc=acc, cls=cls,
                               CLS=bank.CLASSES, units=ledger.erp_options(con))


# ---------------------------------------------------------------- Doanh thu chưa lập hóa đơn
@app.route("/chua-lap-hd", methods=["GET", "POST"])
def uninv_view():
    import uninv
    with db.connect() as con:
        if request.method == "POST":
            fs = request.files.get("file")
            if not fs or not fs.filename:
                flash("Chưa chọn file", "err")
            else:
                with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(fs.filename)[1].lower()) as t:
                    fs.save(t.name)
                    path = t.name
                try:
                    r = uninv.import_file(con, path, fs.filename)
                    flash(f"Đã nạp {fs.filename}: kỳ {r['d1']} → {r['d2']}, {r['rows']} dòng, {r['staff']} nhân viên, "
                          f"tổng {r['total']:,.2f}", "ok")
                except Exception as ex:  # noqa: BLE001
                    flash(f"Lỗi nạp {fs.filename}: {ex}", "err")
                finally:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
            return redirect(url_for("uninv_view"))
        zero = bool(request.args.get("zero"))
        branch = request.args.get("branch", "")
        allr = uninv.rows(con, None, zero)
        summ = uninv.summary(allr)
        rs = [r for r in allr if r["br"] == branch] if branch else []
        sts = uninv.by_staff(rs)
        batches = con.execute("SELECT * FROM import_batches WHERE kind='CLHD' ORDER BY id DESC LIMIT 5").fetchall()
        period = (min(r["d1"] for r in allr), max(r["d2"] for r in allr)) if allr else None
    if request.args.get("xlsx"):
        data = [[r["br"] if r["br"] != db.UNMAPPED else "Chưa map", r["br_name"] or "", r["staff_code"], r["staff_name"], r["grp"],
                 r["product_code"], r["product_name"], r["qty"], r["price"], r["sub"], r["disc"], r["amount"], r["d1"], r["d2"]]
                for r in (rs if branch else allr)]
        return xlsx(f"ChuaLapHD_{branch or 'TatCa'}.xlsx", "DOANH THU CHƯA LẬP HÓA ĐƠN",
                    ["Chi nhánh", "Tên CN", "Mã NV", "Tên NV", "Loại", "Mã hàng", "Hàng hóa", "Số lượng", "Đơn giá",
                     "Tổng cộng", "Chiết khấu", "Giá trị", "Từ ngày", "Đến ngày"], data)
    return render_template("uninv.html", summ=summ, branch=branch, sts=sts, rs=rs, batches=batches,
                           period=period, zero=zero, UNMAPPED=db.UNMAPPED, total=sum(r["amount"] for r in allr))


@app.get("/chua-lap-hd/png")
def uninv_png():
    import uninv
    branch = request.args.get("branch", "")
    with db.connect() as con:
        pages = uninv.png(con, branch, lang())
    if not pages:
        return "not found", 404
    p = min(max(int(request.args.get("p", 1) or 1), 1), len(pages))
    resp = send_file(io.BytesIO(pages[p - 1]), mimetype="image/png", as_attachment=bool(request.args.get("dl")),
                     download_name=f"NhacLapHD_{branch}" + (f"_trang{p}" if len(pages) > 1 else "") + ".png")
    resp.headers["X-Pages"] = str(len(pages))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/chua-lap-hd/txt")
def uninv_txt():
    import uninv
    import msgs
    br, fmt = request.args.get("branch", ""), request.args.get("fmt", "")
    with db.connect() as con:
        if fmt in ("wa", "mail"):
            rs = uninv.rows(con, br)
            if not rs:
                return Response("", mimetype="text/plain")
            wa, mail = msgs.uninv(br, rs[0]["br_name"] or br, rs, lang())
            return Response(wa if fmt == "wa" else mail, mimetype="text/plain")
        return Response(uninv.text(con, br, lang()), mimetype="text/plain")


@app.get("/chua-lap-hd/zip")
def uninv_zip():
    import uninv
    import zipfile
    buf = io.BytesIO()
    with db.connect() as con, zipfile.ZipFile(buf, "w") as z:
        for b in uninv.summary(uninv.rows(con)):
            if b["br"] == db.UNMAPPED:
                continue
            pages = uninv.png(con, b["br"], lang())
            for i, pg in enumerate(pages, 1):
                z.writestr(f"NhacLapHD_{b['br']}" + (f"_trang{i}" if len(pages) > 1 else "") + ".png", pg)
            z.writestr(f"NhacLapHD_{b['br']}.txt", uninv.text(con, b["br"], lang()))
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name="NhacLapHoaDon.zip")


# ---------------------------------------------------------------- Đối chiếu import (chỉ đọc)
AUDIT_CACHE = {}


@app.route("/kiem-tra-import", methods=["GET", "POST"])
def audit_view():
    import audit
    import uuid
    res = err = None
    kind = request.form.get("kind") or request.args.get("kind") or "BCCS"
    if request.method == "POST":
        fs = request.files.get("file")
        if not fs or not fs.filename:
            err = "Chưa chọn file"
        else:
            raw = fs.read()
            path = None
            try:
                with db.connect() as con:
                    if kind == "SAOKE":
                        res = audit.statement(con, raw, fs.filename)
                    else:
                        with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(fs.filename)[1].lower()) as t:
                            t.write(raw)
                            path = t.name
                        res = audit.bccs(con, path) if kind == "BCCS" else audit.payment(con, path)
                res["filename"] = fs.filename
                tok = uuid.uuid4().hex[:12]
                AUDIT_CACHE.clear() if len(AUDIT_CACHE) > 20 else None
                AUDIT_CACHE[tok] = res
                res["token"] = tok
            except Exception as ex:  # noqa: BLE001
                err = f"Lỗi đọc file {fs.filename}: {ex}"
            finally:
                if path:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
    return render_template("audit.html", res=res, err=err, kind=kind, KIND=audit.KIND_VI)


@app.get("/kiem-tra-import/xlsx")
def audit_xlsx():
    import audit
    import openpyxl
    from openpyxl.styles import Font
    res = AUDIT_CACHE.get(request.args.get("t", ""))
    if not res:
        return redirect(url_for("audit_view"))
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    tr = (lambda s: s)
    if lang() == "en":
        import i18n
        tr = i18n.tr_cell
    for name, head, rows in audit.xlsx_rows(res):
        ws = wb.create_sheet(name[:31])
        ws.append([tr(h) for h in head])
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append([tr(v) if isinstance(v, str) else v for v in r])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"KiemTraImport_{res['kind']}_{res['d1']}_{res['d2']}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/lien-ket")
def api_link():
    import lienket
    with db.connect() as con:
        return {"v": request.args.get("v", ""), "sections": lienket.lookup(con, request.args.get("v", ""))}


@app.route("/doi-chieu")
def reconcile_view():
    import bank
    d1 = request.args.get("d1") or date.today().replace(day=1).isoformat()
    d2 = request.args.get("d2") or today()
    tol = int(request.args.get("tol", 3))
    with db.connect() as con:
        rc = bank.reconcile(con, d1, d2, tol)
    if request.args.get("xlsx"):
        data = [["Nhập tay - không có trên sao kê", d["dep_date"], d["bank"], d["branch_code"], d["service"], d["amount"], d["note"] or ""] for d in rc["unmatched_dep"]]
        data += [["Sao kê - chưa nhập tay", t["tx_date"], t["bank"], t["branch_code"] or "", t["account_no"], t["credit"], t["description"]] for t in rc["unmatched_tx"]]
        data += [["TK chuyên chi - chờ xác nhận", t["tx_date"], t["bank"], "", t["account_no"], t["credit"], t["description"]] for t in rc["pending"]]
        return xlsx(f"DoiChieu_SaoKe_{d1}_{d2}.xlsx", f"ĐỐI CHIẾU TIỀN NỘP NHẬP TAY VỚI SAO KÊ {d1} → {d2}",
                    ["Loại chênh lệch", "Ngày", "Ngân hàng", "Chi nhánh", "Dịch vụ / TK", "Số tiền", "Ghi chú / Diễn giải"], data)
    return render_template("reconcile.html", rc=rc, d1=d1, d2=d2, tol=tol)


def xlsx(fname, title, head, data):
    import openpyxl
    from openpyxl.styles import Font
    if lang() == "en":
        import i18n
        title, head = i18n.tr(title), [i18n.tr_cell(h) for h in head]
        data = [[i18n.tr_cell(c) for c in r] for r in data]
        fname = i18n.tr(fname)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    ws.append(head)
    for c in ws[3]:
        c.font = Font(bold=True)
    for r in data:
        ws.append(r)
    for row in ws.iter_rows(min_row=4):
        for c in row:
            if isinstance(c.value, float):
                c.number_format = "#,##0.00"
    for i, _ in enumerate(head, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = 16
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=fname,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


db.init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    if not os.environ.get("NO_BROWSER"):
        threading.Timer(1.5, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    print(f"CongNoCN dang chay: http://127.0.0.1:{port}  (dong cua so nay de tat)")
    print(f"Du lieu: {db.DB_PATH}")
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=port, debug=False)
