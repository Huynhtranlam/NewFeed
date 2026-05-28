"""Patchright launch_persistent_context — Patchright tu launch Chrome de apply stealth patches.

KHAC voi pokemon-monitor: pokemon-monitor dung CDP attach (Patchright connect Chrome dang chay),
hop voi DataDome. Nhung Akamai (Target) detect duoc CDP attach + missing stealth patches va silent drop.
Patchright khuyen dung launch_persistent_context — Patchright launch Chrome -> inject full stealth.
"""
import logging
import shutil
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

log = logging.getLogger("browser")

ROOT = Path(__file__).resolve().parent
PROFILE_DIR = ROOT / "chrome-profile"

CACHE_FOLDERS = {
    "Cache", "Code Cache", "GPUCache", "GraphiteDawnCache", "ShaderCache",
    "Service Worker", "DawnGraphiteCache", "DawnWebGPUCache",
    "Application Cache", "Media Cache", "component_crx_cache",
    "optimization_guide_model_store",
}


def _ignore_caches(_dir, names):
    return [n for n in names if n in CACHE_FOLDERS]


# Cac file login/session critical. Neu bi skip do lock = Google/Target session se KHONG transfer.
_CRITICAL_FILES = {"Cookies", "Login Data", "Web Data", "Preferences", "Local Storage"}
_skipped_critical: list[str] = []


def _safe_copy(src: str, dst: str):
    """copy2 nhung neu file dang locked (Chrome chinh dang mo) thi skip."""
    try:
        shutil.copy2(src, dst)
    except (PermissionError, OSError) as e:
        name = Path(src).name
        log.warning(f"Skip locked file: {name} ({e.__class__.__name__})")
        if name in _CRITICAL_FILES:
            _skipped_critical.append(src)


def _cleanup_singleton_locks(profile_dir: Path):
    for pat in ("SingletonLock", "SingletonSocket", "SingletonCookie", "lockfile"):
        for f in profile_dir.rglob(pat):
            try:
                f.unlink()
            except Exception:
                pass


def ensure_fresh_profile() -> Path:
    """Tao fresh empty profile dir. Khong copy tu Default vi:
       Copy Default lam Target SPA hang luc login (service worker cu / HSTS / cache state).
       Da verify: fresh profile -> login form render binh thuong.
       User login Target 1 lan duy nhat trong Chrome bot mo, sau do reuse mai."""
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    if any(PROFILE_DIR.iterdir()):
        log.info(f"Reusing existing fresh profile at {PROFILE_DIR}")
    else:
        log.info(f"Creating fresh empty profile at {PROFILE_DIR}")
    _cleanup_singleton_locks(PROFILE_DIR)
    return PROFILE_DIR


def launch_stealth_context(playwright, profile_name: str, locale: str = "en-US",
                           timezone_id: str = "America/New_York"):
    """Patchright launch real Chrome with full stealth. Return (context, page).

    Quan trong:
      - user_data_dir = chrome-profile/ (PARENT), KHONG phai chrome-profile/Default/.
        Chrome quy uoc: --user-data-dir=X => doc profile o X/Default/ (hoac X/<profile-directory>).
      - channel='chrome': dung Chrome that (User-Agent thuc) thay vi Chromium bundle.
      - chromium_sandbox=True: TAT --no-sandbox (Akamai fingerprint flag nay rat manh).
      - khong --remote-debugging-port: tranh Akamai detect CDP attach.
      - khong headless: Akamai detect headless tu xa.
    """
    # Playwright them ~30 flag default toi Chrome de phu hop test automation. Mot so
    # flag DO trong list nay pha browsing thuc te (Google search hang, Target SPA hang):
    #   --disable-background-networking -> tat SafeBrowsing/cert check -> SPA cho timeout.
    #   --disable-features=... -> tat hang ta tinh nang Chrome (incl. PaintHolding, HttpsUpgrades).
    #   --disable-back-forward-cache, --metrics-recording-only, --disable-sync, ...
    # Selective ignore: chi bo cac flag pha browsing, GIU --remote-debugging-pipe va friends
    # de Patchright van noi chuyen voi Chrome qua CDP.
    args = []
    if profile_name and profile_name != "Default":
        args.append(f"--profile-directory={profile_name}")
    args.append("--start-maximized")
    # Google Search blocks the current datacenter/VPN IP with captcha/blank pages.
    # Direct URLs still work, but user-typed keywords in the omnibox go through
    # the default search provider. Prefer DuckDuckGo for manual browsing in bot Chrome.
    args.extend([
        "--search-provider-name=DuckDuckGo",
        "--search-provider-keyword=duckduckgo.com",
        "--search-provider-search-url=https://duckduckgo.com/?q={searchTerms}&ia=web",
        "--search-provider-suggest-url=https://duckduckgo.com/ac/?q={searchTerms}&type=list",
    ])

    ignore = [
        "--enable-automation",
        "--disable-blink-features=AutomationControlled",
        "--disable-background-networking",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-back-forward-cache",
        "--disable-breakpad",
        "--disable-client-side-phishing-detection",
        "--disable-component-extensions-with-background-pages",
        "--disable-component-update",
        "--disable-default-apps",
        "--disable-extensions",
        "--disable-hang-monitor",
        "--disable-ipc-flooding-protection",
        "--disable-popup-blocking",
        "--disable-prompt-on-repost",
        "--disable-renderer-backgrounding",
        "--disable-sync",
        "--disable-field-trial-config",
        "--metrics-recording-only",
        "--no-service-autorun",
        "--export-tagged-pdf",
        "--disable-search-engine-choice-screen",
        "--unsafely-disable-devtools-self-xss-warnings",
        "--enable-use-zoom-for-dsf=false",
        # Playwright's --disable-features (full string, must match exactly):
        "--disable-features=AcceptCHFrame,AutoExpandDetailsElement,AvoidUnnecessaryBeforeUnloadCheckSync,CertificateTransparencyComponentUpdater,DeferRendererTasksAfterInput,DestroyProfileOnBrowserClose,DialMediaRouteProvider,ExtensionManifestV2Disabled,GlobalMediaControls,HttpsUpgrades,ImprovedCookieControls,LazyFrameLoading,LensOverlay,MediaRouter,PaintHolding,ThirdPartyStoragePartitioning,Translate",
        "--disable-features=ImprovedCookieControls,LazyFrameLoading,GlobalMediaControls,DestroyProfileOnBrowserClose,MediaRouter,DialMediaRouteProvider,AcceptCHFrame,AutoExpandDetailsElement,CertificateTransparencyComponentUpdater,AvoidUnnecessaryBeforeUnloadCheckSync,Translate",
    ]

    log.info(f"Patchright launching Chrome (channel=chrome, user_data_dir={PROFILE_DIR}, profile={profile_name})")
    context = playwright.chromium.launch_persistent_context(
        user_data_dir=str(PROFILE_DIR),
        channel="chrome",
        headless=False,
        no_viewport=True,
        viewport=None,
        locale=locale,
        timezone_id=timezone_id,
        chromium_sandbox=True,
        args=args,
        ignore_default_args=ignore,
    )

    def _google_search_query(url: str) -> str:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        if host != "www.google.com":
            return ""
        if parsed.path.startswith("/sorry/"):
            cont = parse_qs(parsed.query).get("continue", [""])[0]
            if cont:
                return _google_search_query(unquote(cont))
        if parsed.path != "/search":
            return ""
        return parse_qs(parsed.query).get("q", [""])[0].strip()

    def _watch_manual_google_search(pg):
        def _on_frame_navigated(frame):
            try:
                if frame != pg.main_frame:
                    return
                q = _google_search_query(frame.url)
                if not q or getattr(pg, "_redirecting_manual_search", False):
                    return
                setattr(pg, "_redirecting_manual_search", True)
                log.info(f"Manual Google search blocked; redirecting omnibox query to DuckDuckGo: {q!r}")
                pg.goto(f"https://duckduckgo.com/?q={quote_plus(q)}&ia=web", wait_until="domcontentloaded", timeout=20000)
            except Exception as e:
                log.warning(f"Manual search redirect failed: {e}")
            finally:
                try:
                    setattr(pg, "_redirecting_manual_search", False)
                except Exception:
                    pass

        pg.on("framenavigated", _on_frame_navigated)

    for pg in context.pages:
        _watch_manual_google_search(pg)
    context.on("page", _watch_manual_google_search)

    # Reuse tab target.com neu co; khong thi new tab.
    page = None
    for pg in context.pages:
        try:
            if "target.com" in (pg.url or "").lower():
                page = pg
                break
        except Exception:
            continue
    if page is None:
        page = context.pages[0] if context.pages else context.new_page()

    page.set_default_timeout(20000)
    page.set_default_navigation_timeout(45000)
    return context, page


def is_context_alive(context) -> bool:
    try:
        _ = context.pages
        return True
    except Exception:
        return False
