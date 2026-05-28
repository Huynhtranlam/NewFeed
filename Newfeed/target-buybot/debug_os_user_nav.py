"""Use Windows-level keyboard input to test real manual Chrome navigation.

Unlike page.keyboard, this sends keys to the visible Chrome window / omnibox,
which is closer to what the user does by hand.
"""
import ctypes
import time
from pathlib import Path

from patchright.sync_api import sync_playwright

from browser import PROFILE_DIR, launch_stealth_context

ROOT = Path(__file__).resolve().parent
STATE_DIR = ROOT / "state"
STATE_DIR.mkdir(exist_ok=True)

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.restype = ctypes.c_bool
user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
user32.SetClipboardData.restype = ctypes.c_void_p

VK_CONTROL = 0x11
VK_L = 0x4C
VK_V = 0x56
VK_RETURN = 0x0D
KEYEVENTF_KEYUP = 0x0002
SW_MAXIMIZE = 3

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def _key(vk: int, up: bool = False):
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP if up else 0, 0)


def hotkey(*keys: int):
    for key in keys:
        _key(key)
        time.sleep(0.03)
    for key in reversed(keys):
        _key(key, up=True)
        time.sleep(0.03)


def press(vk: int):
    _key(vk)
    time.sleep(0.04)
    _key(vk, up=True)


def set_clipboard_text(text: str):
    data = text + "\0"
    size = len(data) * ctypes.sizeof(ctypes.c_wchar)
    h_global = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
    if not h_global:
        raise RuntimeError("GlobalAlloc failed")
    locked = kernel32.GlobalLock(h_global)
    if not locked:
        raise RuntimeError("GlobalLock failed")
    ctypes.memmove(locked, ctypes.create_unicode_buffer(data), size)
    kernel32.GlobalUnlock(h_global)

    if not user32.OpenClipboard(None):
        raise RuntimeError("OpenClipboard failed")
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_UNICODETEXT, h_global):
            raise RuntimeError("SetClipboardData failed")
        h_global = None
    finally:
        user32.CloseClipboard()


def find_chrome_window() -> int:
    matches: list[tuple[int, str, str]] = []

    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        title_buf = ctypes.create_unicode_buffer(512)
        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title_buf, 512)
        user32.GetClassNameW(hwnd, class_buf, 256)
        title = title_buf.value
        klass = class_buf.value
        if klass == "Chrome_WidgetWin_1" and ("Chrome" in title or "about:blank" in title or "Target" in title):
            matches.append((int(hwnd), title, klass))
        return True

    user32.EnumWindows(EnumWindowsProc(callback), None)
    if not matches:
        raise RuntimeError("No visible Chrome window found")
    print("Chrome windows:")
    for hwnd, title, klass in matches:
        print(f"  hwnd={hwnd} class={klass} title={title!r}")
    for hwnd, title, _klass in matches:
        if "about:blank" in title:
            return hwnd
    for hwnd, title, _klass in matches:
        if "Visual Studio Code" not in title:
            return hwnd
    return matches[0][0]


def focus_chrome(hwnd: int):
    user32.ShowWindow(hwnd, SW_MAXIMIZE)
    time.sleep(0.3)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.8)


def useful_pages(ctx):
    pages = []
    for page in ctx.pages:
        try:
            url = page.url
            if not url.startswith("chrome://omnibox-popup"):
                pages.append(page)
        except Exception:
            pass
    return pages or list(ctx.pages)


def report(ctx, label: str):
    time.sleep(10)
    print(f"\n--- result: {label} ---")
    for idx, page in enumerate(useful_pages(ctx)):
        try:
            body = page.evaluate("() => document.body.innerText.substring(0, 220).replace(/\\n/g, ' | ')")
        except Exception as e:
            body = f"<body err: {e.__class__.__name__}>"
        try:
            title = page.title()
        except Exception as e:
            title = f"<title err: {e.__class__.__name__}>"
        print(f"  page[{idx}] url={page.url}")
        print(f"  page[{idx}] title={title!r}")
        print(f"  page[{idx}] body={body!r}")
        try:
            page.screenshot(path=str(STATE_DIR / f"os_nav_{label}_{idx}.png"), full_page=False)
        except Exception:
            pass


def os_omnibox_nav(ctx, hwnd: int, text: str, label: str):
    print(f"\n=== OS omnibox: {label}: {text} ===")
    focus_chrome(hwnd)
    set_clipboard_text(text)
    hotkey(VK_CONTROL, VK_L)
    time.sleep(0.3)
    hotkey(VK_CONTROL, VK_V)
    time.sleep(0.3)
    press(VK_RETURN)
    report(ctx, label)


def main():
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    for pat in ("SingletonLock", "SingletonSocket", "SingletonCookie", "lockfile"):
        for f in PROFILE_DIR.rglob(pat):
            try:
                f.unlink()
            except Exception:
                pass

    with sync_playwright() as p:
        ctx, _page = launch_stealth_context(p, "Default", locale="en-US", timezone_id="America/New_York")
        hwnd = find_chrome_window()
        os_omnibox_nav(ctx, hwnd, "https://example.com", "direct_example")
        os_omnibox_nav(ctx, hwnd, "https://www.target.com", "direct_target")
        os_omnibox_nav(ctx, hwnd, "https://duckduckgo.com/?q=asda", "duckduckgo_search")
        os_omnibox_nav(ctx, hwnd, "asda", "keyword_default_search")
        print("\nKeep open 8s.")
        time.sleep(8)
        ctx.close()


if __name__ == "__main__":
    main()
