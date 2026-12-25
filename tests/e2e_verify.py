"""Live server + Playwright Chromium E2E verification for PATRIK AI Ultimate."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
import time

import requests
from playwright.sync_api import sync_playwright

from modules.scheduler import automation_center
from modules.voice import voice_engine
from remote.authentication import auth_manager


def main() -> None:
    # Ensure a known password exists or read initial password
    hint = auth_manager.get_initial_password_hint()
    if hint and ":" in hint:
        pw = hint.splitlines()[0].split(":", 1)[1].strip()
    else:
        pw = "PatrikE2E#2026"
        auth_manager.set_password(pw)

    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve().parents[1] / "app.py"), "--no-browser"],
        cwd=str(Path(__file__).resolve().parents[1]),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        for _ in range(30):
            try:
                r = requests.get("http://127.0.0.1:8766/api/healthz", timeout=1)
                if r.status_code == 200:
                    print("LIVE_SERVER_UP:", r.json())
                    break
            except Exception:
                time.sleep(0.5)
        else:
            raise RuntimeError("Server did not start within 15s")

        with sync_playwright() as pw_ctx:
            browser = pw_ctx.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: d.accept())

            page.goto("http://127.0.0.1:8766/login", wait_until="networkidle")
            page.fill("#pw", pw)
            page.click("button[type=submit]")
            page.wait_for_url("http://127.0.0.1:8766/", timeout=10000)
            page.wait_for_timeout(1200)

            nav_count = page.locator(".nav-item").count()
            page_count = page.locator(".page").count()
            print(f"UI_PAGES: nav={nav_count}, sections={page_count}")
            assert nav_count == 20 and page_count == 20

            for pg in [
                "voice", "overview", "doctor", "performance", "wifi", "windows",
                "remote", "screen", "files", "developer", "browser", "security",
                "automation", "memory", "permissions", "notifications", "logs",
                "settings", "about", "command",
            ]:
                page.click(f'.nav-item[data-page="{pg}"]')
                page.wait_for_timeout(200)

            page.click("#btnEstop")
            page.wait_for_timeout(400)
            estop_banner = page.locator("#estopBanner").evaluate('el => el.classList.contains("show")')
            print("ESTOP_BANNER_SHOWN:", estop_banner)
            assert estop_banner

            page.click("#btnEstop")
            page.wait_for_timeout(400)
            estop_cleared = not page.locator("#estopBanner").evaluate('el => el.classList.contains("show")')
            print("ESTOP_CLEARED:", estop_cleared)
            assert estop_cleared

            print("JS_PAGE_ERRORS:", errors)
            assert errors == []
            browser.close()

        # Verify scheduler job & TTS queuing
        sched_res = automation_center._run_job("sys_health_watch")
        print("SCHEDULER_RUN:", sched_res)
        tts_res = voice_engine.speak("PATRIK E2E check complete.")
        print("TTS_QUEUE:", tts_res)
        time.sleep(0.5)
        voice_engine.stop_speaking()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        print("GRACEFUL_EXIT_CODE:", proc.returncode)


if __name__ == "__main__":
    main()
