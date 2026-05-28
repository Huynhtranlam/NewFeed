"""Debug 4: Launch Patchright voi PROFILE MOI HOAN TOAN (khong copy tu Default).
Neu Target login render duoc -> van de o profile copy. Neu khong -> Patchright fundamental issue.
"""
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
    print(f"fresh profile: {FRESH_DIR}")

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
        page.set_default_navigation_timeout(25000)

        print("\n=== Homepage warmup ===")
        page.goto("https://www.target.com/", wait_until="domcontentloaded", timeout=25000)
        time.sleep(5)
        print(f"  url={page.url} title={page.title()!r}")
        page.screenshot(path=str(STATE_DIR / "fresh_01_home.png"))

        print("\n=== Goto login ===")
        try:
            page.goto("https://www.target.com/login", wait_until="domcontentloaded", timeout=25000)
        except Exception as e:
            print(f"  goto exception: {e}")

        # Wait long for SPA
        print("  Waiting 20s for SPA hydration...")
        for i in range(20):
            time.sleep(1)
            try:
                body = page.evaluate("() => document.body.innerText.substring(0, 200)")
                if i % 3 == 0:
                    print(f"  t={i+1}s body={body!r}")
                # check for form
                has_email = page.evaluate("() => !!document.querySelector('input[type=\"email\"], input[id*=\"username\" i]')")
                if has_email:
                    print(f"  FORM FOUND at t={i+1}s")
                    break
            except Exception:
                pass

        print(f"\n  Final url={page.url}")
        print(f"  Final title={page.title()!r}")
        try:
            body = page.evaluate("() => document.body.innerText.substring(0, 400)")
            print(f"  Final body={body!r}")
        except Exception:
            pass

        page.screenshot(path=str(STATE_DIR / "fresh_02_login.png"))

        # Check form
        form_present = False
        for sel in ['input[type="email"]', 'input[id*="login" i]', 'input[name="username"]', 'input[type="password"]']:
            try:
                if page.locator(sel).first.is_visible(timeout=500):
                    print(f"  FORM PRESENT: {sel}")
                    form_present = True
                    break
            except Exception:
                pass
        if not form_present:
            print("  FORM NOT VISIBLE")

        print("\nKeep open 8s.")
        time.sleep(8)
        ctx.close()


if __name__ == "__main__":
    main()
