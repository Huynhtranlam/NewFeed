import os
import sys
from pathlib import Path
from dotenv import load_dotenv

from telegram_notify import TelegramNotifier

load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

if not BOT_TOKEN or not CHAT_ID:
    print("[FAIL] Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID in .env")
    sys.exit(1)

print(f"[INFO] BOT_TOKEN starts with: {BOT_TOKEN[:10]}...")
print(f"[INFO] CHAT_ID: {CHAT_ID}")

notifier = TelegramNotifier(BOT_TOKEN, CHAT_ID)

print("[1/2] Sending test text message...")
ok = notifier.send_text(
    "<b>Pokemon Center monitor - TEST</b>\n"
    "If you see this, Telegram setup is working correctly.\n"
    "Next test: a fake queue alert with screenshot."
)
print(f"      -> {'OK' if ok else 'FAILED'}")

ROOT = Path(__file__).resolve().parent
ss = ROOT / "last_screenshot.png"

print("[2/2] Sending fake queue alert...")
if ss.exists():
    ok = notifier.send_photo(
        str(ss),
        caption=(
            "<b>[TEST] Pokemon Center QUEUE detected!</b>\n"
            "(This is a fake alert from test_telegram.py)\n"
            "URL: https://www.pokemoncenter.com/"
        ),
    )
    print(f"      -> sent screenshot: {'OK' if ok else 'FAILED'}")
else:
    ok = notifier.send_text(
        "<b>[TEST] Pokemon Center QUEUE detected!</b>\n"
        "(No screenshot yet - run monitor.py once first to generate one.)\n"
        "URL: https://www.pokemoncenter.com/"
    )
    print(f"      -> sent text only (no screenshot file yet): {'OK' if ok else 'FAILED'}")

print("\nDone. Check your Telegram chat to verify both messages arrived.")
