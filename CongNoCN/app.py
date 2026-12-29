"""Phần mềm theo dõi công nợ chi nhánh (BCCS & PAYMENT) - Flask + SQLite.

Chạy:  python app.py   rồi mở http://127.0.0.1:5000
"""
import calendar
import sys
import threading
import webbrowser
import io
import os
import re
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta

from flask import Flask, flash, g, session, redirect, render_template, request, send_file, url_for, Response

import chohd
import db
import importers
import ledger
import mang
import rasoat
import safety
import thugach

BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
app = Flask(__name__, template_folder=os.path.join(BASE, "templates"))
app.json.ensure_ascii = False      # để dịch được thông báo JSON
app.secret_key = os.environ.get("CONGNO_SECRET") or mang.secret()
app.config.update(SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_NAME="congnocn")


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
    import sqlite3
    import traceback
    if isinstance(e, sqlite3.IntegrityError) and "đã khóa sổ" in str(e):       # không phải lỗi phần mềm
        if request.path.startswith("/api/"):
            return {"ok": False, "error": str(e), "results": [{"ok": False, "error": str(e), "row": None}]}, 200
        flash(str(e), "err")
        return redirect(request.referrer or url_for("home"))
    traceback.print_exc()
    try:
        log = os.path.join(os.path.dirname(db.DB_PATH), "congnocn_error.log")
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"\n--- {datetime.now()} {request.method} {request.path}\n{traceback.format_exc()}")
    except OSError:
        pass
    if request.path.startswith("/api/"):
        return {"ok": False, "error": f"Lỗi: {e}", "results": [{"ok": False, "error": f"Lỗi: {e}", "row": None}]}, 200
    flash(f"Lỗi: {e} (chi tiết ghi trong congnocn_error.log)", "err")
    return redirect(request.referrer or url_for("home"))


def is_lan():
    """Yêu cầu đến từ máy khác (cổng mạng nội bộ), không phải cửa sổ trên máy chủ."""
    return bool(request.environ.get("congnocn.lan"))


def is_admin():
    return not is_lan() or (g.get("user") or {}).get("role") == "admin"


def lang():
    # lưu trong CSDL (bản desktop đổi cổng mỗi lần mở nên cookie không giữ được); mặc định tiếng Anh
    if is_lan() and session.get("lang"):           # máy khác vào: mỗi người chọn riêng
        return session["lang"]
    return "vi" if db.get_setting("lang", "en", main=True) == "vi" else "en"


@app.after_request
def translate_response(resp):
    """Chế độ English: dịch trang HTML / JSON trước khi gửi (giao diện gốc viết tiếng Việt)."""
    if lang() == "en" and resp.status_code < 400 and not resp.direct_passthrough and \
            (resp.mimetype in ("text/html", "application/json")):
        import i18n
        resp.set_data(i18n.tr(resp.get_data(as_text=True)))
    return resp


# ------------------------------------------------------------------ Nhật ký thao tác / sao lưu tự động
NO_LOG = {"rs_open", "rs_leave", "rs_catalog", "rs_detect", "rs_transfer", "login_view", "logout", "password_view", "net_view", "net_users", "connect_view", "remind_mark", "undo_op", "backup_view", "audit_view", "upload_detect"}      # không ghi dữ liệu kế toán
ACTIONS = {"rs_import": "Nạp file nhân viên theo dõi", "rs_delete": "Xóa file nhân viên theo dõi", "rs_fix": "Sửa theo sao kê", "rs_note": "Ghi kết quả rà soát",
           "api_deposit_save": "Lưu tiền nộp", "api_match_set": "Ghép / bỏ ghép sao kê", "api_deposit_delete": "Xóa khoản nộp",
           "deposits": "Lưu tiền nộp", "deposit_import": "Import tiền nộp từ file", "deposit_delete": "Xóa khoản nộp",
           "upload": "Nạp doanh thu", "upload_run": "Nạp file", "delete_batch": "Xóa lần nạp", "delete_range": "Xóa doanh thu theo khoảng ngày",
           "mapping": "Sửa mapping nhân viên", "branches": "Sửa chi nhánh / số dư đầu", "erp": "Sửa mapping ERP",
           "import_openings": "Nạp số dư đầu kỳ", "api_pay_dep_alloc": "Gạch hóa đơn", "api_pay_dep_note": "Ghi chú khoản nộp", "api_pay_dep_wait": "Account chờ HĐ",
           "api_pay_dep_unalloc": "Bỏ gạch hóa đơn", "payment_mark": "Ghi nhận chuyển khoản", "payment_unmark": "Bỏ ghi nhận chuyển khoản",
           "holidays_view": "Sửa lịch nghỉ / mốc giờ", "statements": "Sửa sao kê ngân hàng", "uninv_view": "Nạp file chưa lập HĐ",
           "pay_over_release": "Trả tiền từ hóa đơn hủy", "lock_view": "Khóa / mở sổ", "dup_save": "Ghi kết quả hóa đơn trùng"}
PRE_IMPORT = {"rs_import", "rs_delete", "upload", "upload_run", "deposit_import", "import_openings", "uninv_view", "delete_batch", "delete_range"}
PRE_DELETE = {"api_deposit_delete", "deposit_delete"}


def _touched(name):
    """Ô này có được sửa trên trang không (trang gửi danh sách ô đã sửa trong _chg)."""
    chg = request.form.get("_chg")
    return chg is None or name in chg.split("\n")


def note_op(text):
    """Mô tả thao tác đang làm để ghi vào nhật ký."""
    g.op_note = text


PUBLIC = {"logo", "static", "ping", "login_view", "set_lang"}
ADMIN_ONLY = {"rs_transfer", "backup_view", "backup_download", "lock_view", "net_users"}
GET_WRITES = {"rs_home", "rs_transfer", "statements", "deposits", "reconcile_view", "api_match_candidates"}      # trang xem nhưng có tự ghép sao kê
SLOW_READ = {"rs_detect", "upload_detect", "audit_view", "login_view", "net_view", "connect_view"}      # POST nhưng không ghi dữ liệu kế toán


@app.before_request
def gate():
    """Máy khác vào: bắt buộc đăng nhập + kiểm tra quyền. Sau đó xếp hàng thao tác ghi."""
    if not mang.same_origin(request.environ):
        return "forbidden", 403
    if session.get("book") == "rs" and os.path.exists(db.review_path()):
        g.book = "rs"
    if request.method in ("POST", "DELETE"):         # trang mở từ trước khi đổi sổ: không cho ghi nhầm sổ
        pb = request.headers.get("X-Book") or request.form.get("_book")
        if pb and pb != g.get("book", "main"):
            msg = "Bạn đã chuyển sang sổ khác ở cửa sổ khác. Tải lại trang rồi làm lại."
            if request.path.startswith("/api/"):
                return {"ok": False, "error": msg, "results": [{"ok": False, "error": msg, "row": None}]}, 409
            flash(msg, "err")
            return redirect(url_for("home"))
    if is_lan() and request.endpoint not in PUBLIC:
        g.user = mang.session_user(session.get("u"), session.get("sv"))
        api = request.path.startswith("/api/")
        if not g.user:
            if api:
                return {"ok": False, "error": "Phiên đăng nhập đã hết, hãy đăng nhập lại"}, 401
            return redirect(url_for("login_view"))
        if request.endpoint in ADMIN_ONLY and not is_admin():
            flash("Chỉ quản lý được dùng mục này", "err")
            return redirect(url_for("home"))
    if (request.method in ("POST", "DELETE") and request.endpoint not in SLOW_READ) or request.endpoint in GET_WRITES:
        if request.is_json:                  # đọc hết dữ liệu gửi lên trước, máy có mạng chậm không giữ hàng đợi
            request.get_data()
        else:
            request.form  # noqa: B018
        if not mang.WRITE.acquire(timeout=90):
            raise RuntimeError("Máy khác đang nạp dữ liệu, hãy thử lại sau ít phút")
        g.locked = True


@app.teardown_request
def ungate(_e=None):
    if g.pop("locked", False):
        mang.WRITE.release()


@app.before_request
def op_start():
    if request.endpoint in PUBLIC | {"connect_view", "news"}:
        return
    safety.daily_backup()
    if request.method not in ("POST", "DELETE") or request.endpoint in NO_LOG or not request.endpoint:
        return
    act = request.form.get("action", "") if request.form else ""
    big = request.endpoint in PRE_IMPORT or (request.endpoint == "statements" and act == "upload") or act.startswith("del_opening")
    small = request.endpoint in PRE_DELETE          # xóa lẻ: 1 bản / 10 phút là đủ (đã có hoàn tác)
    if small:
        last = max((b["ts"] for b in safety.list_backups()), default="")
        small = last < (datetime.now() - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
    if big or small:
        try:
            safety.backup("truoc")
        except Exception as e:  # noqa: BLE001 - sao lưu lỗi không chặn công việc, báo ở trang chủ
            db.set_setting("backup_err", f"Sao lưu trước khi import/xóa bị lỗi: {e}")
    with db.connect() as con:
        op = safety.begin_op(con, ACTIONS.get(request.endpoint, request.endpoint))
    g.op = op


@app.after_request
def op_finish(resp):
    op = g.pop("op", None)
    if op:
        with db.connect() as con:
            n = safety.end_op(con, op, g.get("op_note"))
            row = con.execute("SELECT action FROM oplog WHERE id=?", (op,)).fetchone()
        if n:
            text = row["action"]
            if lang() == "en":
                import i18n
                text = i18n.tr(text)
            if 300 <= resp.status_code < 400:
                session["undo"] = [op, text]           # hiện nút Hoàn tác ở trang kế tiếp
            else:
                from urllib.parse import quote
                resp.headers["X-Op"] = f"{op}|{quote(text)}"
    return resp


@app.get("/logo.png")
def logo():
    return send_file(os.path.join(BASE, "fonts", "telemor_logo.png"), mimetype="image/png", max_age=86400)


@app.get("/lang/<code>")
def set_lang(code):
    code = "vi" if code == "vi" else "en"
    if is_lan():
        session["lang"] = code
    else:
        db.set_setting("lang", code, main=True)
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
    undo_ = session.pop("undo", None) if request.method == "GET" else None
    shared = is_lan() or mang.host_status()["on"]
    return {"UNDO": undo_, "RS": db.in_review(), "LAN": is_lan(), "ADMIN": is_admin(), "USER": g.get("user"), "SHARED": shared,
            "OPV": _op_ver() if shared else 0, "PROXIED": bool(request.headers.get("X-CongNo-Client")), "LANG": lang(), "BANKS": db.BANKS, "SERVICES": db.SERVICES, "AGING": [b[0] for b in ledger.AGING_BUCKETS],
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
        batches = con.execute("SELECT * FROM import_batches ORDER BY id DESC LIMIT 5").fetchall()
        tree, grand = ledger.erp_tree(con, db.SERVICES, d1, d2)
        comp = ledger.compliance(con, d1, d2)
        tchk, _ = ledger.today_check(con, today())
        import viec
        todo = [x for x in viec.todo(con, tchk) if is_admin() or x["url"] not in ("/sao-luu", "/dung-chung")]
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
    return render_template("home.html", todo=todo, today_month=first.isoformat(), today_=today(),
                           prev_m1=prev_end.replace(day=1).isoformat(), prev_m2=prev_end.isoformat(), charts=charts, staff_pay=staff_pay, staff_bccs=staff_bccs, day=day, mode=mode, d1=d1, d2=d2, bccs=bccs, pay=pay, batches=batches,
                           tree=tree, grand=grand)


# ------------------------------------------------------------------ Nhập tiền
def _parse_amount(s):
    """Đọc số tiền kiểu Anh (1,234.50) hoặc kiểu Việt (1.234,50). Tiền USD chỉ có 2 số lẻ nên 1.250 = 1,250.00."""
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        return round(float(s), 2)
    t = str(s).strip().replace(" ", "").replace("\u00a0", "").replace("$", "").upper().replace("USD", "")
    neg = t.startswith("-")
    t = t[1:] if neg else t
    if re.fullmatch(r"\d+", t):
        v = float(t)
    elif re.fullmatch(r"\d*[.,]\d{1,2}", t):                                      # 1234.5 · 1234,50
        v = float(t.replace(",", "."))
    elif re.fullmatch(r"[1-9]\d{0,2}(?:,\d{3})+", t):                            # 1,250
        v = float(t.replace(",", ""))
    elif re.fullmatch(r"[1-9]\d{0,2}(?:\.\d{3})+", t):                            # 1.250 · 1.234.567
        v = float(t.replace(".", ""))
    elif re.fullmatch(r"\d{1,3}(?:,\d{3})+\.\d+|\d+\.\d+", t) and not re.search(r"\.\d\d0*[1-9]", t):   # 1,234.50 · 12.5000
        v = float(t.replace(",", ""))
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d{1,2}", t):                         # 1.234,50
        v = float(t.replace(".", "").replace(",", "."))
    else:
        raise ValueError(f"không đọc được số tiền '{s}'")
    return -v if neg else v


def _ambiguous(s):
    """'1.250': có người hiểu là 1,25 — cần báo rõ số app đã hiểu."""
    return isinstance(s, str) and bool(re.fullmatch(r"-?[1-9]\d{0,2}\.\d{3}", s.strip()))


def _save_deposit(con, f, dedupe=False, ask=False):
    """Kiểm tra + lưu 1 khoản nộp. Trả về (id, lỗi). dedupe=True (import file / dán nhiều dòng):
    bỏ qua dòng trùng hệt khoản đã có (cùng ngày, giờ, đơn vị, số tiền, ngân hàng, dịch vụ, ghi chú).
    ask=True (nhập tay 1 khoản): nghi trùng / ngày quá cũ thì trả lỗi bắt đầu bằng 'ASK:' để hỏi lại người dùng."""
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
    if dt > (date.today() + timedelta(days=1)).isoformat():
        return None, f"Ngày nộp {dt[8:]}/{dt[5:7]}/{dt[:4]} ở tương lai — kiểm tra lại ngày"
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
    old = con.execute("SELECT d.*, COALESCE((SELECT SUM(m.amount) FROM pay_match m WHERE m.deposit_id=d.id),0) applied "
                      "FROM deposits d WHERE id=?", (int(f["id"]),)).fetchone() if f.get("id") else None
    if f.get("id") and not old:
        return None, "Khoản nộp này không còn (đã bị xóa) — tải lại trang"
    if old and old["applied"] > 0.005:                      # đã gạch hóa đơn: không cho sửa làm sai số đã gạch
        if amount < old["applied"] - 0.005:
            return None, f"Khoản nộp đã gạch hóa đơn {old['applied']:,.2f}, không sửa xuống {amount:,.2f} được — hãy bỏ gạch bớt hóa đơn trước"
        if (old["service"], old["branch_code"]) != (svc, b["code"]):
            return None, f"Khoản nộp đã gạch hóa đơn {old['applied']:,.2f} — hãy bỏ gạch trước khi đổi đơn vị hoặc dịch vụ"
    wait = None
    if f.get("wait") is not None or (old and svc != "PAYMENT"):      # account khách nộp trước, chờ có hóa đơn thì tự gạch
        try:
            wait = chohd.parse(f.get("wait"), _parse_amount) if svc == "PAYMENT" else []
            chohd.check(wait, amount)
        except ValueError as e:
            return None, str(e)
    lk = safety.lock_to(con)
    if lk and (min(dt, old["dep_date"]) if old else dt) <= lk and (not old or (
            old["dep_date"], old["branch_code"], old["bank"], old["service"]) != (dt, b["code"], bank, svc) or abs(old["amount"] - amount) > 0.004):
        return None, safety.lock_msg(lk)
    if ask and not f.get("force"):
        q = []
        same = old and (old["dep_date"], old["branch_code"], old["service"]) == (dt, b["code"], svc) and abs(old["amount"] - amount) < 0.005
        if not same:
            d0 = con.execute("SELECT dep_time, bank, created_at FROM deposits WHERE dep_date=? AND branch_code=? AND service=? "
                             "AND ABS(amount-?)<0.005 AND id<>?", (dt, b["code"], svc, amount, old["id"] if old else 0)).fetchall()
            if d0:
                q.append(f"CÓ THỂ TRÙNG: đã có {len(d0)} khoản cùng số tiền {amount:,.2f} · {b['erp_code'] or b['code']} · {dt[8:]}/{dt[5:7]} ("
                         + "; ".join(f"{x['bank']}, nhập lúc {x['created_at'] or '?'}" for x in d0[:3]) + ").")
        if (not old or old["dep_date"] != dt) and dt < (date.today() - timedelta(days=60)).isoformat():
            q.append(f"Ngày nộp {dt[8:]}/{dt[5:7]}/{dt[:4]} đã quá 60 ngày.")
        if q:
            return None, "ASK:" + " ".join(q)
    note_op(("Sửa" if old else "Lưu") + f" khoản nộp {b['erp_code'] or b['code']} · {amount:,.2f} · {bank} · {svc} · {dt[8:]}/{dt[5:7]}")
    if f.get("id"):
        con.execute("UPDATE deposits SET dep_date=?,dep_time=?,branch_code=?,amount=?,bank=?,service=?,note=? WHERE id=?",
                    vals + (int(f["id"]),))
        i = int(f["id"])
    else:
        i = con.execute("INSERT INTO deposits(dep_date,dep_time,branch_code,amount,bank,service,note) VALUES(?,?,?,?,?,?,?)", vals).lastrowid
    if wait is not None:
        chohd.save(con, i, wait)
    return i, None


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
    r = con.execute("SELECT d.*, (SELECT GROUP_CONCAT(w.account||CASE WHEN w.amount IS NULL THEN '' ELSE '='||printf('%.2f',w.amount) END,'; ') FROM dep_wait w WHERE w.deposit_id=d.id) wait, (SELECT COALESCE(SUM(pm.amount),0) FROM pay_match pm WHERE pm.deposit_id=d.id) applied, (SELECT COUNT(*) FROM pay_match pm WHERE pm.deposit_id=d.id) n_inv, (SELECT COUNT(*) FROM pay_match pm WHERE pm.deposit_id=d.id AND pm.src='auto') n_auto, b.name bname, b.erp_code erp, e.name ename, m.tx_id, m.manual m_manual, "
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
            if it.get("tx_id") and con.execute("SELECT 1 FROM dep_match WHERE tx_id=? AND deposit_id<>?", (it["tx_id"], it.get("id") or 0)).fetchone():
                out.append({"ok": False, "error": "Giao dịch này đã có khoản nộp ghép rồi (có thể người khác vừa nhập) — tải lại trang", "ask": False, "row": None})
                continue
            if it.get("tx_id") and it.get("_bulk"):        # nhập nhiều khoản từ sao kê: khoản đã gõ tay mà chưa ghép thì không tạo thêm
                bc = ledger.resolve_unit(con, str(it.get("branch_code", "")).strip())
                old = con.execute("SELECT dep_date FROM deposits WHERE branch_code=? AND bank=? AND ABS(amount-?)<0.005 AND ABS(julianday(dep_date)-julianday(?))<=3 "
                                  "AND id NOT IN (SELECT deposit_id FROM dep_match)", (bc, it.get("bank"), _parse_amount(it.get("amount", 0)), it.get("dep_date"))).fetchone()
                if old:
                    out.append({"ok": False, "error": f"Đã có khoản nộp cùng số tiền ngày {old[0][8:]}/{old[0][5:7]} chưa ghép sao kê — hãy bấm Ghép ở khoản đó, hoặc Nhập riêng nếu là khoản khác", "ask": False, "row": None})
                    continue
            i, err = _save_deposit(con, it, dedupe=bool(it.get("_bulk") and not it.get("tx_id")), ask=not it.get("_bulk"))
            if err == "DUP":
                err = "Trùng khoản nộp đã có (bỏ qua)"
            if i and it.get("tx_id"):                     # nhập từ giao dịch sao kê: ghép luôn
                con.execute("DELETE FROM dep_match WHERE deposit_id=? OR tx_id=?", (i, it["tx_id"]))
                con.execute("INSERT INTO dep_match(deposit_id, tx_id, manual) VALUES(?,?,1)", (i, it["tx_id"]))
            ask = bool(err and err.startswith("ASK:"))
            out.append({"ok": err is None, "error": err[4:] if ask else err, "ask": ask, "row": i})
        if len(items) > 1:
            note_op(f"Nhập nhiều dòng tiền nộp: {sum(o['ok'] for o in out)} khoản")
        bank.auto_match(con)
        done = chohd.auto(con) if any(it.get("wait") for it in items) else []
        info = chohd.report(con, done)[:1] if done else []
        for o in out:
            o["row"] = _dep_row(con, o["row"]) if o["row"] else None
    return {"results": out, "info": info}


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
        d0 = _dep_row(con, j["deposit_id"])
        if not d0:
            return {"ok": False, "error": "Khoản nộp này không còn (đã bị xóa) — tải lại trang"}
        note_op(("Ghép" if j.get("tx_id") else "Bỏ ghép") + f" sao kê khoản nộp {d0['erp'] or d0['branch_code']} · {d0['amount']:,.2f} · {d0['dep_date'][8:]}/{d0['dep_date'][5:7]}")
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
        _delete_deposit(con, i)
    return {"ok": True}


def _delete_deposit(con, i):
    d0 = _dep_row(con, i)
    if not d0:
        return
    note_op(f"Xóa khoản nộp {d0['erp'] or d0['branch_code']} · {d0['amount']:,.2f} · {d0['bank']} · {d0['service']} · {d0['dep_date'][8:]}/{d0['dep_date'][5:7]}"
            + (f" (đang gạch {d0['n_inv']} HĐ)" if d0["n_inv"] else ""))
    for t in ("pay_match", "dep_match", "dep_nomatch", "dep_wait"):
        con.execute(f"DELETE FROM {t} WHERE deposit_id=?", (i,))
    con.execute("DELETE FROM deposits WHERE id=?", (i,))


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
        sql = ("SELECT d.*, (SELECT GROUP_CONCAT(w.account||CASE WHEN w.amount IS NULL THEN '' ELSE '='||printf('%.2f',w.amount) END,'; ') FROM dep_wait w WHERE w.deposit_id=d.id) wait, (SELECT COALESCE(SUM(pm.amount),0) FROM pay_match pm WHERE pm.deposit_id=d.id) applied, (SELECT COUNT(*) FROM pay_match pm WHERE pm.deposit_id=d.id) n_inv, (SELECT COUNT(*) FROM pay_match pm WHERE pm.deposit_id=d.id AND pm.src='auto') n_auto, b.name bname, b.erp_code erp, e.name ename, m.tx_id, m.manual m_manual, "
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
        bank.suggest(con, stmt_open, allb)
        has_stmt = con.execute("SELECT 1 FROM bank_tx LIMIT 1").fetchone() is not None
        return render_template("deposits.html", stmt_open=stmt_open, has_stmt=has_stmt, rows=rows, d1=d1, d2=d2, allb=allb, edit=edit, args=a,
                               today=today(), bank=a.get("bank", ""), service=a.get("service", ""))


@app.get("/nop-tien/mau")
def deposit_template():
    return xlsx("Mau_NhapTienNop.xlsx", "MẪU NHẬP TIỀN NỘP (từ dòng 4; Ngày dd/mm/yyyy; Chi nhánh = mã; Ngân hàng: "
                + ", ".join(db.BANKS) + "; Dịch vụ: BCCS/PAYMENT)",
                ["Ngày nộp", "Giờ nộp", "Đơn vị (mã ERP)", "Số tiền", "Ngân hàng", "Dịch vụ", "Ghi chú", "Account chờ HĐ"],
                [["01/12/2026", "09:30", "BC01", 1250.0, "BNU", "BCCS", "ví dụ - xóa dòng này", ""]])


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
    keys = {"wait": ("account chờ", "acc chờ", "awaiting"), "time": ("giờ", "time", "hour"), "date": ("ngày", "date"), "branch": ("chi nhánh", "branch", "mã cn", "đơn vị", "unit", "erp"),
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
        cols = {"date": 0, "time": 1, "branch": 2, "amount": 3, "bank": 4, "service": 5, "note": 6, "wait": 7}
    g = lambda r, k: (r[cols[k]] if k in cols and cols[k] < len(r) else "")
    ok, errs, dups, tot, amb = 0, [], 0, 0.0, []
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
            if str(g(r, "wait")).strip():
                w = g(r, "wait")
                item["wait"] = str(int(w)) if isinstance(w, float) and w == int(w) else str(w)
            _, err = _save_deposit(con, item, dedupe=True)
            if err == "DUP":
                dups += 1
            elif err:
                errs.append(f"Dòng {n}: {err}")
            else:
                ok += 1
                tot += _parse_amount(item["amount"])
                if _ambiguous(item["amount"]):
                    amb.append(f"dòng {n}: '{item['amount']}' = {_parse_amount(item['amount']):,.2f}")
        for m in chohd.report(con, chohd.auto(con))[:1]:
            flash(m, "ok" if m[0] == "✓" else "err")
        note_op(f"Import tiền nộp {fs.filename}: {ok} dòng, tổng {tot:,.2f}")
    if amb:
        flash("Kiểm tra lại số tiền app đã hiểu: " + "; ".join(amb[:20]), "err")
    flash(f"Import tiền nộp: lưu {ok} dòng, tổng {tot:,.2f}, lỗi {len(errs)}" + (f", bỏ qua {dups} dòng trùng đã có" if dups else ""),
          "ok" if not errs else "err")
    for e in errs[:30]:
        flash(e, "err")
    return redirect(url_for("deposits"))


@app.post("/nop-tien/<int:i>/xoa")
def deposit_delete(i):
    with db.connect() as con:
        _delete_deposit(con, i)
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
                results.append(_import_one(kind, path, fs.filename, rev_date, seen_days))
            finally:
                _rm(path)
        n_ok = sum(r["ok"] for r in results)
        note_op(f"Nạp {kind}: " + ", ".join(r["file"] for r in results if r["ok"])[:200])
        flash(f"Nạp {kind}: {n_ok}/{len(results)} file thành công", "ok" if n_ok == len(results) else "err")
        _flash_new_staff(results)
    return _upload_page(results=results, kind=request.form.get("kind", ""))


def _flash_new_staff(results):
    n_new = sum(r["new"] for r in results)
    if n_new:
        flash(f"Có {n_new} nhân viên mới đã tự thêm vào danh mục và gợi ý chi nhánh/ERP — vào trang mapping, lọc 'NV mới' để xác nhận.", "err")


def _upload_page(results=(), kind="", files=None, token=""):
    import nhandien
    with db.connect() as con:
        batches = con.execute("SELECT b.*, CASE kind WHEN 'BCCS' THEN (SELECT COUNT(*) FROM bccs_check r WHERE r.rev_date=b.date_from "
                              "AND b.id=(SELECT MAX(id) FROM import_batches x WHERE x.kind='BCCS' AND x.date_from=b.date_from)) "
                              "WHEN 'CLHD' THEN (SELECT COUNT(*) FROM uninv r WHERE r.batch_id=b.id) "
                              "ELSE (SELECT COUNT(*) FROM payment_rev r WHERE r.batch_id=b.id) END live "
                              "FROM import_batches b ORDER BY id DESC LIMIT 50").fetchall()
    return render_template("upload.html", results=results, kind=kind, batches=batches, files=files, token=token, KINDS=nhandien.KINDS)


def _import_one(kind, path, name, rev_date=None, seen_days=None):
    """Nạp 1 file trong 1 giao dịch riêng: file lỗi không ảnh hưởng file khác."""
    seen_days = {} if seen_days is None else seen_days
    out = {"file": name, "kind": kind, "ok": True, "src": "", "new": 0}
    try:
        with db.connect() as con:
            if kind == "BCCS":
                p = importers.import_bccs(con, path, name, rev_date)
                if p["date"] in seen_days:
                    p["checks"].insert(0, f"CẢNH BÁO: ngày {p['date']} đã có file {seen_days[p['date']]} trong lần nạp này "
                                          "— dữ liệu ngày này lấy theo file sau (ghi đè, không cộng dồn).")
                seen_days[p["date"]] = name
                out.update(date=p["date"], total=p["total"], checks=p["checks"], new=p["new_staff"],
                           src="TH_CN" if p["branches"] else "CT_NV (mapping NV)")
            elif kind == "PAYMENT":
                p = importers.import_payment(con, path, name)
                p["checks"] += chohd.report(con, chohd.auto(con))
                out.update(date=f"{p['from']} → {p['to']}", total=p["total"], checks=p["checks"], new=p["new_staff"])
            elif kind == "SAOKE":
                import bank
                with open(path, "rb") as f:
                    r = bank.import_statement(con, f.read(), name)
                bank.auto_match(con)
                out.update(date=f"{r['d1']} → {r['d2']}", total=r["credit"], src=f"{r['bank']} {r['account']}",
                           checks=[f"{r['new']} giao dịch mới, {r['dup']} giao dịch đã có sẵn"]
                           + ([f"CẢNH BÁO: bỏ qua {r['locked']} giao dịch thuộc kỳ đã khóa sổ"] if r["locked"] else []))
            elif kind == "CLHD":
                import uninv
                r = uninv.import_file(con, path, name)
                out.update(date=f"{r['d1']} → {r['d2']}", total=r["total"], checks=[f"{r['rows']} dòng, {r['staff']} nhân viên"])
            else:
                raise ValueError("chưa chọn loại file")
    except Exception as ex:  # noqa: BLE001
        out.update(ok=False, date="", total=None, checks=[f"LỖI: {ex}"], src="", new=0)
    return out


UPLOADS = {}          # token -> [{path, name}] file đang chờ xác nhận nạp


@app.post("/nap-doanh-thu/nhan-dien")
def upload_detect():
    """Bước 1: thả mọi file vào, app nhận loại + đọc thử. Chưa ghi gì."""
    import nhandien
    import uuid
    files = [f for f in request.files.getlist("file") if f and f.filename]
    if not files:
        flash("Chưa chọn file", "err")
        return redirect(url_for("upload"))
    for old in list(UPLOADS)[:-12]:
        for x in UPLOADS.pop(old):
            _rm(x["path"])
    items = []
    with db.connect() as con:
        for fs in files:
            with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(fs.filename)[1].lower()) as t:
                fs.save(t.name)
                path = t.name
            it = {"path": path, "name": fs.filename, "kind": "", "warn": [], "d1": "", "d2": "", "n": None, "total": None}
            try:
                it["kind"], msg = nhandien.guess(path, fs.filename)
                pv = nhandien.preview(con, path, fs.filename, it["kind"])
                it.update(pv, warn=([msg] if msg else []) + pv["warn"])
            except Exception as ex:  # noqa: BLE001
                it["warn"] = [f"LỖI: {ex}"]
            items.append(it)
    order = list(nhandien.KINDS)
    items.sort(key=lambda x: (order.index(x["kind"]) if x["kind"] else 9, x["d1"], x["name"]))
    tok = uuid.uuid4().hex[:12]
    UPLOADS[tok] = items
    return _upload_page(files=items, token=tok)


@app.post("/nap-doanh-thu/nap-tat-ca")
def upload_run():
    """Bước 2: nạp các file đã xác nhận."""
    items = UPLOADS.pop(request.form.get("token", ""), None)
    if not items:
        flash("Phiên nạp đã hết hạn, hãy chọn lại file", "err")
        return redirect(url_for("upload"))
    results, seen = [], {}
    for i, it in enumerate(items):
        k = request.form.get(f"k_{i}", "")
        if k and k != "SKIP":
            results.append(_import_one(k, it["path"], it["name"], None, seen))
        _rm(it["path"])
    n_ok = sum(r["ok"] for r in results)
    note_op("Nạp file: " + ", ".join(r["file"] for r in results if r["ok"])[:200])
    flash(f"Nạp file: {n_ok}/{len(results)} file thành công", "ok" if n_ok == len(results) and results else "err")
    _flash_new_staff(results)
    return _upload_page(results=results, kind="")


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
        elif b["kind"] == "CLHD":
            n = con.execute("DELETE FROM uninv WHERE batch_id=?", (bid,)).rowcount
        con.execute("DELETE FROM import_batches WHERE id=?", (bid,))
        note_op(f"Xóa lần nạp {b['kind']} {b['filename']}: {n} dòng")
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
    note_op(f"Xóa doanh thu {kind} {d1} → {d2}: {n} dòng")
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
                        if not _touched(k):          # không sửa ô này: giữ giá trị hiện có (máy khác có thể vừa đổi)
                            con.execute("UPDATE staff_map SET confirmed=1 WHERE source=? AND staff_code=? AND branch_code<>''", (source, k[3:]))
                            continue
                        con.execute("UPDATE staff_map SET branch_code=?, confirmed=CASE WHEN ?<>'' THEN 1 ELSE confirmed END "
                                    "WHERE source=? AND staff_code=?", (v or None, v or "", source, k[3:]))
            if source == "BCCS":
                importers.rebuild_bccs_from_staff(con)
            else:                                 # HĐ vừa được gán chi nhánh: gạch cho khách nộp trước nếu khớp
                for m in chohd.report(con, chohd.auto(con)):
                    flash(m, "ok" if m[0] == "✓" else "err")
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
                                (f["service"], f["branch_code"], f["as_of"], _parse_amount(f["amount"])))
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
                    if k.startswith("e__") and _touched(k):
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
        thugach.add(con, r["invoice_no"], dep["id"], x, "alloc", "tay")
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
        "SELECT m.invoice_no, m.amount, COALESCE(m.src,'tay') src, m.at, m.by_user, p.subscriber, p.customer, p.contract, p.pay_date, p.amount inv_amount FROM pay_match m "
        "LEFT JOIN payment_rev p ON p.invoice_no=m.invoice_no WHERE m.deposit_id=? ORDER BY p.pay_date", (dep_id,))]
    d["wait"] = chohd.text(con, dep_id)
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
        note_op(f"Gạch {n} hóa đơn – {used:,.2f} từ khoản nộp {st['dep']['branch_code']} {st['dep']['dep_date'][8:]}/{st['dep']['dep_date'][5:7]}")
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
    return {"msg": "Đã lưu ghi chú", **st} if st else ({"error": "Khoản nộp này không còn (đã bị xóa) — tải lại trang"}, 404)


@app.post("/api/pay-dep/<int:dep_id>/cho-hd")
def api_pay_dep_wait(dep_id):
    """Ghi account khách nộp trước cho khoản nộp Payment; đã có hóa đơn thì gạch luôn."""
    with db.connect() as con:
        st = _dep_state(con, dep_id)
        if not st:
            return {"error": "Khoản nộp này không còn (đã bị xóa) — tải lại trang"}, 404
        try:
            items = chohd.parse(request.get_json(force=True).get("wait"), _parse_amount)
            chohd.check(items, st["dep"]["amount"])
        except ValueError as e:
            return {"error": str(e)}, 400
        new = chohd.save(con, dep_id, items)
        note_op(f"Account chờ HĐ khoản nộp {st['dep']['branch_code']} {st['dep']['dep_date'][8:]}/{st['dep']['dep_date'][5:7]}: "
                + (", ".join(a for a, _ in items) or "bỏ hết"))
        done = [x for x in chohd.auto(con) if x[0] == dep_id]
        st = _dep_state(con, dep_id)
    msg = "Đã lưu account chờ HĐ" if items else "Đã bỏ account chờ HĐ"
    if done:
        msg += f". Đã gạch luôn {len(done)} hóa đơn – {sum(x[3] for x in done):,.2f}"
    if new:
        msg += f". Account chưa có trong dữ liệu Payment (đúng nếu là khách mới): {', '.join(new)}"
    return {"msg": msg, **st}


@app.get("/thu-gach-no")
def collect_report():
    """Báo cáo thu và gạch nợ Payment: tự gạch / gạch tay / chờ hóa đơn / chưa gạch."""
    a = request.args
    d1, d2 = a.get("d1") or date.today().replace(day=1).isoformat(), a.get("d2") or today()
    if d1 > d2:
        d1, d2 = d2, d1
    view = a.get("view") if a.get("view") in ("unit", "day", "dep", "inv") else "unit"
    unit, src, by, q = a.get("unit", ""), a.get("src", ""), a.get("by", "dep"), a.get("q", "").strip()
    with db.connect() as con:
        deps = thugach.deposits(con, d1, d2, unit)
        inv = thugach.invoices(con, d1, d2, unit, src, by, q) if view == "inv" or a.get("xlsx") else []
        units = ledger.erp_options(con)
    tot = thugach.total(deps)
    by_unit, by_day = thugach.group(deps, "unit", "uname"), thugach.group(deps, "dep_date")
    if a.get("xlsx"):
        h = ["Tiền thu", "Tự gạch", "Số HĐ tự gạch", "Gạch tay", "Số HĐ gạch tay", "Chờ HĐ", "Chưa gạch"]
        n = lambda r: [float(r["amount"]), float(r["auto"]), r["n_auto"], float(r["tay"]), r["n_tay"], float(r["wait"]), float(r["rest"])]
        ky = f" - {d1} → {d2}" + (f" - {unit}" if unit else "")
        return xlsx(f"ThuGachNo_{d1}_{d2}.xlsx", "THU VÀ GẠCH NỢ PAYMENT THEO ĐƠN VỊ" + ky, ["Đơn vị", "Tên đơn vị", "Số khoản"] + h,
                    [[r["key"], r["name"], r["n"]] + n(r) for r in by_unit] + [["Tổng", "", tot["n"]] + n(tot)], sheet="Theo đơn vị", more=[
                        ("Theo ngày thu", "THU VÀ GẠCH NỢ PAYMENT THEO NGÀY" + ky, ["Ngày thu", "Số khoản"] + h, [[r["key"], r["n"]] + n(r) for r in by_day] + [["Tổng", tot["n"]] + n(tot)]),
                        ("Theo khoản thu", "TỪNG KHOẢN THU PAYMENT" + ky, ["Ngày thu", "Đơn vị", "Tên đơn vị", "Ngân hàng"] + h + ["Account chờ HĐ", "Ghi chú"],
                         [[r["dep_date"], r["unit"], r["uname"], r["bank"]] + n(r) + [r["accs"] or "", " | ".join(x for x in (r["note"], r["pend_note"]) if x)] for r in deps]),
                        ("Chi tiết HĐ đã gạch", "HÓA ĐƠN ĐÃ GẠCH" + ky, ["Ngày thu", "Đơn vị", "Ngân hàng", "Khoản thu", "Cách gạch", "Người gạch", "Lúc gạch", "Số HĐ", "Ngày gạch nợ",
                                                                         "Account", "Hợp đồng", "Khách hàng", "Giá trị HĐ", "Đã gạch"],
                         [[r["dep_date"], r["unit"], r["bank"], float(r["dep_amount"]), "Tự động" if r["src"] == "auto" else "Gạch tay", r["by_user"] or "", r["at"] or "", r["invoice_no"],
                           r["pay_date"] or "", r["subscriber"], r["contract"], r["customer"], None if r["inv_amount"] is None else float(r["inv_amount"]), float(r["amount"])] for r in inv])])
    keep = {k: v for k, v in dict(d1=d1, d2=d2, unit=unit, src=src, by=by, q=q).items() if v}
    return render_template("thugach.html", d1=d1, d2=d2, view=view, unit=unit, src=src, by=by, q=q, units=units, tot=tot,
                           rows={"unit": by_unit, "day": by_day, "dep": deps, "inv": inv}[view],
                           url=lambda **k: url_for("collect_report", **{**keep, **k}))


@app.get("/cho-hoa-don")
def prepaid_view():
    with db.connect() as con:
        return render_template("prepaid.html", rows=chohd.waiting(con))


@app.delete("/api/pay-dep/<int:dep_id>/<path:inv>")
def api_pay_dep_unalloc(dep_id, inv):
    with db.connect() as con:
        note_op(f"Bỏ gạch hóa đơn {inv}")
        acc = chohd.dropped(con, dep_id, inv)
        con.execute("DELETE FROM pay_match WHERE deposit_id=? AND invoice_no=? AND mode='alloc'", (dep_id, inv))
        st = _dep_state(con, dep_id)
    return {"msg": "Đã bỏ gạch hóa đơn" + (f". Đã bỏ {acc} khỏi account chờ HĐ để app không tự gạch lại" if acc else ""), **st} if st else ({"error": "Khoản nộp này không còn (đã bị xóa) — tải lại trang"}, 404)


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
            thugach.add(con, r["invoice_no"], cur.lastrowid, r["left"], "new", "tay")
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
        c["rem"] = _reminded(kind, c["code"])
    miss, last = [], None
    if kind == "BCCS":
        import viec
        with db.connect() as con:
            miss = viec.dm(viec.missing_days(con, (date.fromisoformat(d1) - timedelta(days=14)).isoformat(), d2))   # thiếu ngày trước kỳ thì dư nợ cũng sai
            last = con.execute("SELECT MAX(rev_date) FROM bccs_days").fetchone()[0]
    return render_template("remind.html", miss=miss, last=last, cards=cards, d1=d1, d2=d2, unit=unit or "", units=units, kind=kind, op=op,
                           view=view,
                           qs=f"kind={kind}&d1={d1}&d2={d2}&op={'1' if op else '0'}")


def _reminded(kind, unit):
    """Lần nhắc gần nhất của đơn vị: {ts, channel, today} hoặc None."""
    with db.connect() as con:
        r = con.execute("SELECT ts, channel, user, d1, d2 FROM remind_log WHERE kind=? AND unit=? ORDER BY id DESC LIMIT 1", (kind, unit)).fetchone()
    return dict(r, today=r["ts"][:10] == today()) if r else None


@app.post("/api/da-nhac")
def remind_mark():
    """Ghi lại đơn vị đã được nhắc (khi copy/tải phiếu, hoặc bấm đánh dấu)."""
    j = request.get_json(force=True)
    with db.connect() as con:
        for u in j.get("units") or []:
            con.execute("INSERT INTO remind_log(ts,user,kind,unit,d1,d2,channel) VALUES(?,?,?,?,?,?,?)",
                        (safety.now(), safety.user(), j["kind"], u, j.get("d1"), j.get("d2"), j.get("channel")))
    return {"ok": True, "ts": safety.now()[:16]}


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
        import viec
        miss = viec.dm(viec.missing_days(con, (date.fromisoformat(day) - timedelta(days=7)).isoformat(), (date.fromisoformat(day) - timedelta(days=1)).isoformat()))
    if request.args.get("xlsx"):
        data = [[r["code"], r["name"], ", ".join(r["days"]), r["need"], r["on_time"], r["paid"], r["left"],
                 r["status"], r["old_left"]] for r in rows]
        return xlsx(f"NopHomNay_{day}.xlsx", f"KIỂM TRA NỘP TIỀN BCCS NGÀY {day}",
                    ["Mã ERP", "Đơn vị", "Doanh thu các ngày bán", "Phải nộp hôm nay", "Đã nộp đúng giờ",
                     "Đã nộp", "Còn thiếu", "Trạng thái", "Nợ cũ quá hạn"], data)
    return render_template("today.html", miss=miss, rows=rows, info=info, day=day)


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
                        note_op("Nạp sao kê: " + ", ".join(x["file"] for x in results if x["ok"])[:200])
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
                note_op("Phân loại giao dịch sao kê")
                for k, v in request.form.items():
                    if k.startswith("c__"):
                        tid = int(k[3:])
                        if not (_touched(k) or _touched(f"b__{tid}") or _touched(f"n__{tid}")):
                            continue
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
                    note_op(f"Nạp file chưa lập HĐ {fs.filename}")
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
        for b in summ:
            b["rem"] = _reminded("CLHD", b["br"])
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


@app.get("/huong-dan")
def help_page():
    return render_template("help.html")


@app.get("/api/tim")
def api_search():
    import lienket
    with db.connect() as con:
        return {"sections": lienket.search(con, request.args.get("q", ""))}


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


# ------------------------------------------------------------------ HĐ hủy còn giữ tiền
@app.get("/hd-huy")
def pay_over_view():
    with db.connect() as con:
        return render_template("pay_over.html", rows=ledger.pay_over(con))


@app.post("/hd-huy")
def pay_over_release():
    """Trả tiền của HĐ đã hủy / giảm tiền về khoản nộp để gạch cho hóa đơn khác."""
    sel = set(request.form.getlist("k"))
    n = amt = 0
    with db.connect() as con:
        for r in ledger.pay_over(con):
            if f"{r['deposit_id']}|{r['invoice_no']}" not in sel:
                continue
            key = (r["invoice_no"], r["deposit_id"])
            if r["amount"] - r["excess"] <= 0.005:
                con.execute("DELETE FROM pay_match WHERE invoice_no=? AND deposit_id=?", key)
            else:
                con.execute("UPDATE pay_match SET amount=amount-? WHERE invoice_no=? AND deposit_id=?", (r["excess"],) + key)
            con.execute("UPDATE deposits SET reserved=1 WHERE id=?", (r["deposit_id"],))      # giữ lại để gạch tay
            n += 1
            amt += r["excess"]
        note_op(f"Trả tiền HĐ hủy về khoản nộp: {amt:,.2f} ({n} HĐ)")
    flash(f"Đã trả tiền về khoản nộp: {amt:,.2f} ({n} dòng) — vào Nhập tiền nộp → Gạch HĐ để gạch cho hóa đơn khác" if n else "Chưa tích hóa đơn nào",
          "ok" if n else "err")
    return redirect(url_for("pay_over_view"))


# ------------------------------------------------------------------ Hóa đơn Payment nghi xuất trùng
DUP_STATES = {"NEW": "Chưa kiểm tra", "DUP": "Đã xác nhận trùng, chờ hủy", "OK": "Không trùng", "ALL": "Tất cả"}


@app.get("/hd-trung")
def dup_view():
    import trunghd
    from urllib.parse import urlencode
    a = request.args
    d1 = a.get("d1") or date.today().replace(month=1, day=1).isoformat()
    d2 = a.get("d2") or today()
    state = a.get("state") if a.get("state") in DUP_STATES else "NEW"
    typ = a.get("type") if a.get("type") in trunghd.TYPES else ""
    with db.connect() as con:
        gs = trunghd.groups(con, d1, d2)
        trunghd.paid(con, gs, today())
        units = ledger.erp_options(con)
        gone = trunghd.cancelled(con)
    staffs = sorted({r["staff_code"] for x in gs for r in x["inv"]})
    q = a.get("q", "").strip().lower()
    if a.get("unit"):
        gs = [x for x in gs if any(r["unit"] == a["unit"] for r in x["inv"])]
    if a.get("staff"):
        gs = [x for x in gs if any(r["staff_code"] == a["staff"] for r in x["inv"])]
    if q:
        gs = [x for x in gs if any(q in " ".join(str(r.get(c) or "") for c in ("subscriber", "customer", "contract", "invoice_no")).lower() for r in x["inv"])]
    new = [x for x in gs if x["state"] == "NEW"]
    dups = {r["invoice_no"]: r["amount"] for x in gs for r in x["inv"] if r["st"] == "DUP"}
    k = {"new": len({x["sub"].lower() for x in new}), "new_amt": sum(x["extra"] for x in new), "dup": len(dups), "dup_amt": sum(dups.values()), "gone": gone}
    if state != "ALL":
        gs = [x for x in gs if x["state"] == state]
    cnt = {t: sum(x["type"] == t for x in gs) for t in trunghd.TYPES}
    if typ:
        gs = [x for x in gs if x["type"] == typ]
    staff = trunghd.by_staff(gs)
    if a.get("xlsx"):
        res = {"DUP": "Trùng, cần hủy", "OK": "Giữ"}
        data = [[i, x["sub"], x["customer"], trunghd.TYPES[x["type"]], r["invoice_no"], r["pay_date"], r["amount"], r["service"], r["staff_code"], r["staff_name"],
                 r["unit"] if r["unit"] != db.UNMAPPED else "Chưa mapping", r["contract"], r["paid"], r["left"], x["n_acc"], x["span"], res.get(r["st"], "Chưa kiểm tra"), r["mnote"] or ""]
                for i, x in enumerate(gs, 1) for r in x["inv"]]
        return xlsx(f"HD_NghiTrung_{d1}_{d2}.xlsx", f"HÓA ĐƠN PAYMENT NGHI XUẤT TRÙNG {d1} → {d2}",
                    ["Nhóm", "Account", "Khách hàng", "Loại nghi trùng", "Số HĐ", "Ngày gạch nợ", "Số tiền", "Dịch vụ", "NV gạch nợ", "Tên", "Mã ERP", "Hợp đồng",
                     "Đã CK", "Còn nợ", "Số HĐ của account", "Số tháng", "Kết quả", "Ghi chú"], data, "Nghi trùng",
                    [("Theo nhân viên", f"HÓA ĐƠN NGHI TRÙNG THEO NHÂN VIÊN {d1} → {d2}",
                      ["NV gạch nợ", "Tên", "Account nghi trùng", "Nghi ngờ cao", "HĐ đã xác nhận trùng", "Tiền xác nhận trùng"],
                      [[s["code"], s["name"], s["acc"], s["strong"], s["dup"], s["amt"]] for s in staff])])
    keep = {x: v for x, v in a.items() if x not in ("type", "xlsx") and v}

    def url(t, st=None):
        return "?" + urlencode({**keep, **({"type": t} if t else {}), **({"staff": st} if st else {})})
    return render_template("trunghd.html", gs=gs, k=k, cnt=cnt, type=typ, state=state, staff=staff, staffs=staffs, units=units, a=a, d1=d1, d2=d2,
                           TYPES=trunghd.TYPES, STRONG=trunghd.STRONG, STATES=DUP_STATES, url=url, back=url(typ))


@app.post("/hd-trung")
def dup_save():
    import trunghd
    f = request.form
    invs, dups = f.getlist("inv"), set(f.getlist("dup"))
    with db.connect() as con:
        note_op(f"Kiểm tra hóa đơn trùng {f.get('acc', '')}: " + (f"{len(dups)} HĐ trùng" if dups else "không trùng"))
        trunghd.mark(con, invs, dups, (f.get("note") or "").strip() or None, safety.user(), safety.now())
    flash(f"Đã lưu {f.get('acc', '')}: " + (f"{len(dups)} HĐ trùng, cần hủy trên hệ thống" if dups else "không trùng"), "ok")
    back = f.get("back", "")
    return redirect("/hd-trung" + (back if back.startswith("?") else ""))


# ------------------------------------------------------------------ Nhật ký / hoàn tác
@app.get("/nhat-ky")
def journal():
    with db.connect() as con:
        rows = con.execute("SELECT * FROM oplog WHERE n>0 ORDER BY id DESC LIMIT 500").fetchall()
        last = safety.last_op(con)
    return render_template("journal.html", rows=rows, last=last["id"] if last else 0, keep=safety.KEEP_UNDO)


@app.post("/hoan-tac")
def undo_op():
    try:
        with db.connect() as con:
            op = int(request.form["op"])
            own = con.execute("SELECT user FROM oplog WHERE id=?", (op,)).fetchone()
            if own and not is_admin() and own["user"] != safety.user():
                raise ValueError(f"Thao tác này của {own['user']}, chỉ người đó hoặc quản lý hoàn tác được")
            r = safety.undo(con, op)
        flash(f"Đã hoàn tác: {r['action']}", "ok")
    except ValueError as e:
        flash(str(e), "err")
    # trang có được sau khi POST (vd. kết quả nạp file) không mở lại bằng GET được
    back = request.referrer or ""
    return redirect(url_for("journal") if not back or "/nap-doanh-thu/" in back else back)


# ------------------------------------------------------------------ Sổ rà soát công nợ kỳ trước (rasoat.py)
@app.before_request
def rs_only():
    if request.endpoint in ("rs_detect", "rs_import", "rs_delete", "rs_fix", "rs_note", "rs_transfer", "rs_catalog") and not db.in_review():
        flash("Mở Sổ rà soát trước", "err")
        return redirect(url_for("rs_home"))


@app.post("/ra-soat/mo")
def rs_open():
    if not os.path.exists(db.review_path()):
        if not is_admin():
            flash("Chỉ quản lý được tạo Sổ rà soát", "err")
            return redirect(url_for("rs_home"))
        rasoat.create()
    session["book"] = "rs"
    return redirect(url_for("rs_home"))


@app.post("/ra-soat/ve")
def rs_leave():
    session.pop("book", None)
    return redirect(url_for("home"))


@app.post("/ra-soat/danh-muc")
def rs_catalog():
    rasoat.copy_catalog()
    flash("Đã chép lại chi nhánh, mapping, tài khoản ngân hàng, ngày lễ từ sổ hàng ngày", "ok")
    return redirect(url_for("rs_home"))


def _rs_period(con):
    a = request.values
    p = rasoat.period(con)
    d1, d2 = a.get("d1") or p[0], a.get("d2") or p[1]
    return (d1, d2) if d1 <= d2 else (d2, d1)


@app.get("/ra-soat")
def rs_home():
    if not db.in_review():
        return render_template("rasoat.html", intro=True, exists=os.path.exists(db.review_path()))
    a = request.args
    with db.connect() as con:
        d1, d2 = _rs_period(con)
        iss = rasoat.issues(con, d1, d2)
        cmp_ = rasoat.compare(con, d1, d2)
        cov, chg = rasoat.coverage(con, d1, d2), rasoat.changes(con)
        files = con.execute("SELECT * FROM rs_file ORDER BY id DESC").fetchall()
        units = ledger.erp_options(con)
    unit, svc = a.get("unit", ""), a.get("svc", "")
    if unit:
        iss, cmp_ = [x for x in iss if x["unit"] == unit], [x for x in cmp_ if x["unit"] == unit]
    if svc:
        iss, cmp_ = [x for x in iss if x["service"] in (svc, "")], [x for x in cmp_ if x["service"] == svc]
    kinds = []
    for t, label in rasoat.TYPES.items():
        l = [x for x in iss if x["type"] == t]
        if l:
            o = [x for x in l if not x["status"]]
            kinds.append({"t": t, "label": label, "n": len(l), "open": len(o), "amt": sum(x["amt"] for x in o), "nodata": t in rasoat.NODATA})
    real = [x for x in iss if x["type"] not in rasoat.NODATA]
    kpi = {"n": len(real), "open": sum(not x["status"] for x in real), "amt": sum(x["amt"] for x in real if not x["status"]), "nodata": len(iss) - len(real),
           "done": sum(x["status"] != "" for x in real), "chg": len(chg)}
    if a.get("xlsx"):
        ky = f" - {d1} → {d2}" + (f" - {unit}" if unit else "")
        n = lambda v: None if v is None else float(v)
        return xlsx(f"KetQua_{d1}_{d2}.xlsx", "SO SÁNH CÔNG NỢ CŨ VÀ TÍNH LẠI" + ky,
                    ["Đơn vị", "Tên đơn vị", "Dịch vụ", "Dư đầu", "Doanh thu (NV ghi)", "Doanh thu (hệ thống)", "Tiền nộp (NV ghi)", "Tiền nộp (sau rà soát)", "Chưa thấy trên sao kê",
                     "Dư cuối (NV ghi)", "Dư cuối (tính lại)", "Chênh lệch"],
                    [[x["unit"], x["name"], x["service"], n(x["opening"]), n(x["o_rev"]), n(x["rev"]), n(x["o_dep"]), n(x["dep"]), n(x["unver"]), n(x["o_closing"]), n(x["closing"]), n(x["diff"])]
                     for x in cmp_], sheet="So sánh", more=[
                        ("Chỗ lệch", "CÁC CHỖ LỆCH" + ky, ["Loại lệch", "Dịch vụ", "Ngày", "Đơn vị", "Ngân hàng", "NV ghi", "Đúng", "Tiền lệch", "Chi tiết", "Dòng trong file NV", "Tình trạng", "Nguyên nhân", "Người xử lý"],
                         [[x["label"], x["service"], x["day"], x["unit"], x["bank"], n(x["old"]), n(x["new"]), x["amt"], x["text"], x["note"] or "", rasoat.STATUS[x["status"]], x["reason"], x["by"]] for x in iss]),
                        ("Khoản nộp đã sửa", "KHOẢN NỘP ĐÃ SỬA SO VỚI FILE NHÂN VIÊN", ["Ngày", "Đơn vị", "Dịch vụ", "Ngân hàng", "NV ghi", "Sau rà soát", "Thay đổi"],
                         [[x["day"], x["unit"], x["service"], x["bank"], n(x["old"]), n(x["new"]), x["what"]] for x in chg])])
    view, typ, st = a.get("view", "lech"), a.get("type", ""), a.get("st", "mo")
    rows = [x for x in iss if (not typ or x["type"] == typ) and (st == "all" or bool(x["status"]) == (st == "xong"))]
    keep = {k: v for k, v in dict(d1=d1, d2=d2, unit=unit, svc=svc, view=view, type=typ, st=st).items() if v}
    return render_template("rasoat.html", d1=d1, d2=d2, unit=unit, svc=svc, view=view, typ=typ, st=st, rows=rows, kinds=kinds, kpi=kpi, cmp=cmp_, cov=cov, chg=chg, files=files,
                           units=units, STATUS=rasoat.STATUS, url=lambda **k: url_for("rs_home", **{**keep, **k}))


def _rs_map_page(tok, unknown=(), errs=()):
    f = rasoat.FILES[tok]
    with db.connect() as con:
        units = ledger.erp_options(con)
    return render_template("rasoat_file.html", token=tok, f=f, units=units, ROLES=rasoat.ROLES, unknown=unknown, errs=errs)


@app.post("/ra-soat/file")
def rs_detect():
    fs = request.files.get("file")
    if not fs or not fs.filename:
        flash("Chưa chọn file", "err")
        return redirect(url_for("rs_home", view="file"))
    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(fs.filename)[1].lower()) as t:
        fs.save(t.name)
        path = t.name
    try:
        with db.connect() as con:
            groups = rasoat.detect(con, path, fs.filename)
    except Exception as e:  # noqa: BLE001
        _rm(path)
        flash(f"Lỗi đọc file: {e}", "err")
        return redirect(url_for("rs_home", view="file"))
    return _rs_map_page(rasoat.stash(path, fs.filename, groups))


@app.post("/ra-soat/file/nap")
def rs_import():
    f, tok = request.form, request.form.get("token", "")
    it = rasoat.FILES.get(tok)
    if not it:
        flash("Phiên nạp đã hết hạn, hãy chọn lại file", "err")
        return redirect(url_for("rs_home", view="file"))
    for i, gr in enumerate(it["groups"]):
        gr.update(use=int(f.get(f"use_{i}") == "1"), svc=f.get(f"svc_{i}", ""), month=f.get(f"month_{i}", ""), mxkind=f.get(f"mx_{i}") or "dep",
                  hdr=int(f.get(f"hdr_{i}") or 1), roles=[f.get(f"r_{i}_{j}", "") for j in range(len(gr["roles"]))])
    with db.connect() as con:
        for i, gr in enumerate(it["groups"]):
            gr["unit"] = ledger.resolve_unit(con, f.get(f"unit_{i}"))
        for k, v in f.items():
            if k.startswith("al_") and v and f.get("an_" + k[3:]):
                con.execute("INSERT OR REPLACE INTO rs_alias(raw,branch_code) VALUES(?,?)", (f["an_" + k[3:]], "-" if v == "-" else ledger.resolve_unit(con, v)))
        rows, unknown, errs = rasoat.parse(con, it["path"], it["name"], it["groups"], _parse_amount)
        if unknown or not rows or (errs and f.get("skip_err") != "1"):
            return _rs_map_page(tok, unknown.most_common(), errs or ([] if unknown else ["Không đọc được số liệu nào, kiểm tra lại các cột đã chọn"]))
        try:
            r = rasoat.import_staff(con, it["path"], it["name"], it["groups"], _parse_amount)
        except ValueError as e:
            flash(str(e), "err")
            return redirect(url_for("rs_home", view="file"))
        note_op(f"Nạp file nhân viên theo dõi {it['name']}")
    rasoat.FILES.pop(tok, None)
    _rm(it["path"])
    flash(f"Đã nạp {it['name']}: {r['rev']} dòng doanh thu, {r['dep']} khoản nộp, {r['bal']} dòng dư nợ"
          + (f"; bỏ qua {r['dup']} dòng đã có ở file nạp trước" if r["dup"] else "") + (f"; {len(r['errs'])} dòng không đọc được" if r["errs"] else ""), "ok")
    return redirect(url_for("rs_home"))


@app.post("/ra-soat/file/xoa")
def rs_delete():
    with db.connect() as con:
        rasoat.delete_file(con, int(request.form["id"]))
    flash("Đã xóa file nhân viên theo dõi và các khoản nộp lấy từ file đó", "ok")
    return redirect(url_for("rs_home", view="file"))


@app.post("/ra-soat/sua")
def rs_fix():
    """Sửa theo sao kê: 1 dòng (key) hoặc nhiều dòng đã tích (k)."""
    f, back = request.form, request.form.get("back") or url_for("rs_home")
    one = f.get("one", "")
    keys = {one} if one else set(f.getlist("k"))
    ok, err = 0, []
    with db.connect() as con:
        for x in rasoat.issues(con, f["d1"], f["d2"]):
            if x["key"] in keys:
                try:
                    msg = rasoat.fix(con, x, f.get("u_" + x["key"], ""), f.get("s_" + x["key"], ""))
                    ok += 1
                except ValueError as e:
                    err.append(f"{x['day']} {x['unit']}: {e}")
        note_op(f"Rà soát: sửa {ok} dòng theo sao kê")
    if ok:
        flash(msg if ok == 1 else f"Đã sửa {ok} dòng theo sao kê", "ok")
    for e in err[:10] or ([] if ok else ["Chưa tích dòng nào, hoặc dòng đó đã được sửa"]):
        flash(e, "err")
    return redirect(back)


@app.post("/ra-soat/ghi-chu")
def rs_note():
    f = request.form
    ks, st = f.getlist("k"), f.get("status", "")
    if not ks:
        flash("Chưa tích dòng nào", "err")
    elif st in rasoat.STATUS:
        with db.connect() as con:
            for k in ks:
                con.execute("INSERT OR REPLACE INTO rs_note(key,status,reason,user,ts) VALUES(?,?,?,?,?)", (k, st, f.get("reason", "").strip(), safety.user(), safety.now()))
            note_op(f"Rà soát: ghi kết quả {len(ks)} dòng")
        flash(f"Đã ghi kết quả {len(ks)} dòng", "ok")
    return redirect(f.get("back") or url_for("rs_home"))


@app.route("/ra-soat/chot", methods=["GET", "POST"])
def rs_transfer():
    """Đưa dư nợ đã rà soát sang sổ hàng ngày làm số dư đầu kỳ. Nơi duy nhất Sổ rà soát ghi vào sổ hàng ngày."""
    with db.connect() as con:
        day = request.values.get("day") or rasoat.period(con)[1]
        opened = [x for x in rasoat.issues(con, rasoat.period(con)[0], day) if not x["status"]]
        con.commit()
        with db.connect(path=db.DB_PATH) as m:
            rows = rasoat.plan(con, m, day)
            lk = safety.lock_to(m)
    if request.method == "POST":
        pick = [r for r in rows if r["ok"] and f"{r['service']}|{r['branch']}" in request.form.getlist("k")]
        locked = lk and (day <= lk or any(r["old_day"] and r["old_day"] <= lk for r in pick))
        if not pick or request.form.get("sure") != "1" or locked or day > today():
            flash(f"Sổ hàng ngày đã khóa đến {lk}. Mở khóa sổ hàng ngày trước." if locked else "Ngày chốt không được sau hôm nay" if day > today()
                  else "Tích đơn vị cần chốt và ô xác nhận trước khi ghi", "err")
            return redirect(url_for("rs_transfer", day=day))
        g.book = "main"                              # sao lưu sổ hàng ngày trước khi ghi
        try:
            name = safety.backup("truoc")
            rasoat.transfer(pick, day)
        finally:
            g.book = "rs"
        flash(f"Đã ghi {len(pick)} số dư đầu kỳ đến {day} vào sổ hàng ngày. Bản sao lưu trước khi ghi: {name}. "
              "Muốn bỏ: về sổ hàng ngày → Nhật ký / Hoàn tác.", "ok")
        return redirect(url_for("rs_transfer", day=day))
    return render_template("rasoat_chot.html", rows=rows, day=day, left=Counter((x["service"], x["unit"]) for x in opened), n_nodata=sum(x["type"] in rasoat.NODATA for x in opened), n_open=len(opened), amt_open=sum(x["amt"] for x in opened))


# ------------------------------------------------------------------ Sao lưu / khóa sổ
@app.route("/sao-luu", methods=["GET", "POST"])
def backup_view():
    if request.method == "POST":
        act = request.form.get("action")
        try:
            if act == "now":
                flash(f"Đã sao lưu: {safety.backup('tay')}", "ok")
            elif act == "dir2":
                d = request.form.get("dir2", "").strip().strip('"')
                if d and not os.path.isdir(d):
                    raise ValueError(f"Không thấy thư mục {d}")
                db.set_setting("backup_dir2", d, main=True)
                flash("Đã lưu thư mục sao lưu thứ hai", "ok")
                if d:
                    safety.backup("tay")
            elif act in ("restore", "restore_file"):
                if act == "restore":
                    name = request.form.get("name", "")
                    if not safety.NAME_RE.match(name):
                        raise ValueError("Tên bản sao lưu không hợp lệ")
                    path, tmp = os.path.join(safety.backup_dir(), name), None
                else:
                    fs = request.files.get("file")
                    if not fs or not fs.filename:
                        raise ValueError("Chưa chọn file")
                    with tempfile.NamedTemporaryFile(delete=False, suffix=".bak") as t:
                        fs.save(t.name)
                        path = tmp = t.name
                try:
                    before = safety.restore(path)
                finally:
                    if tmp:
                        _rm(tmp)
                flash(f"Đã khôi phục. Dữ liệu ngay trước khi khôi phục được giữ ở {before}", "ok")
        except (ValueError, OSError) as e:
            flash(f"Lỗi: {e}", "err")
        return redirect(url_for("backup_view"))
    with db.connect() as con:
        lk = safety.lock_to(con)
    prev = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    return render_template("backup.html", rows=safety.list_backups(), dir1=safety.backup_dir(), dir2=db.get_setting("backup_dir2", "", main=True),
                           err=db.get_setting("backup_err", ""), lk=lk, prev=prev, db_path=os.path.abspath(db.cur_path()))


@app.get("/sao-luu/tai/<name>")
def backup_download(name):
    if not safety.NAME_RE.match(name):
        return "not found", 404
    return send_file(os.path.join(safety.backup_dir(), name), as_attachment=True, download_name=name)


@app.post("/khoa-so")
def lock_view():
    with db.connect() as con:
        if request.form.get("action") == "unlock":
            con.execute("DELETE FROM settings WHERE key='lock_to'")
            note_op("Mở khóa sổ")
            flash("Đã mở khóa sổ", "ok")
        else:
            m = request.form.get("month", "")
            if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m) or m >= date.today().strftime("%Y-%m"):
                flash("Chỉ khóa được tháng đã kết thúc", "err")
                return redirect(url_for("backup_view"))
            end = f"{m}-{calendar.monthrange(int(m[:4]), int(m[5:]))[1]:02d}"
            con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('lock_to',?)", (end,))
            note_op(f"Khóa sổ đến {end[8:]}/{end[5:7]}/{end[:4]}")
            flash(f"Đã khóa sổ đến {end[8:]}/{end[5:7]}/{end[:4]}", "ok")
    return redirect(url_for("backup_view"))


# ------------------------------------------------------------------ Dùng chung nhiều máy
@app.get("/ping")
def ping():
    return {"app": mang.APP_ID}


@app.route("/dang-nhap", methods=["GET", "POST"])
def login_view():
    if not is_lan():
        return redirect(url_for("home"))
    if request.method == "POST":
        try:
            u, sv = mang.login(request.form.get("user"), request.form.get("pw"), request.remote_addr)
            keep = session.get("lang")
            session.clear()
            session.update({"u": u, "sv": sv}, **({"lang": keep} if keep else {}))
            return redirect(url_for("home"))
        except ValueError as e:
            flash(str(e), "err")
    return render_template("login.html")


@app.post("/dang-xuat")
def logout():
    session.clear()
    return redirect(url_for("home"))


@app.route("/doi-mat-khau", methods=["GET", "POST"])
def password_view():
    if not is_lan():
        return redirect(url_for("net_view"))
    if request.method == "POST":
        f = request.form
        try:
            mang.login(g.user["name"], f.get("old"), request.remote_addr)
            if f.get("new") != f.get("new2"):
                raise ValueError("Hai lần nhập mật khẩu mới không giống nhau")
            mang.save_user(g.user["name"], g.user["role"], f.get("new") or "x")
            session["sv"] = mang.load()["users"][g.user["name"]]["sv"]
            flash("Đã đổi mật khẩu", "ok")
            return redirect(url_for("home"))
        except ValueError as e:
            flash(str(e), "err")
    return render_template("password.html")


@app.route("/dung-chung", methods=["GET", "POST"])
def net_view():
    """Chọn chế độ của máy này. Chỉ đổi được ngay trên máy đó."""
    if is_lan():
        if not is_admin():
            return redirect(url_for("home"))
        if request.method == "POST":
            return "forbidden", 403
    if request.method == "POST":
        f = request.form
        try:
            if f.get("mode") == "host":
                port = int(f.get("port") or mang.PORT)
                if not 1024 <= port <= 65535:
                    raise ValueError("Cổng phải từ 1024 đến 65535")
                if not mang.start_host(app, port):
                    raise ValueError(mang.host_status()["err"])
                mang.set_pc(mode="host", port=port)
                flash("Đã bật máy chủ", "ok")
            elif f.get("mode") == "client":
                h, p = mang.parse_server(f.get("server"))
                err = mang.ping(f"{h}:{p}")
                if err:
                    raise ValueError(err + f" ({h}:{p})")
                if mang.host_status()["on"] and f"{h}:{p}" in mang.addresses(mang.pc()["port"]) + [f"127.0.0.1:{p}", f"localhost:{p}"]:
                    raise ValueError("Đây là địa chỉ của chính máy này")
                mang.stop_host()
                mang.set_pc(mode="client", server=f"{h}:{p}")
                return redirect(url_for("home"))
            else:
                mang.stop_host()
                mang.set_pc(mode="local")
                flash("Máy này không còn dùng chung", "ok")
        except ValueError as e:
            flash(str(e), "err")
        return redirect(url_for("net_view"))
    p = mang.pc()
    with db.connect() as con:
        n_dep = con.execute("SELECT COUNT(*) FROM deposits").fetchone()[0]
    return render_template("net.html", pc=p, st=mang.host_status(), addrs=mang.addresses(p["port"]), users=mang.users(),
                           ROLES=mang.ROLES, n_dep=n_dep, netdrive=mang.on_network_drive())


@app.post("/dung-chung/nguoi-dung")
def net_users():
    f = request.form
    try:
        if f.get("action") == "del":
            mang.delete_user(f.get("name"))
            flash(f"Đã xóa người dùng {f.get('name')}", "ok")
        else:
            flash(f"Đã lưu người dùng {mang.save_user(f.get('name'), f.get('role'), f.get('pw'))}", "ok")
    except ValueError as e:
        flash(str(e), "err")
    return redirect(url_for("net_view"))


@app.route("/ket-noi", methods=["GET", "POST"])
def connect_view():
    """Trang riêng của máy trạm: không vào được máy chủ / đổi địa chỉ / thôi làm máy trạm."""
    p = mang.pc()
    if is_lan() or p["mode"] != "client":
        return redirect("/")
    err = ""
    if request.method == "POST":
        if request.form.get("action") == "local":
            mang.set_pc(mode="local")
            return redirect("/")
        try:
            h, port = mang.parse_server(request.form.get("server"))
            p["server"] = f"{h}:{port}"
            err = mang.ping(p["server"])
            if not err:
                mang.set_pc(server=p["server"])
                return redirect("/")
        except ValueError as e:
            err = str(e)
    else:
        err = mang.ping(p["server"])
        if not err and not request.args.get("edit"):
            return redirect("/")
    return render_template("connect.html", server=p["server"], err=err)


def _op_ver():
    with db.connect() as con:
        return con.execute("SELECT COALESCE(MAX(id),0) FROM oplog WHERE n>0").fetchone()[0]


@app.get("/api/moi")
def news():
    """Có thao tác nào của người khác từ lúc mở trang không."""
    since = request.args.get("since", 0, int)
    with db.connect() as con:
        r = con.execute("SELECT user, action FROM oplog WHERE id>? AND n>0 AND user<>? ORDER BY id DESC LIMIT 1", (since, safety.user())).fetchone()
    return {"user": r["user"], "action": r["action"]} if r else {}


def xlsx(fname, title, head, data, sheet=None, more=()):
    """1 bảng = 1 sheet; more = [(tên sheet, tiêu đề, cột, dữ liệu)] cho các sheet tiếp theo."""
    import openpyxl
    from openpyxl.styles import Font
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sheet, title, head, data in [(sheet, title, head, data), *more]:
        if lang() == "en":
            import i18n
            title, head = i18n.tr(title), [i18n.tr_cell(h) for h in head]
            data = [[i18n.tr_cell(c) for c in r] for r in data]
            sheet = i18n.tr_cell(sheet) if sheet else sheet
        ws = wb.create_sheet((sheet or "Sheet")[:31])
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
    if lang() == "en":
        import i18n
        fname = i18n.tr(fname)
    if db.in_review():
        fname = "RaSoat_" + fname
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=fname,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


db.init_db()
if os.path.exists(db.review_path()):
    db.init_db(db.review_path())

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    if not os.environ.get("NO_BROWSER"):
        threading.Timer(1.5, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    print(f"CongNoCN dang chay: http://127.0.0.1:{port}  (dong cua so nay de tat)")
    print(f"Du lieu: {db.DB_PATH}")
    if mang.pc()["mode"] == "host":
        mang.start_host(app, mang.pc()["port"])
    mang.make_server("127.0.0.1", port, mang.local_wsgi(app)).serve_forever()
