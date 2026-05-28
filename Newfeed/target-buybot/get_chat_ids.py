"""Helper: in ra danh sach chat_id ma bot da nhan tin nhan tu.

Cach dung:
  1) Nguoi thu 2 mo Telegram, search bot cua ban, bam Start (hoac /start).
  2) Chay file nay: python get_chat_ids.py
  3) Copy chat_id moi vao TELEGRAM_CHAT_IDS trong .env (ngan cach bang phay).

Bot phai NHAN duoc tin tu ho truoc — Telegram khong cho bot chu dong nhan dien
user. Bat ky tin nhan nao tu user (ke ca /start) deu se xuat hien trong getUpdates.
"""
import os
import sys
import requests
from dotenv import load_dotenv

load_dotenv()

token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
if not token:
    print("Khong tim thay TELEGRAM_BOT_TOKEN trong .env")
    sys.exit(1)

try:
    r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=15)
    r.raise_for_status()
except Exception as e:
    print(f"Goi getUpdates loi: {e}")
    sys.exit(1)

data = r.json()
if not data.get("ok"):
    print(f"Telegram API tra loi: {data}")
    sys.exit(1)

results = data.get("result", [])
if not results:
    print("Chua co tin nhan nao. Yeu cau nguoi thu 2 nhan /start cho bot truoc, roi chay lai.")
    sys.exit(0)

seen = {}
for upd in results:
    msg = upd.get("message") or upd.get("edited_message") or upd.get("channel_post")
    if not msg:
        continue
    chat = msg.get("chat", {})
    cid = chat.get("id")
    if cid is None:
        continue
    info = {
        "type": chat.get("type"),
        "title": chat.get("title"),
        "username": chat.get("username"),
        "first_name": chat.get("first_name"),
        "last_name": chat.get("last_name"),
    }
    seen[cid] = info

print(f"\nFound {len(seen)} unique chat(s) that have messaged the bot:\n")
for cid, info in seen.items():
    name = info.get("title") or " ".join(filter(None, [info.get("first_name"), info.get("last_name")])) or info.get("username") or "?"
    print(f"  chat_id={cid}  type={info['type']}  name={name!r}  username=@{info.get('username') or '-'}")

print("\nDe broadcast ca 2: sua .env ->")
print(f"  TELEGRAM_CHAT_IDS={','.join(str(c) for c in seen)}")
