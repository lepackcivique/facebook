from __future__ import annotations

import base64
import html
import logging
import mimetypes
import re
from pathlib import Path

from playwright.sync_api import sync_playwright
from PIL import Image

from .image_quality import is_nearly_black

log = logging.getLogger(__name__)

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
DEFAULT_PALETTE = {
    "bg1": "#0a1a35",
    "bg2": "#061224",
    "panel": "#0a1f52",
    "accent": "#ffd400",
    "secondary": "#d10a10",
}


def _data_uri(path: Path, forced_mime: str | None = None) -> str:
    mime = forced_mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def resolve_palette(cfg: dict, key: str | None) -> dict[str, str]:
    palettes = cfg.get("palettes") or {}
    default_key = str(cfg.get("palette_default") or "classique").lower()
    chosen = None
    if key:
        chosen = palettes.get(str(key).lower())
    if chosen is None:
        chosen = palettes.get(default_key)
    if chosen is None and isinstance(palettes, dict) and palettes:
        chosen = next(iter(palettes.values()))

    palette = dict(DEFAULT_PALETTE)
    if isinstance(chosen, dict):
        for name in palette:
            value = str(chosen.get(name, "")).strip()
            if HEX_RE.fullmatch(value):
                palette[name] = value
    return palette


def _title_lines_html(lines: list[str]) -> str:
    split = (len(lines) + 1) // 2  # première moitié blanche, seconde moitié jaune
    parts: list[str] = []
    for index, line in enumerate(lines):
        css_class = "white" if index < split else "accent"
        parts.append(f'<span class="tline {css_class}">{html.escape(line, quote=True)}</span>')
    return "\n".join(parts)


def _fallback_panel(brand: str) -> str:
    safe_brand = html.escape(brand, quote=True)
    return (
        '<div class="fallback-visual">'
        '<span class="fallback-orbit orbit-a"></span>'
        '<span class="fallback-orbit orbit-b"></span>'
        f'<span class="fallback-brand">{safe_brand}</span>'
        '</div>'
    )


def _photo_tag(path: Path | None, brand: str, side: str) -> str:
    if not path:
        log.warning("Photo %s absente : panneau éditorial de secours utilisé", side)
        return _fallback_panel(brand)
    candidate = Path(path)
    if not candidate.exists():
        log.warning("Photo %s introuvable (%s) : panneau éditorial de secours utilisé", side, candidate)
        return _fallback_panel(brand)
    try:
        with Image.open(candidate) as image:
            image.load()
            if is_nearly_black(image.convert("RGB")):
                log.warning("Photo %s quasi noire (%s) : panneau éditorial de secours utilisé", side, candidate)
                return _fallback_panel(brand)
    except Exception as exc:  # noqa: BLE001
        log.warning("Photo %s illisible (%s : %s) : panneau éditorial utilisé", side, candidate, exc)
        return _fallback_panel(brand)
    return f'<img src="{_data_uri(candidate)}" alt="">'


def render_card(
    article: dict,
    photo_top: Path | None,
    photo_bottom: Path | None,
    source_label: str,
    out_path: Path,
    cfg: dict,
) -> Path:
    root = Path(cfg["_root"])
    template = (root / cfg["paths"]["template"]).read_text(encoding="utf-8")
    font_path = root / cfg["paths"]["font"]
    logo_path = root / cfg["image"]["logo"]
    width = int(cfg.get("image", {}).get("width", 1080))
    height = int(cfg.get("image", {}).get("height", 1350))

    raw_lines = article.get("title_lines") or []
    lines = [str(item).strip() for item in raw_lines if str(item).strip()]
    if not lines:
        lines = [str(article.get("title", "")).strip()]
    if not lines or not lines[0]:
        raise ValueError("Titre manquant pour la carte")

    palette = resolve_palette(cfg, article.get("palette"))
    brand = str(cfg.get("image", {}).get("brand", "ghorbalife"))
    source_text = (
        f'* المصدر: <span dir="ltr">{html.escape(source_label)}</span>'
        if source_label
        else ""
    )

    rendered = (
        template.replace("{{FONT_URL}}", _data_uri(font_path, "font/ttf"))
        .replace("{{LOGO_URL}}", _data_uri(logo_path))
        .replace("{{TOP_TAG}}", _photo_tag(photo_top, brand, "haut"))
        .replace("{{BOTTOM_TAG}}", _photo_tag(photo_bottom, brand, "bas"))
        .replace("{{C_BG1}}", palette["bg1"])
        .replace("{{C_BG2}}", palette["bg2"])
        .replace("{{C_ACCENT}}", palette["accent"])
        .replace("{{C_BANNER}}", palette["secondary"])
        .replace("{{TITLE_LINES_HTML}}", _title_lines_html(lines))
        .replace("{{SOURCE_TEXT}}", source_text)
        .replace("{{BRAND}}", html.escape(brand))
    )

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
            page.set_content(rendered, wait_until="load")
            page.evaluate("() => window.fitCard && window.fitCard()")
            page.wait_for_timeout(120)
            title_size = page.evaluate("() => document.documentElement.getAttribute('data-title-size')")
            title_lines = page.evaluate("() => document.documentElement.getAttribute('data-title-lines')")
            page.locator("#card").screenshot(path=str(out_path), type="png")
        finally:
            browser.close()

    if not out_path.exists() or out_path.stat().st_size < 10_000:
        raise RuntimeError(f"Capture d'image invalide : {out_path}")
    log.info("Carte générée (titre %spx, %s ligne(s)) : %s", title_size, title_lines, out_path)
    return out_path
