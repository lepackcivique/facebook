from __future__ import annotations

import base64
import html
import logging
import mimetypes
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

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


def _info_html(info_line: str, emphasis: list[str]) -> str:
    line = str(info_line or "")
    if not line:
        return ""
    ranges: list[tuple[int, int]] = []
    for phrase in emphasis or []:
        phrase = str(phrase).strip()
        if len(phrase) < 2:
            continue
        start = 0
        while True:
            index = line.find(phrase, start)
            if index < 0:
                break
            ranges.append((index, index + len(phrase)))
            start = index + len(phrase)

    ranges.sort()
    merged: list[tuple[int, int]] = []
    for start, end in ranges:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))

    parts: list[str] = []
    position = 0
    for start, end in merged:
        if start > position:
            parts.append(html.escape(line[position:start]))
        parts.append(f'<span class="em">{html.escape(line[start:end])}</span>')
        position = end
    if position < len(line):
        parts.append(html.escape(line[position:]))
    return "".join(parts)


def render_card(article: dict, bg_path: Path | None, out_path: Path, cfg: dict) -> Path:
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
    line1 = lines[0]
    line2 = lines[1] if len(lines) > 1 else ""

    info_html = _info_html(
        str(article.get("info_line") or ""),
        [str(item) for item in (article.get("info_emphasis") or [])],
    )
    palette = resolve_palette(cfg, article.get("palette"))
    brand = str(cfg.get("image", {}).get("brand", "ghorbalife"))

    bg_tag = ""
    if bg_path and Path(bg_path).exists():
        bg_tag = f'<img class="bg" src="{_data_uri(Path(bg_path))}" alt="">'

    rendered = (
        template.replace("{{FONT_URL}}", _data_uri(font_path, "font/ttf"))
        .replace("{{LOGO_URL}}", _data_uri(logo_path))
        .replace("{{BG_TAG}}", bg_tag)
        .replace("{{C_BG1}}", palette["bg1"])
        .replace("{{C_BG2}}", palette["bg2"])
        .replace("{{C_PANEL}}", palette["panel"])
        .replace("{{C_ACCENT}}", palette["accent"])
        .replace("{{C_SECONDARY}}", palette["secondary"])
        .replace("{{TITLE_1}}", html.escape(line1, quote=True))
        .replace("{{TITLE_2}}", html.escape(line2, quote=True))
        .replace("{{INFO_HTML}}", info_html)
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
            page.locator("#card").screenshot(path=str(out_path), type="png")
        finally:
            browser.close()

    if not out_path.exists() or out_path.stat().st_size < 10_000:
        raise RuntimeError(f"Capture d'image invalide : {out_path}")
    log.info("Carte générée (titre %spx) : %s", title_size, out_path)
    return out_path
