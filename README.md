# CongNoCN – Theo dõi công nợ chi nhánh (BCCS & Payment)

Ứng dụng web chạy nội bộ (Python Flask + SQLite), thư mục `CongNoCN/`.

## Cài & chạy
- Windows: cài Python 3.10+, bấm đúp `CongNoCN/run.bat`.
- Hoặc: `pip install -r CongNoCN/requirements.txt` rồi `python CongNoCN/app.py`, mở http://127.0.0.1:5000
- Dữ liệu lưu ở `CongNoCN/congnocn.db` (đổi bằng biến môi trường `CONGNO_DB`). Sao lưu = copy file này.
- Dùng chung nhiều máy trong mạng nội bộ: Cấu hình → Dùng chung nhiều máy. Một máy bật máy chủ (cổng mặc định 5080), thêm người dùng; máy khác chọn "Kết nối tới máy chủ" hoặc mở trình duyệt vào địa chỉ đó. Không đặt file dữ liệu trên ổ mạng, không mở cổng ra Internet (HTTP không mã hóa).
- Cấu hình dùng chung và mật khẩu (đã băm) ở `congnocn_mang.json` cạnh file dữ liệu, không nằm trong bản sao lưu.

## Quy trình hằng ngày
1. **Nạp doanh thu**: file BCCS (đọc sheet `CT_NV`, đối chiếu tổng với `TH_CN`, `TH_CTY`) và file PAYMENT.
   - BCCS ghi đè theo ngày doanh thu; nếu file xuất nhiều ngày thì phải chọn ngày.
   - PAYMENT ghi đè theo khoảng ngày của file (From–To) → xuất lũy kế không bị trùng.
2. **Mapping** nhân viên → chi nhánh (chỉ làm 1 lần cho NV mới):
   - BCCS: danh mục chi nhánh lấy từ `TH_CN`; bảng *Đối chiếu với TH_CN* cho biết mapping đúng chưa (lệch = 0).
   - PAYMENT: user gạch nợ (cột M); tự gợi ý theo mã `BCxx` trong user.
   - Có quy tắc tiền tố (VD `VTL_AIN*` → BC02) để map hàng loạt.
3. **Nhập tiền nộp**: ngày, chi nhánh, số tiền, ngân hàng (BNU, BNCTL, MANDIRI, MOSAN, BRI), dịch vụ (BCCS/PAYMENT), ghi chú.

## Nguyên tắc tính
- Công nợ = Doanh thu − Tiền nộp, tách 2 nhóm BCCS và PAYMENT.
- BCCS: hạn nộp = ngày bán + 1 (trước 10h). Nợ quá hạn cuối ngày D = DT đến hết D−1 chưa nộp đến hết D.
- PAYMENT: chỉ giảm khi nhập tiền khách chuyển khoản; theo dõi tuổi nợ từ ngày gạch nợ, xem chi tiết từng khách (FIFO).
- Tiền nộp phân bổ FIFO vào khoản cũ nhất → tuổi nợ: chưa đến hạn, 1-3, 4-7, 8-30, >30 ngày.

## Báo cáo
Theo ngày / tháng / chu kỳ (từ–đến), sổ chi tiết chi nhánh, cước chờ khách chuyển khoản; tất cả xuất Excel.

## Bản portable để chạy thử (Windows, không cần cài Python)
- GitHub tự đóng gói mỗi lần cập nhật nhánh `main`: tab **Actions → Build portable (Windows)** → chọn lần chạy mới nhất → tải `CongNoCN-portable-win64` ở mục *Artifacts*.
- Giải nén, bấm đúp `CongNoCN/CongNoCN.exe` → ứng dụng mở trong cửa sổ riêng, không cần trình duyệt (dùng WebView2 có sẵn trên Windows 10/11; máy thiếu WebView2 sẽ tự mở bằng trình duyệt). Dữ liệu lưu ở `congnocn.db` cạnh file exe → test xong xóa file này là sạch.
- Phát hành chính thức: tạo tag `v1.0.0` → file zip được đính kèm vào trang Releases.
