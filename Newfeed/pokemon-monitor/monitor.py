import os
import sys
import json
import time
import random
import shutil
import socket
import subprocess
import unicodedata
import urllib.request
import logging
from pathlib import Path

from dotenv import load_dotenv
# patchright is a drop-in for playwright that avoids Runtime.Enable and other
# CDP commands DataDome / Imperva listen for. Same API surface as playwright.
from patchright.sync_api import sync_playwright, TimeoutError as PWTimeout

from telegram_notify import TelegramNotifier


load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
TARGET_URL = os.getenv("TARGET_URL", "https://www.pokemoncenter.com/").strip()

MIN_REFRESH = float(os.getenv("MIN_REFRESH_SECONDS", "60"))
MAX_REFRESH = float(os.getenv("MAX_REFRESH_SECONDS", "120"))
LONG_PAUSE_PROB = float(os.getenv("LONG_PAUSE_PROBABILITY", "0.10"))
LONG_PAUSE_MIN = float(os.getenv("LONG_PAUSE_MIN_SECONDS", "240"))
LONG_PAUSE_MAX = float(os.getenv("LONG_PAUSE_MAX_SECONDS", "480"))
BROWSE_AROUND_PROB = float(os.getenv("BROWSE_AROUND_PROBABILITY", "0.30"))
REPEAT_NOTIFY_SECS = float(os.getenv("REPEAT_NOTIFY_MINUTES", "5")) * 60

BLOCK_BACKOFF_MIN = float(os.getenv("BLOCK_BACKOFF_MIN_MINUTES", "20"))
BLOCK_BACKOFF_MAX = float(os.getenv("BLOCK_BACKOFF_MAX_MINUTES", "40"))

CHROME_USER_DATA_SOURCE = os.getenv(
    "CHROME_USER_DATA_SOURCE",
    r"C:\Users\Admin\AppData\Local\Google\Chrome\User Data",
)
CHROME_PROFILE_NAME = os.getenv("CHROME_PROFILE_NAME", "Profile 1")
CDP_PORT = int(os.getenv("CDP_PORT", "9222"))
TIMEZONE_ID = os.getenv("TIMEZONE_ID", "America/Los_Angeles").strip()
LOCALE = os.getenv("LOCALE", "en-US").strip()

ROOT = Path(__file__).resolve().parent
PROFILE_DIR = ROOT / "chrome-profile"
SCREENSHOT_PATH = ROOT / "last_screenshot.png"
LOG_PATH = ROOT / "monitor.log"

STATE_DIR = ROOT / "state"
SESSION_FILE = STATE_DIR / "session.json"
REFRESH_FLAG = STATE_DIR / "refresh_request.flag"


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("monitor")


CACHE_FOLDERS = {
    "Cache", "Code Cache", "GPUCache", "GraphiteDawnCache", "ShaderCache",
    "Service Worker", "DawnGraphiteCache", "DawnWebGPUCache",
    "Application Cache", "Media Cache", "component_crx_cache",
    "optimization_guide_model_store",
}


def _ignore_caches(_dir, names):
    return [n for n in names if n in CACHE_FOLDERS]


def ensure_profile_copy() -> Path:
    src_root = Path(CHROME_USER_DATA_SOURCE)
    src_profile = src_root / CHROME_PROFILE_NAME
    if not src_profile.exists():
        raise FileNotFoundError(
            f"Chrome profile not found: {src_profile}. "
            f"Check CHROME_USER_DATA_SOURCE and CHROME_PROFILE_NAME in .env"
        )

    dest_profile = PROFILE_DIR / CHROME_PROFILE_NAME

    if dest_profile.exists() and any(dest_profile.iterdir()):
        log.info(f"Reusing existing profile copy at {PROFILE_DIR}")
        return PROFILE_DIR

    log.info(f"First run: copying Chrome profile from {src_profile} to {dest_profile}...")
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("Local State", "First Run"):
        src = src_root / name
        if src.exists():
            shutil.copy2(src, PROFILE_DIR / name)
    shutil.copytree(src_profile, dest_profile, ignore=_ignore_caches, dirs_exist_ok=True)
    log.info("Profile copy done.")
    return PROFILE_DIR


def find_chrome_exe() -> str:
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    raise FileNotFoundError(
        "chrome.exe not found in standard locations. Set CHROME_EXE in .env to its full path."
    )


def cdp_is_up(port: int) -> bool:
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2).read()
        return True
    except Exception:
        return False


def port_in_use(port: int) -> bool:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", port))
        s.close()
        return False
    except Exception:
        return True


def ensure_cdp_chrome(port: int) -> subprocess.Popen | None:
    if cdp_is_up(port):
        log.info(f"Chrome CDP is already responsive on port {port}, reusing it.")
        return None
    if port_in_use(port):
        raise RuntimeError(
            f"Port {port} is in use but not by a CDP-enabled Chrome. "
            "Close whatever is using it, or change CDP_PORT in .env."
        )

    user_data_dir = ensure_profile_copy()
    chrome_exe = os.getenv("CHROME_EXE", "").strip() or find_chrome_exe()
    log.info(f"Launching Chrome ({chrome_exe}) with --remote-debugging-port={port}")

    use_incognito = os.getenv("USE_INCOGNITO", "true").strip().lower() in ("1", "true", "yes")

    args = [
        chrome_exe,
        f"--remote-debugging-port={port}",
        "--remote-allow-origins=*",
        f"--user-data-dir={user_data_dir}",
        f"--profile-directory={CHROME_PROFILE_NAME}",
        "--no-first-run",
        "--no-default-browser-check",
        "--start-maximized",
    ]
    if use_incognito:
        # Incognito mode disables extensions, history, autofill and most persistent
        # state — closely matching the manual incognito Chrome test that passed
        # DataDome on the same VPN IP.
        args.append("--incognito")
        log.info("Chrome will run in INCOGNITO mode (matches the manual incognito test that passed).")
    proc = subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    for _ in range(30):
        if cdp_is_up(port):
            log.info("Chrome CDP is up.")
            return proc
        time.sleep(1)
    proc.terminate()
    raise RuntimeError(f"Chrome CDP did not become responsive on port {port} within 30s")


QUEUE_KEYWORDS = [
    "virtual queue",
    "estimated wait time",
    "you're in the virtual queue",
    "youre in the virtual queue",
    "you are in the virtual queue",
    "in line to enter",
    "waiting room",
]

BLOCK_KEYWORDS_RAW = [
    # DataDome (what Pokemon Center actually uses)
    "var dd={",
    "datadome",
    "dd-captcha-",
    # English variants (Imperva, Cloudflare, generic)
    "access denied",
    "access has been temporarily restricted",
    "your access to this site has been limited",
    "request unsuccessful",
    "incident id",
    # Vietnamese block page (Pokemon Center serves Vietnamese to VN visitors)
    "truy cập tạm thời bị hạn chế",
    "tại sao bị chặn này",
    "có một robot trên cùng mạng",
    "duyệt và nhấp chuột nhanh hơn nhiều",
    # Imperva brand markers
    "imperva",
    "incapsula",
]

QUEUE_KEYWORDS_RAW = QUEUE_KEYWORDS  # already plain ASCII


def _norm(s: str) -> str:
    """Normalize to NFC (canonical) and lower-case so Vietnamese diacritics compare reliably."""
    if not s:
        return ""
    return unicodedata.normalize("NFC", s).casefold()


BLOCK_KEYWORDS = [_norm(k) for k in BLOCK_KEYWORDS_RAW]
QUEUE_KEYWORDS_NORM = [_norm(k) for k in QUEUE_KEYWORDS]


_GET_TEXT_JS = """
() => {
    const parts = [];
    try { parts.push(document.title || ''); } catch(e) {}
    try { if (document.body) { parts.push(document.body.innerText || ''); parts.push(document.body.textContent || ''); } } catch(e) {}
    try { if (document.documentElement) parts.push(document.documentElement.innerText || ''); } catch(e) {}
    try {
        for (const f of document.querySelectorAll('iframe')) {
            try {
                const fd = f.contentDocument;
                if (fd && fd.body) parts.push(fd.body.innerText || fd.body.textContent || '');
                if (fd) parts.push(fd.title || '');
            } catch(e) {}
        }
    } catch(e) {}
    return parts.join('\\n');
}
"""


def _get_body_text(page) -> str:
    """Read visible text from the page. Imperva block pages often live in iframes
    or render via JS after load, so we grab from multiple sources and retry once
    if the first read is empty."""
    try:
        t = page.evaluate(_GET_TEXT_JS) or ""
        if not t.strip():
            time.sleep(1.5)
            t = page.evaluate(_GET_TEXT_JS) or ""
        return _norm(t)
    except Exception:
        return ""


def is_queue_page(page) -> bool:
    try:
        url = _norm(page.url or "")
        if "queue-it" in url or "queue.pokemoncenter" in url or "/queue" in url:
            return True
        body = _get_body_text(page)
        return any(k in body for k in QUEUE_KEYWORDS_NORM)
    except Exception:
        return False


def _has_block_iframe(page) -> bool:
    """DataDome and similar render the user-facing block UI inside a cross-origin
    iframe (geo.captcha-delivery.com, captcha.datadome.co, etc.). We can't read
    the iframe content, but we CAN read the iframe src attribute."""
    try:
        return bool(page.evaluate("""() => {
            const re = /datadome|captcha-delivery|geo\\.captcha|incapsula|imperva/i;
            for (const f of document.querySelectorAll('iframe')) {
                const src = (f.getAttribute('src') || '') + ' ' + (f.getAttribute('data-src') || '');
                if (re.test(src)) return true;
            }
            return false;
        }"""))
    except Exception:
        return False


def is_blocked_page(page) -> bool:
    try:
        body = _get_body_text(page)
        if body and any(k in body for k in BLOCK_KEYWORDS):
            return True
        # Cross-origin iframe rendered by DataDome / Imperva.
        if _has_block_iframe(page):
            return True
        # Heuristic: real pokemoncenter pages set a real <title>. The block page
        # often falls back to the bare hostname as title and an essentially empty
        # body (the dd-config script tag is not user-visible text).
        try:
            title = (page.title() or "").strip().lower()
            url_host = "pokemoncenter.com"
            if title == url_host:
                # Title equals the bare hostname → not a normal pokemoncenter page.
                # Combine with short body to confirm it's a block, not just slow loading.
                if not body or len(body) < 80:
                    return True
        except Exception:
            pass
        return False
    except Exception:
        return False


SESSION_DOMAINS = (
    "pokemoncenter.com",
    "datadome.co",
    "captcha-delivery.com",
    "queue-it.net",
)


def dump_session(context, page) -> bool:
    """Export the current verified session (cookies + UA + Accept-Language) so the
    HTTP poller can reuse it for fast availability checks. Only useful when the
    page just successfully passed DataDome — call this after state == 'passed'."""
    try:
        all_cookies = context.cookies()
        relevant = [c for c in all_cookies if any(d in (c.get("domain") or "") for d in SESSION_DOMAINS)]
        try:
            ua = page.evaluate("() => navigator.userAgent")
        except Exception:
            ua = "Mozilla/5.0"
        try:
            langs = page.evaluate("() => Array.from(navigator.languages || [])") or ["en-US", "en"]
        except Exception:
            langs = ["en-US", "en"]
        # Build Accept-Language header from navigator.languages with descending q-values.
        accept_lang_parts = []
        for i, lang in enumerate(langs[:6]):
            if i == 0:
                accept_lang_parts.append(lang)
            else:
                accept_lang_parts.append(f"{lang};q={max(0.1, 1.0 - i * 0.1):.1f}")
        accept_lang = ",".join(accept_lang_parts) if accept_lang_parts else "en-US,en;q=0.9"

        data = {
            "timestamp": time.time(),
            "user_agent": ua,
            "languages": langs,
            "accept_language": accept_lang,
            "cookies": relevant,
        }
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        SESSION_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
        log.info(f"Session dumped: {len(relevant)} cookies, UA={(ua or '')[:60]!r}")
        return True
    except Exception as e:
        log.warning(f"dump_session failed: {e}")
        return False


def consume_refresh_flag() -> bool:
    """Returns True if the HTTP poller has asked us to refresh the DataDome cookie."""
    try:
        if REFRESH_FLAG.exists():
            REFRESH_FLAG.unlink()
            log.info("Refresh flag from poller consumed — will reload to refresh cookie.")
            return True
    except Exception:
        pass
    return False


def log_page_state(page, tag: str = ""):
    """Diagnostic: log a snippet of what the script currently sees on page."""
    try:
        url = page.url
        title = page.title()
        body = _get_body_text(page)
        # Replace newlines with literal " | " and strip non-ASCII for console safety;
        # the full UTF-8 version is still saved by the FileHandler at log.debug level below.
        snippet_full = body[:300].replace("\n", " | ")
        snippet_ascii = snippet_full.encode("ascii", "replace").decode("ascii")
        log.info(f"[state{(' ' + tag) if tag else ''}] url={url} | title={title!r} | body[:300]={snippet_ascii!r}")
        log.debug(f"[state-full{(' ' + tag) if tag else ''}] body[:300]={snippet_full!r}")
    except Exception as e:
        log.debug(f"log_page_state failed: {e}")


def _bezier_points(x1, y1, x2, y2, jitter=120, steps=30):
    cx = (x1 + x2) / 2 + random.uniform(-jitter, jitter)
    cy = (y1 + y2) / 2 + random.uniform(-jitter, jitter)
    for i in range(steps + 1):
        t = i / steps
        x = (1 - t) ** 2 * x1 + 2 * (1 - t) * t * cx + t ** 2 * x2
        y = (1 - t) ** 2 * y1 + 2 * (1 - t) * t * cy + t ** 2 * y2
        yield x, y


def human_mouse_move(page):
    try:
        vp = page.viewport_size or {"width": 1280, "height": 800}
        w, h = vp["width"], vp["height"]
        x1, y1 = random.randint(80, max(81, w - 80)), random.randint(80, max(81, h - 80))
        x2, y2 = random.randint(80, max(81, w - 80)), random.randint(80, max(81, h - 80))
        for x, y in _bezier_points(x1, y1, x2, y2, steps=random.randint(20, 40)):
            page.mouse.move(x, y)
            time.sleep(random.uniform(0.005, 0.025))
    except Exception:
        pass


def human_scroll(page):
    try:
        for _ in range(random.randint(2, 5)):
            page.mouse.wheel(0, random.randint(150, 500))
            time.sleep(random.uniform(0.6, 1.8))
        if random.random() < 0.6:
            for _ in range(random.randint(1, 3)):
                page.mouse.wheel(0, -random.randint(100, 350))
                time.sleep(random.uniform(0.5, 1.4))
    except Exception:
        pass


def human_idle(page, min_secs=8, max_secs=20):
    end = time.time() + random.uniform(min_secs, max_secs)
    while time.time() < end:
        action = random.choices(["move", "scroll", "rest"], weights=[3, 4, 3], k=1)[0]
        if action == "move":
            human_mouse_move(page)
        elif action == "scroll":
            human_scroll(page)
        else:
            time.sleep(random.uniform(1.5, 4.0))


BROWSE_AROUND_URLS = [
    "https://www.pokemoncenter.com/",
    "https://www.pokemoncenter.com/category/trading-card-game",
    "https://www.pokemoncenter.com/category/plush",
    "https://www.pokemoncenter.com/category/apparel",
    "https://www.pokemoncenter.com/category/accessories",
]


def browse_around(page):
    candidates = [u for u in BROWSE_AROUND_URLS if u.rstrip("/") != TARGET_URL.rstrip("/")]
    if not candidates:
        return
    other = random.choice(candidates)
    log.info(f"Browse-around: navigating to {other}")
    try:
        # Inside the same site, referer should be the page we're on (natural browsing).
        page.goto(other, wait_until="domcontentloaded", timeout=45000, referer=page.url)
        human_idle(page, 6, 14)
    except Exception as e:
        log.warning(f"Browse-around nav failed: {e}")
    try:
        log.info(f"Browse-around: returning to {TARGET_URL}")
        page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=45000, referer=page.url)
    except Exception as e:
        log.warning(f"Return nav failed: {e}")


def connect_via_cdp(p, port: int):
    cdp_url = f"http://127.0.0.1:{port}"
    log.info(f"Connecting Playwright over CDP at {cdp_url}")
    browser = p.chromium.connect_over_cdp(cdp_url)
    context = browser.contexts[0] if browser.contexts else browser.new_context()

    # Reuse an existing pokemoncenter tab if Chrome already had one open; otherwise open a new tab.
    page = None
    for pg in context.pages:
        try:
            if "pokemoncenter" in (pg.url or "").lower():
                page = pg
                break
        except Exception:
            continue
    if page is None:
        page = context.new_page()

    page.set_default_timeout(60000)
    page.set_default_navigation_timeout(60000)

    # Clear cookies + storage for pokemoncenter / DataDome domains.
    # User confirmed manually: Incognito (no cookies) passes the same VPN IP that
    # Profile 1 (with cookies) gets blocked on. The flagged `datadome` cookie is
    # what tags us. We clear it every connect so each session starts "clean" like
    # Incognito would, while still keeping the rest of the real Chrome profile.
    cleared_domains = []
    for domain in (
        "pokemoncenter.com", ".pokemoncenter.com",
        "queue-it.net", ".queue-it.net",
        "captcha-delivery.com", ".captcha-delivery.com",
        "datadome.co", ".datadome.co",
    ):
        try:
            context.clear_cookies(domain=domain)
            cleared_domains.append(domain)
        except TypeError:
            # Old Playwright doesn't support domain filter; bail to avoid wiping all cookies.
            log.warning("Playwright too old for clear_cookies(domain=...). Skipping cookie clear.")
            cleared_domains = []
            break
        except Exception as e:
            log.debug(f"clear_cookies({domain}) failed: {e}")
    if cleared_domains:
        log.info(f"Cleared cookies for {len(cleared_domains)} domains (DataDome / pokemoncenter / queue-it)")

    # Clear localStorage / sessionStorage / IndexedDB for the same origins via CDP.
    try:
        cdp = context.new_cdp_session(page)
        for origin in (
            "https://www.pokemoncenter.com",
            "https://pokemoncenter.com",
            "https://geo.captcha-delivery.com",
            "https://js.datadome.co",
        ):
            try:
                cdp.send("Storage.clearDataForOrigin", {
                    "origin": origin,
                    "storageTypes": "cookies,local_storage,session_storage,indexeddb,service_workers,cache_storage",
                })
            except Exception:
                pass
        log.info("Cleared per-origin storage for pokemoncenter / DataDome.")
    except Exception as e:
        log.debug(f"Storage.clearDataForOrigin failed: {e}")

    return browser, context, page


REFERER = os.getenv("REFERER", "https://www.google.com/").strip()


def _wait_for_challenge_to_settle(page, max_seconds: float = 15.0) -> str:
    """After navigation, DataDome briefly serves a challenge HTML page containing
    `var dd={...}`. JS then verifies the client. If verified → page reloads to
    real content. If failed → an iframe with the captcha/block is injected.

    We poll for up to max_seconds and return:
      - 'passed'  : real content is now showing
      - 'blocked' : iframe shows DataDome block, or challenge stays past timeout
      - 'unknown' : neither — page might still be settling
    """
    end = time.time() + max_seconds
    while time.time() < end:
        try:
            body = _get_body_text(page)
            # Block iframe injected → definitive block.
            if _has_block_iframe(page):
                return "blocked"
            # Real content present (long body, no dd config) → success.
            if body and "var dd={" not in body and "datadome" not in body and len(body) > 400:
                return "passed"
        except Exception:
            pass
        time.sleep(0.8)
    return "blocked"  # Treat lingering challenge as block (DataDome did not let us through).


def goto_with_referer(page, url: str):
    """Navigate with a Google referrer so we look like an organic search/ads click,
    then wait for any DataDome challenge to settle before returning."""
    resp = page.goto(url, wait_until="load", referer=REFERER, timeout=60000)
    # Give DataDome's JS challenge time to verify the client and either reload
    # the page to real content or render the block iframe.
    state = _wait_for_challenge_to_settle(page, max_seconds=15.0)
    log.info(f"Post-nav challenge state: {state}")
    return resp


def sleep_with_jitter(min_s, max_s):
    secs = random.uniform(min_s, max_s)
    log.info(f"Sleeping {secs:.1f}s")
    time.sleep(secs)


def main():
    if not BOT_TOKEN or not CHAT_ID:
        log.error("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID in .env")
        sys.exit(1)

    notifier = TelegramNotifier(BOT_TOKEN, CHAT_ID)
    log.info(
        f"Mode: CDP (port {CDP_PORT}) | target={TARGET_URL} | "
        f"reload {MIN_REFRESH:.0f}-{MAX_REFRESH:.0f}s | long-pause prob={LONG_PAUSE_PROB:.0%}"
    )
    notifier.send_text(f"Pokemon Center monitor STARTED (CDP mode)\nTarget: {TARGET_URL}")

    chrome_proc = None
    try:
        chrome_proc = ensure_cdp_chrome(CDP_PORT)
    except Exception as e:
        log.error(f"Could not start/connect to Chrome with CDP: {e}")
        notifier.send_text(f"Monitor failed to start: {e}")
        sys.exit(1)

    with sync_playwright() as p:
        browser = None
        context = None
        page = None
        last_queue_notify = 0.0
        last_block_notify = 0.0
        queue_active = False
        cycles_since_browse = 0

        while True:
            try:
                if browser is None or page is None:
                    if not cdp_is_up(CDP_PORT):
                        log.warning("Chrome CDP went away. Re-launching...")
                        chrome_proc = ensure_cdp_chrome(CDP_PORT)
                    browser, context, page = connect_via_cdp(p, CDP_PORT)
                    log.info(f"Initial navigation to {TARGET_URL} (referer={REFERER})")
                    goto_with_referer(page, TARGET_URL)
                    log_page_state(page, tag="after-initial-nav")
                    try:
                        page.screenshot(path=str(ROOT / "last_view.png"), full_page=False)
                    except Exception:
                        pass
                    # If we just successfully passed DataDome, hand the verified
                    # session to the HTTP poller for fast restock checks.
                    if not is_blocked_page(page) and not is_queue_page(page):
                        dump_session(context, page)
                    human_idle(page, 5, 10)

                # If the HTTP poller asked for a cookie refresh, reload now instead
                # of waiting for the next normal-cycle reload.
                if consume_refresh_flag():
                    try:
                        page.reload(wait_until="load", timeout=60000)
                        time.sleep(random.uniform(2.0, 3.5))
                        log_page_state(page, tag="after-refresh-request")
                        if not is_blocked_page(page) and not is_queue_page(page):
                            dump_session(context, page)
                    except Exception as e:
                        log.warning(f"Refresh reload failed: {e}")

                if is_blocked_page(page):
                    now = time.time()
                    if (now - last_block_notify) > REPEAT_NOTIFY_SECS:
                        try:
                            page.screenshot(path=str(SCREENSHOT_PATH))
                            notifier.send_photo(
                                str(SCREENSHOT_PATH),
                                caption=(
                                    "<b>BLOCKED by site</b>\n"
                                    f"Backing off {BLOCK_BACKOFF_MIN:.0f}-{BLOCK_BACKOFF_MAX:.0f} min."
                                ),
                            )
                        except Exception:
                            notifier.send_text("BLOCKED. Backing off.")
                        last_block_notify = now
                    log.warning("Block detected. Backing off (Chrome stays open).")
                    backoff = random.uniform(BLOCK_BACKOFF_MIN * 60, BLOCK_BACKOFF_MAX * 60)
                    log.info(f"Sleeping {backoff/60:.1f} min...")
                    time.sleep(backoff)
                    try:
                        goto_with_referer(page, TARGET_URL)
                    except Exception:
                        pass
                    continue

                if is_queue_page(page):
                    now = time.time()
                    if not queue_active or (now - last_queue_notify) > REPEAT_NOTIFY_SECS:
                        try:
                            page.screenshot(path=str(SCREENSHOT_PATH))
                        except Exception as e:
                            log.warning(f"screenshot failed: {e}")
                        notifier.send_photo(
                            str(SCREENSHOT_PATH),
                            caption=(
                                "<b>Pokemon Center QUEUE detected!</b>\n"
                                "Switch to the Chrome window now.\n"
                                f"URL: {page.url}"
                            ),
                        )
                        log.info("Queue detected -> Telegram notified.")
                        last_queue_notify = now
                        queue_active = True
                    else:
                        log.info("Queue still active. Not reloading (preserving queue position).")
                    time.sleep(random.uniform(20, 35))
                    continue

                if queue_active:
                    notifier.send_text("Queue page is gone (left the queue or page changed).")
                    queue_active = False

                human_idle(page, 6, 14)

                if random.random() < LONG_PAUSE_PROB:
                    sleep_with_jitter(LONG_PAUSE_MIN, LONG_PAUSE_MAX)

                if cycles_since_browse >= 3 and random.random() < BROWSE_AROUND_PROB:
                    browse_around(page)
                    cycles_since_browse = 0
                    continue

                cycles_since_browse += 1
                sleep_with_jitter(MIN_REFRESH, MAX_REFRESH)

                try:
                    log.info("Reloading target...")
                    page.reload(wait_until="load", timeout=60000)
                    time.sleep(random.uniform(1.2, 2.5))
                except PWTimeout:
                    log.warning("Reload timeout, fallback to goto...")
                    goto_with_referer(page, TARGET_URL)

                log_page_state(page, tag="after-reload")
                try:
                    page.screenshot(path=str(ROOT / "last_view.png"), full_page=False)
                except Exception:
                    pass
                # Re-dump session after each successful reload so the poller's
                # cookies stay fresh.
                if not is_blocked_page(page) and not is_queue_page(page):
                    dump_session(context, page)

            except KeyboardInterrupt:
                log.info("Interrupted by user.")
                notifier.send_text("Pokemon Center monitor STOPPED (manual). Chrome left open.")
                try:
                    if browser:
                        browser.close()
                except Exception:
                    pass
                return

            except Exception as e:
                log.exception(f"Loop error: {e}")
                try:
                    if browser:
                        browser.close()
                except Exception:
                    pass
                browser = None
                context = None
                page = None
                log.info("Sleeping 60s then re-connecting...")
                time.sleep(60)


if __name__ == "__main__":
    main()
