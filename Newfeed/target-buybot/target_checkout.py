"""Target checkout flow: PDP -> add to cart -> cart -> shipping -> STOP @ payment.

Khong nhap payment / khong place order. Khi den trang payment, screenshot va return
TRANG payment de main.py thong bao Telegram cho ban vao tay.

Day la skeleton — Target rat thich doi selector. Khi 1 step fail, code log chi tiet
URL + screenshot vao state/ de ban iterate.
"""
import logging
import random
import time
from pathlib import Path

from target_selectors import (
    PDP_URL_PATTERN,
    PDP_ADD_TO_CART_SHIP,
    PDP_OOS_INDICATORS,
    PDP_PRICE,
    ATC_MODAL_VIEW_CART,
    ATC_MODAL_SHIP_OPTION,
    CART_URL,
    CART_CHECKOUT_BUTTON,
    SHIPPING_SAVE_CONTINUE,
    PAYMENT_PAGE_INDICATORS,
    PAYMENT_URL_PATTERNS,
    LOGIN_WALL_INDICATORS,
)
from humanize import human_pre_click, human_mouse_move, short_pause, medium_pause

log = logging.getLogger("checkout")

ROOT = Path(__file__).resolve().parent
STATE_DIR = ROOT / "state"
STATE_DIR.mkdir(parents=True, exist_ok=True)


class CheckoutResult:
    PAYMENT_REACHED = "payment_reached"
    OUT_OF_STOCK = "out_of_stock"
    LOGIN_REQUIRED = "login_required"
    ATC_FAILED = "atc_failed"
    CART_FAILED = "cart_failed"
    SHIPPING_FAILED = "shipping_failed"
    PRICE_EXCEEDED = "price_exceeded"
    ERROR = "error"


class CheckoutOutcome:
    def __init__(self, status: str, message: str = "", screenshot: str | None = None,
                 url: str | None = None, price: float | None = None):
        self.status = status
        self.message = message
        self.screenshot = screenshot
        self.url = url
        self.price = price

    def __repr__(self):
        return f"<Outcome {self.status} msg={self.message!r} url={self.url}>"


def _find_first(page, selectors: list[str], timeout_ms: int = 4000):
    """Try moi selector, return Locator dau tien visible. None neu khong thay."""
    deadline = time.time() + timeout_ms / 1000.0
    while time.time() < deadline:
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if loc.is_visible(timeout=400):
                    return loc, sel
            except Exception:
                continue
        time.sleep(0.25)
    return None, None


def _any_visible(page, selectors: list[str]) -> str | None:
    """Trong list selectors co cai nao visible khong? Return selector match."""
    for sel in selectors:
        try:
            if page.locator(sel).first.is_visible(timeout=300):
                return sel
        except Exception:
            continue
    return None


def _snapshot(page, tag: str) -> str:
    ts = int(time.time())
    path = STATE_DIR / f"{ts}_{tag}.png"
    try:
        page.screenshot(path=str(path), full_page=False)
        return str(path)
    except Exception as e:
        log.warning(f"screenshot {tag} failed: {e}")
        return ""


def _parse_price_usd(text: str) -> float | None:
    import re
    m = re.search(r"\$\s*([0-9]+(?:\.[0-9]{1,2})?)", text or "")
    if m:
        try:
            return float(m.group(1))
        except Exception:
            return None
    return None


def _is_on_payment_page(page) -> bool:
    url = (page.url or "").lower()
    if any(p in url for p in PAYMENT_URL_PATTERNS):
        return True
    return bool(_any_visible(page, PAYMENT_PAGE_INDICATORS))


def _is_login_wall(page) -> bool:
    return bool(_any_visible(page, LOGIN_WALL_INDICATORS))


def run_checkout(page, tcin: str, cfg: dict) -> CheckoutOutcome:
    """Chay full flow tu PDP den payment page. Khong dien thanh toan, khong place order."""
    url = PDP_URL_PATTERN.format(tcin=tcin)
    log.info(f"[{tcin}] navigating to PDP: {url}")
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
    except Exception as e:
        return CheckoutOutcome(CheckoutResult.ERROR, f"PDP nav failed: {e}", _snapshot(page, "nav_fail"))

    medium_pause(1.0, 2.0)
    human_mouse_move(page)

    if _is_login_wall(page):
        return CheckoutOutcome(CheckoutResult.LOGIN_REQUIRED,
                               "Target yeu cau login. Vao Chrome dang chay, login Target, roi thu lai.",
                               _snapshot(page, "login_wall"), page.url)

    # Check out of stock truoc.
    if _any_visible(page, PDP_OOS_INDICATORS):
        return CheckoutOutcome(CheckoutResult.OUT_OF_STOCK,
                               "PDP bao het hang.", _snapshot(page, "oos"), page.url)

    # Check price neu config gioi han.
    max_price = float(cfg.get("max_price_usd") or 0)
    price_value = None
    if max_price > 0:
        price_loc, _ = _find_first(page, PDP_PRICE, timeout_ms=3000)
        if price_loc:
            try:
                price_text = price_loc.inner_text(timeout=2000)
                price_value = _parse_price_usd(price_text)
                if price_value and price_value > max_price:
                    return CheckoutOutcome(
                        CheckoutResult.PRICE_EXCEEDED,
                        f"Gia ${price_value} > max ${max_price}",
                        _snapshot(page, "price_too_high"), page.url, price=price_value)
            except Exception:
                pass

    # === STEP 1: Add to cart ===
    atc, matched = _find_first(page, PDP_ADD_TO_CART_SHIP, timeout_ms=8000)
    if not atc:
        return CheckoutOutcome(CheckoutResult.ATC_FAILED,
                               "Khong tim thay nut Add to cart. Co the PDP layout doi hoac het hang.",
                               _snapshot(page, "no_atc"), page.url, price=price_value)
    log.info(f"[{tcin}] clicking ATC ({matched})")
    human_pre_click(page, atc)
    short_pause(1.0, 2.0)

    # Modal "added to cart" co the offer pickup as default — bam "Ship it" neu co.
    ship_opt = _any_visible(page, ATC_MODAL_SHIP_OPTION)
    if ship_opt:
        try:
            page.locator(ship_opt).first.click()
            short_pause()
        except Exception:
            pass

    # === STEP 2: View cart ===
    view_cart, _ = _find_first(page, ATC_MODAL_VIEW_CART, timeout_ms=6000)
    if view_cart:
        human_pre_click(page, view_cart)
    else:
        log.info(f"[{tcin}] No modal view-cart link; navigating to cart directly.")
        try:
            page.goto(CART_URL, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            return CheckoutOutcome(CheckoutResult.CART_FAILED,
                                   f"goto cart failed: {e}", _snapshot(page, "cart_nav_fail"),
                                   page.url, price=price_value)
    medium_pause(1.5, 3.0)

    # === STEP 3: Cart -> Checkout ===
    checkout_btn, _ = _find_first(page, CART_CHECKOUT_BUTTON, timeout_ms=8000)
    if not checkout_btn:
        return CheckoutOutcome(CheckoutResult.CART_FAILED,
                               "Khong tim thay nut Checkout tren trang gio hang.",
                               _snapshot(page, "no_checkout_btn"), page.url, price=price_value)
    log.info(f"[{tcin}] clicking Checkout")
    human_pre_click(page, checkout_btn)
    medium_pause(2.0, 4.0)

    # === STEP 4: Shipping page -> Save & Continue (neu da co address) ===
    # Co the redirect ngay sang payment neu Target khong yeu cau xac nhan address.
    if _is_on_payment_page(page):
        log.info(f"[{tcin}] da o payment page sau checkout, khong can shipping step")
        return CheckoutOutcome(CheckoutResult.PAYMENT_REACHED,
                               "DA DEN TRANG PAYMENT. Vao Chrome nhap CVV + click Place Order.",
                               _snapshot(page, "payment_ready"), page.url, price=price_value)

    save_btn, _ = _find_first(page, SHIPPING_SAVE_CONTINUE, timeout_ms=8000)
    if save_btn:
        log.info(f"[{tcin}] clicking Save & Continue (shipping)")
        human_pre_click(page, save_btn)
        medium_pause(2.0, 4.0)
    else:
        log.warning(f"[{tcin}] khong thay Save&Continue. Co the can nhap address tay.")

    # === STEP 5: Confirm dang o payment page ===
    deadline = time.time() + 15
    while time.time() < deadline:
        if _is_on_payment_page(page):
            return CheckoutOutcome(CheckoutResult.PAYMENT_REACHED,
                                   "DA DEN TRANG PAYMENT. Vao Chrome nhap CVV + click Place Order.",
                                   _snapshot(page, "payment_ready"), page.url, price=price_value)
        if _is_login_wall(page):
            return CheckoutOutcome(CheckoutResult.LOGIN_REQUIRED,
                                   "Session expired giua chung — can re-login.",
                                   _snapshot(page, "login_mid_flow"), page.url, price=price_value)
        time.sleep(0.7)

    return CheckoutOutcome(CheckoutResult.SHIPPING_FAILED,
                           "Khong toi duoc payment page sau 15s. Co the can nhap shipping address tay.",
                           _snapshot(page, "no_payment"), page.url, price=price_value)
