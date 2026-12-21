from __future__ import annotations

import base64
import io
import logging
import os
import random
import re
import time
from pathlib import Path
from urllib.parse import quote

import requests
from PIL import Image, ImageEnhance, ImageOps

log = logging.getLogger(__name__)

PALETTE_LOOKS = {
    "classique": "deep navy blue, bright red, white and golden yellow",
    "ocean": "deep ocean blue, turquoise, white and coral red",
    "emeraude": "deep forest green, emerald, white and warm gold",
    "ambre": "deep brown-black, amber orange, cream white and crimson",
    "pourpre": "deep purple, royal magenta, white and gold",
}

NO_TEXT_RULES = (
    "STRICT RULES: absolutely no text, no letters, no words, no digits, no numbers, no captions, "
    "no readable signs, no licence plates, no book covers with titles, no logos, no brand marks, "
    "no emblems with writing, no watermarks, no UI. Any document must be blank with no writing; "
    "any coin, banknote, sign or screen must carry no numbers or letters. Do not draw typographic elements."
)

RATE_LIMIT_RE = re.compile(r"retry after[^0-9]*(\d+)\s*s", re.IGNORECASE)


def build_visual_prompt(facts: dict, cfg: dict) -> str:
    palette_key = str(facts.get("palette") or cfg.get("palette_default") or "classique").lower()
    look = PALETTE_LOOKS.get(palette_key, PALETTE_LOOKS["classique"])

    subject = " ".join(str(facts.get("visual_subject") or facts.get("topic") or "").split())
    if not subject:
        subject = "a strong visual subject illustrating a current French news story"

    raw_elements = facts.get("visual_elements") or []
    if isinstance(raw_elements, str):
        raw_elements = [raw_elements]
    elements = []
    for item in raw_elements if isinstance(raw_elements, list) else []:
        cleaned = " ".join(str(item).split())
        if cleaned:
            elements.append(cleaned)

    mood = " ".join(str(facts.get("mood") or "").split()) or "tense, dramatic, high contrast"

    prompt = (
        "Premium photorealistic editorial news portrait/illustration for a news collage. "
        f"MAIN SUBJECT (single, iconic, centered): {subject}. "
        "COMPOSITION: clean and minimal — one strong main subject against a simple dark, uncluttered studio or neutral background; "
        "head-and-shoulders or medium shot, dramatic cinematic rim lighting, deep rich colors, strong contrast, sharp focus, "
        "realistic anatomy, natural skin texture, realistic hands, 50mm photojournalism, ultra-detailed, vertical 4:5 composition. "
        f"COLOR PALETTE: {look}. "
        "DO NOT INCLUDE microphones, podiums, nameplates, banners, signs, papers, documents, books, screens, banknotes, licence plates, "
        "flags with writing, logos or any object that could carry writing or numbers. "
        + NO_TEXT_RULES
    )
    return prompt[:2048]


def _prepare_ai_image(data: bytes, strip_bottom: bool = False) -> Image.Image:
    image = Image.open(io.BytesIO(data)).convert("RGB")
    if strip_bottom:
        crop_height = int(image.height * 0.96)
        if crop_height > 0:
            image = image.crop((0, 0, image.width, crop_height))
    image = ImageEnhance.Color(image).enhance(1.08)
    image = ImageEnhance.Contrast(image).enhance(1.04)
    image = ImageEnhance.Sharpness(image).enhance(1.12)
    return image


def _cloudflare_flux(prompt: str, cfg: dict, timeout: int = 90) -> bytes | None:
    account = os.getenv("CF_ACCOUNT_ID", "").strip()
    token = os.getenv("CF_API_TOKEN", "").strip()
    if not account or not token:
        log.warning("Cloudflare Workers AI non configuré (CF_ACCOUNT_ID / CF_API_TOKEN manquants)")
        return None

    image_cfg = cfg.get("image", {})
    model = str(image_cfg.get("cloudflare_model", "@cf/black-forest-labs/flux-1-schnell"))
    steps = max(1, min(8, int(image_cfg.get("cloudflare_steps", 4))))
    url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}"
    body = {
        "prompt": prompt[:2048],
        "steps": steps,
    }
    try:
        response = requests.post(
            url,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json=body,
            timeout=timeout,
        )
        if response.status_code != 200:
            log.warning("Cloudflare FLUX HTTP %s : %s", response.status_code, response.text[:220])
            return None
        payload = response.json()
        encoded = (payload.get("result") or {}).get("image")
        if not encoded:
            log.warning("Cloudflare FLUX : réponse sans image (%s)", str(payload)[:220])
            return None
        data = base64.b64decode(encoded)
        Image.open(io.BytesIO(data)).verify()
        return data
    except Exception as exc:  # noqa: BLE001
        log.warning("Cloudflare FLUX indisponible : %s", exc)
        return None


def _pollinations(prompt: str, width: int, height: int, model: str = "flux", timeout: int = 150) -> bytes | None:
    url = "https://image.pollinations.ai/prompt/" + quote(prompt, safe="")
    for attempt in range(1, 4):
        params = {
            "width": width,
            "height": height,
            "seed": random.randint(1, 2_147_483_647),
            "nologo": "true",
            "model": model,
        }
        try:
            response = requests.get(
                url,
                params=params,
                timeout=timeout,
                headers={"User-Agent": "Mozilla/5.0"},
            )
            if response.status_code in (402, 429):
                match = RATE_LIMIT_RE.search(response.text or "")
                wait = max(48, min(int(match.group(1)) + 6, 85)) if match else 48
                if attempt < 3:
                    log.info("Pollinations : limite gratuite atteinte, attente de %ds (essai %d/3)", wait, attempt)
                    time.sleep(wait)
                    continue
                log.warning("Pollinations : limite gratuite toujours atteinte")
                return None
            response.raise_for_status()
            content = response.content
            content_type = response.headers.get("content-type", "").lower()
            if content_type.startswith("image/") or content[:8].startswith(b"\x89PNG") or content[:3] == b"\xff\xd8\xff":
                return content
            log.warning("Pollinations : réponse non image (%s)", content_type)
            return None
        except Exception as exc:  # noqa: BLE001
            log.warning("Pollinations indisponible (essai %d/3) : %s", attempt, exc)
            if attempt < 3:
                time.sleep(4)
    return None


def generate_visual(
    ai_client,
    facts: dict,
    cfg: dict,
    out_dir: Path,
    stamp: str,
    variant: int = 0,
) -> Path | None:
    """Génère le visuel IA (portrait/scène, sans texte) destiné au collage."""
    image_cfg = cfg.get("image", {})
    provider = str(image_cfg.get("provider", "cloudflare")).lower()
    tries = max(1, int(image_cfg.get("max_ai_tries", 2)))
    check_text = bool(image_cfg.get("check_ai_text", True))
    pollinations_model = str(image_cfg.get("pollinations_model", "flux"))
    prompt = build_visual_prompt(facts, cfg)
    if variant > 0:
        prompt = prompt.replace(
            "Premium photorealistic editorial news portrait/illustration for a news collage. ",
            "Premium photorealistic editorial news illustration for a news collage, alternative framing, angle and composition. ",
        )
    subject = str(facts.get("visual_subject") or facts.get("topic") or "")
    raw_elements = facts.get("visual_elements") or []
    if isinstance(raw_elements, str):
        raw_elements = [raw_elements]
    elements = [str(item) for item in raw_elements] if isinstance(raw_elements, list) else []

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / (f"ai_{stamp}.jpg" if variant <= 0 else f"ai_{stamp}_{variant + 1}.jpg")

    for attempt in range(1, tries + 1):
        data: bytes | None = None
        source = ""
        if provider == "cloudflare":
            data = _cloudflare_flux(prompt, cfg)
            source = "Cloudflare FLUX"
        if not data and image_cfg.get("pollinations_fallback", True):
            data = _pollinations(prompt, 1024, 1280, model=pollinations_model)
            source = "Pollinations (secours)"
        if not data:
            log.warning("Visuel IA : aucune image reçue (essai %d/%d)", attempt, tries)
            continue

        try:
            image = _prepare_ai_image(data, strip_bottom=source.startswith("Pollinations"))
        except Exception as exc:  # noqa: BLE001
            log.warning("Visuel IA illisible (%s) — essai suivant", exc)
            continue

        report: dict = {
            "contains_text_or_logo": False,
            "visual_quality": 6,
            "subject_match": 6,
            "composition": 6,
            "notes": "QA désactivé",
        }
        if check_text and ai_client is not None:
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=90)
            try:
                report = ai_client.background_report(
                    buffer.getvalue(),
                    "image/jpeg",
                    subject=subject,
                    elements=[],
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("Contrôle du visuel IA impossible (%s) : visuel accepté", exc)

        log.info(
            "Visuel IA %s (essai %d/%d) : texte/logo=%s | qualité=%s | sujet=%s | composition=%s",
            source,
            attempt,
            tries,
            report.get("contains_text_or_logo"),
            report.get("visual_quality"),
            report.get("subject_match"),
            report.get("composition"),
        )
        if report.get("contains_text_or_logo"):
            log.info("Visuel IA rejeté (texte, chiffres ou logo détecté) — nouvel essai (%s)", report.get("notes", ""))
            continue

        image.save(out_path, format="JPEG", quality=92, optimize=True)
        log.info("Visuel IA retenu (%s) : %s", source, out_path)
        return out_path

    log.warning("Aucun visuel IA valide après %d essai(s) : collage sans visuel IA", tries)
    return None
