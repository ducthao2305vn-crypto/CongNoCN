"""Danh sách việc cần làm hôm nay (trang chủ). Mỗi việc: mức độ, nội dung, đường dẫn tới đúng chỗ xử lý."""
from datetime import date, timedelta
from urllib.parse import urlencode

import db
import ledger


def _u(path, **kw):
    return path + "?" + urlencode(kw)


def missing_days(con, a, b):
    """Các ngày trong [a, b] (đến hôm qua) chưa nạp BCCS; bỏ ngày nghỉ, trừ thứ trong tuần từng có doanh thu."""
    first = con.execute("SELECT MIN(rev_date) FROM bccs_days").fetchone()[0]
    if not first:
        return []
    hol = ledger.holidays(con)
    have = {r[0] for r in con.execute("SELECT rev_date FROM bccs_days")}
    wd = {date.fromisoformat(x).weekday() for x in have}
    b = min(b, (date.today() - timedelta(days=1)).isoformat())
    out, x = [], date.fromisoformat(max(first, a))
    while x.isoformat() <= b:
        s = x.isoformat()
        if s not in have and (not hol.is_off(s) or x.weekday() in wd):
            out.append(s)
        x += timedelta(days=1)
    return out


def dm(days):
    """Danh sách ngày dạng 19/12, chỉ hiện 7 ngày cuối."""
    return (["…"] if len(days) > 7 else []) + [f"{d[8:]}/{d[5:7]}" for d in days[-7:]]


def todo(con, tchk):
    t = date.today()
    today, yday = t.isoformat(), (t - timedelta(days=1)).isoformat()
    since = max((t - timedelta(days=45)).isoformat(), "2000-01-01")
    lk = (con.execute("SELECT value FROM settings WHERE key='lock_to'").fetchone() or [""])[0] or ""
    if lk >= since:
        since = (date.fromisoformat(lk) + timedelta(days=1)).isoformat()
    out = []

    def add(level, text, url, act):
        out.append({"level": level, "text": text, "url": url, "act": act})

    tn = [r for r in tchk if r["status"] in ("NOPAY", "PART")]
    if tn:
        add("bad", f"{len(tn)} đơn vị chưa nộp đủ tiền BCCS hôm nay – thiếu {sum(r['left'] for r in tn):,.2f}", "/nop-hom-nay", "Xem")

    # ---- dữ liệu chưa nạp
    miss = missing_days(con, since, yday)
    if miss:
        add("bad", f"Chưa nạp BCCS {len(miss)} ngày: " + ", ".join(f"{m[8:]}/{m[5:7]}" for m in miss[-7:]) + (" …" if len(miss) > 7 else ""),
            "/nap-doanh-thu", "Nạp file")
    p = con.execute("SELECT MAX(date_to) FROM import_batches WHERE kind='PAYMENT'").fetchone()[0]
    if p and p < yday:
        add("warn", f"Payment mới nạp đến {p[8:]}/{p[5:7]}", "/nap-doanh-thu", "Nạp file")
    old = [r for r in con.execute("SELECT a.account_no, a.bank, MAX(t.tx_date) m FROM bank_accounts a JOIN bank_tx t ON t.account_no=a.account_no "
                                  "WHERE a.purpose='THU' GROUP BY a.account_no") if r["m"] < (t - timedelta(days=3)).isoformat()]
    if old:
        add("warn", "Sao kê đã cũ: " + ", ".join(f"{r['bank']} …{r['account_no'][-4:]} (đến {r['m'][8:]}/{r['m'][5:7]})" for r in old), "/nap-doanh-thu", "Nạp file")

    # ---- chờ xử lý
    n, a = con.execute("SELECT COUNT(*), COALESCE(SUM(credit),0) FROM bank_tx WHERE cls='CHO' AND credit>0 AND tx_date>=?", (since,)).fetchone()
    if n:
        add("warn", f"{n} giao dịch sao kê chờ phân loại – {a:,.2f}", _u("/sao-ke", cls="CHO", d1=since, d2=today), "Phân loại")
    n, a = con.execute("SELECT COUNT(*), COALESCE(SUM(credit),0) FROM bank_tx WHERE cls='DT' AND credit>0 AND tx_date>=? "
                       "AND id NOT IN (SELECT tx_id FROM dep_match)", (since,)).fetchone()
    if n:
        add("warn", f"{n} khoản tiền đã về ngân hàng nhưng chưa nhập tay – {a:,.2f}", _u("/nop-tien", d1=since, d2=today) + "#stmtbox", "Nhập")
    # khoản nộp mà sao kê của ngân hàng đó đã nạp tới ngày nộp nhưng không thấy tiền
    n, a = con.execute("SELECT COUNT(*), COALESCE(SUM(d.amount),0) FROM deposits d JOIN (SELECT a.bank, MAX(t.tx_date) m FROM bank_accounts a "
                       "JOIN bank_tx t ON t.account_no=a.account_no GROUP BY a.bank) s ON s.bank=d.bank "
                       "WHERE d.dep_date>=? AND d.dep_date<=s.m AND d.id NOT IN (SELECT deposit_id FROM dep_match)", (since,)).fetchone()
    if n:
        add("bad", f"{n} khoản nộp đã nhập nhưng không thấy trên sao kê – {a:,.2f}", _u("/nop-tien", d1=since, d2=today, f_match="no"), "Kiểm tra")
    n, a = con.execute("SELECT COUNT(*), COALESCE(SUM(r),0) FROM (SELECT d.amount-COALESCE((SELECT SUM(m.amount) FROM pay_match m WHERE m.deposit_id=d.id),0) r "
                       "FROM deposits d WHERE d.service='PAYMENT' AND d.dep_date>=? AND COALESCE(d.pend_note,'')='' AND d.id NOT IN (SELECT deposit_id FROM dep_wait)) WHERE r>0.005", (since,)).fetchone()
    if n:
        add("warn", f"{n} khoản nộp Payment chưa gạch hết hóa đơn – còn {a:,.2f}", _u("/nop-tien", d1=since, d2=today, f_service="PAYMENT"), "Gạch HĐ")
    import chohd
    ws = chohd.waiting(con)
    n = sum(w["status"] != "WAIT" for w in ws)
    if n:
        add("bad", f"{n} account nộp trước đã có hóa đơn nhưng app không tự gạch được", "/cho-hoa-don", "Xử lý")
    n = sum(w["status"] == "WAIT" and w["days"] > 30 for w in ws)
    if n:
        add("warn", f"{n} account nộp trước chờ hóa đơn quá 30 ngày", "/cho-hoa-don", "Kiểm tra")
    ov = ledger.pay_over(con)
    if ov:
        add("bad", f"{len(ov)} hóa đơn đã hủy / giảm tiền nhưng còn giữ {sum(r['excess'] for r in ov):,.2f} của khoản nộp", "/hd-huy", "Xử lý")

    import trunghd
    dg = [g for g in trunghd.groups(con, since) if g["state"] == "NEW" and g["type"] in trunghd.STRONG]
    if dg:
        add("warn", f"{len(dg)} account nghi xuất trùng hóa đơn – có thể thừa {sum(g['extra'] for g in dg):,.2f}", _u("/hd-trung", d1=since, d2=today), "Kiểm tra")
    # ---- mapping, nhắc
    for r in con.execute("SELECT source, COUNT(*) n FROM staff_map WHERE confirmed=0 GROUP BY source"):
        add("warn", f"{r['n']} nhân viên {r['source']} mới chờ xác nhận chi nhánh", f"/mapping/{r['source']}?only=new", "Xác nhận")
    n = con.execute("SELECT COUNT(*) FROM staff_map WHERE (branch_code IS NULL OR branch_code='') AND source='PAYMENT'").fetchone()[0]
    if n:
        add("bad", f"{n} user PAYMENT chưa mapping chi nhánh", "/mapping/PAYMENT", "Mapping")

    import mang
    st = mang.host_status()
    if st["err"]:
        add("bad", f"Máy khác chưa vào được: {st['err']}", "/dung-chung", "Kiểm tra")
    if mang.on_network_drive():
        add("bad", "File dữ liệu đang nằm trên ổ mạng: nhiều máy cùng mở có thể làm hỏng file. Hãy chuyển sang Dùng chung nhiều máy", "/dung-chung", "Xem")
    err = (con.execute("SELECT value FROM settings WHERE key='backup_err'").fetchone() or [""])[0]
    if err:
        add("bad", err, "/sao-luu", "Kiểm tra")
    elif not (con.execute("SELECT value FROM settings WHERE key='backup_dir2'").fetchone() or [""])[0]:
        add("info", "Bản sao lưu đang nằm cùng máy với dữ liệu — nên chọn thêm 1 thư mục trên USB / OneDrive", "/sao-luu", "Chọn thư mục")
    return sorted(out, key=lambda x: {"bad": 0, "warn": 1, "info": 2}[x["level"]])
