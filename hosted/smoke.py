"""Optional local UI checks against a running deployment."""

import os
import sys

from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    b = p.chromium.launch(
        executable_path=os.environ.get("CHROMIUM_PATH"), args=["--enable-unsafe-swiftshader"]
    )
    t = b.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    t.on("pageerror", lambda e: errors.append(str(e)))
    t.set_default_timeout(15000)

    def see(sel):
        t.wait_for_selector(sel)

    def click(sel):
        t.locator(sel).click()

    try:
        t.goto(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000", timeout=120000)
        see("#nav button")
        t.route("**/market/*", lambda r: r.fulfill(status=503, json={"detail": "Feed offline"}))
        click(".starts button >> nth=0")
        see("#results .error")
        assert "Feed offline" in t.locator("#results").inner_text()
        assert not t.locator("#ticket, #plot").count()
        t.unroute("**/market/*")
        click("#demoMode")
        see("#plot .main-svg")
        for k in [
            "european",
            "american",
            "digital",
            "barrier",
            "basket",
            "variance",
            "autocallable",
        ]:
            t.select_option("#kind", k)
            see("#plot .main-svg")
            print(k, t.locator(".num").first.inner_text(), flush=True)
            if k == "european":
                t.locator('[aria-label="Help for Spot ($)"]').hover()
                assert "Current stock price" in t.locator("#fieldTip").inner_text()
                assert "Binomial" in t.locator("#results table").inner_text()
                t.fill("[name=spot]", "115")
                click("#ticket .primary")
                see("#plot .main-svg")
                assert t.locator(".num").first.inner_text() != "$5.4313"
        click("#nav button >> nth=2")
        for i in [0, 1, 2, 3]:
            click(f'[data-vol="{i}"]')
            see("#results table" if not i else "#plot canvas" if i == 3 else "#plot .main-svg")
            print("vol", i, flush=True)
        click("#nav button >> nth=3")
        see("#pnlPlot .main-svg")
        for k in [1, 2, 3, 4, 5, 6, 11, 12, 13, 18]:
            t.select_option("#scenario", str(k))
            for i in [0, 1, 2, 3]:
                click(f".methodTabs button >> nth={i}")
                see("#results table")
            print("pnl", k, flush=True)
        t.set_viewport_size({"width": 390, "height": 844})
        for i in [0, 1, 2, 3]:
            click(f"#nav button >> nth={i}")
            see([".starts", "#plot .main-svg", "#plot canvas", "#results table"][i])
            assert t.evaluate("document.documentElement.scrollWidth") <= 390, i
        assert not errors
    finally:
        b.close()
