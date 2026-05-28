"""Debug script: launch Patchright voi profile copy + test tung URL.
Print status + screenshot moi URL ra state/dbg_*.png.

Usage:
    python debug_browse.py              # default: keep extensions
    python debug_browse.py --no-ext     # disable extensions
    python debug_browse.py --headless   # headless mode (KO recommend)
"""
import sys
import time
from pathlib import Path
from patchright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
PROFILE_DIR = ROOT / "chrome-profile"
STATE_DIR = ROOT / "state"
STATE_DIR.mkdir(exist_ok=True)

URLS = [
    "https://example.com",
    "https://en.wikipedia.org/wiki/Pokemon",
    "https://duckduckgo.com",
    "https://www.google.com",
    "https://www.target.com",
    "https://www.target.com/login",
]

NO_EXT = "--no-ext" in sys.argv
HEADLESS = "--headless" in sys.argv


def safe_name(url: str) -> str:
    return url.replace("https://", "").replace("http://", "").replace("/", "_").replace("?", "_")[:60]


def main():
    print(f"profile_dir={PROFILE_DIR}")
    print(f"no_ext={NO_EXT} headless={HEADLESS}")
    args = []
    if NO_EXT:
        args.append("--disable-extensions")

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            channel="chrome",
            headless=HEADLESS,
            no_viewport=True,
            viewport=None,
            locale="en-US",
            timezone_id="America/New_York",
            args=args,
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(15000)
        page.set_default_navigation_timeout(20000)

        results = []
        for url in URLS:
            print(f"\n=== {url} ===")
            t0 = time.time()
            status_code = None
            err = None
            final_url = ""
            title = ""
            body_len = 0
            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=20000)
                status_code = resp.status if resp else None
                time.sleep(1.5)  # cho JS chay 1 chut
                final_url = page.url
                try:
                    title = page.title()
                except Exception:
                    title = "<title err>"
                try:
                    body_len = len(page.content())
                except Exception:
                    body_len = -1
            except Exception as e:
                err = f"{e.__class__.__name__}: {str(e)[:200]}"

            dt = time.time() - t0
            print(f"  time={dt:.1f}s status={status_code} title={title!r} body_chars={body_len}")
            print(f"  final_url={final_url}")
            if err:
                print(f"  ERROR: {err}")

            try:
                sp = STATE_DIR / f"dbg_{safe_name(url)}.png"
                page.screenshot(path=str(sp), full_page=False)
                print(f"  screenshot: {sp}")
            except Exception as e:
                print(f"  screenshot fail: {e}")

            results.append({
                "url": url, "time_s": round(dt, 1), "status": status_code,
                "title": title, "body_chars": body_len, "final_url": final_url, "err": err,
            })

        print("\n========== SUMMARY ==========")
        for r in results:
            ok = "OK" if (r["body_chars"] and r["body_chars"] > 500 and not r["err"]) else "FAIL"
            print(f"  {ok:4s} {r['url']:50s} t={r['time_s']:>4.1f}s status={r['status']} body={r['body_chars']}")

        print("\nDone. Keeping Chrome open 5s then close.")
        time.sleep(5)
        ctx.close()


if __name__ == "__main__":
    main()
