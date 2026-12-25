"""An toàn dữ liệu: sao lưu / khôi phục, nhật ký thao tác + hoàn tác, khóa sổ.

Nhật ký & khóa sổ dùng TRIGGER TẠM (chỉ sống trong kết nối của 1 thao tác ghi) nên không sửa cấu trúc bảng,
bản cũ của phần mềm vẫn mở được file dữ liệu.
"""
import getpass
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import date, datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS oplog(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, user TEXT, action TEXT, n INTEGER NOT NULL DEFAULT 0,
    undone_at TEXT
);
CREATE TABLE IF NOT EXISTS undo_log(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, op INTEGER NOT NULL, sql TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_undo_op ON undo_log(op);
-- hóa đơn đã gạch tiền nhưng không còn trong file nạp mới (giữ thông tin để tra)
CREATE TABLE IF NOT EXISTS pay_gone(
    invoice_no TEXT PRIMARY KEY, pay_date TEXT, contract TEXT, subscriber TEXT, customer TEXT, amount REAL, seen TEXT
);
-- phiếu đã nhắc
CREATE TABLE IF NOT EXISTS remind_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, user TEXT,
    kind TEXT NOT NULL, unit TEXT NOT NULL, d1 TEXT, d2 TEXT, channel TEXT
);
CREATE INDEX IF NOT EXISTS ix_rlog ON remind_log(kind, unit, ts);
"""
SKIP = {"oplog", "undo_log", "remind_log"}
KEEP_UNDO = 20          # số thao tác gần nhất còn hoàn tác được
KEEP_DAILY, KEEP_PRE = 30, 40
NAME_RE = re.compile(r"^congnocn_\d{8}_\d{6}_(ngay|truoc|tay)\.zip$")


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def user():
    """Người đang thao tác: tên đăng nhập (máy khác vào) hoặc tên người dùng Windows của máy chủ."""
    from flask import g, has_request_context
    if has_request_context() and g.get("user"):
        return g.user["name"]
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 - máy không có biến môi trường tên người dùng
        return ""


# ------------------------------------------------------------------ nhật ký + khóa sổ (trigger tạm)
def _q(name):
    return '"' + name + '"'


def lock_to(con):
    r = con.execute("SELECT value FROM settings WHERE key='lock_to'").fetchone()
    return (r[0] or "") if r else ""


def lock_msg(lk):
    return f"Kỳ đến {lk[8:10]}/{lk[5:7]}/{lk[:4]} đã khóa sổ, không sửa được. Mở khóa ở Cấu hình → Sao lưu / Khóa sổ."


def attach(con, op):
    """Gắn trigger tạm cho kết nối đang thực hiện thao tác `op`: ghi câu lệnh đảo ngược + chặn sửa kỳ đã khóa."""
    con.execute("PRAGMA recursive_triggers=ON")      # để INSERT OR REPLACE cũng ghi lại dòng bị thay
    sql = []
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    for t in tables:
        if t in SKIP:
            continue
        info = con.execute(f"PRAGMA table_info({_q(t)})").fetchall()
        cols = [r["name"] for r in info]
        pk = [r for r in info if r["pk"]]
        alias = len(pk) == 1 and (pk[0]["type"] or "").upper() == "INTEGER"     # cột id chính là rowid
        ins_cols = ([] if alias else ["rowid"]) + [_q(c) for c in cols]
        ins_vals = "||','||".join(([] if alias else ["OLD.rowid"]) + [f"quote(OLD.{_q(c)})" for c in cols])
        sets = "||','||".join(f"'{_q(c)}='||quote(OLD.{_q(c)})" for c in cols)
        diff = " OR ".join(f"OLD.{_q(c)} IS NOT NEW.{_q(c)}" for c in cols)
        # ghép tự động (manual=0) không ghi nhật ký: chạy lại tự ghép là có
        w = {"ins": "", "del": "", "upd": f"WHEN {diff}"}
        if t == "dep_match":
            w = {"ins": "WHEN NEW.manual=1", "del": "WHEN OLD.manual=1", "upd": f"WHEN {diff}"}
        log = f"INSERT INTO undo_log(op,sql) VALUES({int(op)},"
        sql.append(f"CREATE TEMP TRIGGER {_q('u_i_' + t)} AFTER INSERT ON main.{_q(t)} {w['ins']} BEGIN "
                   f"{log}'DELETE FROM {_q(t)} WHERE rowid='||NEW.rowid); END;")
        sql.append(f"CREATE TEMP TRIGGER {_q('u_d_' + t)} AFTER DELETE ON main.{_q(t)} {w['del']} BEGIN "
                   f"{log}'INSERT OR REPLACE INTO {_q(t)}({','.join(ins_cols)}) VALUES('||{ins_vals}||')'); END;")
        sql.append(f"CREATE TEMP TRIGGER {_q('u_u_' + t)} AFTER UPDATE ON main.{_q(t)} {w['upd']} BEGIN "
                   f"{log}'UPDATE {_q(t)} SET '||{sets}||' WHERE rowid='||NEW.rowid); END;")
    lk = lock_to(con)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", lk):
        act = f"BEGIN SELECT RAISE(ABORT,'{lock_msg(lk)}'); END;"
        for t, c, up in (("deposits", "dep_date", ["dep_date", "branch_code", "amount", "bank", "service"]),
                         ("bccs_rev", "rev_date", ["rev_date", "staff_code", "amount"]),
                         ("bccs_check", "rev_date", ["rev_date", "branch_code", "amount"]),
                         ("payment_rev", "pay_date", ["pay_date", "invoice_no", "staff_code", "amount"]),
                         ("openings", "as_of", ["service", "branch_code", "as_of", "amount"]),
                         ("bank_tx", "tx_date", ["tx_date", "account_no", "credit", "debit"])):
            sql.append(f"CREATE TEMP TRIGGER k_i_{t} BEFORE INSERT ON main.{t} WHEN NEW.{c}<='{lk}' {act}")
            sql.append(f"CREATE TEMP TRIGGER k_d_{t} BEFORE DELETE ON main.{t} WHEN OLD.{c}<='{lk}' {act}")
            ch = " OR ".join(f"OLD.{x} IS NOT NEW.{x}" for x in up)
            sql.append(f"CREATE TEMP TRIGGER k_u_{t} BEFORE UPDATE ON main.{t} WHEN "
                       f"(OLD.{c}<='{lk}' OR NEW.{c}<='{lk}') AND ({ch}) {act}")
    con.executescript("\n".join(sql))


def begin_op(con, action):
    return con.execute("INSERT INTO oplog(ts,user,action) VALUES(?,?,?)", (now(), user(), action)).lastrowid


def end_op(con, op, action=None):
    """Chốt thao tác: không thay đổi gì thì bỏ khỏi nhật ký. Trả về số dòng đã đổi."""
    n = con.execute("SELECT COUNT(*) FROM undo_log WHERE op=?", (op,)).fetchone()[0]
    if not n:
        con.execute("DELETE FROM oplog WHERE id=?", (op,))
        return 0
    con.execute("UPDATE oplog SET n=?, action=COALESCE(?,action) WHERE id=?", (n, action, op))
    con.execute("DELETE FROM undo_log WHERE op NOT IN (SELECT id FROM oplog WHERE undone_at IS NULL ORDER BY id DESC LIMIT ?)",
                (KEEP_UNDO,))
    return n


def last_op(con):
    """Thao tác gần nhất còn hoàn tác được (chỉ hoàn tác lần lượt từ mới → cũ)."""
    r = con.execute("SELECT * FROM oplog WHERE undone_at IS NULL AND n>0 ORDER BY id DESC LIMIT 1").fetchone()
    if r and con.execute("SELECT 1 FROM undo_log WHERE op=? LIMIT 1", (r["id"],)).fetchone():
        return r
    return None


def undo(con, op):
    r = last_op(con)
    if not r or r["id"] != op:
        raise ValueError("Chỉ hoàn tác được thao tác gần nhất. Mở lại trang Nhật ký để xem thao tác gần nhất.")
    con.execute("PRAGMA defer_foreign_keys=ON")
    for x in con.execute("SELECT sql FROM undo_log WHERE op=? ORDER BY seq DESC", (op,)).fetchall():
        con.execute(x[0])
    con.execute("DELETE FROM undo_log WHERE op=?", (op,))
    con.execute("UPDATE oplog SET undone_at=? WHERE id=?", (now(), op))
    import bank
    bank.auto_match(con)
    return r


# ------------------------------------------------------------------ sao lưu / khôi phục
def backup_dir():
    import db
    d = os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), "saoluu_rasoat" if db.in_review() else "saoluu_congnocn")
    os.makedirs(d, exist_ok=True)
    return d


def backup(kind="tay"):
    """Chụp CSDL (kể cả khi đang mở) → file .zip. kind: ngay | truoc (trước import/xóa) | tay."""
    import db
    d = backup_dir()
    name = f"congnocn_{datetime.now():%Y%m%d_%H%M%S}_{kind}.zip"
    out = os.path.join(d, name)
    fd, tmp = tempfile.mkstemp(suffix=".db", dir=d)
    os.close(fd)
    try:
        src, dst = sqlite3.connect(db.cur_path()), sqlite3.connect(tmp)
        try:
            src.backup(dst)
            dst.execute("DELETE FROM undo_log")      # bản sao lưu không cần dữ liệu hoàn tác
            dst.commit()
            dst.execute("VACUUM")
        finally:
            src.close()
            dst.close()
        with zipfile.ZipFile(out + ".part", "w", zipfile.ZIP_DEFLATED) as z:
            z.write(tmp, "congnocn.db")
        os.replace(out + ".part", out)
    finally:
        for p in (tmp, out + ".part"):
            if os.path.exists(p):
                os.unlink(p)
    _prune(d)
    second = db.get_setting("backup_dir2", "", main=True)
    if second and db.in_review():
        second = os.path.join(second, "saoluu_rasoat")
    err2 = ""
    if second:
        try:
            os.makedirs(second, exist_ok=True)
            shutil.copy2(out, os.path.join(second, name))
            _prune(second)
        except OSError as e:
            err2 = f"Không chép được bản sao lưu sang {second}: {e}"
    db.set_setting("backup_err", err2)
    return name


def _prune(d):
    for kind, keep in (("ngay", KEEP_DAILY), ("truoc", KEEP_PRE), ("tay", KEEP_PRE)):
        fs = sorted(f for f in os.listdir(d) if NAME_RE.match(f) and f.endswith(f"_{kind}.zip"))
        for f in fs[:-keep]:
            os.unlink(os.path.join(d, f))


def list_backups():
    d = backup_dir()
    out = []
    for f in sorted((f for f in os.listdir(d) if NAME_RE.match(f)), reverse=True):
        p = f.split("_")
        out.append({"name": f, "ts": f"{p[1][:4]}-{p[1][4:6]}-{p[1][6:]} {p[2][:2]}:{p[2][2:4]}:{p[2][4:]}",
                    "kind": p[3][:-4], "size": os.path.getsize(os.path.join(d, f))})
    return out


_day = {}


def daily_backup():
    """1 bản mỗi ngày, trước thao tác đầu tiên trong ngày. Lỗi (đầy đĩa…) không chặn công việc, hiện ở trang chủ."""
    import db
    t = f"{date.today():%Y%m%d}"
    if _day.get(db.in_review()) == t:
        return
    _day[db.in_review()] = t
    try:
        if not any(b["kind"] == "ngay" and b["name"].split("_")[1] == t for b in list_backups()):
            backup("ngay")
    except Exception as e:  # noqa: BLE001
        db.set_setting("backup_err", f"Sao lưu tự động bị lỗi: {e}")


def restore(path):
    """Thay toàn bộ dữ liệu hiện tại bằng bản sao lưu (.zip hoặc .db). Luôn chụp dữ liệu hiện tại trước."""
    import db
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                names = [n for n in z.namelist() if n.lower().endswith(".db")]
                if not names:
                    raise ValueError("File zip không có dữ liệu CongNoCN (.db)")
                with z.open(names[0]) as a, open(tmp, "wb") as b:
                    shutil.copyfileobj(a, b)
        else:
            shutil.copyfile(path, tmp)
        src = sqlite3.connect(tmp)
        try:
            try:
                ok = src.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                names = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            except sqlite3.DatabaseError:
                ok, names = False, set()
            if not ok or not {"deposits", "branches", "payment_rev", "bccs_rev"} <= names:
                raise ValueError("File không phải bản sao lưu CongNoCN hợp lệ")
            rs = "settings" in names and src.execute("SELECT 1 FROM settings WHERE key='book' AND value='rs'").fetchone() is not None
            if rs != db.in_review():
                raise ValueError("Bản sao lưu này là của " + ("Sổ rà soát" if rs else "sổ hàng ngày") + ", không khôi phục vào sổ đang mở được")
            keep = {k: db.get_setting(k, "") for k in ("backup_dir2", "lang")}
            before = backup("truoc")
            dst = sqlite3.connect(db.cur_path(), timeout=30)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        db.init_db()
        for k, v in keep.items():
            if v:
                db.set_setting(k, v)
        return before
    finally:
        os.unlink(tmp)
