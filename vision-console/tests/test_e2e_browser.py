from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright


pytestmark = pytest.mark.skipif(
    os.getenv("VISION_E2E") != "1",
    reason="set VISION_E2E=1 with the local gateway running",
)


def test_console_core_browser_flow() -> None:
    artifacts = Path(__file__).resolve().parents[1] / "artifacts"
    artifacts.mkdir(exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.set_default_timeout(5_000)
        page.goto("http://127.0.0.1:8090/", wait_until="domcontentloaded")

        expect(page).to_have_title("K230 视觉控制台")
        expect(page.locator(".video-card")).to_have_count(2)
        expect(page.locator("#connection-title")).to_contain_text(
            "K230", timeout=4_000
        )
        columns = page.locator("#video-grid").evaluate(
            "node => getComputedStyle(node).gridTemplateColumns.split(' ').length"
        )
        assert columns <= 2

        page.locator("#app-menu summary").click()
        page.locator("#open-diagnostics").click()
        expect(page.locator("#diagnostics-dialog")).to_be_visible()
        expect(page.locator("#diagnostics-json")).to_contain_text("schema_version")
        page.locator("#diagnostics-dialog .dialog-close").click()

        first = page.locator(".video-card").first
        pause = first.locator("button.pause")
        if "is-paused" not in (first.get_attribute("class") or ""):
            pause.click()
        expect(first).to_have_class(re.compile(r"\bis-paused\b"))
        assert first.locator("img.stream").get_attribute("src") is None
        pause.click()

        page.screenshot(path=artifacts / "console-desktop.png", full_page=True)
        page.set_viewport_size({"width": 375, "height": 900})
        mobile_columns = page.locator("#video-grid").evaluate(
            "node => getComputedStyle(node).gridTemplateColumns.split(' ').length"
        )
        assert mobile_columns == 1
        page.screenshot(path=artifacts / "console-mobile.png", full_page=True)
        browser.close()


def test_reconnect_button_retries_until_board_recovers() -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1000, "height": 800})
        attempts = {"count": 0}
        recovery = {"enabled": False, "attempts": 0}
        reconnect_requests = {"count": 0}

        def status_route(route) -> None:
            attempts["count"] += 1
            if recovery["enabled"]:
                recovery["attempts"] += 1
            online = recovery["attempts"] >= 4
            route.fulfill(
                status=200,
                content_type="application/json",
                json={
                    "schema_version": "1.0",
                    "connection": {
                        "state": "online" if online else "offline",
                        "camera": "online" if online else "unknown",
                        "frame_age_ms": 0 if online else None,
                    },
                    "detection": {"ok": False, "locked": False},
                    "performance": {"detect_fps": 0, "preview_fps": 0},
                },
            )

        def reconnect_route(route) -> None:
            reconnect_requests["count"] += 1
            route.fulfill(
                status=200,
                content_type="application/json",
                json={
                    "connection": {"state": "offline", "camera": "unknown"},
                    "detection": {"ok": False, "locked": False},
                    "performance": {},
                },
            )

        page.route("**/api/v1/status", status_route)
        page.route("**/api/v1/reconnect", reconnect_route)
        page.route(
            "**/api/v1/views",
            lambda route: route.fulfill(
                status=200,
                content_type="application/json",
                json={
                    "schema_version": "1.0",
                    "source_contract": "v1",
                    "views": [
                        {"key": "raw", "name": "原始画面", "description": "raw", "available": True},
                        {"key": "annotated", "name": "识别画面", "description": "annotated", "available": True},
                    ],
                },
            ),
        )
        page.goto("http://127.0.0.1:8090/", wait_until="domcontentloaded")
        reconnect = page.locator("#reconnect-inline")
        expect(reconnect).to_be_visible()

        recovery["enabled"] = True
        reconnect.click()

        expect(page.locator("#connection-title")).to_have_text("K230 已连接", timeout=800)
        assert recovery["attempts"] >= 4
        assert reconnect_requests["count"] == 1
        expect(page.locator(".video-card img.stream").first).to_have_attribute(
            "src", re.compile(r"/api/v1/streams/")
        )
        browser.close()
