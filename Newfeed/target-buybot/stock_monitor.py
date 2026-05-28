"""stock_monitor.py — Target restock notifier (Telegram only, no purchase flow).

Reads a list of product URLs / TCINs from config.yaml or the WATCH_URLS env var,
polls Target's redsky API for each on a loop, and pings Telegram (one or more
chat_ids) the moment a SKU flips from out_of_stock -> in_stock or
preorder_unavailable -> preorder.

Replaces the old buy-bot flow (main.py + browser.py + discord_listener.py +
target_checkout.py). Those files are kept for reference but are not used here.
"""
from __future__ import annotations

import html
import logging
import os
import re
import sys
import time
import json
import random
from pathlib import Path
from urllib.parse import urlparse

# curl_cffi instead of plain `requests`: Target/Akamai blocks Python's stdlib
# TLS handshake (JA3 fingerprint) with HTTP 403, even when headers + cookies are
# perfect. curl_cffi wraps libcurl with browser TLS impersonation and exposes a
# requests-compatible API. Verified 2026-05-25 — switching from `requests` to
# `curl_cffi.requests(impersonate='chrome')` turned 403 into 200.
from curl_cffi import requests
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
log = logging.getLogger("stock_monitor")


# ---- Config -----------------------------------------------------------------

POLL_INTERVAL = float(os.getenv("STOCK_POLL_INTERVAL_SECONDS", "30"))
REQUEST_TIMEOUT = float(os.getenv("STOCK_REQUEST_TIMEOUT", "12"))
REPEAT_NOTIFY_MIN = float(os.getenv("STOCK_REPEAT_NOTIFY_MINUTES", "15"))
# Default store / geo used for the redsky fulfillment query. These don't have
# to be exactly correct — they just need to be a valid US store for the API to
# return shipping availability (the bit we actually care about).
DEFAULT_STORE_ID = os.getenv("TARGET_STORE_ID", "1357")     # Manhattan SquareOne
DEFAULT_ZIP = os.getenv("TARGET_ZIP", "10001")
DEFAULT_STATE = os.getenv("TARGET_STATE", "NY")
DEFAULT_LAT = os.getenv("TARGET_LAT", "40.7506")
DEFAULT_LNG = os.getenv("TARGET_LNG", "-73.9971")

# This is Target's PUBLIC web key embedded in their own JS bundle — it is sent
# from every browser hitting target.com. Not a secret. Multiple OSS Target
# stock-tracker projects use it. If Target rotates it, update this string.
REDSKY_KEY = os.getenv("TARGET_REDSKY_KEY", "9f36aeafbe60771e321a7cc95a78140772ab3e96")

# Endpoints — verified live on target.com 2026-05-25.
# pdp_fulfillment_v1 was retired (returns HTTP 410); replacement is product_fulfillment_v1.
# If Target deprecates again, grep the HTML of any /p/.../A-<tcin> page for
# `redsky_aggregations/v1/web/` to find current versions. ENDPOINT_BASE is
# mutable at runtime via auto_discover_endpoint().
REDSKY_BASE = "https://redsky.target.com/redsky_aggregations/v1/web"

# Mutable state for endpoint auto-recovery. Updated at runtime when 410 hits.
_ENDPOINT_STATE = {
    "fulfillment_path": os.getenv("TARGET_FULFILLMENT_PATH", "product_fulfillment_v1"),
    "alt_fulfillment_path": os.getenv("TARGET_ALT_FULFILLMENT_PATH",
                                       "product_summary_with_fulfillment_v1"),
    "pdp_path": os.getenv("TARGET_PDP_PATH", "pdp_client_v1"),
    "key": REDSKY_KEY,
}

def fulfillment_url() -> str:
    return f"{REDSKY_BASE}/{_ENDPOINT_STATE['fulfillment_path']}"

def alt_fulfillment_url() -> str:
    return f"{REDSKY_BASE}/{_ENDPOINT_STATE['alt_fulfillment_path']}"

def pdp_url() -> str:
    return f"{REDSKY_BASE}/{_ENDPOINT_STATE['pdp_path']}"


# === Tiered fallback configuration ============================================
# Tier 1: primary endpoint + Chrome TLS impersonation
# Tier 2: rotate impersonate profile (defeat per-fingerprint blocks)
# Tier 3: switch to alt endpoint (product_summary_with_fulfillment_v1) — different
#         code path, possibly different protection rules
# Tier 4: pause + Telegram red alert; retry every hour

# Available curl_cffi impersonation profiles. Ordered roughly by recency.
IMPERSONATE_PROFILES = ["chrome", "chrome131", "chrome124", "chrome120",
                        "edge101", "safari17_2", "safari15_5"]

# Failures at the current tier needed to escalate. (Resets when a request
# succeeds; doesn't carry across tiers.)
TIER_ESCALATE_AFTER = int(os.getenv("STOCK_TIER_ESCALATE_AFTER", "5"))
# Cooldown before Tier 4 sends *another* red alert (don't spam).
TIER4_ALERT_COOLDOWN_S = float(os.getenv("STOCK_TIER4_ALERT_COOLDOWN_S", "3600"))
# Sleep between Tier 4 retry attempts.
TIER4_RETRY_S = float(os.getenv("STOCK_TIER4_RETRY_S", "3600"))


TCIN_RE = re.compile(r"/A-(\d+)", re.IGNORECASE)


def load_config() -> dict:
    cfg_path = ROOT / "config.yaml"
    if not cfg_path.exists():
        return {}
    with open(cfg_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def tcin_from_url(url: str) -> str | None:
    m = TCIN_RE.search(url)
    return m.group(1) if m else None


def load_watch_list(cfg: dict) -> list[dict]:
    """Returns a list of {tcin, url, label} dicts.

    Source priority:
      1) cfg['watch_urls']  — list of full product URLs, parses TCIN out
      2) cfg['watch_tcins'] — list of bare TCINs (we'll build a generic URL)
      3) env WATCH_URLS    — comma-separated URLs
    """
    items: list[dict] = []

    def _add_url(u: str, label: str | None = None):
        u = u.strip()
        if not u:
            return
        tcin = tcin_from_url(u)
        if not tcin:
            log.warning(f"Cannot extract TCIN from URL, skipping: {u}")
            return
        items.append({"tcin": tcin, "url": u, "label": label or f"TCIN {tcin}"})

    def _add_tcin(t: str, label: str | None = None):
        t = str(t).strip()
        if not t.isdigit():
            log.warning(f"Skip non-numeric TCIN: {t!r}")
            return
        items.append({
            "tcin": t,
            "url": f"https://www.target.com/p/-/A-{t}",
            "label": label or f"TCIN {t}",
        })

    for u in cfg.get("watch_urls", []) or []:
        if isinstance(u, str):
            _add_url(u)
        elif isinstance(u, dict):
            _add_url(u.get("url", ""), label=u.get("label"))

    for t in cfg.get("watch_tcins", []) or []:
        _add_tcin(t)

    env_urls = os.getenv("WATCH_URLS", "").strip()
    if env_urls:
        for u in env_urls.split(","):
            _add_url(u)

    # Dedup by TCIN, keep first occurrence
    seen = set()
    deduped = []
    for it in items:
        if it["tcin"] in seen:
            continue
        seen.add(it["tcin"])
        deduped.append(it)
    return deduped


# ---- Stock checking ---------------------------------------------------------

def build_session(impersonate: str = "chrome"):
    """curl_cffi Session impersonating a browser TLS handshake. Akamai (Target's
    edge protection) profiles JA3/JA4 — Python's stdlib TLS is on the bot list,
    libcurl's Chrome impersonation is not. We warm up by hitting target.com
    so the `_tgt_session` cookie is set before redsky calls."""
    s = requests.Session(impersonate=impersonate)
    s.headers.update({
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Origin": "https://www.target.com",
        "Referer": "https://www.target.com/",
    })
    try:
        s.get("https://www.target.com/", timeout=REQUEST_TIMEOUT)
    except Exception as e:
        log.debug(f"session warm-up ({impersonate}) failed (continuing anyway): {e}")
    return s


# === Auto-discovery: re-grep target.com HTML for current endpoint + key =======

_ENDPOINT_VERSION_RE = re.compile(
    r"redsky_aggregations/v1/web/(product_fulfillment_v\d+|product_summary_with_fulfillment_v\d+|pdp_client_v\d+)",
    re.IGNORECASE,
)
_KEY_RE = re.compile(r"key=([a-f0-9]{40})", re.IGNORECASE)


def auto_discover_endpoint(session) -> bool:
    """Scrape target.com HTML to refresh _ENDPOINT_STATE when current endpoint
    returns 410 (retired) or 401 (key rotated). Returns True if anything changed."""
    log.warning("Auto-discovering current redsky endpoints from target.com HTML...")
    try:
        r = session.get("https://www.target.com/p/-/A-1001304528", timeout=REQUEST_TIMEOUT)
        if not (200 <= r.status_code < 400):
            log.warning(f"auto-discover: PDP HTML fetch HTTP {r.status_code}")
            return False
        html = r.text
    except Exception as e:
        log.warning(f"auto-discover: fetch failed: {e}")
        return False

    changed = False
    found_versions = set(_ENDPOINT_VERSION_RE.findall(html))
    if not found_versions:
        log.warning("auto-discover: no redsky endpoint hits found in HTML")
        return False

    def _newest(prefix: str) -> str | None:
        candidates = [v for v in found_versions if v.startswith(prefix)]
        if not candidates:
            return None
        return sorted(candidates, key=lambda s: int(s.rsplit("_v", 1)[1]))[-1]

    new_fulfillment = _newest("product_fulfillment_v")
    new_alt = _newest("product_summary_with_fulfillment_v")
    new_pdp = _newest("pdp_client_v")
    if new_fulfillment and new_fulfillment != _ENDPOINT_STATE["fulfillment_path"]:
        log.warning(f"auto-discover: fulfillment_path {_ENDPOINT_STATE['fulfillment_path']!r} -> {new_fulfillment!r}")
        _ENDPOINT_STATE["fulfillment_path"] = new_fulfillment
        changed = True
    if new_alt and new_alt != _ENDPOINT_STATE["alt_fulfillment_path"]:
        log.warning(f"auto-discover: alt_fulfillment_path {_ENDPOINT_STATE['alt_fulfillment_path']!r} -> {new_alt!r}")
        _ENDPOINT_STATE["alt_fulfillment_path"] = new_alt
        changed = True
    if new_pdp and new_pdp != _ENDPOINT_STATE["pdp_path"]:
        log.warning(f"auto-discover: pdp_path {_ENDPOINT_STATE['pdp_path']!r} -> {new_pdp!r}")
        _ENDPOINT_STATE["pdp_path"] = new_pdp
        changed = True

    # Refresh key too (rarer, but cheap)
    keys = set(_KEY_RE.findall(html))
    if keys:
        new_key = next(iter(keys))
        if new_key != _ENDPOINT_STATE["key"]:
            log.warning(f"auto-discover: key rotated -> {new_key}")
            _ENDPOINT_STATE["key"] = new_key
            changed = True

    if not changed:
        log.info("auto-discover: nothing changed (endpoints + key still current).")
    return changed


def _fulfillment_params(tcin: str) -> dict:
    return {
        "key": REDSKY_KEY,
        "is_bot": "false",
        "tcin": tcin,
        "store_id": DEFAULT_STORE_ID,
        "store_positions_store_id": DEFAULT_STORE_ID,
        "has_store_positions_store_id": "true",
        "scheduled_delivery_store_id": DEFAULT_STORE_ID,
        "required_store_id": DEFAULT_STORE_ID,
        "has_required_store_id": "true",
        "zip": DEFAULT_ZIP,
        "state": DEFAULT_STATE,
        "latitude": DEFAULT_LAT,
        "longitude": DEFAULT_LNG,
        "channel": "WEB",
        "page": f"/p/A-{tcin}",
    }


def _pdp_params(tcin: str) -> dict:
    return {
        "key": REDSKY_KEY,
        "tcin": tcin,
        "store_id": DEFAULT_STORE_ID,
        "has_store_id": "true",
        "pricing_store_id": DEFAULT_STORE_ID,
        "has_pricing_store_id": "true",
        "scheduled_delivery_store_id": DEFAULT_STORE_ID,
        "has_financing_options": "true",
        "channel": "WEB",
        "page": f"/p/A-{tcin}",
    }


def _interpret_status(ship_status: str, is_preorder: bool, info: dict) -> tuple[str, dict]:
    if ship_status in ("IN_STOCK", "AVAILABLE", "LIMITED_STOCK"):
        return ("in_stock", info)
    if ship_status in ("OUT_OF_STOCK", "UNAVAILABLE", "NOT_SOLD_IN_STORE"):
        if is_preorder:
            return ("preorder", info)
        return ("out_of_stock", info)
    return ("unknown", info)


def _availability_from_payload(data: dict) -> tuple[str, dict]:
    """Parser for the Tier 1 endpoint shape: data.product.* (single product).
    Returns (state, info_dict).
      state in {'in_stock','out_of_stock','preorder','unknown','error'}
    """
    try:
        product = data.get("data", {}).get("product", {}) or {}
        fulfillment = product.get("fulfillment", {}) or {}

        ship = fulfillment.get("shipping_options", {}) or {}
        ship_status = (ship.get("availability_status") or "").upper()

        is_preorder = bool(product.get("item", {}).get("eligibility_rules", {})
                           .get("preorder", {}).get("is_active"))

        price = (product.get("price", {}) or {}).get("formatted_current_price") \
            or (product.get("price", {}) or {}).get("current_retail")
        title = ((product.get("item", {}) or {})
                 .get("product_description", {}) or {}).get("title")

        info = {"ship_status": ship_status, "price": price, "title": title,
                "is_preorder": is_preorder}
        return _interpret_status(ship_status, is_preorder, info)
    except Exception as e:
        log.debug(f"availability_from_payload failed: {e}")
        return ("error", {})


def _availability_from_alt_payload(data: dict, tcin: str) -> tuple[str, dict]:
    """Parser for the Tier 3 endpoint shape: data.product_summaries[] (list).
    Used by product_summary_with_fulfillment_v1."""
    try:
        prods = data.get("data", {}).get("product_summaries") or []
        match = next((p for p in prods if p.get("tcin") == tcin), None)
        if not match:
            return ("unknown", {})
        fulfillment = match.get("fulfillment", {}) or {}
        ship = fulfillment.get("shipping_options", {}) or {}
        ship_status = (ship.get("availability_status") or "").upper()
        title = ((match.get("item", {}) or {})
                 .get("product_description", {}) or {}).get("title")
        price = (match.get("price", {}) or {}).get("formatted_current_price")
        is_preorder = False  # alt endpoint doesn't surface this clearly
        info = {"ship_status": ship_status, "price": price, "title": title,
                "is_preorder": is_preorder, "via": "alt_endpoint"}
        return _interpret_status(ship_status, is_preorder, info)
    except Exception as e:
        log.debug(f"availability_from_alt_payload failed: {e}")
        return ("error", {})


def _check_via_primary(session, item: dict) -> tuple[str, dict]:
    """Tier 1/2 path: call product_fulfillment_v1, optional pdp_client_v1 enrich."""
    tcin = item["tcin"]
    try:
        r = session.get(fulfillment_url(), params=_fulfillment_params(tcin),
                        timeout=REQUEST_TIMEOUT)
    except Exception as e:
        log.warning(f"[{tcin}] primary GET failed: {e}")
        return ("error", {"error": str(e)})

    if r.status_code == 410:
        log.warning(f"[{tcin}] primary HTTP 410 — endpoint retired, will trigger auto-discover.")
        return ("endpoint_dead", {"http_status": 410})
    if r.status_code in (401,):
        log.warning(f"[{tcin}] primary HTTP 401 — key likely rotated, will trigger auto-discover.")
        return ("endpoint_dead", {"http_status": 401})
    if r.status_code in (403, 429):
        log.warning(f"[{tcin}] primary HTTP {r.status_code} (TLS/IP block)")
        return ("blocked", {"http_status": r.status_code})
    if not r.ok:
        log.warning(f"[{tcin}] primary HTTP {r.status_code}")
        return ("error", {"http_status": r.status_code})

    try:
        payload = r.json()
    except Exception as e:
        log.warning(f"[{tcin}] primary JSON parse failed: {e}")
        return ("error", {"error": "parse"})

    state, info = _availability_from_payload(payload)
    info["tier_path"] = "primary"

    if state in ("in_stock", "preorder") and (not info.get("title") or not info.get("price")):
        try:
            r2 = session.get(pdp_url(), params=_pdp_params(tcin), timeout=REQUEST_TIMEOUT)
            if r2.ok:
                _, info2 = _availability_from_payload(r2.json())
                if info2.get("title") and not info.get("title"):
                    info["title"] = info2["title"]
                if info2.get("price") and not info.get("price"):
                    info["price"] = info2["price"]
        except Exception as e:
            log.debug(f"[{tcin}] PDP enrich failed: {e}")

    return (state, info)


# Target enforces a hard limit of 30 TCINs per product_summary_with_fulfillment_v1
# call. Hit experimentally — verified by Target's own error: "Tcins cannot be
# more than 30". If you watch >30 items the bot transparently splits into
# multiple back-to-back batched calls (still much cheaper than per-TCIN).
TCINS_PER_BATCH = int(os.getenv("STOCK_TCINS_PER_BATCH", "30"))


def _check_batched_alt_single(session, items: list[dict]) -> dict[str, tuple[str, dict]]:
    """ONE call to product_summary_with_fulfillment_v1 for up to 30 TCINs.
    Caller (`_check_batched_alt`) chunks the watch list to stay under the limit."""
    tcins_csv = ",".join(it["tcin"] for it in items)
    try:
        params = {
            "key": _ENDPOINT_STATE["key"],
            "tcins": tcins_csv,
            "store_id": DEFAULT_STORE_ID,
            "zip": DEFAULT_ZIP,
            "state": DEFAULT_STATE,
            "latitude": DEFAULT_LAT,
            "longitude": DEFAULT_LNG,
            "channel": "WEB",
        }
        r = session.get(alt_fulfillment_url(), params=params, timeout=REQUEST_TIMEOUT)
    except Exception as e:
        log.warning(f"batched-alt GET failed: {e}")
        return {it["tcin"]: ("error", {"error": str(e)}) for it in items}

    if r.status_code == 410:
        return {it["tcin"]: ("endpoint_dead", {"http_status": 410}) for it in items}
    if r.status_code in (401,):
        return {it["tcin"]: ("endpoint_dead", {"http_status": 401}) for it in items}
    if r.status_code in (403, 429):
        log.warning(f"batched-alt HTTP {r.status_code} (TLS/IP block)")
        return {it["tcin"]: ("blocked", {"http_status": r.status_code}) for it in items}
    if not r.ok:
        return {it["tcin"]: ("error", {"http_status": r.status_code}) for it in items}

    try:
        payload = r.json()
    except Exception as e:
        log.warning(f"batched-alt JSON parse failed: {e}")
        return {it["tcin"]: ("error", {"error": "parse"}) for it in items}

    out: dict[str, tuple[str, dict]] = {}
    for it in items:
        state, info = _availability_from_alt_payload(payload, it["tcin"])
        info["tier_path"] = "batched_alt"
        out[it["tcin"]] = (state, info)
    return out


def _check_batched_alt(session, items: list[dict]) -> dict[str, tuple[str, dict]]:
    """Public batched check. Auto-splits into chunks of TCINS_PER_BATCH (30) so
    a watch list of N items takes ceil(N / 30) HTTP calls per cycle — still
    vastly cheaper than the old per-TCIN approach (which was N calls)."""
    out: dict[str, tuple[str, dict]] = {}
    for i in range(0, len(items), TCINS_PER_BATCH):
        chunk = items[i:i + TCINS_PER_BATCH]
        out.update(_check_batched_alt_single(session, chunk))
        # Light jitter between chunks so we don't fire 3 calls back-to-back
        # in the same millisecond when watch list is large.
        if i + TCINS_PER_BATCH < len(items):
            time.sleep(random.uniform(0.3, 0.7))
    return out


def _enrich_with_price(session, tcin: str) -> dict:
    """One-off call to pdp_client_v1 (single TCIN) to fetch price + nicer title
    for an item that just transitioned to in_stock. product_fulfillment_v1 does
    NOT return price; only pdp_client_v1 does. Cheap because this only runs at
    the moment of transition — most cycles never call this."""
    try:
        r = session.get(pdp_url(), params=_pdp_params(tcin), timeout=REQUEST_TIMEOUT)
        if r.ok:
            _, info = _availability_from_payload(r.json())
            return {"price": info.get("price"), "title": info.get("title")}
        else:
            log.debug(f"[{tcin}] enrich_with_price HTTP {r.status_code}")
    except Exception as e:
        log.debug(f"[{tcin}] enrich_with_price failed: {e}")
    return {}


def _check_per_tcin_primary(session, items: list[dict]) -> dict[str, tuple[str, dict]]:
    """Tier 3 path: per-TCIN call to product_fulfillment_v1. Different endpoint
    family + per-TCIN means a different Akamai code path — sometimes works when
    the batched endpoint is being throttled.

    Returns dict {tcin: (state, info)} same shape as batched function."""
    out: dict[str, tuple[str, dict]] = {}
    for it in items:
        state, info = _check_via_primary(session, it)
        out[it["tcin"]] = (state, info)
        time.sleep(random.uniform(0.4, 0.9))  # mild jitter between per-TCIN calls
    return out


# Legacy single-item alt path — kept so anything calling _check_via_alt still works.
def _check_via_alt(session, item: dict) -> tuple[str, dict]:
    res = _check_batched_alt(session, [item])
    return res[item["tcin"]]


# === Resilient client with 4-tier fallback ====================================

class ResilientClient:
    """Holds tier + session state, escalates on repeated failures, sends
    Telegram red alert at Tier 4. Exposes one entrypoint: check(item) -> (state, info)."""

    def __init__(self, notifier: TelegramNotifier):
        self.notifier = notifier
        self.tier = 1
        self.impersonate_idx = 0
        self.fail_count = 0      # consecutive non-OK results at current tier
        self.session = None
        self.last_tier4_alert_ts = 0.0
        # Cache price/title per TCIN. The batched endpoint doesn't include price,
        # so we'd otherwise call pdp_client_v1 once per alert. Caching makes it
        # exactly 1 enrich call per TCIN lifetime — every subsequent alert reuses.
        self._price_cache: dict[str, dict] = {}

    def _new_session(self):
        profile = IMPERSONATE_PROFILES[self.impersonate_idx % len(IMPERSONATE_PROFILES)]
        log.info(f"[tier {self.tier}] (re)build session with impersonate={profile!r}")
        self.session = build_session(impersonate=profile)

    def _escalate(self):
        old_tier = self.tier
        old_profile = IMPERSONATE_PROFILES[self.impersonate_idx % len(IMPERSONATE_PROFILES)]
        if self.tier == 1:
            self.tier = 2
            self.impersonate_idx = 1
            self._new_session()
        elif self.tier == 2:
            self.impersonate_idx += 1
            if self.impersonate_idx >= len(IMPERSONATE_PROFILES):
                self.tier = 3
                self._new_session()
            else:
                self._new_session()
        elif self.tier == 3:
            self.tier = 4
            self._maybe_alert_tier4(reason="all tiers exhausted")
        else:
            self._maybe_alert_tier4(reason="still failing at tier 4")
        self.fail_count = 0

        # Only ping Telegram when the tier number actually changes; impersonate
        # rotation within tier 2 is noisy and uninteresting to the user.
        if self.tier != old_tier:
            log.warning(f"ESCALATE tier {old_tier} -> tier {self.tier}")
            try:
                self.notifier.send_text(
                    f"<b>Stock monitor escalated to tier {self.tier}</b>\n"
                    f"Tier {old_tier} hit {TIER_ESCALATE_AFTER} consecutive failures."
                )
            except Exception:
                pass
        else:
            new_profile = IMPERSONATE_PROFILES[self.impersonate_idx % len(IMPERSONATE_PROFILES)]
            log.warning(f"Rotating impersonate within tier {self.tier}: {old_profile!r} -> {new_profile!r}")

    def _de_escalate(self):
        """A successful response means the current path works — reset to tier 1
        on next cycle so we don't stay on degraded paths forever."""
        if self.tier > 1:
            log.info(f"Tier {self.tier} succeeded — de-escalating back to tier 1.")
        self.tier = 1
        self.impersonate_idx = 0
        self.fail_count = 0

    def _maybe_alert_tier4(self, reason: str):
        now = time.time()
        if (now - self.last_tier4_alert_ts) < TIER4_ALERT_COOLDOWN_S:
            return
        self.last_tier4_alert_ts = now
        try:
            self.notifier.send_text(
                f"<b>STOCK MONITOR OFFLINE — Tier 4</b>\n"
                f"Reason: {reason}\n"
                f"Bot is pausing & retrying once per hour. Endpoint may be retired, "
                f"key rotated, or IP banned by Akamai. Check log:\n"
                f"<code>state/stock_monitor.log</code>"
            )
        except Exception:
            pass

    def _attempt_auto_discover(self) -> bool:
        if self.session is None:
            self._new_session()
        return auto_discover_endpoint(self.session)

    def _call_current_tier(self, items: list[dict]) -> dict[str, tuple[str, dict]]:
        """Dispatch to the tier-specific check function. Returns dict {tcin: (state, info)}."""
        if self.tier in (1, 2, 4):
            # Tier 1/2 use batched alt endpoint. Tier 4 probes with batched
            # since it's the cheapest healthy-state check.
            return _check_batched_alt(self.session, items)
        elif self.tier == 3:
            return _check_per_tcin_primary(self.session, items)
        else:
            return _check_batched_alt(self.session, items)

    def check_all(self, items: list[dict]) -> dict[str, tuple[str, dict]]:
        """ONE entrypoint per cycle. Returns dict {tcin: (state, info)} for all items.

        Batched path means 1 HTTP call covers N TCINs — so the bot's rate-limit
        pressure no longer scales with watch-list size. (Was N req/cycle → now 1.)
        Price enrichment for in_stock transitions is a separate per-TCIN call,
        but only fires on the rare transition event."""
        if self.session is None:
            self._new_session()

        results = self._call_current_tier(items)

        # Endpoint-death recovery: if ALL items came back endpoint_dead, run
        # auto-discover then retry the batched call once. Endpoint-death is a
        # cycle-wide condition (key rotated or endpoint retired affects all items).
        if all(s == "endpoint_dead" for s, _ in results.values()):
            log.warning("All items report endpoint_dead — running auto-discover.")
            if self._attempt_auto_discover():
                results = self._call_current_tier(items)

        # Decide cycle outcome from aggregated results.
        # blocked/error in ALL items = full cycle failure → escalate counter.
        # any successful state = partial or full success → reset counter.
        bad = sum(1 for s, _ in results.values() if s in ("blocked", "error", "endpoint_dead"))
        good = sum(1 for s, _ in results.values()
                   if s in ("in_stock", "out_of_stock", "preorder", "unknown"))
        if bad >= 1 and good == 0:
            # Full cycle failed at this tier.
            self.fail_count += 1
            if self.fail_count >= TIER_ESCALATE_AFTER:
                self._escalate()
        elif good >= 1:
            # At least one TCIN got a real answer → tier path works.
            if self.tier > 1:
                self._de_escalate()
            else:
                self.fail_count = 0

        # Stamp current tier onto every result's info dict so the main loop can
        # log/tag the alert with which tier produced it.
        for tcin, (st, inf) in results.items():
            inf["tier"] = self.tier
        return results

    def enrich_price(self, tcin: str) -> dict:
        """Get price + title for a TCIN, calling pdp_client_v1 at most ONCE per
        TCIN per bot lifetime. Subsequent calls are served from cache, so even
        with 15-minute in_stock reminders × 50 items × 24 hours the bot makes
        N total enrich calls (one per watched item), not N × cycles."""
        cached = self._price_cache.get(tcin)
        if cached and cached.get("price"):
            return cached
        if self.session is None:
            self._new_session()
        fresh = _enrich_with_price(self.session, tcin)
        if fresh.get("price"):
            self._price_cache[tcin] = fresh
            log.info(f"[{tcin}] price cached: {fresh.get('price')!r}")
        return fresh


# ---- Snapshot persistence ---------------------------------------------------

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


# ---- Main loop --------------------------------------------------------------

def format_alert(item: dict, info: dict, transition: str) -> str:
    # Target stores titles with HTML entities (&#233; etc.). Decode for Telegram.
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


def main():
    cfg = load_config()
    items = load_watch_list(cfg)
    if not items:
        log.error("No products to watch. Add `watch_urls:` to config.yaml or set WATCH_URLS in .env")
        sys.exit(1)

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    # Prefer TELEGRAM_CHAT_IDS (plural, multiple); fall back to TELEGRAM_CHAT_ID.
    chat_ids = os.getenv("TELEGRAM_CHAT_IDS", "").strip() or os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_ids:
        log.error("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_IDS/TELEGRAM_CHAT_ID in .env")
        sys.exit(1)

    notifier = TelegramNotifier(token, chat_ids)
    log.info(
        f"Stock monitor starting — interval={POLL_INTERVAL:.0f}s, "
        f"watching {len(items)} product(s), notifying {len(notifier.chat_ids)} chat(s)"
    )
    for it in items:
        log.info(f"  - TCIN {it['tcin']} | {it['label']} | {it['url']}")

    notifier.send_text(
        f"<b>Target stock monitor STARTED</b>\n"
        f"Watching {len(items)} product(s) every {POLL_INTERVAL:.0f}s\n"
        f"Broadcasting to {len(notifier.chat_ids)} Telegram chat(s)"
    )

    snapshot = load_snapshot()
    last_alert_ts: dict[str, float] = {}  # tcin -> last alert time, for repeat-throttle
    repeat_window = REPEAT_NOTIFY_MIN * 60
    client = ResilientClient(notifier)

    items_by_tcin = {it["tcin"]: it for it in items}

    while True:
        try:
            # ONE batched HTTP call covers every TCIN at Tier 1/2.
            # Rate-limit pressure no longer scales with watch-list size.
            results = client.check_all(items)
            cycle_blocked = 0
            for tcin, (state, info) in results.items():
                it = items_by_tcin[tcin]
                prev = snapshot.get(tcin, {}).get("state", "unknown")
                snapshot[tcin] = {
                    "state": state, "ts": time.time(),
                    "title": info.get("title"), "price": info.get("price"),
                    "url": it["url"], "label": it["label"],
                    "tier": info.get("tier", client.tier),
                }

                tier_tag = f"[tier{info.get('tier', client.tier)}]"
                log.info(f"{tier_tag} [{tcin}] {it['label']!r} -> {state}"
                         + (f" (was {prev})" if prev != state else ""))

                if state in ("blocked", "endpoint_dead"):
                    cycle_blocked += 1
                    continue

                # Transition rules that trigger an alert:
                #   out_of_stock / unknown / error -> in_stock
                #   out_of_stock / unknown         -> preorder
                # Plus a throttled "still in stock" repeat every REPEAT_NOTIFY_MIN.
                fire = False
                transition = ""
                if state == "in_stock" and prev != "in_stock":
                    fire = True
                    transition = f"{prev} -> in_stock"
                elif state == "preorder" and prev in ("out_of_stock", "unknown"):
                    fire = True
                    transition = f"{prev} -> preorder"
                elif state == "in_stock" and prev == "in_stock":
                    last = last_alert_ts.get(tcin, 0.0)
                    if (time.time() - last) > repeat_window:
                        fire = True
                        transition = "still in_stock (reminder)"

                if fire:
                    # Batched endpoint omits price — fetch it via 1 extra single
                    # call only at the transition moment (rare event, cheap).
                    if state == "in_stock" and not info.get("price"):
                        extra = client.enrich_price(tcin)
                        if extra.get("price") and not info.get("price"):
                            info["price"] = extra["price"]
                        if extra.get("title") and not info.get("title"):
                            info["title"] = extra["title"]
                            snapshot[tcin]["title"] = info["title"]
                        snapshot[tcin]["price"] = info.get("price")

                    msg = format_alert(it, info, transition)
                    log.info(f"[{tcin}] ALERT -> Telegram: {transition}")
                    notifier.send_text(msg)
                    last_alert_ts[tcin] = time.time()

            save_snapshot(snapshot)

            # Tier 4: long sleep between probe attempts (don't hammer when broken).
            if client.tier == 4:
                wait = TIER4_RETRY_S
                log.warning(f"[tier4] paused — next probe in {wait:.0f}s")
            elif cycle_blocked > 0:
                # Within-tier blocks: scaled backoff. Escalation already happens
                # inside ResilientClient via fail_count.
                wait = min(300.0, POLL_INTERVAL * (1 + cycle_blocked))
                log.warning(f"backoff: sleeping {wait:.0f}s ({cycle_blocked} blocks this cycle)")
            else:
                wait = POLL_INTERVAL
            time.sleep(wait)

        except KeyboardInterrupt:
            log.info("Interrupted by user.")
            notifier.send_text("Target stock monitor STOPPED (manual).")
            return
        except Exception as e:
            log.exception(f"Loop error: {e}")
            time.sleep(POLL_INTERVAL * 2)


if __name__ == "__main__":
    main()
