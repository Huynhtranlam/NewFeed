"""Discord selfbot listener.

CANH BAO: Selfbot vi pham Discord ToS. Co kha nang bi khoa acc Discord.
Nen dung acc Discord PHU, khong phai acc chinh.

Su dung discord.py-self (fork cua discord.py de chay tren user token).
Lang nghe message tu cac kenh trong DISCORD_CHANNEL_IDS, parse Target link/TCIN,
filter theo config.yaml, day vao signal_queue.
"""
import logging
import re
import threading
from urllib.parse import urlparse, parse_qs

import discord  # discord.py-self

from signal_queue import Signal, SignalQueue

log = logging.getLogger("discord")

# Target link patterns:
#   https://www.target.com/p/...-/A-12345678
#   https://www.target.com/p/-/A-12345678
#   target.com/p/foo/-/A-12345678?...
#   redirect.viglink.com/?u=https%3A%2F%2Ftarget.com%2Fp%2F...A-12345678
TARGET_TCIN_RE = re.compile(r"target\.com/[^\s)<>'\"]*?A-(\d{6,9})", re.IGNORECASE)
# Cung detect TCIN trong dang text: "TCIN: 12345678" hoac "TCIN 12345678"
BARE_TCIN_RE = re.compile(r"\bTCIN[:\s#]+(\d{6,9})\b", re.IGNORECASE)

# Affiliate / tracking redirectors thuong wrap link Target.
REDIRECTOR_HOSTS = {
    "redirect.viglink.com", "go.skimresources.com", "click.linksynergy.com",
    "anrdoezrs.net", "dpbolvw.net", "jdoqocy.com",
    "discord.com",  # Discord's safelink wrapper
}


def extract_tcins_from_text(text: str) -> list[tuple[str, str]]:
    """Return list of (tcin, clean_url) tu noi dung message."""
    out: list[tuple[str, str]] = []
    seen = set()

    # Truong hop 1: link Target thuan (hoac qua redirector co target.com trong query).
    for m in TARGET_TCIN_RE.finditer(text or ""):
        tcin = m.group(1)
        if tcin in seen:
            continue
        seen.add(tcin)
        out.append((tcin, f"https://www.target.com/p/-/A-{tcin}"))

    # Truong hop 2: redirector — co the chua link Target trong query string.
    for url_match in re.finditer(r"https?://[^\s)<>'\"]+", text or ""):
        url = url_match.group(0)
        try:
            parsed = urlparse(url)
            if parsed.netloc.lower() not in REDIRECTOR_HOSTS:
                continue
            qs = parse_qs(parsed.query)
            for vals in qs.values():
                for v in vals:
                    inner = TARGET_TCIN_RE.search(v)
                    if inner:
                        tcin = inner.group(1)
                        if tcin not in seen:
                            seen.add(tcin)
                            out.append((tcin, f"https://www.target.com/p/-/A-{tcin}"))
        except Exception:
            pass

    # Truong hop 3: bare TCIN (vd "Pokemon TCG | TCIN: 12345678 | $99")
    for m in BARE_TCIN_RE.finditer(text or ""):
        tcin = m.group(1)
        if tcin not in seen:
            seen.add(tcin)
            out.append((tcin, f"https://www.target.com/p/-/A-{tcin}"))

    return out


def passes_filter(message_text: str, tcin: str, cfg: dict) -> tuple[bool, str]:
    """Return (passed, reason). Check tcin whitelist + keywords."""
    text_lc = (message_text or "").lower()

    blocked = cfg.get("blocked_keywords") or []
    for kw in blocked:
        if kw.lower() in text_lc:
            return False, f"blocked_keyword:{kw}"

    required = cfg.get("required_keywords") or []
    if required:
        if not any(kw.lower() in text_lc for kw in required):
            return False, "no_required_keyword"

    whitelist = cfg.get("tcin_whitelist") or []
    if whitelist:
        if str(tcin) not in [str(t) for t in whitelist]:
            return False, "tcin_not_whitelisted"

    return True, "ok"


class DiscordListener(discord.Client):
    def __init__(self, channel_ids: set[int], cfg: dict, signal_q: SignalQueue, on_signal=None):
        super().__init__()
        self.channel_ids = channel_ids
        self.cfg = cfg
        self.signal_q = signal_q
        self.on_signal = on_signal  # callback(signal) — optional, vd cho logging

    async def on_ready(self):
        log.info(f"Discord selfbot logged in as {self.user} (id={self.user.id})")
        log.info(f"Watching {len(self.channel_ids)} channel(s): {sorted(self.channel_ids)}")

    async def on_message(self, message: discord.Message):
        if message.channel.id not in self.channel_ids:
            return
        # Gop noi dung message + tat ca embeds (kenh notify thuong xai embed).
        parts = [message.content or ""]
        for emb in message.embeds or []:
            for attr in ("title", "description", "url"):
                v = getattr(emb, attr, None)
                if v:
                    parts.append(str(v))
            for f in getattr(emb, "fields", []) or []:
                parts.append(f"{f.name or ''} {f.value or ''}")
        full_text = "\n".join(parts)

        tcins = extract_tcins_from_text(full_text)
        if not tcins:
            return

        for tcin, clean_url in tcins:
            ok, reason = passes_filter(full_text, tcin, self.cfg)
            if not ok:
                log.info(f"Skip TCIN {tcin}: {reason}")
                continue
            sig = Signal(
                tcin=tcin,
                url=clean_url,
                source_message=full_text[:500],
                raw_link=clean_url,
            )
            added = self.signal_q.put(sig)
            if added:
                log.info(f"SIGNAL queued: TCIN={tcin} channel={message.channel.id}")
                if self.on_signal:
                    try:
                        self.on_signal(sig)
                    except Exception:
                        pass
            else:
                log.debug(f"Deduped TCIN={tcin}")


def start_listener_thread(token: str, channel_ids: set[int], cfg: dict,
                          signal_q: SignalQueue, on_signal=None) -> threading.Thread:
    """Run discord client in 1 thread rieng (no co event loop rieng)."""
    def runner():
        client = DiscordListener(channel_ids, cfg, signal_q, on_signal=on_signal)
        try:
            client.run(token)
        except Exception as e:
            log.exception(f"Discord listener crashed: {e}")

    t = threading.Thread(target=runner, name="discord-listener", daemon=True)
    t.start()
    return t
