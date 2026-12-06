# ruff: noqa: E501  (embedded JavaScript)
"""Tiny screen recorder for the README GIFs: CDP screencast → Pillow GIF.

README GIF'leri için küçük ekran kaydedici: CDP ekran yayını → Pillow GIF.

Requires ``pip install playwright pillow`` and a local Google Chrome (``channel="chrome"``); the stack must be
running (``docker compose up``). Used by ``scripts/record_gifs.py``.
"""

from __future__ import annotations

import base64
import contextlib
import io
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from PIL import Image
from playwright.sync_api import Page, sync_playwright

BASE = "http://localhost:5173"
PASSWORD = "Demo!Pass2026"
W, H = 1280, 800

# A visible cursor + click ripple (headless Chrome draws none) and frozen decorative loops (smaller GIF deltas).
# Görünür imleç + tıklama halkası; dekoratif sonsuz animasyonlar dondurulur (GIF farkları küçük kalır).
CURSOR_JS = r"""
(() => {
  if (window.__ffCursor) return; window.__ffCursor = true;
  const add = () => {
    const c = document.createElement('div');
    c.style.cssText = 'position:fixed;left:0;top:0;width:22px;height:22px;z-index:2147483647;pointer-events:none;transform:translate(-100px,-100px)';
    c.innerHTML = '<svg width="22" height="22" viewBox="0 0 24 24"><path d="M4 2l15 11.5-6.6.9 3.9 7.4-2.8 1.4-3.9-7.5L4 20z" fill="#111" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
    document.documentElement.appendChild(c);
    const r = document.createElement('div');
    r.style.cssText = 'position:fixed;left:0;top:0;width:34px;height:34px;margin:-17px 0 0 -17px;border-radius:50%;background:rgba(16,185,129,.35);z-index:2147483646;pointer-events:none;opacity:0';
    document.documentElement.appendChild(r);
    addEventListener('mousemove', e => { c.style.transform = `translate(${e.clientX-3}px,${e.clientY-2}px)`; }, true);
    addEventListener('mousedown', e => {
      r.style.transition = 'none'; r.style.opacity = '1'; r.style.transform = `translate(${e.clientX}px,${e.clientY}px) scale(.4)`;
      requestAnimationFrame(() => { r.style.transition = 'transform .35s ease-out, opacity .45s ease-out'; r.style.transform = `translate(${e.clientX}px,${e.clientY}px) scale(1.3)`; r.style.opacity = '0'; });
    }, true);
  };
  setInterval(() => { for (const a of document.getAnimations()) { try {
    const t = a.effect && a.effect.getTiming(); const el = a.effect && a.effect.target;
    if (t && t.iterations === Infinity && !(el && el.classList && el.classList.contains('animate-spin')) && a.playState === 'running') { a.currentTime = 0; a.pause(); }
  } catch (e) {} } }, 100);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', add); else add();
})();
"""


class Recorder:
    def __init__(self, page: Page) -> None:
        self.page = page
        self.cdp = page.context.new_cdp_session(page)
        self.frames: list[tuple[float, bytes]] = []
        self.on = False
        self.cdp.on("Page.screencastFrame", self._frame)
        self.mouse = (W / 2, H / 2)

    def _frame(self, ev: dict[str, Any]) -> None:
        if self.on:
            self.frames.append((time.monotonic(), base64.b64decode(ev["data"])))
        with contextlib.suppress(Exception):  # the session may be closing / oturum kapanıyor olabilir
            self.cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})

    def start(self) -> None:
        self.frames.clear()
        self.on = True
        self.cdp.send("Page.startScreencast", {"format": "png", "maxWidth": W, "maxHeight": H})
        self.hold(300)

    def hold(self, ms: int) -> None:
        self.page.wait_for_timeout(ms)

    def stop(self) -> float:
        self.hold(150)
        self.on = False
        self.cdp.send("Page.stopScreencast")
        return time.monotonic()

    def move(self, x: float, y: float, ms: int = 450) -> None:
        sx, sy = self.mouse
        steps = max(8, ms // 16)
        for i in range(1, steps + 1):
            t = i / steps
            e = t * t * (3 - 2 * t)
            self.page.mouse.move(sx + (x - sx) * e, sy + (y - sy) * e)
            self.page.wait_for_timeout(16)
        self.mouse = (x, y)

    def move_to(self, locator: Any, ms: int = 450) -> None:
        locator.scroll_into_view_if_needed()
        box = locator.bounding_box()
        assert box, locator
        self.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, ms)

    def click(self, locator: Any, ms: int = 450, pause: int = 250) -> None:
        self.move_to(locator, ms)
        self.page.wait_for_timeout(120)
        self.page.mouse.down()
        self.page.mouse.up()
        self.page.wait_for_timeout(pause)

    def type(self, locator: Any, text: str, delay: int = 45) -> None:
        self.click(locator)
        locator.press("ControlOrMeta+a")
        locator.press_sequentially(text, delay=delay)

    def scroll(self, dy: int, ms: int = 900) -> None:
        steps = max(10, ms // 16)
        for _ in range(steps):
            self.page.mouse.wheel(0, dy / steps)
            self.page.wait_for_timeout(16)


def _palette(montage: Image.Image) -> Image.Image:
    """176 colours for the whole clip + 80 reserved for saturated pixels (badges, charts, accents)."""
    base = montage.quantize(colors=176, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    hsv = montage.convert("HSV")
    px = [rgb for rgb, (_h, s, v) in zip(montage.getdata(), hsv.getdata(), strict=True) if s > 70 and v > 50]
    colours = base.getpalette()[: 176 * 3]
    if px:
        side = int(len(px) ** 0.5) + 1
        sat = Image.new("RGB", (side, side), px[0])
        sat.putdata(px + [px[0]] * (side * side - len(px)))
        colours += sat.quantize(colors=80, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).getpalette()[:240]
    colours += [0, 0, 0] * (256 - len(colours) // 3)
    pal = Image.new("P", (1, 1))
    pal.putpalette(colours[:768])
    return pal


def save_gif(frames: list[tuple[float, bytes]], end: float, path: str, *, width: int = 1000, fps: int = 10,
             speed: float = 1.0) -> None:
    """Resample the variable-rate screencast to a fixed timeline, merge duplicates, write one-palette GIF."""
    assert frames, "no frames captured"
    step = speed / fps
    timeline: list[bytes] = []
    i, t = 0, frames[0][0]
    while t <= end:
        while i + 1 < len(frames) and frames[i + 1][0] <= t:
            i += 1
        timeline.append(frames[i][1])
        t += step
    merged: list[tuple[bytes, int]] = []
    for data in timeline:
        if merged and merged[-1][0] == data:
            merged[-1] = (data, merged[-1][1] + 1)
        else:
            merged.append((data, 1))
    decoded = []
    for data, n in merged:
        im = Image.open(io.BytesIO(data)).convert("RGB")
        decoded.append((im.resize((width, round(im.height * width / im.width)), Image.LANCZOS), n))
    picks = [decoded[round(k * (len(decoded) - 1) / 11)][0] for k in range(12)] if len(decoded) > 1 else [decoded[0][0]]
    tw, th = picks[0].width // 2, picks[0].height // 2
    montage = Image.new("RGB", (tw * 4, th * 3))
    for k, im in enumerate(picks):
        montage.paste(im.resize((tw, th), Image.BILINEAR), ((k % 4) * tw, (k // 4) * th))
    palette = _palette(montage)
    images = [im.quantize(palette=palette, dither=Image.Dither.NONE) for im, _ in decoded]
    durations = [round(n * 1000 / fps) for _, n in decoded]
    durations[-1] = max(durations[-1], 1800)  # hold the final state before looping
    images[0].save(path, save_all=True, append_images=images[1:], duration=durations, loop=0, disposal=1)


@contextmanager
def browser(lang: str = "en", theme: str = "light") -> Iterator[Page]:
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome")
        ctx = b.new_context(viewport={"width": W, "height": H}, device_scale_factor=1, locale="en-US")
        ctx.add_init_script(CURSOR_JS)
        ctx.add_init_script(
            f"try{{if(!sessionStorage.getItem('__ffinit')){{sessionStorage.setItem('__ffinit','1');"
            f"localStorage.setItem('finflow.lang','{lang}');localStorage.setItem('finflow.theme','{theme}')}}}}"
            f"catch(e){{}}"
        )
        page = ctx.new_page()
        try:
            yield page
        finally:
            b.close()


def login(page: Page, email: str = "admin@finflow.local") -> None:
    page.goto(f"{BASE}/login")
    if email != "admin@finflow.local":
        page.get_by_label("E-mail").fill(email)
    page.get_by_role("button", name="Sign in", exact=True).click()
    page.wait_for_url("**/dashboard")
    page.wait_for_load_state("networkidle")
