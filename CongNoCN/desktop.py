"""CongNoCN - bản ứng dụng cửa sổ (không cần mở trình duyệt).

Chạy Flask ở nền trên cổng trống, hiển thị bằng cửa sổ WebView2 (có sẵn trên Windows 10/11).
"""
import os
import socket
import sys
import threading
import traceback

os.environ.setdefault("NO_BROWSER", "1")

import db  # noqa: E402
import mang  # noqa: E402
from app import app  # noqa: E402


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main():
    port = free_port()
    threading.Thread(target=mang.make_server("127.0.0.1", port, mang.local_wsgi(app)).serve_forever, daemon=True).start()
    pc = mang.pc()
    if pc["mode"] == "host":
        mang.start_host(app, pc["port"])          # lỗi (cổng bận) hiện ở trang chủ
    url = f"http://127.0.0.1:{port}/"
    try:
        import webview
        webview.settings["ALLOW_DOWNLOADS"] = True        # cho phép lưu file Excel xuất ra
        webview.create_window("CongNoCN - Branch Receivables", url,
                              width=1400, height=860, min_size=(1000, 600), confirm_close=True)
        webview.start()
    except Exception:  # noqa: BLE001 - máy thiếu WebView2: mở bằng trình duyệt
        log = os.path.join(os.path.dirname(db.DB_PATH), "congnocn_error.log")
        with open(log, "w", encoding="utf-8") as f:
            traceback.print_exc(file=f)
        import time
        import webbrowser
        webbrowser.open(url)
        while True:
            time.sleep(3600)


if __name__ == "__main__":
    sys.exit(main())
