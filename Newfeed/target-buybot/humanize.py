"""Human-like mouse / scroll / idle. Trich tu pokemon-monitor/monitor.py."""
import random
import time


def _bezier_points(x1, y1, x2, y2, jitter=120, steps=30):
    cx = (x1 + x2) / 2 + random.uniform(-jitter, jitter)
    cy = (y1 + y2) / 2 + random.uniform(-jitter, jitter)
    for i in range(steps + 1):
        t = i / steps
        x = (1 - t) ** 2 * x1 + 2 * (1 - t) * t * cx + t ** 2 * x2
        y = (1 - t) ** 2 * y1 + 2 * (1 - t) * t * cy + t ** 2 * y2
        yield x, y


def human_mouse_move(page):
    try:
        vp = page.viewport_size or {"width": 1280, "height": 800}
        w, h = vp["width"], vp["height"]
        x1, y1 = random.randint(80, max(81, w - 80)), random.randint(80, max(81, h - 80))
        x2, y2 = random.randint(80, max(81, w - 80)), random.randint(80, max(81, h - 80))
        for x, y in _bezier_points(x1, y1, x2, y2, steps=random.randint(20, 40)):
            page.mouse.move(x, y)
            time.sleep(random.uniform(0.005, 0.025))
    except Exception:
        pass


def human_scroll(page, downs=(2, 5), ups=(1, 3)):
    try:
        for _ in range(random.randint(*downs)):
            page.mouse.wheel(0, random.randint(150, 500))
            time.sleep(random.uniform(0.4, 1.2))
        if random.random() < 0.5:
            for _ in range(random.randint(*ups)):
                page.mouse.wheel(0, -random.randint(100, 350))
                time.sleep(random.uniform(0.3, 0.9))
    except Exception:
        pass


def human_pre_click(page, locator, min_hover_ms=200, max_hover_ms=600):
    """Move chuot toi element theo bezier, hover 1 luc, roi click. Giong nguoi that hon
    `locator.click()` tuc thi."""
    try:
        box = locator.bounding_box()
        if not box:
            locator.click()
            return
        target_x = box["x"] + box["width"] / 2 + random.uniform(-box["width"] * 0.2, box["width"] * 0.2)
        target_y = box["y"] + box["height"] / 2 + random.uniform(-box["height"] * 0.2, box["height"] * 0.2)
        vp = page.viewport_size or {"width": 1280, "height": 800}
        start_x = random.randint(50, vp["width"] - 50)
        start_y = random.randint(50, vp["height"] - 50)
        for x, y in _bezier_points(start_x, start_y, target_x, target_y, steps=random.randint(18, 32)):
            page.mouse.move(x, y)
            time.sleep(random.uniform(0.005, 0.02))
        time.sleep(random.uniform(min_hover_ms / 1000.0, max_hover_ms / 1000.0))
        page.mouse.click(target_x, target_y)
    except Exception:
        # Fallback safe.
        try:
            locator.click()
        except Exception:
            pass


def short_pause(min_s=0.4, max_s=1.2):
    time.sleep(random.uniform(min_s, max_s))


def medium_pause(min_s=1.5, max_s=3.5):
    time.sleep(random.uniform(min_s, max_s))
