"""Mo Chrome bot, navigate den target.com -> click Sign in -> giu open lau de user login.
Cookies/session se duoc luu vao chrome-profile/. Lan sau bot mo se da login san.

User chi can:
  1. Cho mo
  2. Form Sign in xuat hien
  3. Nhap email + password Target US, click Continue
  4. (Optional) Add address / payment
  5. Bao 'xong' trong terminal hoac dong Chrome -> script tu thoat va luu profile
"""
import time
from pathlib import Path
from patchright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
PROFILE_DIR = ROOT / "chrome-profile"

IGNORE = [
    "--enable-automation",
    "--disable-blink-features=AutomationControlled",
    "--disable-background-networking",
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-back-forward-cache",
    "--disable-breakpad",
    "--disable-client-side-phishing-detection",
    "--disable-component-extensions-with-background-pages",
    "--disable-component-update",
    "--disable-default-apps",
    "--disable-extensions",
    "--disable-hang-monitor",
    "--disable-ipc-flooding-protection",
    "--disable-popup-blocking",
    "--disable-prompt-on-repost",
    "--disable-renderer-backgrounding",
    "--disable-sync",
    "--disable-field-trial-config",
    "--metrics-recording-only",
    "--no-service-autorun",
    "--export-tagged-pdf",
    "--disable-search-engine-choice-screen",
    "--unsafely-disable-devtools-self-xss-warnings",
    "--enable-use-zoom-for-dsf=false",
    "--disable-features=AcceptCHFrame,AutoExpandDetailsElement,AvoidUnnecessaryBeforeUnloadCheckSync,CertificateTransparencyComponentUpdater,DeferRendererTasksAfterInput,DestroyProfileOnBrowserClose,DialMediaRouteProvider,ExtensionManifestV2Disabled,GlobalMediaControls,HttpsUpgrades,ImprovedCookieControls,LazyFrameLoading,LensOverlay,MediaRouter,PaintHolding,ThirdPartyStoragePartitioning,Translate",
    "--disable-features=ImprovedCookieControls,LazyFrameLoading,GlobalMediaControls,DestroyProfileOnBrowserClose,MediaRouter,DialMediaRouteProvider,AcceptCHFrame,AutoExpandDetailsElement,CertificateTransparencyComponentUpdater,AvoidUnnecessaryBeforeUnloadCheckSync,Translate",
]


def main():
    # Clean leftover lock
    for pat in ("SingletonLock", "SingletonSocket", "SingletonCookie", "lockfile"):
        for f in PROFILE_DIR.rglob(pat):
            try:
                f.unlink()
            except Exception:
                pass

    print("===== LOGIN HELPER =====")
    print(f"Profile: {PROFILE_DIR}")
    print()
    print("Mo Chrome, di den target.com -> click Sign in. Hay nhap email + password Target.")
    print("Khi login xong, ban CO THE:")
    print("  - Vao Account/Addresses de them shipping address")
    print("  - Vao Account/Payments de them payment (tuy y, bot KHONG can payment de chay)")
    print()
    print("Khi DONG Chrome (X) hoac dong script (Ctrl+C trong terminal), cookies se duoc luu.")
    print("=" * 30)
    print()

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            channel="chrome",
            headless=False,
            no_viewport=True, viewport=None,
            locale="en-US",
            timezone_id="America/New_York",
            chromium_sandbox=True,
            args=["--start-maximized"],
            ignore_default_args=IGNORE,
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_navigation_timeout(45000)

        print("[1] Goto target.com homepage...")
        try:
            page.goto("https://www.target.com/", wait_until="domcontentloaded", timeout=45000)
            time.sleep(5)
            print(f"    OK: {page.title()!r}")
        except Exception as e:
            print(f"    nav err: {e}")

        print("[2] Hover Account & click Sign in...")
        try:
            page.locator('[data-test="@web/AccountLink"]').first.hover()
            time.sleep(1.5)
            page.locator('button:has-text("Sign in or create account")').first.click()
            print("    clicked Sign in")
        except Exception as e:
            print(f"    click err: {e}")

        time.sleep(4)
        print(f"[3] Now at: {page.url[:100]}")
        print(f"    title: {page.title()!r}")
        print()
        print(">>> Vao Chrome do, nhap email + password Target. <<<")
        print(">>> Khi xong, dong Chrome hoac Ctrl+C terminal nay. <<<")
        print()

        # Keep alive cho den khi user dong Chrome.
        try:
            while True:
                try:
                    _ = ctx.pages
                    if not ctx.pages:
                        print("Chrome dong het tabs. Thoat.")
                        break
                except Exception:
                    print("Chrome dong. Thoat.")
                    break
                time.sleep(3)
        except KeyboardInterrupt:
            print("\nNhan Ctrl+C, dang dong...")

        try:
            ctx.close()
        except Exception:
            pass
        print("Cookies va profile state da duoc luu vao chrome-profile/.")


if __name__ == "__main__":
    main()
