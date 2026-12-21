from __future__ import annotations

import io
import logging
import random
import re
import time
from pathlib import Path
from urllib.parse import quote

import requests
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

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
    "no emblems with writing, no watermarks, no UI elements. Any document must be blank with no writing; "
    "any coin, banknote, sign or screen must carry no numbers or letters. Do not draw typographic elements."
)

RATE_LIMIT_RE = re.compile(r"retry after[^0-9]*(\d+)\s*s", re.IGNORECASE)


def build_prompt(facts: dict, cfg: dict) -> str:
    palette_key = str(facts.get("palette") or cfg.get("palette_default") or "classique").lower()
    look = PALETTE_LOOKS.get(palette_key, PALETTE_LOOKS["classique"])

    subject = " ".join(str(facts.get("visual_subject") or facts.get("topic") or "").split())
    if not subject:
        subject = "the key person, place or object of a current French news story"

    raw_elements = facts.get("visual_elements") or []
    if isinstance(raw_elements, str):
        raw_elements = [raw_elements]
    elements = []
    for item in raw_elements if isinstance(raw_elements, list) else []:
        cleaned = " ".join(str(item).split())
        if cleaned:
            elements.append(cleaned)
    elements_text = "; ".join(elements[:6]) or (
        "French tricolor flag, official French building facade, blank official document, plain gold coins"
    )

    mood = " ".join(str(facts.get("mood") or "").split()) or "tense, dramatic, high contrast"

    return (
        "Premium photorealistic editorial news photograph (photojournalism), with symbolic elements naturally arranged around the subject. "
        f"MAIN SUBJECT, in the foreground, centered horizontally and placed in the middle-lower part of the frame "
        f"(head around the center of the image): {subject}. "
        f"CONTEXTUAL ELEMENTS, naturally integrated behind and around the subject: {elements_text}. "
        f"VISUAL STYLE: {mood}, dramatic cinematic lighting, deep rich colors, strong contrast, realistic anatomy, "
        "natural skin texture, realistic hands, sharp focus, 50mm photojournalism, ultra-detailed, "
        "vertical 4:5 composition (1080x1350). "
        f"COLOR PALETTE: {look}. "
        "COMPOSITION: the top quarter of the frame is dark, empty and uncluttered; the main subject stays clearly "
        "visible in the central band; do not draw frames or borders. "
        + NO_TEXT_RULES
    )


def _prepare_image(data: bytes, width: int, height: int) -> Image.Image:
    image = Image.open(io.BytesIO(data)).convert("RGB")
    # Retire une fine bande en bas (filigrane éventuel du générateur gratuit).
    crop_height = int(image.height * 0.96)
    if crop_height > 0:
        image = image.crop((0, 0, image.width, crop_height))
    image = ImageOps.fit(
        image,
        (width, height),
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.42),
    )
    # Léger étalonnage pour compenser l'upscale du générateur gratuit.
    image = ImageEnhance.Color(image).enhance(1.12)
    image = ImageEnhance.Contrast(image).enhance(1.06)
    image = ImageEnhance.Sharpness(image).enhance(1.25)
    image = image.filter(ImageFilter.UnsharpMask(radius=2, percent=110, threshold=3))
    return image


def _pollinations(
    prompt: str,
    width: int,
    height: int,
    model: str = "flux",
    timeout: int = 150,
) -> bytes | None:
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


def generate_background(ai_client, facts: dict, cfg: dict, out_dir: Path, stamp: str) -> Path | None:
    width = int(cfg.get("image", {}).get("width", 1080))
    height = int(cfg.get("image", {}).get("height", 1350))
    candidates = max(1, int(cfg.get("image", {}).get("background_candidates", 3)))
    check_text = bool(cfg.get("image", {}).get("check_background_text", True))
    fallback = cfg.get("image", {}).get("background_fallback", "pollinations")
    pollinations_model = str(cfg.get("image", {}).get("pollinations_model", "flux"))
    subject = str(facts.get("visual_subject") or facts.get("topic") or "")
    raw_elements = facts.get("visual_elements") or []
    if isinstance(raw_elements, str):
        raw_elements = [raw_elements]
    elements = [str(item) for item in raw_elements] if isinstance(raw_elements, list) else []
    prompt = build_prompt(facts, cfg)
    out_path = out_dir / f"bg_{stamp}.png"

    best_image: Image.Image | None = None
    best_score = -1.0
    best_report: dict = {}

    for candidate in range(1, candidates + 1):
        data: bytes | None = None
        source = ""
        if ai_client is not None and getattr(ai_client, "image_models", None):
            data = ai_client.generate_image(prompt)
            source = "Gemini Image"
        if not data and fallback == "pollinations":
            data = _pollinations(prompt, width, height, model=pollinations_model)
            source = "Pollinations"
        if not data:
            log.warning("Aucun fond reçu (candidat %d/%d)", candidate, candidates)
            continue

        try:
            image = _prepare_image(data, width, height)
        except Exception as exc:  # noqa: BLE001
            log.warning("Image de fond illisible (%s) — candidat suivant", exc)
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
            image.save(buffer, format="JPEG", quality=88)
            try:
                report = ai_client.background_report(
                    buffer.getvalue(),
                    "image/jpeg",
                    subject=subject,
                    elements=elements,
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("Contrôle du fond impossible (%s) : évaluation neutre", exc)

        log.info(
            "Candidat fond %d/%d (%s) : texte/logo=%s | qualité=%s | sujet=%s | composition=%s",
            candidate,
            candidates,
            source,
            report.get("contains_text_or_logo"),
            report.get("visual_quality"),
            report.get("subject_match"),
            report.get("composition"),
        )
        if report.get("contains_text_or_logo"):
            log.info("Candidat rejeté : texte, chiffres ou logo détecté (%s)", report.get("notes", ""))
            continue

        score = (
            float(report.get("visual_quality", 6)) * 1.5
            + float(report.get("subject_match", 6))
            + float(report.get("composition", 6))
        )
        if score > best_score:
            best_score = score
            best_image = image
            best_report = report
        if (
            float(report.get("visual_quality", 0)) >= 9
            and float(report.get("subject_match", 0)) >= 8
            and float(report.get("composition", 0)) >= 8
        ):
            log.info("Candidat excellent (score %.1f) : fin de la recherche", score)
            break

    if best_image is None:
        log.warning("Aucun fond valide (%d candidat(s)) : la carte utilisera le dégradé de secours", candidates)
        return None

    best_image.save(out_path, format="PNG", optimize=True)
    log.info(
        "Fond retenu : %s (score %.1f | qualité=%s | sujet=%s | composition=%s | %s)",
        out_path,
        best_score,
        best_report.get("visual_quality"),
        best_report.get("subject_match"),
        best_report.get("composition"),
        best_report.get("notes", ""),
    )
    return out_path
