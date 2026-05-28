"""Debug 2: Vao target.com -> click Sign in or create account -> chup man hinh form login that.
Form login Target nam o login.target.com (subdomain rieng, Akamai check ky hon).
"""
import time
from pathlib import Path
from patchright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
PROFILE_DIR = ROOT / "chrome-profile"
STATE_DIR = ROOT / "state"
STATE_DIR.mkdir(exist_ok=True)


def screenshot(page, tag):
    p = STATE_DIR / f"login_{tag}.png"
    try:
        page.screenshot(path=str(p), full_page=False)
        print(f"  screenshot -> {p}")
    except Exception as e:
        print(f"  screenshot fail: {e}")


def main():
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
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

        # 1) Vao homepage
        print("=== Step 1: goto target.com ===")
        page.goto("https://www.target.com/", wait_until="domcontentloaded", timeout=25000)
        time.sleep(3)
        print(f"  url={page.url} title={page.title()!r}")
        screenshot(page, "01_homepage")

        # 2) Hover Account de mo dropdown
        print("\n=== Step 2: hover Account ===")
        account_selectors = [
            '[data-test="@web/AccountLink"]',
            'a[aria-label*="account" i]',
            'button[aria-label*="account" i]',
            '[data-test="accountNav"]',
        ]
        for sel in account_selectors:
            try:
                loc = page.locator(sel).first
                if loc.is_visible(timeout=2000):
                    print(f"  hover {sel}")
                    loc.hover()
                    time.sleep(1.5)
                    break
            except Exception as e:
                print(f"  {sel} -> {e.__class__.__name__}")
        screenshot(page, "02_account_hover")

        # 3) Click Sign in or create account
        print("\n=== Step 3: click Sign in ===")
        signin_selectors = [
            'a:has-text("Sign in or create account")',
            'button:has-text("Sign in or create account")',
            'a:has-text("Sign in")',
            '[data-test="accountNav-signIn"]',
            'a[href*="/login"]',
            'a[href*="login.target.com"]',
        ]
        clicked = False
        for sel in signin_selectors:
            try:
                loc = page.locator(sel).first
                if loc.is_visible(timeout=2000):
                    print(f"  click {sel}")
                    loc.click()
                    clicked = True
                    break
            except Exception as e:
                print(f"  {sel} -> {e.__class__.__name__}")
        if not clicked:
            print("  KHONG TIM THAY NUT SIGN IN, fallback: goto login.target.com")
            try:
                page.goto("https://login.target.com/", wait_until="domcontentloaded", timeout=25000)
            except Exception as e:
                print(f"  fallback nav fail: {e}")

        time.sleep(5)
        print(f"  url={page.url} title={page.title()!r}")
        screenshot(page, "03_after_signin_click")

        # 4) Check co form login khong
        print("\n=== Step 4: detect login form ===")
        form_selectors = {
            "email_input": ['input[type="email"]', 'input[id*="login" i]', 'input[name="username"]', 'input[id="username"]'],
            "password_input": ['input[type="password"]'],
            "signin_button": ['button[type="submit"]', 'button:has-text("Sign in")', 'button:has-text("Continue")'],
        }
        for name, sels in form_selectors.items():
            found = False
            for sel in sels:
                try:
                    if page.locator(sel).first.is_visible(timeout=1500):
                        print(f"  {name}: FOUND ({sel})")
                        found = True
                        break
                except Exception:
                    pass
            if not found:
                print(f"  {name}: not visible")

        # 5) Final state
        print("\n=== Step 5: final state ===")
        print(f"  url={page.url}")
        print(f"  title={page.title()!r}")
        try:
            body_text = page.evaluate("() => document.body.innerText.substring(0, 500)")
            print(f"  body[:500]={body_text!r}")
        except Exception as e:
            print(f"  body read fail: {e}")
        screenshot(page, "04_final")

        print("\nKeeping Chrome open 8s.")
        time.sleep(8)
        ctx.close()


if __name__ == "__main__":
    main()
