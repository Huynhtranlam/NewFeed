"""Simulate manual user navigation in the bot Chrome profile.

This tests the difference between Playwright page.goto() and a user typing in
Chrome's address bar / omnibox.
"""
import time
from pathlib import Path

from patchright.sync_api import sync_playwright

from browser import PROFILE_DIR, launch_stealth_context

ROOT = Path(__file__).resolve().parent
STATE_DIR = ROOT / "state"
STATE_DIR.mkdir(exist_ok=True)


def safe_name(label: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in label.lower()).strip("_")[:80]


def manual_nav(page, text: str, label: str):
    print(f"\n=== manual omnibox: {label}: {text} ===")
    t0 = time.time()
    page.keyboard.press("Control+L")
    time.sleep(0.2)
    page.keyboard.type(text, delay=20)
    time.sleep(0.2)
    page.keyboard.press("Enter")
    try:
        page.wait_for_load_state("domcontentloaded", timeout=25000)
    except Exception as e:
        print(f"  wait domcontentloaded: {e.__class__.__name__}: {str(e)[:160]}")
    time.sleep(4)

    try:
        body = page.evaluate("() => document.body.innerText.substring(0, 280).replace(/\\n/g, ' | ')")
    except Exception as e:
        body = f"<body err: {e.__class__.__name__}>"
    try:
        title = page.title()
    except Exception as e:
        title = f"<title err: {e.__class__.__name__}>"

    out = STATE_DIR / f"user_nav_{safe_name(label)}.png"
    try:
        page.screenshot(path=str(out), full_page=False)
    except Exception as e:
        print(f"  screenshot err: {e}")

    print(f"  time={time.time() - t0:.1f}s")
    print(f"  url={page.url}")
    print(f"  title={title!r}")
    print(f"  body={body!r}")
    print(f"  screenshot={out}")


def main():
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    for pat in ("SingletonLock", "SingletonSocket", "SingletonCookie", "lockfile"):
        for f in PROFILE_DIR.rglob(pat):
            try:
                f.unlink()
            except Exception:
                pass

    with sync_playwright() as p:
        ctx, page = launch_stealth_context(p, "Default", locale="en-US", timezone_id="America/New_York")
        page.set_default_navigation_timeout(30000)

        manual_nav(page, "https://example.com", "direct_example")
        manual_nav(page, "https://www.target.com", "direct_target")
        manual_nav(page, "https://duckduckgo.com/?q=asda", "direct_duckduckgo_search")
        manual_nav(page, "asda", "keyword_default_search")

        print("\nKeep open 8s.")
        time.sleep(8)
        ctx.close()


if __name__ == "__main__":
    main()
