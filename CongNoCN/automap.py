"""Tự động mapping nhân viên BCCS -> chi nhánh (danh mục TH_CN) và chi nhánh -> ERP.

Quy tắc đọc mã nhân viên của CT_NV (theo thứ tự ưu tiên):
 1. Có mã BCxx trong mã NV            : VTL_BC19_ANHDV, VTL_DIL_BC16_X  -> BC19, BC16
 2. Bắt đầu bằng Bn (B1C01, B2S1, B3_) : -> BRANCH0n
 3. Mã bộ phận                          : MAR -> BC15 (Sales Controlling), FBB -> DILSH07 (FBB Tech Team)
 4. Tên/viết tắt địa bàn                : VTL_AIN_, JEFRI_AINARO, LIQFD00001 -> chi nhánh có tên địa bàn đó
 5. Cộng tác viên CLxx đứng riêng       : theo chi nhánh của mã có cùng CLxx (VD B1C01_CL94 -> CL94)
 6. Còn lại có tiền tố VTL               : -> VTL (Telemor)
Sau đó dùng sheet TH_CN để cân đối: nếu 1 NV có doanh thu đúng bằng phần lệch giữa 2 chi nhánh thì chuyển NV đó.
"""
import re

from db import UNMAPPED

# viết tắt địa bàn -> từ khóa trong tên chi nhánh (sheet TH_CN)
DISTRICTS = {
    "AIL": "aileu", "AILEU": "aileu", "AIN": "ainaro", "AINARO": "ainaro", "BAU": "baucau", "BAUCAU": "baucau",
    "BOB": "bobonaro", "BOBONARO": "bobonaro", "COL": "covalima", "COV": "covalima", "COVALIMA": "covalima",
    "DIL": "dili", "DILI": "dili", "ERM": "ermera", "ERMERA": "ermera", "LAT": "lautem", "LAUTEM": "lautem",
    "LIQ": "liquica", "LIQUICA": "liquica", "MAF": "manufahi", "MANUFAHI": "manufahi", "MAN": "manatuto",
    "MANATUTO": "manatuto", "OEC": "oecusse", "OECUSSE": "oecusse", "VIQ": "viqueque", "VIQUEQUE": "viqueque",
}
DEPTS = {"MAR": "BC15", "FBB": "DILSH07", "BC15": "BC15"}
# chi nhánh không có mã riêng trong danh mục ERP -> đối tượng ERP mặc định
ERP_DEFAULTS = {"BC14": "VTL_Branch_0001", "DILSH07": "VTL_Branch_0001", "VTL": "VTL_Branch_0001"}


def _branch_catalog(con):
    rows = con.execute("SELECT code, name FROM branches WHERE code NOT LIKE '\\_\\_%' ESCAPE '\\'").fetchall()
    codes = {r["code"].upper(): r["code"] for r in rows}
    by_district = {}
    for r in rows:
        nm = r["name"].lower()
        for kw in set(DISTRICTS.values()):
            # chọn chi nhánh "gốc" của địa bàn (tên ngắn nhất, VD 'Business center Dili' thay vì 'Dili 02')
            if kw in nm and (kw not in by_district or len(nm) < len(by_district[kw][1])):
                by_district[kw] = (r["code"], nm)
    return codes, {k: v[0] for k, v in by_district.items()}


def guess(code, codes, by_district, cl_map):
    u = code.upper()
    parts = [p for p in re.split(r"[_\-]", u) if p]
    for p in parts:                                     # 1
        if re.fullmatch(r"BC\d{2}", p) and p in codes:
            return codes[p], f"mã {p}"
    m = re.match(r"^B(\d)(?:[CS]\d*)?_", u)              # 2
    if m:
        c = f"BRANCH{int(m.group(1)):02d}"
        if c in codes:
            return codes[c], f"B{m.group(1)} → {c}"
    for p in parts[:3]:                                  # 3
        if p in DEPTS and DEPTS[p] in codes:
            return codes[DEPTS[p]], f"bộ phận {p}"
    # 4: chỉ áp cho mã cửa hàng/NV nội bộ (VTL_AIN_..., LIQFD00001); mã kiểu JEFRI_AINARO là 1 người bán
    #    cho nhiều địa bàn nên KHÔNG suy ra chi nhánh từ địa bàn
    for p in (parts if parts and (parts[0] == "VTL" or len(parts) == 1) else []):
        for tok in (p, p[:3]):
            kw = DISTRICTS.get(tok)
            if kw and kw in by_district and (tok == p or re.match(r"^[A-Z]{3}[A-Z]{2}\d+$", p)):
                return by_district[kw], f"địa bàn {tok}"
    if re.fullmatch(r"CL\d+", u) and u in cl_map:        # 5
        return cl_map[u], "CTV cùng mã"
    if parts and parts[0] == "VTL" and "VTL" in codes:   # 6
        return codes["VTL"], "VTL"
    return None, None


def auto_map_bccs(con, overwrite=False):
    """Gán chi nhánh cho NV BCCS. overwrite=False: chỉ gán NV chưa có chi nhánh."""
    codes, by_district = _branch_catalog(con)
    staff = con.execute("SELECT staff_code, branch_code FROM staff_map WHERE source='BCCS'").fetchall()
    result = {}
    for s in staff:
        if s["branch_code"] and not overwrite:
            continue
        br, why = guess(s["staff_code"], codes, by_district, {})
        if br:
            result[s["staff_code"]] = (br, why)
    # CTV đứng riêng: lấy theo mã có cùng hậu tố CLxx
    cl_map = {}
    for s in staff:
        m = re.search(r"_(CL\d+)$", s["staff_code"].upper())
        br = result.get(s["staff_code"], (s["branch_code"], None))[0]
        if m and br:
            cl_map.setdefault(m.group(1), br)
    for s in staff:
        if s["staff_code"] not in result and (overwrite or not s["branch_code"]):
            br, why = guess(s["staff_code"], codes, by_district, cl_map)
            if br:
                result[s["staff_code"]] = (br, why)
    for code, (br, why) in result.items():
        con.execute("UPDATE staff_map SET branch_code=?, hint=? WHERE source='BCCS' AND staff_code=?",
                    (br, f"tự động: {why}", code))
    movable = set(result) | {r[0] for r in con.execute(
        "SELECT staff_code FROM staff_map WHERE source='BCCS' AND (branch_code IS NULL OR branch_code='')")}
    moved = balance_with_th_cn(con, movable)
    return len(result), moved


def balance_with_th_cn(con, movable):
    """Dùng tổng chi nhánh trong TH_CN để sửa: chuyển NV có doanh thu khớp đúng phần lệch."""
    from ledger import mapping_check
    days = [r[0] for r in con.execute("SELECT DISTINCT rev_date FROM bccs_check ORDER BY 1 DESC")]
    moved = 0
    for day in days:
        for _ in range(50):
            diff = {r["branch"]: r["diff"] for r in mapping_check(con, day)}
            over = {b: d for b, d in diff.items() if d > 0.005}     # gán thừa
            under = {b: -d for b, d in diff.items() if d < -0.005}  # gán thiếu
            if not over or not under:
                break
            staff = con.execute("SELECT r.staff_code, SUM(r.amount) amt, COALESCE(NULLIF(m.branch_code,''), ?) br FROM bccs_rev r "
                                "JOIN staff_map m ON m.source='BCCS' AND m.staff_code=r.staff_code "
                                "WHERE r.rev_date=? GROUP BY r.staff_code", (UNMAPPED, day)).fetchall()
            hit = None
            cands = [x for x in staff if x["staff_code"] in movable and x["br"] in over and x["amt"] > 0.005]
            for b, need in sorted(under.items(), key=lambda t: -t[1]):
                pick = subset_sum(cands, need, over)
                if pick:
                    hit = (pick, b)
                    break
            if not hit:
                break
            for code in hit[0]:
                con.execute("UPDATE staff_map SET branch_code=?, hint='tự động: cân đối theo TH_CN' "
                            "WHERE source='BCCS' AND staff_code=?", (hit[1], code))
                movable.discard(code)
                moved += 1
    return moved


def subset_sum(cands, need, over, max_items=1):
    """Chỉ chuyển khi 1 NV khớp đúng phần lệch (nhiều NV ghép lại dễ khớp ngẫu nhiên → sai).
    Tìm nhóm NV (ít người nhất, tối đa max_items) có tổng doanh thu đúng bằng `need` (làm tròn cent),
    và không lấy của chi nhánh nào nhiều hơn phần đang gán thừa."""
    target = round(need * 100)
    items = [(round(c["amt"] * 100), c) for c in cands if 0 < round(c["amt"] * 100) <= target]
    best = {0: []}                                   # tổng -> danh sách chỉ số (ít phần tử nhất)
    for i, (v, _) in enumerate(items):
        for tot, lst in list(best.items()):
            t = tot + v
            if t <= target and len(lst) < max_items and (t not in best or len(best[t]) > len(lst) + 1):
                best[t] = lst + [i]
        if len(best) > 400000:
            break
    if target not in best:
        return None
    pick = [items[i][1] for i in best[target]]
    taken = {}
    for c in pick:
        taken[c["br"]] = taken.get(c["br"], 0) + c["amt"]
    if any(v > over[b] + 0.006 for b, v in taken.items()):
        return None
    return [c["staff_code"] for c in pick]
