"""Kết nối & khởi tạo CSDL SQLite."""
import os
import sqlite3

import sys



def _writable(d):
    # os.access không đáng tin trên Windows (Program Files) -> thử ghi file thật
    try:
        t = os.path.join(d, ".congnocn_write_test")
        with open(t, "w"):
            pass
        os.remove(t)
        return True
    except OSError:
        return False


def _data_dir():
    """Thư mục lưu dữ liệu.
    - Chạy bằng python: cạnh mã nguồn.
    - Windows exe portable: cạnh file exe (nếu ghi được), bản cài trong Program Files: %LOCALAPPDATA%\\CongNoCN.
    - macOS app: ~/Library/Application Support/CongNoCN.
    """
    if not getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(__file__))
    if sys.platform == "darwin":
        d = os.path.expanduser("~/Library/Application Support/CongNoCN")
    else:
        d = os.path.dirname(sys.executable)
        if not _writable(d):
            d = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "CongNoCN")
    os.makedirs(d, exist_ok=True)
    return d


_HERE = _data_dir()
DB_PATH = os.environ.get("CONGNO_DB", os.path.join(_HERE, "congnocn.db"))

BANKS = ["BNU", "BNCTL", "MANDIRI", "MOSAN", "BRI"]
SERVICES = ["BCCS", "PAYMENT"]
UNMAPPED = "__CHUA_MAP"

DEFAULT_BRANCHES = [
    ("BC01", "Business center Dili"), ("BC02", "Business center Ainaro"), ("BC03", "Business center Covalima"),
    ("BC04", "Business center Ermera"), ("BC05", "Business center Manufahi"), ("BC06", "Business center Baucau"),
    ("BC07", "Business center Lautem"), ("BC08", "Business center Viqueque"), ("BC09", "Business center Bobonaro"),
    ("BC10", "Business center Oecusse"), ("BC11", "Business center Aileu"), ("BC12", "Business center Liquica"),
    ("BC13", "Business center Manatuto"), ("BC14", "Business center Head office"), ("BC15", "Sales Controlling Dept"),
    ("BC16", "Business center Dili 02"), ("BC18", "Business center Dili 05"), ("BC19", "DiLSH10"),
    ("BRANCH01", "BRANCH01"), ("BRANCH02", "BRANCH02"), ("BRANCH03", "BRANCH03"), ("BRANCH04", "BRANCH04"),
    ("DILSH07", "FBB Tech Team"), ("VTL", "Telemor"),
]

SCHEMA = """
-- Danh mục đối tượng trên phần mềm tài chính (ERP)
CREATE TABLE IF NOT EXISTS erp_objects(
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS branches(
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);
-- Mapping nhân viên -> chi nhánh. source = BCCS | PAYMENT
CREATE TABLE IF NOT EXISTS staff_map(
    source TEXT NOT NULL,
    staff_code TEXT NOT NULL,
    staff_name TEXT,
    branch_code TEXT,
    hint TEXT,
    PRIMARY KEY(source, staff_code)
);
-- Quy tắc tiền tố: mã NV bắt đầu bằng prefix -> chi nhánh (dùng khi NV chưa map riêng)
CREATE TABLE IF NOT EXISTS prefix_rules(
    source TEXT NOT NULL,
    prefix TEXT NOT NULL,
    branch_code TEXT NOT NULL,
    PRIMARY KEY(source, prefix)
);
CREATE TABLE IF NOT EXISTS import_batches(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    filename TEXT,
    date_from TEXT, date_to TEXT,
    rows INTEGER, total REAL,
    check_msg TEXT,
    created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS bccs_rev(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rev_date TEXT NOT NULL,
    staff_code TEXT NOT NULL,
    staff_name TEXT,
    amount REAL NOT NULL,
    batch_id INTEGER
);
CREATE INDEX IF NOT EXISTS ix_bccs_date ON bccs_rev(rev_date);
-- Tổng theo chi nhánh từ sheet TH_CN (để đối chiếu mapping)
CREATE TABLE IF NOT EXISTS bccs_check(
    rev_date TEXT NOT NULL,
    branch_code TEXT NOT NULL,
    amount REAL NOT NULL,
    PRIMARY KEY(rev_date, branch_code)
);
-- Nguồn doanh thu chi nhánh từng ngày BCCS: TH_CN (lấy thẳng) hoặc CT_NV (tính qua mapping NV)
CREATE TABLE IF NOT EXISTS bccs_days(
    rev_date TEXT PRIMARY KEY,
    src TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS payment_rev(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pay_date TEXT NOT NULL,
    contract TEXT, subscriber TEXT, customer TEXT, address TEXT,
    amount REAL NOT NULL,
    invoice_no TEXT,
    staff_code TEXT NOT NULL,
    staff_name TEXT,
    service TEXT,
    bc_name TEXT,
    batch_id INTEGER
);
CREATE INDEX IF NOT EXISTS ix_pay_date ON payment_rev(pay_date);
CREATE TABLE IF NOT EXISTS deposits(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dep_date TEXT NOT NULL,
    branch_code TEXT NOT NULL,
    amount REAL NOT NULL,
    bank TEXT NOT NULL,
    service TEXT NOT NULL,
    note TEXT,
    created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_dep ON deposits(service, dep_date);
-- Khách chuyển khoản ghi nhận theo từng hóa đơn cước (invoice_no ổn định khi nạp lại file)
-- mode: 'new' = khoản nộp được tạo khi ghi nhận HĐ; 'alloc' = phân bổ từ khoản nộp có sẵn (1 khoản nộp -> nhiều HĐ)
CREATE TABLE IF NOT EXISTS pay_match(
    invoice_no TEXT NOT NULL,
    deposit_id INTEGER NOT NULL,
    amount REAL NOT NULL,
    mode TEXT NOT NULL DEFAULT 'new',
    PRIMARY KEY(invoice_no, deposit_id)
);
-- Ngày lễ: không tính là ngày làm việc khi xác định hạn nộp doanh thu BCCS (Chủ nhật luôn được bỏ qua)
CREATE TABLE IF NOT EXISTS holidays(
    day TEXT PRIMARY KEY,
    name TEXT
);
CREATE TABLE IF NOT EXISTS settings(
    key TEXT PRIMARY KEY,
    value TEXT
);
-- Số dư đầu kỳ khi bắt đầu dùng phần mềm
CREATE TABLE IF NOT EXISTS openings(
    service TEXT NOT NULL,
    branch_code TEXT NOT NULL,
    as_of TEXT NOT NULL,
    amount REAL NOT NULL,
    PRIMARY KEY(service, branch_code)
);
"""


def review_path():
    """File của Sổ rà soát, nằm cạnh file dữ liệu chính."""
    return os.path.splitext(DB_PATH)[0] + "_rasoat.db"


def in_review():
    """Yêu cầu hiện tại đang làm việc trên Sổ rà soát (gate() trong app.py đặt g.book)."""
    try:
        from flask import g, has_request_context
        return has_request_context() and g.get("book") == "rs"
    except ImportError:
        return False


def cur_path():
    return review_path() if in_review() else DB_PATH


def connect(path=None):
    """path=None: sổ đang mở. Chỉ định path: mở thẳng 1 sổ, không gắn nhật ký của thao tác hiện tại."""
    con = sqlite3.connect(path or cur_path(), timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    if path:
        return con
    try:                                  # đang trong 1 thao tác ghi (POST/DELETE): bật nhật ký hoàn tác + khóa sổ
        from flask import g, has_request_context
        op = g.get("op") if has_request_context() else None
    except ImportError:
        op = None
    if op:
        import safety
        safety.attach(con, op)
    return con


def init_db(path=None):
    with connect(path) as con:
        con.executescript(SCHEMA)
        if (path or cur_path()) == review_path():
            import rasoat
            con.executescript(rasoat.SCHEMA)
        import bank
        bank.init(con)
        import uninv
        uninv.ensure(con)
        import safety
        con.executescript(safety.SCHEMA)
        import chohd
        con.executescript(chohd.SCHEMA)
        import trunghd
        con.executescript(trunghd.SCHEMA)
        cols = [r[1] for r in con.execute("PRAGMA table_info(branches)")]
        if "erp_code" not in cols:        # nâng cấp CSDL cũ
            con.execute("ALTER TABLE branches ADD COLUMN erp_code TEXT")
        pcols = [r[1] for r in con.execute("PRAGMA table_info(pay_match)")]
        if "mode" not in pcols:           # nâng cấp: cho phép 1 HĐ nhận tiền từ nhiều khoản nộp
            con.executescript("""
                ALTER TABLE pay_match RENAME TO pay_match_old;
                CREATE TABLE pay_match(invoice_no TEXT NOT NULL, deposit_id INTEGER NOT NULL, amount REAL NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'new', PRIMARY KEY(invoice_no, deposit_id));
                INSERT INTO pay_match(invoice_no, deposit_id, amount, mode) SELECT invoice_no, deposit_id, amount, 'new' FROM pay_match_old;
                DROP TABLE pay_match_old;""")
        import thugach
        thugach.migrate(con)
        dcols = [r[1] for r in con.execute("PRAGMA table_info(deposits)")]
        if "pend_note" not in dcols:      # ghi chú phần tiền Payment chưa gạch (vd: KH chưa nghiệm thu)
            con.execute("ALTER TABLE deposits ADD COLUMN pend_note TEXT")
        if "reserved" not in dcols:       # khoản nộp PAYMENT dùng để phân bổ tay cho HĐ: số dư giữ lại, không FIFO
            con.execute("ALTER TABLE deposits ADD COLUMN reserved INTEGER NOT NULL DEFAULT 0")
        if "dep_time" not in dcols:       # giờ nộp (HH:MM) để kiểm tra mốc 10h
            con.execute("ALTER TABLE deposits ADD COLUMN dep_time TEXT")
        if "dep_bccs" not in cols:        # cấu hình chi nhánh được phép nhập tiền nộp theo dịch vụ
            con.execute("ALTER TABLE branches ADD COLUMN dep_bccs INTEGER NOT NULL DEFAULT 1")
            con.execute("ALTER TABLE branches ADD COLUMN dep_payment INTEGER NOT NULL DEFAULT 1")
        # chống trùng hóa đơn Payment: dọn bản trùng cũ (giữ dòng mới nhất) rồi khóa duy nhất theo số hóa đơn
        con.execute("DELETE FROM payment_rev WHERE invoice_no<>'' AND id NOT IN "
                    "(SELECT MAX(id) FROM payment_rev WHERE invoice_no<>'' GROUP BY invoice_no)")
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_pay_invoice ON payment_rev(invoice_no) WHERE invoice_no<>''")
        scols = [r[1] for r in con.execute("PRAGMA table_info(staff_map)")]
        if "first_seen" not in scols:     # NV mới: ngày xuất hiện lần đầu + đã xác nhận mapping chưa
            con.execute("ALTER TABLE staff_map ADD COLUMN first_seen TEXT")
            con.execute("ALTER TABLE staff_map ADD COLUMN confirmed INTEGER NOT NULL DEFAULT 0")
            con.execute("UPDATE staff_map SET confirmed=1")
        if con.execute("SELECT COUNT(*) FROM branches").fetchone()[0] == 0:
            for c, n in DEFAULT_BRANCHES:       # danh mục chi nhánh mặc định (theo TH_CN)
                con.execute("INSERT INTO branches(code,name) VALUES(?,?)", (c, n))
        con.execute("INSERT OR IGNORE INTO branches(code,name,active) VALUES(?,?,0)",
                    (UNMAPPED, "(Chưa mapping chi nhánh)"))


def get_setting(key, default=None, main=False):
    with connect(DB_PATH if main else None) as con:
        r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def set_setting(key, value, main=False):
    with connect(DB_PATH if main else None) as con:
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, value))
