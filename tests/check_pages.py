"""Kiểm tra nhanh trước khi phát hành: mọi trang mở được (HTTP 200) và mọi đoạn JavaScript trong trang
hợp lệ ở cả 2 ngôn ngữ (bản dịch có thể làm hỏng chuỗi JS). Cần Node.js.
Chạy:  python tests/check_pages.py"""
import os
import re
import subprocess
import sys
import tempfile

os.environ.setdefault("CONGNO_DB", os.path.join(tempfile.mkdtemp(), "check.db"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "CongNoCN"))
import app as A  # noqa: E402

PAGES = ["/", "/hd-huy", "/cho-hoa-don", "/thu-gach-no", "/thu-gach-no?view=day", "/thu-gach-no?view=dep", "/thu-gach-no?view=inv&src=auto&by=at", "/nop-tien?gach=1", "/nhat-ky", "/sao-luu", "/dung-chung", "/kiem-tra-import", "/chua-lap-hd", "/chua-lap-hd?branch=__CHUA_MAP&zero=1", "/nop-tien", "/nhac-no", "/nap-doanh-thu", "/sao-ke", "/doi-chieu", "/tuan-thu", "/nop-hom-nay",
         "/bao-cao?service=BCCS", "/bao-cao?service=PAYMENT", "/bao-cao-erp", "/so-chi-tiet", "/cuoc-ton",
         "/mapping/BCCS", "/mapping/PAYMENT", "/chi-nhanh", "/erp", "/ngay-le", "/hd-chua-gach", "/nhac-no?kind=PAYMENT", "/cuoc-ton?branch=BC19&view=staff", "/cuoc-ton?branch=BC19&view=month"]
c = A.app.test_client()
bad = 0
PAGES += ["/ra-soat", "/huong-dan", "/hd-trung", "/hd-trung?state=ALL&type=GAN", "/api/tim?q=BC19", "/so-chi-tiet?branch=BC01"]
RS = ["@", "/ra-soat", "/ra-soat?view=sosanh", "/ra-soat?view=sua", "/ra-soat?view=file", "/ra-soat/chot", "/", "/nop-tien", "/doi-chieu", "/chi-nhanh", "/sao-luu"]
for lang in ("en", "vi"):
    c.get("/lang/" + lang)
    for u in PAGES + RS:
        if u == "@":                       # các trang sau xem trong Sổ rà soát
            c.post("/ra-soat/mo")
            continue
        r = c.get(u)
        if r.status_code != 200:
            print("HTTP", r.status_code, lang, u)
            bad += 1
            continue
        for i, js in enumerate(re.findall(r"<script>(.*?)</script>", r.get_data(as_text=True), re.S)):
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
                f.write(js)
            p = subprocess.run(["node", "--check", f.name], capture_output=True, text=True)
            os.unlink(f.name)
            if p.returncode:
                print("JS ERROR", lang, u, "script", i, p.stderr.strip().splitlines()[-1])
                bad += 1
    c.post("/ra-soat/ve")
print("OK" if not bad else f"{bad} lỗi")
sys.exit(1 if bad else 0)
