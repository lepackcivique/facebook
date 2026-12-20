from __future__ import annotations

import io
import logging
import random
from pathlib import Path
from urllib.parse import quote

import requests
from PIL import Image, ImageOps

log = logging.getLogger(__name__)

NO_TEXT_SUFFIX = (
    "vertical 4:5 portrait composition, photorealistic editorial illustration, high detail, "
    "natural lighting, no text, no letters, no words, no caption, no logo, no watermark, no UI"
)


def build_prompt(scene_prompt: str) -> str:
    base = " ".join((scene_prompt or "abstract editorial background evoking international news").split())
    if "no text" not in base.lower():
        base = f"{base}. {NO_TEXT_SUFFIX}"
    return base


def _fit_image(data: bytes, width: int, height: int, out_path: Path) -> Path:
    image = Image.open(io.BytesIO(data)).convert("RGB")
    # Retire une fine bande en bas (filigrane eventuel du generateur gratuit).
    crop_height = int(image.height * 0.96)
    if crop_height > 0:
        image = image.crop((0, 0, image.width, crop_height))
    image = ImageOps.fit(
        image,
        (width, height),
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.42),
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(out_path, format="PNG", optimize=True)
    return out_path


def _pollinations(prompt: str, width: int, height: int, timeout: int = 120) -> bytes | None:
    url = "https://image.pollinations.ai/prompt/" + quote(prompt, safe="")
    params = {
        "width": width,
        "height": height,
        "seed": random.randint(1, 2_147_483_647),
        "nologo": "true",
        "model": "flux",
    }
    try:
        response = requests.get(
            url,
            params=params,
            timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        response.raise_for_status()
        content = response.content
        content_type = response.headers.get("content-type", "").lower()
        if content_type.startswith("image/") or content[:8].startswith(b"\x89PNG") or content[:3] == b"\xff\xd8\xff":
            return content
        log.warning("Pollinations : réponse non image (%s)", content_type)
    except Exception as exc:  # noqa: BLE001
        log.warning("Pollinations indisponible : %s", exc)
    return None


def generate_background(ai_client, scene_prompt: str, cfg: dict, out_dir: Path, stamp: str) -> Path | None:
    width = int(cfg.get("image", {}).get("width", 1080))
    height = int(cfg.get("image", {}).get("height", 1350))
    prompt = build_prompt(scene_prompt)
    out_path = out_dir / f"bg_{stamp}.png"

    data: bytes | None = None
    if ai_client is not None:
        data = ai_client.generate_image(prompt)
    if not data and cfg.get("image", {}).get("background_fallback", "pollinations") == "pollinations":
        data = _pollinations(prompt, width, height)
        if data:
            log.info("Fond généré via Pollinations (fallback)")

    if not data:
        log.warning("Aucun fond généré : la carte utilisera le dégradé de secours")
        return None

    try:
        path = _fit_image(data, width, height, out_path)
        log.info("Fond généré : %s", path)
        return path
    except Exception as exc:  # noqa: BLE001
        log.warning("Image de fond illisible (%s) : fallback dégradé", exc)
        return None
