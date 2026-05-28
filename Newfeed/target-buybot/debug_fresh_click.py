"""Debug 5: Fresh profile + click Sign in nut (mo phong user that)."""
import shutil
import time
from pathlib import Path
from patchright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
FRESH_DIR = ROOT / "chrome-fresh"
STATE_DIR = ROOT / "state"
STATE_DIR.mkdir(exist_ok=True)


def main():
    if FRESH_DIR.exists():
        shutil.rmtree(FRESH_DIR, ignore_errors=True)
    FRESH_DIR.mkdir(parents=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(FRESH_DIR),
            channel="chrome",
            headless=False,
            no_viewport=True,
            viewport=None,
            locale="en-US",
            timezone_id="America/New_York",
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(15000)
        page.set_default_navigation_timeout(30000)

        print("=== Homepage warmup ===")
        page.goto("https://www.target.com/", wait_until="domcontentloaded", timeout=30000)
        time.sleep(5)
        print(f"  homepage url={page.url} title={page.title()!r}")
        page.screenshot(path=str(STATE_DIR / "click_01_home.png"))

        print("\n=== Hover Account & click Sign in ===")
        try:
            page.locator('[data-test="@web/AccountLink"]').first.hover()
            time.sleep(1.5)
        except Exception as e:
            print(f"  hover acc fail: {e}")

        try:
            page.locator('button:has-text("Sign in or create account")').first.click()
            print("  clicked Sign in or create account")
        except Exception as e:
            print(f"  click fail: {e}")

        # Wait for login SPA to load
        print("\n=== Wait for login form ===")
        form_found_at = None
        for i in range(30):
            time.sleep(1)
            try:
                has_email = page.evaluate(
                    "() => !!document.querySelector('input[type=\"email\"], input[id=\"username\"], input[name=\"username\"]')"
                )
                if has_email:
                    form_found_at = i + 1
                    print(f"  FORM FOUND at t={i+1}s")
                    break
                if i % 3 == 0:
                    body = page.evaluate("() => document.body.innerText.substring(0, 150)")
                    print(f"  t={i+1}s url={page.url[:80]} body={body!r}")
            except Exception as e:
                print(f"  t={i+1}s err={e.__class__.__name__}")

        print(f"\n  Final url={page.url}")
        print(f"  Final title={page.title()!r}")
        try:
            body = page.evaluate("() => document.body.innerText.substring(0, 400)")
            print(f"  Final body={body!r}")
        except Exception:
            pass
        page.screenshot(path=str(STATE_DIR / "click_02_after.png"))

        if form_found_at:
            print(f"\n  SUCCESS: form rendered at t={form_found_at}s")
        else:
            print(f"\n  FAIL: form never rendered")

        print("\nKeep open 10s.")
        time.sleep(10)
        ctx.close()


if __name__ == "__main__":
    main()
