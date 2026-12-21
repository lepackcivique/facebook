from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

log = logging.getLogger(__name__)


def _cover(
    path: Path,
    width: int,
    height: int,
    centering: tuple[float, float] = (0.5, 0.42),
    brightness: float = 1.0,
    color: float = 1.0,
    contrast: float = 1.0,
) -> Image.Image:
    with Image.open(path) as source:
        image = source.convert("RGB")
    image = ImageOps.fit(image, (width, height), method=Image.Resampling.LANCZOS, centering=centering)
    if color != 1.0:
        image = ImageEnhance.Color(image).enhance(color)
    if contrast != 1.0:
        image = ImageEnhance.Contrast(image).enhance(contrast)
    if brightness != 1.0:
        image = ImageEnhance.Brightness(image).enhance(brightness)
    return image


def _rounded_mask(size: tuple[int, int], radius: int) -> Image.Image:
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, size[0] - 1, size[1] - 1),
        radius=radius,
        fill=255,
    )
    return mask


def _paste_portrait(
    base: Image.Image,
    portrait: Image.Image,
    position: tuple[int, int],
    radius: int = 34,
    border_color: tuple[int, int, int] = (247, 242, 232),
    border_width: int = 9,
    shadow_opacity: float = 0.62,
) -> Image.Image:
    width, height = portrait.size
    x, y = position
    canvas_w, canvas_h = base.size

    # Ombre portée douce
    shadow_mask = Image.new("L", (canvas_w, canvas_h), 0)
    ImageDraw.Draw(shadow_mask).rounded_rectangle(
        (x + 14, y + 20, x + width + 14 - 1, y + height + 20 - 1),
        radius=radius,
        fill=255,
    )
    shadow_mask = shadow_mask.filter(ImageFilter.GaussianBlur(28))
    shadow_mask = shadow_mask.point(lambda value: int(value * shadow_opacity))
    base = base.copy()
    base.paste((0, 0, 0), (0, 0), shadow_mask)

    # Portrait arrondi
    mask = _rounded_mask((width, height), radius)
    base.paste(portrait, (x, y), mask)

    # Cadre clair
    overlay = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rounded_rectangle(
        (x, y, x + width - 1, y + height - 1),
        radius=radius,
        outline=border_color + (255,),
        width=border_width,
    )
    return Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")


def build_collage(
    article_image: Path | None,
    visual_path: Path | None,
    out_path: Path,
    cfg: dict,
    palette: dict,
) -> Path | None:
    """Assemble la photo de l'article et le visuel IA en un fond 4:5 (sans texte)."""
    image_cfg = cfg.get("image", {})
    width = int(image_cfg.get("width", 1080))
    height = int(image_cfg.get("height", 1350))

    article_ok = bool(article_image and Path(article_image).exists())
    visual_ok = bool(visual_path and Path(visual_path).exists())
    if not article_ok and not visual_ok:
        return None

    collage: Image.Image | None = None
    mode = ""

    if article_ok and visual_ok:
        try:
            base = _cover(
                Path(article_image),
                width,
                height,
                centering=(0.34, 0.42),
                brightness=0.80,
                color=1.04,
                contrast=1.05,
            )
            panel_width = int(round(width * 0.575))
            panel_height = int(round(height * 0.60))
            x = width - 36 - panel_width
            y = 54
            portrait = _cover(
                Path(visual_path),
                panel_width,
                panel_height,
                centering=(0.5, 0.30),
                brightness=1.0,
                color=1.06,
                contrast=1.05,
            )
            collage = _paste_portrait(base, portrait, (x, y), radius=34)
            mode = "photo article + visuel IA"
        except Exception as exc:  # noqa: BLE001
            log.warning("Collage double image impossible (%s) : repli sur une seule image", exc)
            collage = None

    if collage is None and visual_ok:
        try:
            collage = _cover(
                Path(visual_path),
                width,
                height,
                centering=(0.5, 0.30),
                brightness=0.90,
                color=1.05,
                contrast=1.04,
            )
            mode = "visuel IA seul"
        except Exception as exc:  # noqa: BLE001
            log.warning("Visuel IA inutilisable pour le collage (%s)", exc)
            collage = None

    if collage is None and article_ok:
        try:
            collage = _cover(
                Path(article_image),
                width,
                height,
                centering=(0.5, 0.42),
                brightness=0.82,
                color=1.04,
                contrast=1.05,
            )
            mode = "photo article seule"
        except Exception as exc:  # noqa: BLE001
            log.warning("Photo d'article inutilisable pour le collage (%s)", exc)
            collage = None

    if collage is None:
        return None

    out_path.parent.mkdir(parents=True, exist_ok=True)
    collage.save(out_path, format="PNG", optimize=True)
    log.info("Collage généré (%s) : %s", mode, out_path)
    return out_path
