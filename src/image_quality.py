from __future__ import annotations

from PIL import Image, ImageStat


def is_nearly_black(
    image: Image.Image,
    mean_threshold: float = 18.0,
    dark_pixel_threshold: int = 12,
    dark_ratio_threshold: float = 0.95,
) -> bool:
    """Détecte une image quasiment noire (photo ratée ou emplacement vide)."""
    try:
        gray = image.convert("L").resize((64, 64), Image.Resampling.BILINEAR)
        mean = float(ImageStat.Stat(gray).mean[0])
        histogram = gray.histogram()
        total = sum(histogram)
        dark_ratio = sum(histogram[:dark_pixel_threshold]) / float(total) if total else 1.0
        return mean < mean_threshold or dark_ratio > dark_ratio_threshold
    except Exception:  # noqa: BLE001
        return True
