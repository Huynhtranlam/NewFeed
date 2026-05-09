import os
import requests


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str):
        self.token = token
        self.chat_id = chat_id
        self.base = f"https://api.telegram.org/bot{token}"

    def send_text(self, text: str) -> bool:
        try:
            r = requests.post(
                f"{self.base}/sendMessage",
                data={"chat_id": self.chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": False},
                timeout=15,
            )
            return r.ok
        except Exception as e:
            print(f"[telegram] sendMessage failed: {e}")
            return False

    def send_photo(self, photo_path: str, caption: str = "") -> bool:
        if not os.path.exists(photo_path):
            return self.send_text(caption or "(no screenshot)")
        try:
            with open(photo_path, "rb") as f:
                r = requests.post(
                    f"{self.base}/sendPhoto",
                    data={"chat_id": self.chat_id, "caption": caption, "parse_mode": "HTML"},
                    files={"photo": f},
                    timeout=30,
                )
            return r.ok
        except Exception as e:
            print(f"[telegram] sendPhoto failed: {e}")
            return self.send_text(caption or "(screenshot upload failed)")
