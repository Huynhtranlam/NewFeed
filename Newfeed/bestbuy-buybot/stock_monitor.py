"""stock_monitor.py — Best Buy restock notifier (Telegram only).

Uses the OFFICIAL Best Buy Developer API (https://developer.bestbuy.com).
Register at https://developer.bestbuy.com to get a free API key (50,000
calls/day quota). Drop the key into .env as BESTBUY_API_KEY and run.

Why this is simpler than target-buybot:
  * BB provides an official authenticated API — no TLS fingerprint games,
    no Akamai bot wall, no key rotation, no endpoint deprecation drama.
  * Quota is generous: 50,000/day = ~35/min sustained, far above what we
    need. Batched query `sku in(A,B,C,...)` supports many SKUs per call.
  * Errors are clear and stable — HTTP codes carry meaning.

Pipeline:
  - Read SKUs from config.yaml (`watch_urls` or `watch_skus`)
  - Every STOCK_POLL_INTERVAL_SECONDS, GET batched product list
  - Detect out_of_stock -> in_stock transitions
  - Telegram alert (one or more chat_ids)
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
import sys
import time
from pathlib import Path

import requests
import yaml
from dotenv import load_dotenv

from notifier import TelegramNotifier


load_dotenv()

ROOT = Path(__file__).resolve().parent
LOG_PATH = ROOT / "stock_monitor.log"
STATE_DIR = ROOT / "state"
STATE_DIR.mkdir(parents=True, exist_ok=True)
SNAPSHOT_FILE = STATE_DIR / "stock_snapshot.json"


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("bb_stock_monitor")


# ---- Config -----------------------------------------------------------------

BB_API_BASE = "https://api.bestbuy.com/v1"
BB_API_KEY = os.getenv("BESTBUY_API_KEY", "").strip()

POLL_INTERVAL = float(os.getenv("STOCK_POLL_INTERVAL_SECONDS", "45"))
REQUEST_TIMEOUT = float(os.getenv("STOCK_REQUEST_TIMEOUT", "15"))
REPEAT_NOTIFY_MIN = float(os.getenv("STOCK_REPEAT_NOTIFY_MINUTES", "15"))
SKUS_PER_BATCH = int(os.getenv("STOCK_SKUS_PER_BATCH", "50"))
QUOTA_ALERT_REMAIN = int(os.getenv("STOCK_QUOTA_ALERT_REMAIN", "1000"))

# Tier 4 (after sustained failures): pause and ping Telegram once / hour.
TIER_ESCALATE_AFTER = int(os.getenv("STOCK_TIER_ESCALATE_AFTER", "5"))
TIER4_ALERT_COOLDOWN_S = float(os.getenv("STOCK_TIER4_ALERT_COOLDOWN_S", "3600"))
TIER4_RETRY_S = float(os.getenv("STOCK_TIER4_RETRY_S", "3600"))


# Best Buy product URLs look like:
#   https://www.bestbuy.com/site/<slug>/<SKU>.p?skuId=<SKU>
# The SKU is a numeric ID; we accept either path-based or query-string form.
SKU_PATH_RE = re.compile(r"/(\d+)\.p(?:[/?#]|$)")
SKU_QUERY_RE = re.compile(r"[?&]skuId=(\d+)")


def load_config() -> dict:
    cfg_path = ROOT / "config.yaml"
    if not cfg_path.exists():
        return {}
    with open(cfg_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def sku_from_url(url: str) -> str | None:
    m = SKU_QUERY_RE.search(url)
    if m:
        return m.group(1)
    m = SKU_PATH_RE.search(url)
    if m:
        return m.group(1)
    return None


def load_watch_list(cfg: dict) -> list[dict]:
    """Returns a list of {sku, url, label} dicts.

    Source priority:
      1) cfg['watch_urls']  — list of full product URLs
      2) cfg['watch_skus']  — list of bare SKU ids
      3) env WATCH_URLS    — comma-separated URLs
    """
    items: list[dict] = []

    def _add_url(u: str, label: str | None = None):
        u = u.strip()
        if not u:
            return
        sku = sku_from_url(u)
        if not sku:
            log.warning(f"Cannot extract SKU from URL, skipping: {u}")
            return
        items.append({"sku": sku, "url": u, "label": label or f"SKU {sku}"})

    def _add_sku(s: str, label: str | None = None):
        s = str(s).strip()
        if not s.isdigit():
            log.warning(f"Skip non-numeric SKU: {s!r}")
            return
        items.append({
            "sku": s,
            "url": f"https://www.bestbuy.com/site/-/{s}.p?skuId={s}",
            "label": label or f"SKU {s}",
        })

    for u in cfg.get("watch_urls", []) or []:
        if isinstance(u, str):
            _add_url(u)
        elif isinstance(u, dict):
            _add_url(u.get("url", ""), label=u.get("label"))

    for s in cfg.get("watch_skus", []) or []:
        _add_sku(s)

    env_urls = os.getenv("WATCH_URLS", "").strip()
    if env_urls:
        for u in env_urls.split(","):
            _add_url(u)

    seen = set()
    deduped = []
    for it in items:
        if it["sku"] in seen:
            continue
        seen.add(it["sku"])
        deduped.append(it)
    return deduped


# ---- BB API client ----------------------------------------------------------

# Fields we ask the API to include in the response. Limiting reduces payload.
BB_FIELDS = ",".join([
    "sku", "name", "url",
    "salePrice", "regularPrice",
    "onlineAvailability", "onlineAvailabilityText",
    "preowned", "active",
])


def build_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": "bestbuy-restock-monitor/1.0",
        "Accept": "application/json",
    })
    return s


def _availability_from_product(p: dict) -> tuple[str, dict]:
    """Returns (state, info) for one product dict from BB API."""
    info = {
        "title": p.get("name"),
        "price": p.get("salePrice") or p.get("regularPrice"),
        "url": p.get("url"),
        "online_text": p.get("onlineAvailabilityText") or "",
        "active": p.get("active"),
    }
    if p.get("active") is False:
        return ("inactive", info)
    online = p.get("onlineAvailability")
    text = (p.get("onlineAvailabilityText") or "").lower()
    if online is True:
        return ("in_stock", info)
    if online is False:
        if "preorder" in text or "coming soon" in text:
            return ("preorder", info)
        return ("out_of_stock", info)
    return ("unknown", info)


def _check_batched_bb(session: requests.Session, items: list[dict]) -> dict[str, tuple[str, dict]]:
    """ONE call to /products(sku in(A,B,C,...)) for up to SKUS_PER_BATCH items.
    Returns dict {sku: (state, info)}."""
    skus = [it["sku"] for it in items]
    sku_filter = "sku in(" + ",".join(skus) + ")"
    # API requires the parenthesized filter directly in the path component.
    # Build URL manually rather than going through requests.params so the
    # parens / commas are not double-encoded.
    from urllib.parse import quote
    path = f"/products({quote(sku_filter, safe='')})"
    url = f"{BB_API_BASE}{path}"
    params = {
        "apiKey": BB_API_KEY,
        "format": "json",
        "show": BB_FIELDS,
        "pageSize": str(min(len(skus), 100)),
    }
    try:
        r = session.get(url, params=params, timeout=REQUEST_TIMEOUT)
    except Exception as e:
        log.warning(f"BB batched GET failed: {e}")
        return {it["sku"]: ("error", {"error": str(e)}) for it in items}

    if r.status_code == 401:
        log.warning("BB HTTP 401 — API key invalid or missing.")
        return {it["sku"]: ("auth_dead", {"http_status": 401}) for it in items}
    if r.status_code == 403:
        log.warning("BB HTTP 403 — likely quota exhausted or key revoked.")
        return {it["sku"]: ("blocked", {"http_status": 403}) for it in items}
    if r.status_code == 429:
        log.warning("BB HTTP 429 — rate limited (>5/sec or daily quota).")
        return {it["sku"]: ("blocked", {"http_status": 429}) for it in items}
    if not r.ok:
        log.warning(f"BB HTTP {r.status_code}: {r.text[:200]}")
        return {it["sku"]: ("error", {"http_status": r.status_code}) for it in items}

    try:
        payload = r.json()
    except Exception as e:
        log.warning(f"BB JSON parse failed: {e}")
        return {it["sku"]: ("error", {"error": "parse"}) for it in items}

    products = payload.get("products") or []
    # Build sku -> product map
    by_sku = {str(p.get("sku")): p for p in products}

    out: dict[str, tuple[str, dict]] = {}
    for it in items:
        p = by_sku.get(it["sku"])
        if p is None:
            # SKU not present in the response means BB couldn't find it
            # (discontinued / deleted / wrong id). Mark as unknown — alert
            # the user once if it persists.
            out[it["sku"]] = ("not_found", {"http_status": 200})
        else:
            out[it["sku"]] = _availability_from_product(p)
    return out


# ---- Resilient client (lighter than target's; BB API is well-behaved) ------

class ResilientClient:
    """BB-side resilience: track quota / auth / rate-limit failures, send
    Telegram red alert when broken. No TLS rotation needed (official API)."""

    def __init__(self, notifier: TelegramNotifier):
        self.notifier = notifier
        self.tier = 1
        self.fail_count = 0
        self.session = None
        self.last_tier4_alert_ts = 0.0
        self._price_cache: dict[str, dict] = {}  # not currently used (price comes in batched response) but kept for symmetry

    def _new_session(self):
        log.info("[bb] (re)building session")
        self.session = build_session()

    def _maybe_alert_tier4(self, reason: str):
        now = time.time()
        if (now - self.last_tier4_alert_ts) < TIER4_ALERT_COOLDOWN_S:
            return
        self.last_tier4_alert_ts = now
        try:
            self.notifier.send_text(
                "<b>BB STOCK MONITOR OFFLINE — Tier 4</b>\n"
                f"Reason: {reason}\n"
                "Bot pausing and retrying once per hour. Likely causes:\n"
                "  * API key missing / revoked (check developer.bestbuy.com)\n"
                "  * Daily quota exhausted (resets midnight Central Time)\n"
                "  * BB API outage"
            )
        except Exception:
            pass

    def _escalate(self):
        old_tier = self.tier
        if self.tier < 4:
            self.tier += 1
        if self.tier == 4:
            self._maybe_alert_tier4(reason=f"{TIER_ESCALATE_AFTER} consecutive failures")
        self.fail_count = 0
        log.warning(f"ESCALATE tier {old_tier} -> tier {self.tier}")
        if self.tier != old_tier:
            try:
                self.notifier.send_text(
                    f"<b>BB monitor escalated to tier {self.tier}</b>\n"
                    f"Tier {old_tier} hit {TIER_ESCALATE_AFTER} consecutive failures."
                )
            except Exception:
                pass

    def _de_escalate(self):
        if self.tier > 1:
            log.info(f"Tier {self.tier} succeeded — back to tier 1.")
        self.tier = 1
        self.fail_count = 0

    def check_all(self, items: list[dict]) -> dict[str, tuple[str, dict]]:
        if self.session is None:
            self._new_session()

        # Auto-chunk so we never exceed SKUS_PER_BATCH.
        out: dict[str, tuple[str, dict]] = {}
        for i in range(0, len(items), SKUS_PER_BATCH):
            chunk = items[i:i + SKUS_PER_BATCH]
            out.update(_check_batched_bb(self.session, chunk))
            if i + SKUS_PER_BATCH < len(items):
                time.sleep(0.5)  # gentle pacing between chunks

        # Decide cycle outcome
        bad = sum(1 for s, _ in out.values() if s in ("blocked", "error", "auth_dead"))
        good = sum(1 for s, _ in out.values()
                   if s in ("in_stock", "out_of_stock", "preorder", "unknown", "inactive", "not_found"))
        if bad >= 1 and good == 0:
            self.fail_count += 1
            if self.fail_count >= TIER_ESCALATE_AFTER:
                self._escalate()
        elif good >= 1:
            if self.tier > 1:
                self._de_escalate()
            else:
                self.fail_count = 0

        for sku, (st, inf) in out.items():
            inf["tier"] = self.tier
        return out


# ---- Snapshot ---------------------------------------------------------------

def load_snapshot() -> dict:
    if not SNAPSHOT_FILE.exists():
        return {}
    try:
        return json.loads(SNAPSHOT_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_snapshot(snap: dict):
    try:
        SNAPSHOT_FILE.write_text(json.dumps(snap, indent=2), encoding="utf-8")
    except Exception as e:
        log.debug(f"save_snapshot failed: {e}")


# ---- Alert formatting -------------------------------------------------------

def format_alert(item: dict, info: dict, transition: str) -> str:
    raw_title = info.get("title") or item["label"]
    title = html.unescape(raw_title)
    price = info.get("price")
    if isinstance(price, (int, float)):
        price_str = f"${price:.2f}"
    elif isinstance(price, str):
        price_str = price
    else:
        price_str = "?"
    return (
        f"<b>RESTOCK — {title}</b>\n"
        f"Status: {transition}\n"
        f"Price: {price_str}\n"
        f'<a href="{item["url"]}">Open product page</a>'
    )


# ---- Main loop --------------------------------------------------------------

def main():
    if not BB_API_KEY:
        log.error(
            "BESTBUY_API_KEY missing from .env. Register at "
            "https://developer.bestbuy.com to get a free key (50,000 calls/day)."
        )
        sys.exit(1)

    cfg = load_config()
    items = load_watch_list(cfg)
    if not items:
        log.error("No products to watch. Add `watch_urls:` or `watch_skus:` to config.yaml.")
        sys.exit(1)

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_ids = os.getenv("TELEGRAM_CHAT_IDS", "").strip() or os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_ids:
        log.error("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_IDS/TELEGRAM_CHAT_ID in .env")
        sys.exit(1)

    notifier = TelegramNotifier(token, chat_ids)
    log.info(
        f"BB stock monitor starting — interval={POLL_INTERVAL:.0f}s, "
        f"watching {len(items)} product(s), notifying {len(notifier.chat_ids)} chat(s)"
    )
    for it in items:
        log.info(f"  - SKU {it['sku']} | {it['label']} | {it['url']}")

    notifier.send_text(
        f"<b>Best Buy stock monitor STARTED</b>\n"
        f"Watching {len(items)} product(s) every {POLL_INTERVAL:.0f}s\n"
        f"Broadcasting to {len(notifier.chat_ids)} Telegram chat(s)"
    )

    items_by_sku = {it["sku"]: it for it in items}
    snapshot = load_snapshot()
    client = ResilientClient(notifier)
    last_alert_ts: dict[str, float] = {}
    repeat_window = REPEAT_NOTIFY_MIN * 60

    while True:
        try:
            results = client.check_all(items)
            cycle_blocked = 0
            for sku, (state, info) in results.items():
                it = items_by_sku[sku]
                prev = snapshot.get(sku, {}).get("state", "unknown")
                snapshot[sku] = {
                    "state": state, "ts": time.time(),
                    "title": info.get("title"), "price": info.get("price"),
                    "url": it["url"], "label": it["label"],
                    "tier": info.get("tier", client.tier),
                }

                tier_tag = f"[tier{info.get('tier', client.tier)}]"
                log.info(f"{tier_tag} [{sku}] {it['label']!r} -> {state}"
                         + (f" (was {prev})" if prev != state else ""))

                if state in ("blocked", "auth_dead"):
                    cycle_blocked += 1
                    continue

                # Transition rules
                fire = False
                transition = ""
                if state == "in_stock" and prev != "in_stock":
                    fire = True
                    transition = f"{prev} -> in_stock"
                elif state == "preorder" and prev in ("out_of_stock", "unknown"):
                    fire = True
                    transition = f"{prev} -> preorder"
                elif state == "in_stock" and prev == "in_stock":
                    last = last_alert_ts.get(sku, 0.0)
                    if (time.time() - last) > repeat_window:
                        fire = True
                        transition = "still in_stock (reminder)"

                if fire:
                    msg = format_alert(it, info, transition)
                    log.info(f"[{sku}] ALERT -> Telegram: {transition}")
                    notifier.send_text(msg)
                    last_alert_ts[sku] = time.time()

            save_snapshot(snapshot)

            if client.tier == 4:
                wait = TIER4_RETRY_S
                log.warning(f"[tier4] paused — next probe in {wait:.0f}s")
            elif cycle_blocked > 0:
                wait = min(300.0, POLL_INTERVAL * (1 + cycle_blocked))
                log.warning(f"backoff: sleeping {wait:.0f}s ({cycle_blocked} blocks this cycle)")
            else:
                wait = POLL_INTERVAL
            time.sleep(wait)

        except KeyboardInterrupt:
            log.info("Interrupted by user.")
            notifier.send_text("Best Buy stock monitor STOPPED (manual).")
            return
        except Exception as e:
            log.exception(f"Loop error: {e}")
            time.sleep(POLL_INTERVAL * 2)


if __name__ == "__main__":
    main()
