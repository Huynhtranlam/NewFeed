"""Test chinh xac profile bot dang dung (chrome-profile/) co work khong.
Mo profile do, click Sign in, doi 25s, screenshot va print body."""
import time
from pathlib import Path
from patchright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
PROFILE_DIR = ROOT / "chrome-profile"
STATE_DIR = ROOT / "state"
STATE_DIR.mkdir(exist_ok=True)


def main():
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    # Clean any lockfile leftover
    for pat in ("SingletonLock", "SingletonSocket", "SingletonCookie", "lockfile"):
        for f in PROFILE_DIR.rglob(pat):
            try:
                f.unlink()
            except Exception:
                pass

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            channel="chrome",
            headless=False,
            no_viewport=True,
            viewport=None,
            locale="en-US",
            timezone_id="America/New_York",
            chromium_sandbox=True,
            args=["--start-maximized"],
            ignore_default_args=[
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
            ],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_navigation_timeout(30000)

        print("=== Homepage ===")
        page.goto("https://www.target.com/", wait_until="domcontentloaded", timeout=30000)
        time.sleep(5)
        print(f"  url={page.url} title={page.title()!r}")
        page.screenshot(path=str(STATE_DIR / "verify_01_home.png"))

        print("\n=== Click Sign in flow ===")
        try:
            page.locator('[data-test="@web/AccountLink"]').first.hover()
            time.sleep(1.5)
            page.locator('button:has-text("Sign in or create account")').first.click()
            print("  clicked")
        except Exception as e:
            print(f"  click err: {e}")

        print("\n=== Wait 25s, poll body every 2s ===")
        form_at = None
        for i in range(1, 26):
            time.sleep(1)
            try:
                if i % 2 == 0:
                    body = page.evaluate("() => document.body.innerText.substring(0, 120).replace(/\\n/g,' | ')")
                    print(f"  t={i:2d}s url={page.url[:90]} body={body!r}")
                if page.evaluate("() => !!document.querySelector('input[type=\"email\"], input[id=\"username\"], input[name=\"username\"]')"):
                    if not form_at:
                        form_at = i
                        print(f"  >>> FORM FOUND at t={i}s")
            except Exception:
                pass

        page.screenshot(path=str(STATE_DIR / "verify_02_final.png"))
        print(f"\n  RESULT: form_found_at={form_at}s")
        time.sleep(5)
        ctx.close()


if __name__ == "__main__":
    main()
