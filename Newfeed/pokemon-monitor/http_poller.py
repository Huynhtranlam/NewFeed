"""
http_poller.py — fast availability poller, complementary to monitor.py.

Reads the verified session (cookies + UA + Accept-Language) that monitor.py
exports to state/session.json, then polls product page HTML at high frequency.
Parses JSON-LD structured data (preferred) and falls back to text heuristics
('Add to Bag' / 'Sold Out' / 'Notify Me') to determine availability.

When a product transitions from out-of-stock → in-stock, fires Telegram.
When DataDome challenge HTML comes back instead of product page, writes
state/refresh_request.flag so monitor.py knows to refresh the cookie.

Designed to run as a SECOND process alongside monitor.py.
"""

import os
import sys
import re
import json
import time
import logging
from pathlib import Path

import requests
from dotenv import load_dotenv

from telegram_notify import TelegramNotifier


load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

WATCH_URLS_RAW = os.getenv("WATCH_PRODUCT_URLS", "").strip()
WATCH_URLS = [u.strip() for u in WATCH_URLS_RAW.split(",") if u.strip()]

POLL_INTERVAL = float(os.getenv("POLL_INTERVAL_SECONDS", "8"))
SESSION_MAX_AGE = float(os.getenv("SESSION_MAX_AGE_SECONDS", "1800"))
REQUEST_TIMEOUT = float(os.getenv("POLL_REQUEST_TIMEOUT", "15"))

ROOT = Path(__file__).resolve().parent
STATE_DIR = ROOT / "state"
SESSION_FILE = STATE_DIR / "session.json"
SNAPSHOT_FILE = STATE_DIR / "poller_snapshot.json"
REFRESH_FLAG = STATE_DIR / "refresh_request.flag"
LOG_PATH = ROOT / "poller.log"


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("poller")


def load_session():
    """Returns session dict from session.json, or None if missing/invalid/stale."""
    if not SESSION_FILE.exists():
        return None
    try:
        data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        log.warning(f"session.json parse failed: {e}")
        return None
    age = time.time() - data.get("timestamp", 0)
    if age > SESSION_MAX_AGE:
        log.warning(f"session.json is {age:.0f}s old (>{SESSION_MAX_AGE:.0f}s). Asking for refresh.")
        request_refresh()
    return data


def make_session(session_data) -> requests.Session:
    s = requests.Session()
    ua = session_data.get("user_agent") or "Mozilla/5.0"
    accept_lang = session_data.get("accept_language") or "en-US,en;q=0.9"
    s.headers.update({
        "User-Agent": ua,
        "Accept-Language": accept_lang,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Encoding": "gzip, deflate, br",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
    })
    for c in session_data.get("cookies", []):
        try:
            s.cookies.set(
                c["name"],
                c["value"],
                domain=c.get("domain") or "",
                path=c.get("path") or "/",
            )
        except Exception as e:
            log.debug(f"set cookie {c.get('name')!r} failed: {e}")
    return s


def request_refresh():
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        REFRESH_FLAG.touch()
        log.info("Wrote refresh_request.flag for monitor.py")
    except Exception as e:
        log.warning(f"Could not write refresh flag: {e}")


JSON_LD_RE = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.+?)</script>',
    re.DOTALL | re.IGNORECASE,
)


def _scan_for_availability(obj):
    """Recursively walk JSON-LD looking for offers[*].availability."""
    if isinstance(obj, dict):
        avail = obj.get("availability")
        if isinstance(avail, str):
            a = avail.lower()
            if "instock" in a:
                return "in_stock"
            if "outofstock" in a or "soldout" in a:
                return "out_of_stock"
            if "preorder" in a:
                return "preorder"
        for v in obj.values():
            r = _scan_for_availability(v)
            if r:
                return r
    elif isinstance(obj, list):
        # Lists of offers — if ANY in_stock → in_stock
        results = [_scan_for_availability(item) for item in obj]
        if "in_stock" in results:
            return "in_stock"
        if "preorder" in results:
            return "preorder"
        if "out_of_stock" in results:
            return "out_of_stock"
    return None


def parse_availability(html: str) -> str:
    """Returns one of:
      'in_stock'     — confidently available
      'out_of_stock' — confidently sold out
      'preorder'     — pre-order
      'blocked'      — DataDome / queue-it page (not a real product page)
      'unknown'      — could not determine
    """
    if not html:
        return "unknown"

    lower = html.lower()

    # Block / challenge detection
    if "var dd={" in lower or "captcha-delivery.com" in lower:
        return "blocked"
    if "queue-it" in lower or "virtual queue" in lower or "estimated wait time" in lower:
        return "blocked"
    if "truy cập tạm thời bị hạn chế" in lower or "access has been temporarily restricted" in lower:
        return "blocked"

    # 1) JSON-LD (most reliable)
    for match in JSON_LD_RE.finditer(html):
        raw = match.group(1).strip()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        result = _scan_for_availability(data)
        if result:
            return result

    # 2) Text heuristics fallback
    has_sold_out = any(s in lower for s in ("sold out", "out of stock", "notify me when", "notify when available"))
    has_add_to_bag = any(s in lower for s in ("add to bag", "add to cart", "buy now"))
    has_preorder = "pre-order" in lower or "preorder" in lower

    if has_preorder and not has_sold_out:
        return "preorder"
    if has_sold_out and not has_add_to_bag:
        return "out_of_stock"
    if has_add_to_bag and not has_sold_out:
        return "in_stock"

    return "unknown"


def cache_busted(url: str) -> str:
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}_t={int(time.time() * 1000)}"


def load_snapshot():
    if not SNAPSHOT_FILE.exists():
        return {}
    try:
        return json.loads(SNAPSHOT_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_snapshot(snap):
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        SNAPSHOT_FILE.write_text(json.dumps(snap, indent=2), encoding="utf-8")
    except Exception as e:
        log.debug(f"save_snapshot failed: {e}")


def main():
    if not BOT_TOKEN or not CHAT_ID:
        log.error("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID in .env")
        sys.exit(1)
    if not WATCH_URLS:
        log.error("WATCH_PRODUCT_URLS is empty. Add product URLs to .env to monitor.")
        sys.exit(1)

    notifier = TelegramNotifier(BOT_TOKEN, CHAT_ID)
    log.info(f"HTTP poller starting — interval={POLL_INTERVAL:.0f}s, watching {len(WATCH_URLS)} url(s):")
    for u in WATCH_URLS:
        log.info(f"  - {u}")
    notifier.send_text(
        f"<b>HTTP poller STARTED</b>\nInterval: {POLL_INTERVAL:.0f}s\nWatching {len(WATCH_URLS)} URL(s)"
    )

    snapshot = load_snapshot()
    last_session_ts = 0.0
    session = None
    consecutive_blocked = 0

    while True:
        try:
            session_data = load_session()
            if not session_data:
                log.warning("session.json not ready yet. Waiting for monitor.py to verify DataDome.")
                time.sleep(POLL_INTERVAL)
                continue

            ts = session_data.get("timestamp", 0)
            if session is None or ts != last_session_ts:
                log.info(f"(Re)building requests.Session from session.json (ts={ts:.0f})")
                session = make_session(session_data)
                last_session_ts = ts

            for url in WATCH_URLS:
                poll_url = cache_busted(url)
                t0 = time.time()
                try:
                    r = session.get(poll_url, timeout=REQUEST_TIMEOUT, allow_redirects=True)
                except Exception as e:
                    log.warning(f"GET {url} failed: {e}")
                    continue
                elapsed = time.time() - t0

                if r.status_code in (403, 429, 503):
                    log.warning(f"{url} -> HTTP {r.status_code} ({elapsed*1000:.0f}ms). Asking for refresh.")
                    request_refresh()
                    consecutive_blocked += 1
                    continue

                state = parse_availability(r.text)

                if state == "blocked":
                    consecutive_blocked += 1
                    log.warning(f"{url} -> DataDome/queue (HTTP {r.status_code}, {elapsed*1000:.0f}ms). Refresh requested.")
                    request_refresh()
                    if consecutive_blocked == 1:
                        notifier.send_text(
                            f"<b>Poller hit DataDome challenge</b>\nAsked monitor.py to refresh cookie.\n{url}"
                        )
                    continue

                consecutive_blocked = 0
                prev_state = snapshot.get(url, {}).get("state", "unknown")
                snapshot[url] = {"state": state, "ts": time.time(), "elapsed_ms": int(elapsed * 1000)}

                log.info(f"{url} -> {state} ({elapsed*1000:.0f}ms)")

                # Restock detection: out_of_stock → in_stock is the headline event.
                if prev_state == "out_of_stock" and state == "in_stock":
                    log.info(f"RESTOCK detected on {url}")
                    notifier.send_text(
                        f"<b>RESTOCK DETECTED</b>\n"
                        f"<a href=\"{url}\">{url}</a>\n"
                        f"State: out_of_stock -> in_stock\n"
                        f"Go buy now."
                    )
                # Preorder going live also worth knowing.
                elif prev_state in ("out_of_stock", "unknown") and state == "preorder":
                    notifier.send_text(
                        f"<b>Preorder LIVE</b>\n<a href=\"{url}\">{url}</a>"
                    )
                # First time we see in_stock and it was unknown before — soft alert.
                elif prev_state == "unknown" and state == "in_stock" and not snapshot.get(url, {}).get("first_seen_in_stock"):
                    snapshot[url]["first_seen_in_stock"] = True
                    log.info(f"First sighting in_stock for {url} (no prior baseline)")

            save_snapshot(snapshot)
            time.sleep(POLL_INTERVAL)

        except KeyboardInterrupt:
            log.info("Interrupted by user.")
            notifier.send_text("HTTP poller STOPPED (manual).")
            return
        except Exception as e:
            log.exception(f"Poller loop error: {e}")
            time.sleep(POLL_INTERVAL * 2)


if __name__ == "__main__":
    main()
