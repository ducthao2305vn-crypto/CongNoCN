"""Song ngữ Anh / Việt. Mặc định tiếng Anh; chọn ngôn ngữ bằng cookie 'lang' (nút EN | VI trên thanh menu).

Giao diện viết bằng tiếng Việt; khi chọn English, trang HTML / JSON / file Excel được dịch bằng bảng dưới
(cụm dài thay trước, cụm ngắn chỉ thay khi đứng riêng trong 1 ô/nhãn để không dịch nhầm dữ liệu).
"""
import re

EN = {
    # ---- menu / tiêu đề
    "CongNoCN - Công nợ chi nhánh": "CongNoCN - Branch Receivables",
    "CongNoCN - Quản lý công nợ chi nhánh": "CongNoCN - Branch Receivables",
    "Tổng quan": "Dashboard", "Nhập tiền nộp": "Deposits", "Nạp doanh thu": "Import revenue",
    "Sao kê NH": "Bank statements", "Đối chiếu NH": "Bank reconciliation", "Báo cáo BCCS": "BCCS report",
    "Báo cáo Payment": "Payment report", "Sổ chi tiết CN": "Branch ledger", "Payment theo HĐ": "Payment by invoice",
    "NV BCCS (tham khảo)": "BCCS staff (reference)", "Mapping Payment": "Payment mapping",
    "Chi nhánh / Số dư đầu": "Branches / Opening", "Đối tượng ERP": "ERP objects", "Báo cáo ERP": "ERP report",
    # ---- tổng quan
    "Xem theo": "View by", "Một ngày": "Single day", "Từ ngày → đến ngày": "Date range",
    "Ngày xem công nợ": "As-of date", "BCCS – dư nợ cuối kỳ": "BCCS – closing balance",
    "BCCS – quá hạn (sau 10h N+1)": "BCCS – overdue (after 10:00 D+1)",
    "Payment – chờ khách chuyển khoản": "Payment – awaiting customer transfer", "Tổng công nợ": "Total receivable",
    "Theo đối tượng ERP": "By ERP object", "Chi tiết BCCS": "BCCS detail", "Chi tiết Payment": "Payment detail",
    "Công nợ BCCS theo đơn vị": "BCCS receivable by unit", "Công nợ PAYMENT": "PAYMENT receivable",
    "— bán ngày N phải nộp trước 10h ngày N+1": "— sales of day D must be deposited before 10:00 on D+1",
    "— chờ khách chuyển khoản · tích \"Hiện nhân viên\" để xem theo user gạch nợ, bấm \"HĐ\" để xem/ghi nhận từng hóa đơn":
        "— awaiting customer transfer · tick \"Show staff\" to see by collector, click \"INV\" to view/record invoices",
    "Hiện doanh thu từng nhân viên": "Show revenue per staff", "Hiện nhân viên còn nợ": "Show staff outstanding",
    "Hiện tuổi nợ": "Show aging", "Lần nạp dữ liệu gần nhất": "Latest imports",
    "mới đã tự thêm vào danh mục (đã gợi ý chi nhánh/ERP) →": "new, auto-added to the list (branch/ERP suggested) →",
    "chưa mapping chi nhánh →": "not mapped to a branch →", "mapping ngay": "map now",
    "Hiện đối tượng BCCS": "Show BCCS units", "Hiện đối tượng Payment": "Show Payment units",
    "bấm vào 1 dòng ERP để mở/đóng riêng dòng đó": "click an ERP row to expand/collapse it",
    # ---- bảng công nợ
    "Nợ đầu ngày": "Opening (day)", "(phải nộp trước 10h)": "(due before 10:00)", "Dư nợ đầu kỳ": "Opening balance",
    "Dư nợ cuối kỳ": "Closing balance", "Dư nợ cuối": "Closing", "Doanh thu": "Revenue", "Đã nộp": "Deposited",
    "Nợ quá hạn (BCCS)": "Overdue (BCCS)", "Quá hạn (BCCS)": "Overdue (BCCS)", "Nợ quá hạn": "Overdue",
    "Chưa đến hạn": "Not yet due", "1-3 ngày": "1-3 days", "4-7 ngày": "4-7 days", "8-30 ngày": "8-30 days",
    "> 30 ngày": "> 30 days", "&gt; 30 ngày": "&gt; 30 days", "Nợ cũ nhất": "Oldest debt", "Ngày nợ cũ nhất": "Oldest debt date",
    "TỔNG CỘNG": "GRAND TOTAL", "Mã ERP / Chi nhánh": "ERP code / Branch", "Mã ERP": "ERP code",
    "(chưa map ERP)": "(no ERP)", "(CHƯA MAP ERP)": "(NO ERP)", "(Chưa mapping chi nhánh)": "(Unmapped branch)",
    "PS Nợ (Doanh thu)": "Debit (Revenue)", "PS Có (Đã nộp)": "Credit (Deposited)", "PS Nợ (DT)": "Debit (Rev.)",
    "PS Có (Nộp)": "Credit (Dep.)", "Đối tượng": "Object", "ngày bán)": "selling days)",
    "(Chênh lệch TH_CN / không có chi tiết NV)": "(TH_CN difference / no staff detail)",
    "(Chênh lệch TH_CN / số dư đầu / không có NV)": "(TH_CN difference / opening / no staff)",
    "(Số dư đầu kỳ)": "(Opening balance)", "(Tiền nộp thừa chưa phân bổ)": "(Unallocated overpayment)",
    "Công nợ theo đối tượng ERP (dạng cây)": "Receivables by ERP object (tree)",
    "Xuất Excel (dạng cây)": "Export Excel (tree)",
    # ---- báo cáo
    "Báo cáo công nợ": "Receivable report", "Loại": "Type", "Theo ngày": "Daily", "Theo tháng": "Monthly",
    "Theo chu kỳ (từ-đến)": "Period (from-to)", "Theo chu kỳ": "Period", "Tháng": "Month", "Xem": "View",
    "Xuất Excel chênh lệch": "Export differences", "Xuất Excel": "Export Excel",
    ". Tuổi nợ tính tại cuối ngày": ". Aging measured at end of", ", tiền nộp phân bổ cho khoản phát sinh cũ nhất trước (FIFO).":
        ", deposits allocated to the oldest items first (FIFO).",
    "Hạn nộp = ngày bán + 1 (trước 10h). Nợ quá hạn = phần doanh thu đến hết ngày":
        "Due = sales day + 1 (before 10:00). Overdue = revenue up to end of",
    "− 1 chưa được nộp đến hết ngày": "− 1 not deposited by end of",
    "Payment không có hạn N+1; số dư là tiền cước đã gạch nợ chờ khách chuyển khoản.":
        "Payment has no D+1 deadline; balance = collected bills awaiting customer transfer.",
    "Sổ chi tiết công nợ chi nhánh": "Branch receivable ledger", "Doanh thu (Nợ)": "Revenue (Dr)",
    "Nộp tiền (Có)": "Deposit (Cr)", "Số dư đầu kỳ": "Opening balance", "Cộng kỳ": "Period total",
    "Chi tiết các lần nộp": "Deposit details", "Số dư": "Balance",
    # ---- nhập tiền
    "Nhập tiền chi nhánh nộp": "Branch deposits", "Ngày nộp": "Deposit date",
    "Chi nhánh (gõ mã hoặc tên)": "Branch (type code or name)", "VD: BC01 hoặc Ainaro": "e.g. BC01 or Ainaro",
    "Số tiền": "Amount", "Ngân hàng": "Bank", "Dịch vụ": "Service", "Ghi chú": "Note", "Lưu (Enter)": "Save (Enter)",
    "Lưu sửa (Enter)": "Save changes (Enter)", "Hủy sửa (Esc)": "Cancel edit (Esc)",
    "hủy sửa · sau khi lưu con trỏ về ô Số tiền, giữ nguyên ngày/chi nhánh/ngân hàng/dịch vụ để nhập tiếp ·":
        "cancel edit · after saving the cursor returns to Amount, keeping date/branch/bank/service for the next entry ·",
    "ở mỗi dòng: lấy lại chi nhánh, ngân hàng, dịch vụ, ghi chú — chỉ cần sửa ngày và số tiền ·":
        "on each row: reuses branch, bank, service, note — only change date and amount ·",
    "chi nhánh chỉ hiện các đơn vị đang BẬT cho dịch vụ (": "only branches ENABLED for the service are listed (",
    "Nhập nhiều dòng / dán từ Excel": "Multi-row entry / paste from Excel",
    "Nhập nhiều dòng (dán từ Excel)": "Multi-row entry (paste from Excel)", "Mỗi dòng:": "Each row:",
    "Ngày | Chi nhánh | Số tiền | Ngân hàng | Dịch vụ | Ghi chú": "Date | Branch | Amount | Bank | Service | Note",
    "(copy các cột từ Excel rồi dán, cách nhau bằng Tab). Bỏ trống Ngày/Ngân hàng/Dịch vụ → lấy theo ô nhập phía trên.":
        "(copy the columns from Excel and paste, tab-separated). Blank Date/Bank/Service → taken from the form above.",
    "Lưu tất cả": "Save all",
    "Import file (.xlsx/.xls/.csv): Ngày | Chi nhánh | Số tiền | Ngân hàng | Dịch vụ | Ghi chú":
        "Import file (.xlsx/.xls/.csv): Date | Branch | Amount | Bank | Service | Note",
    "NH mặc định (nếu file trống)": "Default bank (if blank)", "DV mặc định": "Default service",
    "Tải file mẫu": "Download template", "Tìm (ghi chú, số tiền…)": "Search (note, amount…)",
    "Hôm nay": "Today", "Tháng này": "This month", "Nhập lúc": "Entered at", "Chép": "Copy", "Sửa": "Edit",
    "Xóa": "Delete", "Chép sang ô nhập: chỉ sửa ngày & số tiền": "Copy to form: only change date & amount",
    "chưa xác định — gõ thêm hoặc chọn trong danh sách": "not identified — keep typing or pick from the list",
    "Chưa chọn đúng chi nhánh": "Please select a valid branch", "Chưa nhập số tiền": "Please enter an amount",
    "Đã chép ": "Copied ", " — nhập ngày & số tiền rồi Enter": " — enter date & amount then press Enter",
    "Đã sửa ": "Updated ", "Đã lưu ": "Saved ", "Lỗi kết nối: ": "Connection error: ", "Xóa khoản ": "Delete deposit ",
    " của ": " of ", " ngày ": " on ", "khoản)": "items)", "Tổng (": "Total (",
    "Import tiền nộp: lưu": "Deposit import: saved", "dòng, lỗi": "rows, errors", "Số tiền phải khác 0": "Amount must not be 0",
    "Số tiền không hợp lệ": "Invalid amount", "Không có chi nhánh": "Unknown branch", "đang TẮT nhập tiền": "is DISABLED for deposits of",
    "phải là BCCS hoặc PAYMENT": "must be BCCS or PAYMENT", "không hợp lệ": "is invalid", "Dịch vụ '": "Service '",
    "Ngân hàng '": "Bank '",
    "MẪU NHẬP TIỀN NỘP (từ dòng 4; Ngày dd/mm/yyyy; Chi nhánh = mã; Ngân hàng: ":
        "DEPOSIT IMPORT TEMPLATE (from row 4; Date dd/mm/yyyy; Branch = code; Bank: ",
    "; Dịch vụ: BCCS/PAYMENT)": "; Service: BCCS/PAYMENT)", "ví dụ - xóa dòng này": "example - delete this row",
    "Ngày": "Date", "Chi nhánh": "Branch", "Nhập tiền BCCS": "BCCS deposits", "Nhập tiền Payment": "Payment deposits",
    # ---- nạp doanh thu
    "Nạp doanh thu từ hệ thống": "Import revenue from the system", "Loại file": "File type",
    "PAYMENT (gạch nợ cước)": "PAYMENT (bill collection)", "Ngày doanh thu BCCS": "BCCS revenue date",
    "bỏ trống: lấy ngày trong file (bắt buộc khi nạp nhiều file)": "blank: use the date inside the file (required for multiple files)",
    "chọn được nhiều file (giữ Ctrl/Shift)": "multiple files allowed (hold Ctrl/Shift)", "Nạp": "Import",
    "BCCS: ghi đè doanh thu của ngày đã chọn. PAYMENT: ghi đè toàn bộ gạch nợ trong khoảng ngày của file (From date → To date), nên xuất lại file lũy kế cũng không bị trùng.":
        "BCCS: overwrites revenue of the chosen day. PAYMENT: overwrites all collections within the file's date range (From → To), so re-importing a cumulative file never duplicates.",
    "Kết quả nạp": "Import result", "Kết quả": "Result", "Nguồn chi nhánh": "Branch source", "Tổng tiền": "Total amount",
    "Kiểm tra": "Checks", "Thành công": "Success", "Kiểm tra mapping nhân viên": "Check staff mapping",
    "Xóa dữ liệu đã nạp": "Delete imported data", "Cả hai": "Both", "Xóa theo khoảng ngày": "Delete date range",
    "Chỉ xóa doanh thu đã nạp. Tiền nộp, mapping nhân viên, chi nhánh, mapping ERP được giữ nguyên. Muốn xóa 1 lần nạp cụ thể: bấm \"xóa\" ở bảng lịch sử bên dưới.":
        "Deletes imported revenue only. Deposits, staff mapping, branches and ERP mapping are kept. To delete one import, click \"delete\" in the history below.",
    "Lịch sử nạp": "Import history", "Lúc": "Time", "Dòng còn lại": "Rows left", "đã bị ghi đè": "overwritten",
    "Dòng": "Rows", "Tổng": "Total", "file thành công": "files succeeded", "nhân viên mới đã tự thêm vào danh mục và gợi ý chi nhánh/ERP — vào trang mapping, lọc 'NV mới' để xác nhận.":
        "new staff auto-added with suggested branch/ERP — open the mapping page, filter 'New staff' to confirm.",
    "CẢNH BÁO: file xuất cột 'Tổng tiền' (K) = 0 nhưng có Sub Total. Đã tính lại":
        "WARNING: column 'Total' (K) is 0 but Sub Total exists. Recalculated",
    "= Sub Total - Chiết khấu. Nên xuất lại file từ hệ thống để đối chiếu.": "= Sub Total - Discount. Please re-export the file to verify.",
    "File không có sheet TH_CN: doanh thu chi nhánh được tính theo mapping nhân viên":
        "No TH_CN sheet: branch revenue computed from staff mapping", "(menu NV BCCS) - kiểm tra NV chưa map.": "(BCCS staff menu) - check unmapped staff.",
    "KHỚP": "MATCH", "LỆCH": "DIFF", "không có dữ liệu": "no data", "Lỗi đọc file": "File read error", "LỖI": "ERROR",
    "Tổng NV vs dòng Total": "Staff total vs Total row", "Tổng CN (TH_CN) vs Total TH_CN": "Branch total (TH_CN) vs Total TH_CN",
    "Tổng chi tiết": "Detail total", "dòng tổng": "total row", "Chưa chọn file": "No file selected",
    "Đã xóa lần nạp": "Deleted import", "Đã xóa": "Deleted", "dòng doanh thu": "revenue rows", "từ": "from", "đến": "to",
    "Khoảng ngày không hợp lệ": "Invalid date range", "Không tìm thấy lần nạp": "Import not found",
    "Đã chọn 'Ngày doanh thu' nhưng nạp nhiều file: bỏ qua ngày chọn, mỗi file lấy ngày ghi trong file.":
        "'Revenue date' ignored for multiple files: each file uses its own date.",
    "không đọc được ngày trong file (dòng 'From date ... to date')": "cannot read the date in the file ('From date ... to date' line)",
    "hãy chọn 'Ngày doanh thu' và nạp riêng file này": "choose a 'Revenue date' and import this file alone",
    "file có khoảng ngày": "file covers dates", "File BCCS không có sheet CT_NV": "BCCS file has no CT_NV sheet",
    # ---- mapping
    "Mapping nhân viên": "Staff mapping", "→ chi nhánh → ERP": "→ branch → ERP",
    "Nhân viên mới xuất hiện trong file doanh thu được": "New staff appearing in revenue files are",
    "tự thêm vào danh mục": "added automatically",
    ", tự gợi ý chi nhánh và đối tượng ERP (theo mapping chi nhánh → ERP). Kiểm tra rồi bấm Lưu để xác nhận.":
        ", with a suggested branch and ERP object (branch → ERP mapping). Review and click Save to confirm.",
    "Công nợ BCCS đã tính": "BCCS receivables are computed", "thẳng theo chi nhánh của sheet TH_CN": "directly by branch from the TH_CN sheet",
    ". Trang này chỉ để tham khảo doanh thu theo nhân viên (CT_NV), mapping ở đây": ". This page is for staff revenue reference (CT_NV); mapping here",
    "không ảnh hưởng": "does not affect", "số công nợ.": "receivable figures.",
    "Tự động mapping nhân viên": "Auto-map staff", "Gán lại cả NV đã map": "Re-map already mapped staff",
    "Quy tắc theo tiền tố": "Prefix rules", "(NV chưa map riêng mà mã bắt đầu bằng tiền tố sẽ vào chi nhánh này)":
        "(staff without an explicit mapping whose code starts with the prefix go to this branch)",
    "Tiền tố mã NV": "Staff code prefix", "Thêm": "Add", "Đối chiếu với TH_CN": "Reconcile with TH_CN",
    "DT theo mapping (CT_NV)": "Revenue by mapping (CT_NV)", "Lệch": "Difference", "Hiển thị": "Show",
    "NV mới chờ xác nhận (": "New staff awaiting confirmation (", "Chưa map": "Unmapped", "Tất cả": "All", "Tìm": "Search",
    "Lọc": "Filter", "Mã NV": "Staff code", "Tên": "Name", "Lý do gán": "Mapping reason",
    "Business center trong file (KH)": "Business center in file (customer)", "Tổng DT": "Total revenue",
    "Ngày cuối": "Last date", "-- chưa map --": "-- unmapped --", "Lưu mapping": "Save mapping",
    "& xác nhận NV mới": "& confirm new staff", "Không có nhân viên nào.": "No staff.", "MỚI": "NEW",
    "Đã lưu mapping": "Mapping saved", "Tự động gán": "Auto-mapped", "nhân viên, cân đối theo TH_CN chuyển": "staff, TH_CN balancing moved",
    "tự động: cân đối theo TH_CN": "auto: TH_CN balancing", "tự động:": "auto:", "địa bàn": "district", "bộ phận": "department",
    "CTV cùng mã": "same collaborator code", "mã": "code",
    # ---- chi nhánh / ERP
    "Danh mục chi nhánh": "Branch list", "Mã": "Code", "Dùng": "Active", "Lưu": "Save",
    "Chi nhánh được tự thêm từ sheet TH_CN khi nạp file BCCS. Có thể thêm/sửa tay, bỏ chọn \"Dùng\" để ẩn.":
        "Branches are added automatically from the TH_CN sheet. You can add/edit manually; untick \"Active\" to hide.",
    "Cấu hình nhập tiền nộp": "Deposit entry settings", "Bật/tắt chi nhánh được phép chọn ở màn hình": "Enable/disable branches selectable on the",
    ", riêng cho BCCS và Payment. Tắt chỉ ẩn khỏi ô chọn khi nhập tiền mới; dữ liệu, báo cáo và tiền đã nhập vẫn giữ nguyên. Bấm nút để bật/tắt ngay, hoặc tích nhiều ô rồi \"Lưu cấu hình\".":
        " screen, separately for BCCS and Payment. Disabling only hides the branch when entering new deposits; data, reports and existing deposits are kept. Click a button to toggle, or tick several boxes and \"Save settings\".",
    "Lưu cấu hình": "Save settings", "chọn tất cả": "select all",
    "Số dư công nợ đầu kỳ (khi bắt đầu dùng phần mềm)": "Opening receivable balances (when starting to use the app)",
    "Tính đến ngày": "As of", "Số dư (để trống = xóa)": "Balance (blank = delete)",
    "Nạp từ Excel (cột: Dịch vụ, Mã chi nhánh hoặc Mã ERP, Ngày chốt, Số dư)": "Import from Excel (columns: Service, Branch code or ERP code, Cut-off date, Balance)",
    "Nạp số dư": "Import balances",
    "Số dư đầu kỳ được coi là đã đến hạn. Không nạp doanh thu/nộp tiền trước ngày này để tránh tính trùng.":
        "Opening balances are treated as due. Do not import revenue/deposits before this date to avoid double counting.",
    "Đã nạp": "Imported", "dòng số dư đầu kỳ.": "opening balance rows.",
    "Mapping chi nhánh → đối tượng phần mềm tài chính (ERP)": "Branch → financial software object (ERP) mapping",
    "File danh mục ERP (.xls/.xlsx: cột A mã, cột B tên)": "ERP list file (.xls/.xlsx: column A code, column B name)",
    "Nạp danh mục": "Import list", "Thêm tay": "Add manually", "Tự gán lại các dòng trống": "Auto-fill empty rows",
    "Quy tắc: trùng mã (BC01 = BC01); BRANCH01..04 → VTL_Branch_0001..0004. Kiểm tra lại vì tên có thể khác.":
        "Rules: same code (BC01 = BC01); BRANCH01..04 → VTL_Branch_0001..0004. Please review, names may differ.",
    "Chi nhánh (từ file doanh thu)": "Branch (from revenue file)", "Lưu mapping ERP": "Save ERP mapping",
    "Danh mục ERP": "ERP list", "Chi nhánh đã gán": "Mapped branches", "chưa có chi nhánh nào": "no branch yet",
    "Đã lưu mapping ERP": "ERP mapping saved", "đối tượng ERP, tự gán được": "ERP objects, auto-mapped",
    "chi nhánh. Kiểm tra lại các dòng còn trống.": "branches. Please review empty rows.", "Tự gán được": "Auto-mapped",
    "chi nhánh": "branches", "(ẩn)": "(hidden)",
    # ---- payment theo hóa đơn
    "Công nợ Payment theo hóa đơn": "Payment receivables by invoice", "-- chọn --": "-- select --",
    "NV gạch nợ": "Collector", "Tìm KH / HĐ / hợp đồng": "Search customer / invoice / contract", "Đến ngày": "To date",
    "Hiện cả HĐ đã CK": "Include paid invoices",
    "Tích các hóa đơn khách đã chuyển khoản rồi bấm \"Ghi nhận\" → tạo khoản nộp PAYMENT gắn đúng hóa đơn đó. Tiền nộp nhập chung ở màn hình Nhập tiền (không gắn HĐ) được trả cho số dư đầu kỳ rồi hóa đơn cũ nhất trước.":
        "Tick the invoices the customer has paid and click \"Record\" → creates a PAYMENT deposit linked to those invoices. General deposits entered on the Deposits screen (not linked) pay the opening balance first, then the oldest invoices.",
    "Còn nợ:": "Outstanding:", "hóa đơn)": "invoices)", "· Số dư đầu kỳ còn:": "· Opening balance left:",
    "Tiền nộp chung chưa phân bổ hết:": "Unallocated general deposits:", "Ngày gạch nợ": "Collection date",
    "Số ngày": "Days", "Hợp đồng": "Contract", "Mã KH": "Customer ID", "Tên KH": "Customer", "Số HĐ": "Invoice no",
    "Đã CK": "Paid", "Còn nợ": "Outstanding", "Ghi nhận": "Recorded", "Bỏ ghi nhận": "Undo record",
    "Đã chọn:": "Selected:", "Ngày khách CK": "Transfer date", "Ghi nhận khách đã chuyển khoản": "Record customer transfer",
    "phân bổ tiền nộp chung": "allocated from general deposits", "Chưa tích hóa đơn nào": "No invoice ticked",
    "Đã ghi nhận khách chuyển khoản": "Recorded customer transfer", "cho": "for", "hóa đơn": "invoices",
    "Đã bỏ ghi nhận chuyển khoản của hóa đơn": "Invoice transfer record removed",
    "Các hóa đơn đã chọn không còn nợ (hoặc đã ghi nhận) tại ngày CK": "Selected invoices are not outstanding (or already recorded) at the transfer date",
    "Địa chỉ": "Address", "Tên NV": "Staff name",
    # ---- sao kê / đối chiếu
    "Sao kê ngân hàng": "Bank statements", "— chỉ dùng để đối chiếu với tiền nộp nhập tay, không làm giảm công nợ":
        "— used only to reconcile manual deposits; does not reduce receivables",
    "File sao kê (BNU *_CMOV.csv, BNCTL account-…-statement.csv, MANDIRI Acc_Statement_….xls) — chọn được nhiều file":
        "Statement files (BNU *_CMOV.csv, BNCTL account-…-statement.csv, MANDIRI Acc_Statement_….xls) — multiple allowed",
    "Nạp sao kê": "Import statements",
    "Nạp lại sao kê trùng ngày không bị nhân đôi (giao dịch đã có sẽ bỏ qua). Tài khoản mới được tự thêm: ngân hàng đoán theo định dạng file, THU/CHI đoán theo số giao dịch thu/chi — kiểm tra ở bảng dưới.":
        "Re-importing overlapping statements never duplicates (existing transactions are skipped). New accounts are added automatically: bank guessed from the file format, COLLECTION/PAYMENT guessed from in/out counts — review below.",
    "Tài khoản": "Account", "Loại TK": "Account type", "Giao dịch": "Transactions", "Mới": "New", "Đã có": "Existing",
    "Tổng tiền vào": "Total inflow", "Tài khoản ngân hàng": "Bank accounts", "Chuyên thu": "Collection",
    "Chuyên chi": "Disbursement", "Số TK": "Account no", "Tên gợi nhớ": "Alias", "Từ → đến": "From → to",
    "Chờ xác nhận": "Pending confirmation", "Doanh thu (DT)": "Revenue (DT)", "Nội bộ / không tính": "Internal / excluded",
    ": tiền vào mặc định là doanh thu (DT).": ": inflows default to revenue (DT).", ": tiền vào mặc định là": ": inflows default to",
    "— có thể nhân viên nộp nhầm doanh thu; kế toán chọn \"Doanh thu\" (nộp nhầm, vẫn đối chiếu) hoặc \"Nội bộ\" (chuyển quỹ, hoàn tiền…)":
        "— staff may have deposited revenue by mistake; accountant picks \"Revenue\" (wrong account, still reconciled) or \"Internal\" (fund transfer, refund…)",
    ". Diễn giải có chữ fund transfer / charges / comissão / interest… tự xếp Nội bộ.":
        ". Descriptions containing fund transfer / charges / comissão / interest… are set to Internal automatically.",
    "Từ": "From", "Đến": "To", "Tất cả tiền vào": "All inflows", "Tiền ra (chi)": "Outflows",
    "Diễn giải": "Description", "Tiền vào": "In", "Tiền ra": "Out", "Phân loại": "Classification",
    "Chi nhánh nộp (tùy chọn)": "Depositing branch (optional)", "Lưu phân loại": "Save classification",
    "Đã lưu phân loại": "Classification saved", "Đã lưu TK": "Account saved",
    "Đối chiếu tiền nộp nhập tay ↔ sao kê ngân hàng": "Manual deposits ↔ bank statement reconciliation",
    "Lệch ngày tối đa": "Max date gap",
    "Ghép từng khoản: cùng ngân hàng, cùng số tiền, lệch ngày ≤": "Item matching: same bank, same amount, date gap ≤",
    "ngày. Chỉ tính tiền vào đã phân loại": "days. Only inflows classified as",
    ". Kết quả chỉ để kiểm tra, không thay đổi công nợ.": " are counted. For checking only; receivables are not changed.",
    "Tổng hợp theo ngân hàng": "Summary by bank", "Nhập tay": "Manual", "Sao kê (DT)": "Statement (Rev.)",
    "Chênh lệch": "Difference", "Số khoản nhập tay": "Manual items", "Đã khớp": "Matched", "Số GD sao kê": "Statement items",
    "TK chi – chờ xác nhận": "Disb. acct – pending", "(chưa có sao kê)": "(no statement)",
    "Nhập tay nhưng KHÔNG thấy trên sao kê (": "Entered manually but NOT on statement (",
    "Có trên sao kê nhưng CHƯA nhập tay (": "On statement but NOT entered manually (",
    "Tiền vào TK chuyên chi – chờ xác nhận (": "Inflows to disbursement accounts – pending (",
    "Chưa tính vào đối chiếu. Nếu là doanh thu nhân viên nộp nhầm → vào Sao kê NH chọn \"Doanh thu\".":
        "Not reconciled yet. If it is revenue deposited by mistake → set it to \"Revenue\" in Bank statements.",
    "Các khoản đã khớp (": "Matched items (", "Ngày nhập": "Entry date", "Ngày sao kê": "Statement date",
    "Diễn giải sao kê": "Statement description", "nhập": "enter", "phân loại": "classify", "xác nhận": "confirm",
    "Loại chênh lệch": "Difference type", "Nhập tay - không có trên sao kê": "Manual - not on statement",
    "Sao kê - chưa nhập tay": "Statement - not entered", "TK chuyên chi - chờ xác nhận": "Disbursement acct - pending",
    "Dịch vụ / TK": "Service / Account", "Ghi chú / Diễn giải": "Note / Description",
    "ĐỐI CHIẾU TIỀN NỘP NHẬP TAY VỚI SAO KÊ": "RECONCILIATION OF MANUAL DEPOSITS WITH STATEMENTS",
    # ---- excel tiêu đề
    "CÔNG NỢ THEO ĐỐI TƯỢNG ERP": "RECEIVABLES BY ERP OBJECT", "CÔNG NỢ PAYMENT THEO HÓA ĐƠN": "PAYMENT RECEIVABLES BY INVOICE",
    "SỔ CHI TIẾT CÔNG NỢ": "RECEIVABLE LEDGER", "CÔNG NỢ": "RECEIVABLES", "TỪ": "FROM", "ĐẾN": "TO",
    "SỐ DƯ CÔNG NỢ ĐẦU KỲ (điền cột Ngày yyyy-mm-dd hoặc dd/mm/yyyy và Số dư; dòng trống số dư được bỏ qua)":
        "OPENING RECEIVABLE BALANCES (fill Date yyyy-mm-dd or dd/mm/yyyy and Balance; rows with blank balance are skipped)",
    "Mã CN": "Branch code", "Tên chi nhánh": "Branch name", "Mã chi nhánh": "Branch code", "Ngày chốt": "Cut-off date",
    "Ngày khách CK": "Transfer date", "Mã ERP / Chi nhánh": "ERP code / Branch", "Tên ERP": "ERP name",
    "Mã đối tượng ERP": "ERP code", "Tên đối tượng ERP": "ERP name", "Chi nhánh (phần mềm)": "Branch (app)",
    "Phát sinh Nợ (Doanh thu)": "Debit (Revenue)", "Phát sinh Có (Đã nộp)": "Credit (Deposited)",
    "Ngày gạch nợ": "Collection date", "Dịch vụ": "Service",
    "Kỳ báo cáo": "Period", "Gạch nợ": "Collected", "Khách CK": "Transferred", "lưu ·": "save ·", "HĐ – ": "INV – ",
    "Từ ngày": "From date",
    "File CT_NV không có chi nhánh, cần gán mỗi mã NV (cột A) cho 1 chi nhánh (danh mục lấy từ sheet TH_CN). Dùng bảng \"Đối chiếu với TH_CN\" bên dưới để biết đã map đúng chưa (lệch = 0 là đúng).":
        "The CT_NV sheet has no branch: map each staff code (column A) to a branch (list from the TH_CN sheet). Use the \"Reconcile with TH_CN\" table below to check the mapping (difference = 0 is correct).",
    "Đọc mã NV: BCxx → BCxx; B1..B4 → BRANCH01..04; MAR → BC15; FBB → DILSH07; tên/viết tắt địa bàn (AIN, BAU, JEFRI_ERMERA, LIQFD…) → BC của địa bàn; CTV CLxx theo mã cùng CLxx; VTL còn lại → VTL. Sau đó cân đối với TH_CN. Tự chạy mỗi khi nạp file BCCS (chỉ cho NV chưa map). Cột \"Gợi ý\" ghi lý do.":
        "Reads staff codes: BCxx → BCxx; B1..B4 → BRANCH01..04; MAR → BC15; FBB → DILSH07; district names/abbreviations (AIN, BAU, LIQFD…) → that district's BC; collaborator CLxx follows the same CLxx code; other VTL → VTL. Then balanced against TH_CN. Runs on every BCCS import (unmapped staff only). The reason column explains each mapping.",
    "User gạch nợ (cột M). Tự gợi ý theo mã BCxx trong user, hoặc theo Business center nếu user chỉ gạch nợ trong 1 BC. Lưu ý: 1 user có thể gạch nợ cho khách ở nhiều BC — công nợ vẫn tính cho chi nhánh của user.":
        "Collector user (column M). Suggested from the BCxx code in the user, or the Business center if the user collects in only one BC. Note: one user may collect for customers in several BCs — the receivable still belongs to the user's branch.",
    "Theo dõi": "Monitor", "Báo cáo ▾": "Reports ▾", "Cấu hình ▾": "Settings ▾", "Nhập liệu": "Entry", "Cấu hình": "Settings",
    "Tuân thủ nộp tiền BCCS": "BCCS deposit compliance", "Tuân thủ nộp doanh thu BCCS": "BCCS deposit compliance",
    "TUÂN THỦ NỘP DOANH THU BCCS": "BCCS DEPOSIT COMPLIANCE", "Từ ngày bán": "Sales from", "Đến ngày bán": "Sales to",
    "Quy định: doanh thu bán ngày N phải nộp trước 10h ngày làm việc kế tiếp (bỏ qua Chủ nhật và": "Rule: sales of day D must be deposited before 10:00 on the next working day (skipping Sundays and",
    "ngày lễ": "holidays", "Ngày lễ": "Holidays",
    "). Tiền nộp của chi nhánh được trả cho số dư đầu kỳ rồi ngày bán cũ nhất trước (FIFO). Tiền nộp chỉ có ngày, không có giờ: nộp trong ngày hạn được coi là đúng hạn.":
        "). Branch deposits pay the opening balance first, then the oldest sales day (FIFO). Deposits carry a date but no time: a deposit on the due date counts as on time.",
    "Đúng hạn": "On time", "Nộp đủ nhưng trễ": "Paid late", "Quá hạn chưa nộp đủ": "Overdue, not fully paid", "Chưa đến hạn": "Not yet due",
    "Không có doanh thu": "No sales", "Chủ nhật / ngày lễ": "Sunday / holiday", "Tổng hợp theo chi nhánh": "Summary by branch",
    "(chi nhánh kém tuân thủ nhất ở trên)": "(least compliant branches first)", "Số ngày bán": "Sales days", "Nộp trễ": "Late",
    "Quá hạn chưa nộp": "Overdue", "Tỷ lệ đúng hạn (ngày)": "On-time rate (days)", "Tỷ lệ đúng hạn (tiền)": "On-time rate (amount)",
    "Tiền nộp trễ/thiếu": "Late/short amount", "Đang quá hạn": "Currently overdue", "Trễ tối đa": "Max delay",
    "Ngày bán": "Sales day", "Hạn nộp": "Due date", "Nộp trong hạn": "Paid on time", "Trạng thái": "Status", "Nộp đủ ngày": "Fully paid on",
    "Trễ": "Late", "Bảng theo ngày bán": "Matrix by sales day", "Tỷ lệ": "Rate",
    "Ô cam ghi số ngày nộp trễ. Rê chuột lên ô để xem doanh thu, hạn nộp và số đã nộp trong hạn.": "Orange cells show days late. Hover a cell for revenue, due date and amount paid on time.",
    "Ngày lễ và Chủ nhật không tính là ngày làm việc: doanh thu bán trước ngày nghỉ được nộp vào ngày làm việc kế tiếp. Ví dụ bán thứ Bảy → hạn nộp thứ Hai.":
        "Holidays and Sundays are not working days: sales before a day off are due on the next working day. E.g. Saturday sales → due Monday.",
    "Thêm ngày lễ, mỗi dòng 1 ngày:": "Add holidays, one per line:", "Ngày | Tên": "Date | Name", "(dán từ Excel được)": "(paste from Excel)",
    "Thứ": "Weekday", "Đã lưu ngày lễ": "Holidays saved", "Ngày không hợp lệ": "Invalid date", " ngày": " days",
    "T2": "Mon", "T3": "Tue", "T4": "Wed", "T5": "Thu", "T6": "Fri", "T7": "Sat", "CN": "Sun", "hạn": "due", "nộp trong hạn": "paid on time", "trễ": "late",
    "Tỷ lệ đúng hạn (ngày) %": "On-time rate (days) %", "Tỷ lệ đúng hạn (tiền) %": "On-time rate (amount) %", "Trễ tối đa (ngày)": "Max delay (days)",
    "BCCS – Doanh thu và Tiền nộp theo ngày": "BCCS – Revenue and Deposits by day", "USD · rê chuột để xem số": "USD · hover for values",
    "Dư nợ cuối ngày": "Closing balance by day", "BCCS và Payment, USD": "BCCS and Payment, USD",
    "Top 10 đối tượng ERP theo dư nợ cuối kỳ": "Top 10 ERP objects by closing balance", "BCCS + Payment, USD": "BCCS + Payment, USD",
    "Tỷ lệ nộp BCCS đúng hạn theo đơn vị": "BCCS on-time deposit rate by unit", "% số ngày bán nộp đủ trong hạn ·": "% of sales days fully paid on time ·",
    "chi tiết": "details", "Payment – Gạch nợ và Khách chuyển khoản theo ngày": "Payment – Collected vs customer transfers by day",
    "Payment – Tuổi nợ cước chờ chuyển khoản": "Payment – Aging of bills awaiting transfer", "tính đến": "as of",
    "'Doanh thu'": "'Revenue'", "'Đã nộp'": "'Deposited'", "'Đúng hạn'": "'On time'", "'Gạch nợ'": "'Collected'",
    "'Khách CK'": "'Transferred'", "'Còn nợ'": "'Outstanding'", "Tháng trước": "Last month",
    "Chống trùng: bỏ": "De-duplication: skipped", "hóa đơn lặp trong file, thay": "duplicate invoices in file, replaced",
    "hóa đơn đã có từ lần nạp trước (không cộng đôi).": "invoices from previous imports (no double counting).",
    "nhân viên": "staff",
    "Đơn vị – mã ERP (gõ mã hoặc tên)": "Unit – ERP code (type code or name)", "Đơn vị (ERP)": "Unit (ERP)",
    "Đơn vị nộp – mã ERP (tùy chọn)": "Depositing unit – ERP code (optional)", "Đối tác trả VTL": "Partner paid VTL",
    "Mã ERP (hoặc mã CN)": "ERP code (or branch code)", "(chi nhánh ": "(branch ", "Không có đơn vị": "Unknown unit",
    "Đơn vị": "Unit", ": tiền đối tác/khách hàng lớn trả thẳng cho công ty, không phải doanh thu chi nhánh nộp — không đưa vào đối chiếu.":
        ": payments from partners/large customers straight to the company, not branch revenue — excluded from reconciliation.",
    "ghi chú": "note",
    "Nhắc nộp tiền BCCS": "BCCS deposit reminders", "Nhắc nộp tiền": "Reminders", "Ngày bán N": "Sales day D",
    "Tất cả đơn vị có doanh thu hoặc còn nợ": "All units with sales or outstanding", "Tải tất cả (ZIP ảnh + chữ)": "Download all (ZIP images + text)",
    "Mỗi phiếu gồm: (1) doanh thu ngày N và chi tiết từng nhân viên bán, (2) công nợ còn tồn đến hết ngày N, phần quá hạn và từng ngày bán chưa nộp đủ. Dùng nút":
        "Each card shows: (1) sales of day D with each salesperson, (2) outstanding as of end of day D, the overdue part and every sales day not fully paid. Use",
    "rồi dán thẳng vào WhatsApp / Telegram / email, hoặc": "and paste straight into WhatsApp / Telegram / email, or",
    "để gửi dạng tin nhắn — không cần chụp màn hình.": "to send as a text message — no screenshots needed.",
    "Copy ảnh": "Copy image", "Tải ảnh": "Download image", "Copy chữ": "Copy text",
    "Không có đơn vị nào có doanh thu hoặc còn nợ ngày này.": "No unit has sales or outstanding on this day.",
    "✓ Đã copy ảnh – dán (Ctrl+V) vào tin nhắn": "✓ Image copied – paste (Ctrl+V) into your message",
    "Không copy được ảnh, hãy dùng Tải ảnh": "Could not copy image, use Download image", "✓ Đã copy chữ": "✓ Text copied",
    "Xóa các số dư đầu kỳ đã tích?": "Delete the ticked opening balances?", "Xóa các dòng đã tích": "Delete ticked rows",
    "Xóa toàn bộ số dư đầu kỳ của": "Delete all opening balances of", "Cả BCCS + PAYMENT": "Both BCCS + PAYMENT", "Xóa toàn bộ": "Delete all",
    "Xóa TOÀN BỘ số dư đầu kỳ ": "Delete ALL opening balances ", "? Không hoàn tác được.": "? This cannot be undone.",
    "Đã xóa": "Deleted", "số dư đầu kỳ": "opening balances",
    "Sửa số dư sai: nhập lại đúng dịch vụ + chi nhánh ở ô phía trên (ghi đè), hoặc nạp lại file Excel (ghi đè các dòng có trong file). Xóa: bấm \"xóa\" ở từng dòng, tích nhiều dòng, hoặc xóa toàn bộ rồi nạp lại.":
        "To fix a wrong balance: re-enter the same service + branch above (overwrites) or re-import the Excel file (overwrites rows in the file). To delete: click \"delete\" on a row, tick several rows, or delete all and re-import.",
    "Sao kê NH": "Bank stmt", "Đã về NH (đã ghép)": "Received (matched)", "Chưa thấy trên sao kê": "Not on statement",
    "chưa nạp sao kê": "no statement yet", "✓ Đã về ": "✓ Received ", " · ghép tay": " · manual", "Bỏ ghép": "Unmatch",
    "✗ Chưa thấy": "✗ Not found", "Ghép": "Match", "Chọn giao dịch sao kê (Doanh thu, cùng ngân hàng, ±10 ngày)": "Pick a statement transaction (Revenue, same bank, ±10 days)",
    "Đóng": "Close", "Chọn": "Pick", "Không có giao dịch doanh thu nào chưa ghép phù hợp.": "No suitable unmatched revenue transaction.",
    "Đã ghép": "Matched", "Đã bỏ ghép – khoản này sẽ không tự ghép lại": "Unmatched – it will not be auto-matched again",
    "Nhập khoản này": "Enter this one",
    "Đã lấy từ sao kê: chọn đơn vị và dịch vụ rồi Enter — khoản nộp sẽ được ghép với giao dịch này": "Taken from the statement: choose unit and service then Enter — the deposit will be matched to this transaction",
    "Tiền doanh thu đã về trên sao kê nhưng CHƯA nhập tay:": "Revenue received on statements but NOT entered manually:", "khoản –": "items –",
    "(chỉ giao dịch phân loại Doanh thu, trong kỳ lọc)": "(Revenue-classified transactions only, within the filter period)",
    "Chỉ ghép với giao dịch loại Doanh thu": "Only Revenue transactions can be matched",
    "Cột": "Column", ": ✓ = khoản nộp đã thấy trên sao kê (tự ghép: cùng ngân hàng, cùng số tiền, lệch ≤3 ngày, chỉ tiền về loại Doanh thu); ✗ = chưa thấy → bấm Ghép để chọn tay.":
        ": ✓ = deposit found on a statement (auto-match: same bank, same amount, ≤3 days apart, Revenue inflows only); ✗ = not found → click Match to pick manually.",
    "Giờ nộp": "Deposit time", "Ngày / giờ": "Date / time", "Giờ nộp tiền (để kiểm tra mốc 10h)": "Deposit time (to check the 10:00 cutoff)",
    "Ngày | [Giờ] | Mã ERP (hoặc mã CN) |": "Date | [Time] | ERP code (or branch code) |",
    "Import file (.xlsx/.xls/.csv): Ngày | Giờ | Đơn vị | Số tiền | Ngân hàng | Dịch vụ | Ghi chú": "Import file (.xlsx/.xls/.csv): Date | Time | Unit | Amount | Bank | Service | Note",
    "Đơn vị (mã ERP)": "Unit (ERP code)", "Giờ nộp không hợp lệ": "Invalid deposit time",
    "Quy định: doanh thu bán ngày N phải nộp trước": "Rule: sales of day D must be deposited before",
    "ngày làm việc kế tiếp (bỏ qua Chủ nhật và": "on the next working day (skipping Sundays and",
    "Khoản nộp vào ngày hạn: có giờ thì so với mốc giờ (sau mốc = <b>trễ giờ</b>); chưa nhập giờ thì tạm coi đúng hạn và được đếm ở cột \"Chưa có giờ\".":
        "Deposits on the due date: with a time they are compared to the cutoff (after it = <b>late by hours</b>); without a time they are provisionally on time and counted under \"No time\".",
    "Đổi mốc giờ": "Change cutoff", "Trễ giờ (sau mốc)": "Late by hours", "Chưa có giờ": "No time", "(chưa có giờ)": "(no time)",
    "trễ giờ": "late (hours)", "Ô cam ghi số ngày nộp trễ (h = đúng ngày hạn nhưng sau mốc giờ).": "Orange cells show days late (h = on the due date but after the cutoff).",
    "Mốc giờ nộp tiền BCCS (ngày làm việc kế tiếp)": "BCCS deposit cutoff time (next working day)", "Lưu mốc giờ": "Save cutoff",
    "Nộp vào ngày hạn sau mốc này = trễ giờ.": "Deposits on the due date after this time are late.", "Mốc giờ nộp": "Deposit cutoff",
    "Lấy tiền từ": "Take money from", "Tạo khoản nộp mới = tổng HĐ đã chọn": "Create a new deposit = total of selected invoices",
    "Khoản nộp ": "Deposit ", "→ hết tiền, chưa trả": "→ no money left, unpaid", "→ trả 1 phần ": "→ partly paid ", "→ trả đủ": "→ fully paid",
    "Khoản nộp còn ": "Deposit remaining ", "→ phân bổ ": "→ allocate ", "còn dư ": "remaining ", "thiếu ": "short ", "vừa đủ": "exact",
    "1 khoản nộp → nhiều hóa đơn:": "1 deposit → many invoices:",
    "chọn khoản nộp PAYMENT có sẵn ở ô \"Lấy tiền từ\" (cuối trang), tích các hóa đơn: tiền được trả lần lượt từ hóa đơn cũ nhất đến khi hết; hóa đơn cuối có thể trả 1 phần, số dư còn lại giữ trên khoản nộp để phân bổ tiếp.":
        "pick an existing PAYMENT deposit in \"Take money from\" (bottom), tick invoices: money pays the oldest invoices first until used up; the last invoice may be partly paid, any remainder stays on the deposit for later.",
    "Đã phân bổ": "Allocated", "từ khoản nộp": "from deposit", " (hóa đơn cuối mới trả 1 phần)": " (last invoice partly paid)",
    "hóa đơn chưa được trả vì hết tiền": "invoices unpaid (money used up)", "khoản nộp còn dư": "deposit remaining", "khoản nộp đã dùng hết": "deposit fully used",
    "Khoản nộp đã chọn không còn số dư": "The selected deposit has no remaining balance", "Các hóa đơn đã chọn không còn nợ": "The selected invoices are not outstanding",
    "Khoản nộp đang phân bổ tay còn dư:": "Manually allocated deposits remaining:",
    "Hiện cả giao dịch đã ghép": "Show matched transactions too", "Đang ẩn": "Hiding",
    "giao dịch đã ghép với khoản nộp nhập tay — chỉ hiện giao dịch chưa ghép. Tích \"Hiện cả giao dịch đã ghép\" để xem.":
        "transactions already matched to manual deposits — only unmatched ones are shown. Tick \"Show matched transactions too\" to see them.",
    "✓ Đã ghép khoản nộp": "✓ Matched to deposit",
    "Trùng khoản nộp đã có (bỏ qua)": "Duplicate of an existing deposit (skipped)", "bỏ qua": "skipped", "dòng trùng đã có": "duplicate rows",
    "CẢNH BÁO: ngày": "WARNING: day", "đã có file": "already has file", "trong lần nạp này": "in this import",
    "— dữ liệu ngày này lấy theo file sau (ghi đè, không cộng dồn).": "— this day uses the later file (overwritten, not added).",
    "Kiểm tra nộp tiền hôm nay (BCCS)": "Today's deposit check (BCCS)", "Kiểm tra nộp tiền BCCS ngày": "BCCS deposit check for",
    "Ngày kiểm tra": "Check date", "Mỗi đơn vị phải nộp hết doanh thu có": "Each unit must deposit all revenue with", "hạn nộp = ngày": "due date =",
    "(doanh thu ngày làm việc trước, cộng các ngày nghỉ dồn lại). Cột \"Nợ cũ quá hạn\" là doanh thu các ngày trước nữa vẫn chưa nộp đủ. Chỉ áp dụng BCCS — Payment theo dõi theo hóa đơn.":
        "(previous working day's sales plus days off carried over). \"Old overdue\" is earlier sales still not fully deposited. BCCS only — Payment is tracked per invoice.",
    "là ngày nghỉ — không có hạn nộp; doanh thu dồn sang ngày làm việc kế tiếp.": "is a day off — nothing is due; sales roll to the next working day.",
    "✓ Nộp đủ đúng giờ": "✓ Paid in full on time", "⏰ Nộp đủ nhưng sau": "⏰ Paid in full after", "◐ Nộp thiếu": "◐ Short", "✗ Chưa nộp": "✗ Not paid",
    "Doanh thu các ngày bán": "Sales days", "Phải nộp hôm nay": "Due today", "Đã nộp đúng giờ": "Paid on time", "Còn thiếu": "Shortfall",
    "Nợ cũ quá hạn": "Old overdue", "✓ Nộp đủ": "✓ Paid", "⏰ Đủ, sau": "⏰ Paid after", "Không có DT phải nộp": "Nothing due", "nhắc": "remind",
    "Không có đơn vị nào phải nộp tiền ngày này.": "No unit has a deposit due on this day.", "KIỂM TRA NỘP TIỀN BCCS NGÀY": "BCCS DEPOSIT CHECK",
    "Nộp tiền BCCS hôm nay": "BCCS deposits today", "đơn vị chưa nộp đủ – thiếu": "units not fully paid – short",
    "tất cả đơn vị đã nộp đủ (hoặc không có hạn nộp hôm nay)": "all units paid in full (or nothing due today)", "xem chi tiết": "details",
    "Lịch làm việc / ngày nghỉ": "Working calendar / days off", "Lịch nghỉ / ngày lễ": "Days off / holidays",
    "Ngày nghỉ trong tuần:": "Weekly days off:", "Thứ 2": "Mon", "Thứ 3": "Tue", "Thứ 4": "Wed", "Thứ 5": "Thu", "Thứ 6": "Fri", "Thứ 7": "Sat", "Chủ nhật": "Sun",
    "Đã lưu ngày nghỉ trong tuần": "Weekly days off saved", "Tháng": "Month",
    "Bấm vào 1 ngày để đặt / bỏ": "Click a day to set / remove a", "Ô viền xanh: ngày phải nộp gộp doanh thu nhiều ngày.": "Blue outline: a due day that collects several sales days.",
    "Nộp DT:": "Due sales:", "Lễ": "Holiday", "Nghỉ": "Off", "Thêm nhiều ngày lễ, mỗi dòng 1 ngày:": "Add holidays, one per line:",
    "Doanh thu bán ngày N phải nộp vào": "Sales of day D must be deposited on the", "ngày làm việc kế tiếp": "next working day",
    ". Doanh thu bán vào ngày nghỉ (Thứ 7, Chủ nhật, ngày lễ) được": ". Sales on days off (Saturday, Sunday, holidays) are",
    "dồn lại": "carried over", "và nộp cùng vào ngày làm việc kế tiếp. Ví dụ nghỉ Thứ 7 + Chủ nhật: doanh thu Thứ 6, Thứ 7, Chủ nhật → hạn trước": "and deposited together on the next working day. E.g. with Sat + Sun off: Fri, Sat and Sun sales → due before",
    "Thứ Hai.": "Monday.", "ngày nghỉ trong tuần và ngày lễ": "weekly days off and holidays",
    "; doanh thu bán ngày nghỉ dồn về ngày làm việc kế tiếp)": "; sales on days off roll to the next working day)", "Ngày nghỉ / lễ": "Day off / holiday",
    "Tên ngày lễ ": "Holiday name ", " (có thể bỏ trống):": " (optional):", "Bỏ ngày lễ ": "Remove holiday ",
    "Gạch HĐ": "Apply to invoices", "Chọn hóa đơn được gạch bằng khoản nộp này": "Choose invoices paid by this deposit",
    "Gạch hóa đơn bằng khoản nộp PAYMENT": "Apply a PAYMENT deposit to invoices", " · số tiền ": " · amount ", "còn chưa gạch ": "unapplied ",
    "Đã chọn ": "Selected ", " HĐ – ": " invoices – ", "</b> → gạch <b>": "</b> → apply <b>", "khoản nộp còn dư ": "deposit remaining ",
    " (HĐ chọn sau sẽ trả 1 phần / chưa trả)": " (later picks partly paid / unpaid)", "Ghi nhận gạch nợ": "Apply", "Tiền trả theo ": "Money is applied in ",
    "thứ tự bạn tích": "the order you tick", "Hóa đơn đã gạch bằng khoản nộp này": "Invoices paid by this deposit", "Giá trị HĐ": "Invoice amount",
    "Đã gạch": "Applied", "bỏ": "remove", "Hóa đơn còn nợ của chi nhánh (": "Outstanding invoices of the branch (", "tìm KH / HĐ / hợp đồng / NV": "search customer / invoice / contract / staff",
    "Giá trị": "Amount", "Sẽ gạch": "Will apply", "hết tiền": "no money left", "1 phần ": "partly ", "đủ ": "full ",
    "Bỏ gạch hóa đơn ": "Remove invoice ", "? Tiền trả lại vào khoản nộp.": "? The money returns to the deposit.",
    "Đã gạch": "Applied", "cho": "to", "Đã bỏ gạch hóa đơn": "Invoice removed", "Khoản nộp đã dùng hết": "Deposit fully used",
    "Không tìm thấy khoản nộp PAYMENT": "PAYMENT deposit not found", "(hóa đơn cuối trả 1 phần)": "(last invoice partly paid)",
    "hóa đơn chưa trả vì hết tiền": "invoices unpaid (money used up)", "còn dư": "remaining",
    "Hóa đơn còn nợ của chi nhánh: hiện ": "Outstanding invoices of the branch: showing ", " – còn nợ ": " – outstanding ",
    "Từ ngày gạch nợ": "Collection date from", "Tài khoản (Mã KH)": "Account (customer ID)", "vd: dil0049": "e.g. dil0049",
    "Tìm KH / HĐ / hợp đồng / địa chỉ": "Search customer / invoice / contract / address", "Xóa lọc": "Clear filters",
    "Tích tất cả đang hiện": "Tick all shown", "Tích tất cả hóa đơn đang hiện (theo thứ tự ngày)": "Tick all invoices shown (by date)",
    "Đang hiện 500 dòng đầu — lọc thêm để thu hẹp.": "Showing the first 500 rows — filter to narrow down.",
    "chưa gạch HĐ nào · còn ": "no invoice applied · remaining ", "đã gạch ": "applied ", " HĐ)": " inv.)", "còn dư ": "remaining ",
    "hết": "fully used", "Chưa tích hóa đơn nào": "No invoice ticked",
    "không có hóa đơn Payment nào còn nợ. Hóa đơn được gắn chi nhánh theo": "has no outstanding Payment invoices. Invoices belong to a branch by their",
    "user gạch nợ": "collector user", "(Cấu hình → Mapping Payment) — kiểm tra user của các hóa đơn có đang map vào": "(Settings → Payment mapping) — check whether the invoices' users are mapped to",
    "không, hoặc khoản nộp đang chọn sai đơn vị.": ", or whether the deposit has the wrong unit.",
    "Đóng (Esc)": "Close (Esc)", "Bỏ chọn hết": "Clear selection", "Không có hóa đơn phù hợp bộ lọc.": "No invoice matches the filters.",
    "Bấm vào dòng để chọn / bỏ. Tiền trả theo": "Click a row to select / unselect. Money is applied in", "thứ tự bạn chọn": "the order you select",
    "(dòng đã chọn hiện lên đầu).": "(selected rows move to the top).", "Hóa đơn đã gạch bằng khoản nộp này (": "Invoices paid by this deposit (",
    "Hóa đơn còn nợ của chi nhánh: hiện ": "Outstanding invoices of the branch: showing ",
    "Đang ghi nhận…": "Applying…", "Đang tải hóa đơn…": "Loading invoices…",
    "Ghi chú phần chưa gạch": "Note on unapplied amount", "Lưu ghi chú": "Save note", "Đã lưu ghi chú": "Note saved",
    "VD: còn 440 chờ KH nghiệm thu HĐ 00045/BC19 tháng 12; KH trả trước…": "e.g. 440 waiting for customer acceptance of contract 00045/BC19 (Dec); prepayment…",
    "HĐ Payment gạch 1 phần / chưa gạch": "Payment invoices partly paid / unpaid", "Hóa đơn Payment gạch nợ 1 phần / chưa gạch nợ": "Payment invoices partly paid / unpaid",
    "Gạch 1 phần": "Partly paid", "Chưa gạch": "Unpaid", "Ngày gạch nợ từ": "Collection date from", "Tìm tài khoản / KH / HĐ / hợp đồng": "Search account / customer / invoice / contract",
    "Tính đến ngày": "As of", ": khách đã chuyển khoản một phần (ghi nhận theo HĐ hoặc phân bổ tiền nộp chung).": ": customer paid part of it (recorded per invoice or from general deposits).",
    ": chưa có đồng nào. Bấm mã ERP để mở Payment theo HĐ của đơn vị đó.": ": nothing paid yet. Click an ERP code to open Payment by invoice for that unit.",
    "◐ Gạch 1 phần": "◐ Partly paid", "✗ Chưa gạch": "✗ Unpaid", " HĐ – còn ": " invoices – remaining ", " HĐ – ": " invoices – ", "Tổng còn nợ": "Total outstanding",
    "Tổng hợp theo đơn vị": "Summary by unit", "HĐ gạch 1 phần": "Partly paid inv.", "Còn nợ (1 phần)": "Outstanding (partly paid)", "HĐ chưa gạch": "Unpaid inv.",
    "Còn nợ (chưa gạch)": "Outstanding (unpaid)", "Chi tiết hóa đơn (": "Invoice details (", ", hiện 3000 dòng đầu — lọc thêm hoặc Xuất Excel": ", showing the first 3000 — filter or export",
    "HÓA ĐƠN PAYMENT GẠCH 1 PHẦN / CHƯA GẠCH ĐẾN": "PAYMENT INVOICES PARTLY PAID / UNPAID AS OF",
    "🔔 Nhắc nộp tiền": "🔔 Reminders", "Tạo phiếu gửi cho trung tâm:": "Create cards to send to centres:",
    "— doanh thu ngày N và công nợ phải nộp;": "— sales of day D and amounts due;", "— hóa đơn cước khách mới chuyển 1 phần và chưa chuyển khoản.": "— bills partly paid and unpaid by customers.",
    "BCCS – doanh thu bán hàng": "BCCS – sales", "Payment – hóa đơn cước": "Payment – bills", "Tất cả đơn vị còn hóa đơn chưa thu": "All units with unpaid bills",
    "Danh sách đầy đủ / Excel": "Full list / Excel", "Ảnh hiện tối đa 20 hóa đơn mỗi nhóm (cũ nhất trước); bản chữ và file Excel có đủ danh sách.": "Images show up to 20 invoices per group (oldest first); text and Excel have the full list.",
    "Dùng": "Use", "Không có đơn vị nào cần nhắc.": "No unit needs a reminder.",
    "Ngày bán từ": "Sales from", "Ngày gạch nợ từ": "Collected from", "Gồm số dư đầu kỳ / nợ cũ": "Include opening / earlier debt",
    "Gồm HĐ còn nợ trước kỳ": "Include earlier outstanding invoices", "Hôm qua (N-1)": "Yesterday (D-1)", "⬇ Xuất Excel để đôn đốc": "⬇ Export Excel for follow-up",
    "Mặc định kỳ = ngày hôm qua (N-1). Bỏ tích \"số dư đầu kỳ\" thì chỉ nhắc phần doanh thu phát sinh trong kỳ chưa nộp; tích thì nhắc cả nợ cũ. Tình trạng nộp tính đến hôm nay.":
        "Default period = yesterday (D-1). Untick \"opening\" to remind only unpaid sales of the period; tick to include earlier debt. Payment status is as of today.",
    "Lọc HĐ có ngày gạch nợ trong kỳ còn chưa thanh toán / thanh toán thiếu; tích để thêm HĐ trước kỳ còn nợ.":
        "Lists invoices collected in the period that are unpaid / partly paid; tick to add earlier outstanding invoices.",
    "Kiểu ảnh": "Image type", "Theo hóa đơn / account (như cũ)": "By invoice / account (as before)", "Còn nợ theo từng ngày": "Outstanding by day",
    "Gộp theo tài khoản": "Grouped by account", "Xuất Excel để đôn đốc": "Export Excel for follow-up", "⬇ Excel các đơn vị đã chọn": "⬇ Excel – selected units",
    "⬇ Excel đầy đủ – tất cả đơn vị": "⬇ Full Excel – all units", "⬇ Chỉ bảng tổng hợp – tất cả đơn vị": "⬇ Summary only – all units",
    "Tải ZIP ảnh + chữ (đơn vị đã chọn)": "ZIP images + text (selected units)", "Chọn đơn vị:": "Select units:", "tất cả": "all", "bỏ hết": "none",
    "Xem theo ngày": "View by day", "Xem theo hóa đơn": "View by invoice", "Chưa chọn đơn vị nào": "No unit selected",
    "Kiểu phiếu": "Card type", "1. Doanh thu kỳ đã nộp chưa?": "1. Period sales paid?", "2. Đầu kỳ – đã nộp – còn lại": "2. Opening – paid – remaining",
    "Đầy đủ (như cũ)": "Full (as before)", ": đã nộp chưa?": ": paid?", "đơn vị chưa nộp đủ": "units not fully paid", "– thiếu": "– short",
    "Doanh thu bán ": "Sales ", "Đã nộp (từ đầu kỳ)": "Deposited (since start)", "Còn lại": "Remaining", "✓ Đã nộp đủ": "✓ Paid", "⏰ Đủ (trễ)": "⏰ Paid (late)",
    "Không có DT": "No sales",
    "Đã nộp / còn thiếu của doanh thu kỳ: tiền nộp trả cho nợ cũ trước, rồi đến ngày bán cũ nhất (FIFO). Dư nợ đầu kỳ = nợ đến hết ngày trước kỳ; Còn lại = đầu kỳ + doanh thu kỳ − đã nộp (từ ngày đầu kỳ đến hôm nay).":
        "Period paid / shortfall: deposits pay earlier debt first, then the oldest sales day (FIFO). Opening = debt up to the day before the period; Remaining = opening + period sales − deposits (from the first day of the period to today).",
    "3. Diễn biến theo ngày (đầu kỳ → N → N+1 …)": "3. Day by day (opening → D → D+1 …)",
    "(nghỉ)": "(off)", "DT bán +": "sales +", "Nộp −": "deposit −", "trả cho: ": "applied to: ", "dư ": "bal ", "= Còn lại đến": "= Remaining as of",
    "Diễn biến theo ngày": "Day by day", "Những ngày nộp không hết / nộp trễ": "Days not fully paid / paid late",
    "Tháng gạch nợ": "Collection month", "hoặc từ ngày": "or from", "đến ngày": "to", "Tình trạng đến": "Status as of",
    "Chi tiết hóa đơn": "Invoice detail", "Tổng hợp theo nhân viên": "Summary by staff", "Tổng hợp theo tháng": "Summary by month",
    "Tổng hợp theo nhân viên gạch nợ": "Summary by collector", "Tổng hợp theo tháng gạch nợ": "Summary by collection month",
    "Tên NV": "Staff name", "Chưa CK": "Unpaid", "Gạch 1 phần": "Partly paid",
    "Cách trừ tiền nộp BCCS": "BCCS deposit allocation", "Nộp ngày N+1 trả cho doanh thu ngày N trước, phần dư trả nợ cũ": "Deposit on D+1 pays day D sales first, remainder pays older debt",
    "Luôn trả nợ cũ nhất trước (FIFO)": "Always pay the oldest debt first (FIFO)", "Đã lưu cách trừ tiền nộp": "Allocation method saved",
    "(số thứ tự hiện ở ô tích).": "(the order number is shown next to the tick).",
    "/ ": "/ ", " trang — Copy ảnh / Tải ảnh lấy trang đang xem; ZIP có đủ các trang": " pages — Copy/Download take the page shown; ZIP has all pages",
    "Trang": "Page",
    "Mỗi trang": "Per page", "Dòng ": "Rows ", "Chọn tất cả dòng trên trang đang xem": "Select all rows on this page",
    # ---- chung
    "sổ": "ledger", "HĐ": "INV", "sửa": "edit", "xóa": "delete", "cấu hình": "settings", "Kỳ:": "Period:", "Kỳ": "Period",
    "Ngày cuối": "Last date", "Nguồn": "Source", "Không có": "None",
}

# Bản dịch được chèn cả vào chuỗi JavaScript trong trang: dấu nháy đơn ' sẽ làm hỏng script
# (vd. lỗi bảng Nhập tiền không hiện ở chế độ English) → luôn đổi sang dấu nháy cong ’ .
EN = {k: (v if "'" in k else v.replace("'", "\u2019")) for k, v in EN.items()}

# từ ngắn (≤ 4 ký tự) chỉ dịch khi đứng riêng
_items = sorted(EN.items(), key=lambda kv: -len(kv[0]))
_LONG = [(k, v) for k, v in _items if len(k) > 4]
_SHORT = {k: v for k, v in _items if len(k) <= 4}
_short_re = re.compile(r"(>|\"|^)(\s*)(" + "|".join(re.escape(k) for k in _SHORT) + r")(\s*)(?=<|\"|$)", re.M) if _SHORT else None
_long_re = re.compile("|".join(re.escape(k) for k, _ in _LONG))
_long_map = dict(_LONG)


def tr(text):
    if not text:
        return text
    text = _long_re.sub(lambda m: _long_map[m.group(0)], text)
    if _short_re:
        text = _short_re.sub(lambda m: m.group(1) + m.group(2) + _SHORT[m.group(3)] + m.group(4), text)
    return text


def tr_cell(v):
    if isinstance(v, str):
        s = tr(v)
        return _SHORT.get(s.strip(), s)
    return v
