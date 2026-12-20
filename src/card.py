from __future__ import annotations

import base64
import html
import logging
import mimetypes
from pathlib import Path

from playwright.sync_api import sync_playwright

log = logging.getLogger(__name__)


def _data_uri(path: Path, forced_mime: str | None = None) -> str:
    mime = forced_mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def render_card(title: str, bg_path: Path | None, out_path: Path, cfg: dict) -> Path:
    root = Path(cfg["_root"])
    template = (root / cfg["paths"]["template"]).read_text(encoding="utf-8")
    font_path = root / cfg["paths"]["font"]
    logo_path = root / cfg["image"]["logo"]
    width = int(cfg.get("image", {}).get("width", 1080))
    height = int(cfg.get("image", {}).get("height", 1350))

    bg_tag = ""
    if bg_path and Path(bg_path).exists():
        bg_tag = f'<img class="bg" src="{_data_uri(Path(bg_path))}" alt="">'

    rendered = (
        template.replace("{{FONT_URL}}", _data_uri(font_path, "font/ttf"))
        .replace("{{LOGO_URL}}", _data_uri(logo_path))
        .replace("{{BG_TAG}}", bg_tag)
        .replace("{{BRAND}}", html.escape(str(cfg.get("image", {}).get("brand", ""))))
        .replace("{{TAGLINE}}", html.escape(str(cfg.get("image", {}).get("tagline", ""))))
        .replace("{{TITLE}}", html.escape(title, quote=True))
    )

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
            page.set_content(rendered, wait_until="load")
            page.evaluate("() => window.fitTitle && window.fitTitle()")
            page.wait_for_timeout(150)
            page.locator("#card").screenshot(path=str(out_path), type="png")
        finally:
            browser.close()

    if not out_path.exists() or out_path.stat().st_size < 10_000:
        raise RuntimeError(f"Capture d'image invalide : {out_path}")
    log.info("Carte générée : %s", out_path)
    return out_path
