"""Test Google search functionality voi config moi (selective ignore_default_args)."""
import time
from pathlib import Path
from patchright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
PROFILE_DIR = ROOT / "chrome-profile"
STATE_DIR = ROOT / "state"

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
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            channel="chrome", headless=False, no_viewport=True, viewport=None,
            locale="en-US", timezone_id="America/New_York",
            chromium_sandbox=True, args=["--start-maximized"],
            ignore_default_args=IGNORE,
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        tests = [
            ("https://www.google.com/", "google homepage"),
            ("https://www.google.com/search?q=asda", "google search"),
            ("https://www.facebook.com/", "facebook"),
        ]
        for url, label in tests:
            print(f"\n=== {label}: {url} ===")
            try:
                t0 = time.time()
                page.goto(url, wait_until="domcontentloaded", timeout=20000)
                time.sleep(3)
                body = page.evaluate("() => document.body.innerText.substring(0, 200).replace(/\\n/g,' | ')")
                print(f"  t={time.time()-t0:.1f}s url={page.url[:80]}")
                print(f"  title={page.title()!r}")
                print(f"  body={body!r}")
                page.screenshot(path=str(STATE_DIR / f"google_{label.replace(' ','_')}.png"))
            except Exception as e:
                print(f"  ERROR: {e.__class__.__name__}: {e}"[:200])

        print("\nKeep 5s.")
        time.sleep(5)
        ctx.close()


if __name__ == "__main__":
    main()
