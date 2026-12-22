"""Playwright UI smoke test (skipped automatically if Playwright is not installed)."""
import threading
import time
import pytest
import uvicorn

playwright = pytest.importorskip("playwright.sync_api")

import main  # noqa: E402
from conftest import PASSWORD, create_user  # noqa: E402


def test_ui_routes_smoke(client):
    create_user()
    server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=8765, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    time.sleep(0.5)

    try:
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)

            page.goto("http://127.0.0.1:8765/")
            page.fill("#login_username", "tester")
            page.fill("#login_password", PASSWORD)
            page.click("#login_submit_btn")
            page.wait_for_selector("#app_shell:not(.hidden)")

            for route in ("executive", "actions", "analytics", "employees", "workload", "projects", "risks", "reports", "data-quality"):
                page.click(f'.nav-item[data-route="{route}"]')
                page.wait_for_timeout(200)
                for tbl in page.locator(f"#view_{route} table").all():
                    cells = [c.inner_text().strip() for c in tbl.locator("tbody td").all()]
                    if cells:
                        assert any(c != "-" for c in cells), f"All '-' cells in {route}"

            assert not errors, f"Console/page errors: {errors}"
            browser.close()
    finally:
        server.should_exit = True
