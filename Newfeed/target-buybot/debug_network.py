"""Debug 3: Mo login.target.com va track tat ca network requests.
Tim request nao pending/failed -> do la cause cua SPA stuck.
"""
import time
from collections import defaultdict
from pathlib import Path
from patchright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
PROFILE_DIR = ROOT / "chrome-profile"
STATE_DIR = ROOT / "state"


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
            args=["--disable-extensions"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        requests_started: dict[str, float] = {}
        responses_done: dict[str, tuple[float, int]] = {}
        request_failed: list[tuple[str, str]] = []

        def on_request(req):
            requests_started[req.url] = time.time()

        def on_response(resp):
            try:
                start = requests_started.get(resp.url, time.time())
                responses_done[resp.url] = (time.time() - start, resp.status)
            except Exception:
                pass

        def on_request_failed(req):
            request_failed.append((req.url, req.failure or "?"))

        page.on("request", on_request)
        page.on("response", on_response)
        page.on("requestfailed", on_request_failed)

        # Goto target.com first to warm up Akamai cookies.
        print("=== Warming target.com homepage ===")
        page.goto("https://www.target.com/", wait_until="domcontentloaded", timeout=25000)
        time.sleep(4)
        print(f"  homepage done. reqs={len(requests_started)} resps={len(responses_done)}")

        # Clear logs and go to login.
        requests_started.clear()
        responses_done.clear()
        request_failed.clear()

        print("\n=== Goto login page ===")
        try:
            page.goto(
                "https://www.target.com/login",
                wait_until="domcontentloaded",
                timeout=25000,
            )
        except Exception as e:
            print(f"  goto raised: {e}")

        # Wait 15s and observe
        print("  Waiting 15s to observe network...")
        time.sleep(15)

        print(f"\n  url={page.url}")
        print(f"  title={page.title()!r}")
        try:
            body = page.evaluate("() => document.body.innerText.substring(0, 200)")
            print(f"  body[:200]={body!r}")
        except Exception:
            pass

        print(f"\n  Total requests started: {len(requests_started)}")
        print(f"  Total responses: {len(responses_done)}")
        print(f"  Failed requests: {len(request_failed)}")

        # Pending = started but no response
        pending = []
        for url, start in requests_started.items():
            if url not in responses_done:
                pending.append((url, time.time() - start))

        print(f"\n  === PENDING (no response after timeout) ===")
        for url, age in sorted(pending, key=lambda x: -x[1])[:25]:
            short = url[:120]
            print(f"  {age:5.1f}s  {short}")

        print(f"\n  === FAILED ===")
        for url, fail in request_failed[:15]:
            print(f"  {fail[:50]:50s}  {url[:100]}")

        # Identify suspect: Akamai, recaptcha, target API.
        print(f"\n  === SUSPECT pending by domain ===")
        domain_pending: dict[str, int] = defaultdict(int)
        for url, _ in pending:
            try:
                from urllib.parse import urlparse
                host = urlparse(url).netloc
                domain_pending[host] += 1
            except Exception:
                pass
        for host, n in sorted(domain_pending.items(), key=lambda x: -x[1]):
            print(f"  {n:3d}  {host}")

        try:
            page.screenshot(path=str(STATE_DIR / "net_final.png"))
        except Exception:
            pass

        print("\nKeep open 5s.")
        time.sleep(5)
        ctx.close()


if __name__ == "__main__":
    main()
