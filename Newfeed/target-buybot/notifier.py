"""Telegram notify. Supports broadcasting to MULTIPLE chat_ids (comma-separated)."""
import os
import requests


class TelegramNotifier:
    def __init__(self, token: str, chat_ids):
        """
        chat_ids: a comma-separated string ("123,456") OR a list ["123", "456"]
                  OR a single string ("123"). All get normalized to a list of
                  non-empty stripped strings.
        """
        self.token = token
        if isinstance(chat_ids, str):
            self.chat_ids = [c.strip() for c in chat_ids.split(",") if c.strip()]
        elif isinstance(chat_ids, (list, tuple)):
            self.chat_ids = [str(c).strip() for c in chat_ids if str(c).strip()]
        else:
            self.chat_ids = []
        self.base = f"https://api.telegram.org/bot{token}" if token else ""
        self.enabled = bool(token and self.chat_ids)

    def send_text(self, text: str) -> bool:
        if not self.enabled:
            print(f"[telegram disabled] {text}")
            return False
        all_ok = True
        for cid in self.chat_ids:
            try:
                r = requests.post(
                    f"{self.base}/sendMessage",
                    data={"chat_id": cid, "text": text, "parse_mode": "HTML",
                          "disable_web_page_preview": False},
                    timeout=15,
                )
                if not r.ok:
                    print(f"[telegram] sendMessage to {cid} failed: HTTP {r.status_code} {r.text[:200]}")
                    all_ok = False
            except Exception as e:
                print(f"[telegram] sendMessage to {cid} failed: {e}")
                all_ok = False
        return all_ok

    def send_photo(self, photo_path: str, caption: str = "") -> bool:
        if not self.enabled:
            print(f"[telegram disabled] photo: {caption}")
            return False
        if not os.path.exists(photo_path):
            return self.send_text(caption or "(no screenshot)")
        all_ok = True
        for cid in self.chat_ids:
            try:
                with open(photo_path, "rb") as f:
                    r = requests.post(
                        f"{self.base}/sendPhoto",
                        data={"chat_id": cid, "caption": caption, "parse_mode": "HTML"},
                        files={"photo": f},
                        timeout=30,
                    )
                if not r.ok:
                    print(f"[telegram] sendPhoto to {cid} failed: HTTP {r.status_code} {r.text[:200]}")
                    all_ok = False
            except Exception as e:
                print(f"[telegram] sendPhoto to {cid} failed: {e}")
                all_ok = False
        if not all_ok:
            return self.send_text(caption or "(screenshot upload failed)")
        return True
