"""Start this exact FoMo checkout on an unused local port."""

import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

DESK_VERSION = "Desk 6.11"


def main():
    src = Path(__file__).resolve().parent / "src"
    sys.path.insert(0, str(src))
    try:
        import uvicorn

        import derivpricing.analytics.implied_vol as iv
        import fomo_ui.app as desk
    except ModuleNotFoundError as exc:
        raise SystemExit(
            f"{exc}. Activate your FoMo environment or run "
            'python -m pip install -e ".[ui,dev,validation]" from this folder.'
        ) from exc
    for module in (desk, iv):
        path = Path(module.__file__).resolve()
        if not path.is_relative_to(src):
            raise SystemExit(f"Unexpected module location: {path}")
        print(f"Loaded {path}", flush=True)
    static = src / "fomo_ui" / "static"
    checks = {
        "desk.css": "DM Sans",
        "index.html": DESK_VERSION,
        "products.js": "syncAutocallMonitoring",
        "pnl.js": "Explained P&L waterfall",
        "volatility_lab.js": "svi_notices",
    }
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/"

        def verify():
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for _ in range(100):
                try:
                    for name, marker in checks.items():
                        with opener.open(
                            url + ("" if name == "index.html" else name), timeout=2
                        ) as response:
                            data = response.read()
                        if data != (static / name).read_bytes() or marker.encode() not in data:
                            print(f"Version mismatch in {name}. Stop with Ctrl+C.", flush=True)
                            return
                    print(f"Verified FoMo {DESK_VERSION} at {url}", flush=True)
                    if "--no-browser" not in sys.argv:
                        webbrowser.open_new_tab(url)
                    return
                except OSError:
                    time.sleep(0.1)
            print("Verification timed out. Check the server log.", flush=True)

        threading.Thread(target=verify, daemon=True).start()
        uvicorn.Server(uvicorn.Config(desk.app, log_level="warning")).run(sockets=[listener])


if __name__ == "__main__":
    main()
