"""Target buybot main entrypoint.

Pipeline:
  Discord selfbot listener (thread) -> SignalQueue -> Checkout worker (main thread, Patchright sync)
  -> STOP @ payment page -> Telegram notify ban vao tay nhap CVV.
"""
import logging
import os
import sys
import time
from datetime import datetime, date
from pathlib import Path

import yaml
from dotenv import load_dotenv
from patchright.sync_api import sync_playwright

from browser import ensure_fresh_profile, launch_stealth_context, is_context_alive
from discord_listener import start_listener_thread
from notifier import TelegramNotifier
from signal_queue import Signal, SignalQueue
from target_checkout import run_checkout, CheckoutResult

load_dotenv()

ROOT = Path(__file__).resolve().parent
LOG_PATH = ROOT / "buybot.log"
STATE_DIR = ROOT / "state"
STATE_DIR.mkdir(parents=True, exist_ok=True)
ORDER_COUNT_FILE = STATE_DIR / "order_count.txt"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("main")


def load_config() -> dict:
    cfg_path = ROOT / "config.yaml"
    if not cfg_path.exists():
        log.warning("config.yaml khong ton tai, dung defaults")
        return {}
    with open(cfg_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def read_today_order_count() -> int:
    if not ORDER_COUNT_FILE.exists():
        return 0
    try:
        text = ORDER_COUNT_FILE.read_text(encoding="utf-8").strip()
        d, n = text.split(",")
        if d == date.today().isoformat():
            return int(n)
        return 0
    except Exception:
        return 0


def bump_today_order_count():
    n = read_today_order_count() + 1
    ORDER_COUNT_FILE.write_text(f"{date.today().isoformat()},{n}", encoding="utf-8")
    return n


def main():
    discord_token = os.getenv("DISCORD_USER_TOKEN", "").strip()
    channel_ids_raw = os.getenv("DISCORD_CHANNEL_IDS", "").strip()
    if not discord_token or not channel_ids_raw:
        log.error("Thieu DISCORD_USER_TOKEN hoac DISCORD_CHANNEL_IDS trong .env")
        sys.exit(1)
    channel_ids = {int(x.strip()) for x in channel_ids_raw.split(",") if x.strip()}

    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    notifier = TelegramNotifier(tg_token, tg_chat)

    chrome_src = os.getenv("CHROME_USER_DATA_SOURCE", r"C:\Users\Admin\AppData\Local\Google\Chrome\User Data")
    chrome_profile = os.getenv("CHROME_PROFILE_NAME", "Default")
    timezone_id = os.getenv("TIMEZONE_ID", "America/New_York")
    locale = os.getenv("LOCALE", "en-US")

    max_orders_per_day = int(os.getenv("MAX_ORDERS_PER_DAY", "3"))
    pre_min = float(os.getenv("PRE_ACTION_DELAY_MIN", "2.0"))
    pre_max = float(os.getenv("PRE_ACTION_DELAY_MAX", "5.0"))

    cfg = load_config()
    log.info(f"Config loaded: {cfg}")

    # === Khoi dong signal queue + Discord listener ===
    signal_q = SignalQueue(dedup_window_s=300.0)

    def _on_signal(sig: Signal):
        notifier.send_text(
            f"<b>SIGNAL</b> TCIN {sig.tcin}\n{sig.url}\n<i>queue size: {signal_q.size()}</i>"
        )

    start_listener_thread(discord_token, channel_ids, cfg, signal_q, on_signal=_on_signal)
    log.info("Discord listener started.")
    notifier.send_text(
        f"<b>buybot ONLINE</b>\nchannels: {sorted(channel_ids)}\nmax orders/day: {max_orders_per_day}"
    )

    # === Patchright tu launch Chrome voi stealth (FRESH profile, khong copy Default) ===
    ensure_fresh_profile()

    with sync_playwright() as p:
        try:
            context, page = launch_stealth_context(p, chrome_profile, locale=locale, timezone_id=timezone_id)
        except Exception as e:
            log.error(f"Patchright launch failed: {e}")
            notifier.send_text(f"[buybot] Patchright launch fail: {e}")
            return
        log.info("Patchright launched real Chrome with stealth.")
        notifier.send_text("Chrome stealth da bat. Vao cua so Chrome do, dam bao da login Target.")
        # Auto-navigate sang target.com de ban thay bot lam viec ngay.
        try:
            log.info("Auto-navigate target.com de warm-up va kiem tra Akamai.")
            page.goto("https://www.target.com/", wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            log.warning(f"Initial nav target.com failed: {e}")

        while True:
            try:
                sig = signal_q.get(timeout=2.0)
                if sig is None:
                    if not is_context_alive(context):
                        log.error("Chrome context died. Exit.")
                        notifier.send_text("[buybot] Chrome died. Restart bot.")
                        return
                    continue

                # Limit don/ngay.
                cnt = read_today_order_count()
                if cnt >= max_orders_per_day:
                    log.warning(f"Hom nay da xu ly {cnt} signals (limit {max_orders_per_day}). Bo qua TCIN {sig.tcin}.")
                    notifier.send_text(f"DA TOI LIMIT {max_orders_per_day} don/ngay. Bo qua TCIN {sig.tcin}.")
                    continue

                # Pre-action delay — tao do tre giong nguoi.
                import random
                delay = random.uniform(pre_min, pre_max)
                log.info(f"[{sig.tcin}] pre-action delay {delay:.1f}s")
                time.sleep(delay)

                # Open new page neu tab chinh chet (user dong tab chang han).
                try:
                    _ = page.url
                except Exception:
                    log.warning("Page chet, mo tab moi")
                    page = context.new_page()
                    page.set_default_timeout(20000)
                    page.set_default_navigation_timeout(45000)

                log.info(f"=== START checkout TCIN {sig.tcin} ===")
                t0 = time.time()
                outcome = run_checkout(page, sig.tcin, cfg)
                dt = time.time() - t0
                log.info(f"=== END checkout TCIN {sig.tcin}: {outcome.status} ({dt:.1f}s) ===")

                # Notify theo outcome.
                if outcome.status == CheckoutResult.PAYMENT_REACHED:
                    bump_today_order_count()
                    msg = (
                        f"<b>READY TO PAY — TCIN {sig.tcin}</b>\n"
                        f"Gia: ${outcome.price if outcome.price else '?'}\n"
                        f"URL: {outcome.url}\n"
                        f"<i>{outcome.message}</i>\n"
                        f"Time: {dt:.1f}s | today: {read_today_order_count()}/{max_orders_per_day}"
                    )
                    if outcome.screenshot:
                        notifier.send_photo(outcome.screenshot, caption=msg)
                    else:
                        notifier.send_text(msg)
                else:
                    msg = (
                        f"<b>{outcome.status.upper()}</b> TCIN {sig.tcin}\n"
                        f"{outcome.message}\nURL: {outcome.url}\nTime: {dt:.1f}s"
                    )
                    if outcome.screenshot:
                        notifier.send_photo(outcome.screenshot, caption=msg)
                    else:
                        notifier.send_text(msg)

            except KeyboardInterrupt:
                log.info("Interrupted.")
                notifier.send_text("[buybot] STOPPED (manual). Chrome left open.")
                return
            except Exception as e:
                log.exception(f"Worker loop error: {e}")
                notifier.send_text(f"[buybot] WORKER ERROR: {e}")
                time.sleep(5)


if __name__ == "__main__":
    main()
