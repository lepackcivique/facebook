from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

from google import genai
from google.genai import types

log = logging.getLogger(__name__)

ARABIC_RE = re.compile(r"[\u0600-\u06FF]")

FACTS_SYSTEM = """Tu es le chef d'édition d'une page d'actualité (Ghorba Life Info).
À partir du matériau fourni (post Facebook et éventuel article lié), tu prépares une fiche factuelle destinée à un rédacteur arabophone.

Règles :
- Ne recopie aucune phrase du matériau : reformule en notes télégraphiques.
- Ne garde que les faits vérifiables et utiles : qui, quoi, quand, où, chiffres, causes, conséquences, contexte.
- Ignore les éléments promotionnels, les appels à l'action, les liens et les commentaires.
- Si le matériau contient moins de deux faits solides exploitables, mets newsworthy à false.
- scene_prompt : description EN ANGLAIS d'une image éditoriale verticale illustrant le sujet (photorealistic editorial illustration), sans aucun texte, lettre, logo ou filigrane.

Réponds STRICTEMENT en JSON :
{"newsworthy": true, "category": "...", "topic": "...", "facts": ["...", "..."], "key_numbers": ["..."], "context": "...", "scene_prompt": "..."}"""

ARTICLE_SYSTEM = """Tu es rédacteur en chef d'une page Facebook d'information (Ghorba Life Info) destinée à un public arabophone.

À partir de la fiche factuelle (JSON) uniquement, rédige un article d'actualité ORIGINAL en arabe standard moderne (فصحى) :
- title : titre accrocheur de 7 à 14 mots, sans point final, sans guillemets, sans emoji.
- body : entre 150 et 250 mots, structure journalistique (accroche, développement, contexte), 2 à 4 paragraphes séparés par \n\n. N'invente aucun fait ni chiffre absent de la fiche. Aucune mention de source, aucun lien, aucune URL, aucun appel à s'abonner.
- hashtags : 3 à 5 hashtags arabes pertinents, chacun commençant par #, sans espace.

Réponds STRICTEMENT en JSON :
{"title": "...", "body": "...", "hashtags": ["#..."]}"""

VISION_PROMPT = """Décris factuellement cette image et transcris intégralement le texte visible (citation exacte). Donne les éléments informatifs utiles pour rédiger une brève : lieux, personnes publiques, objets, contexte. Réponds en français, sans commentaire inutile."""


class AIError(RuntimeError):
    pass


def _parse_json(text: str) -> dict:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            raise AIError("Réponse IA non JSON") from None
        data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise AIError("Réponse IA JSON inattendue")
    return data


def _arabic_chars(text: str) -> int:
    return len(ARABIC_RE.findall(text or ""))


def _first_image_bytes(response: Any) -> bytes | None:
    candidates = getattr(response, "candidates", None) or []
    for candidate in candidates:
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            inline = getattr(part, "inline_data", None)
            if inline is None:
                continue
            data = getattr(inline, "data", None)
            mime = (getattr(inline, "mime_type", "") or "").lower()
            if isinstance(data, (bytes, bytearray)) and (not mime or mime.startswith("image/")):
                return bytes(data)
    return None


class AIClient:
    def __init__(self, cfg: dict):
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise AIError("GEMINI_API_KEY manquant")
        self.client = genai.Client(api_key=api_key)
        self.text_models = list(cfg.get("ai", {}).get("text_models") or ["gemini-2.5-flash"])
        self.image_models = list(cfg.get("ai", {}).get("image_models") or [])
        self.article_min_words = int(cfg.get("ai", {}).get("article_min_words", 150))
        self.article_max_words = int(cfg.get("ai", {}).get("article_max_words", 250))

    def _generate_text(self, system: str, prompt: str, json_mode: bool = True, temperature: float = 0.7) -> str:
        errors: list[str] = []
        for model in self.text_models:
            try:
                kwargs: dict[str, Any] = {
                    "system_instruction": system,
                    "temperature": temperature,
                    "max_output_tokens": 8192,
                }
                if json_mode:
                    kwargs["response_mime_type"] = "application/json"
                response = self.client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(**kwargs),
                )
                text = (getattr(response, "text", None) or "").strip()
                if text:
                    return text
                errors.append(f"{model} : réponse vide")
            except Exception as exc:  # noqa: BLE001 - on essaie le modèle suivant
                errors.append(f"{model} : {exc}")
                log.warning("Échec Gemini texte (%s) : %s", model, exc)
        raise AIError("Échec des modèles texte : " + " | ".join(errors))

    def make_facts(self, material: str) -> dict:
        prompt = "Matériau source :\n<<<\n" + material[:14000] + "\n>>>"
        last_error = "fiche vide"
        for attempt in range(1, 3):
            raw = self._generate_text(FACTS_SYSTEM, prompt, temperature=0.4)
            try:
                data = _parse_json(raw)
            except (AIError, json.JSONDecodeError) as exc:
                last_error = str(exc)
                log.warning("Fiche de faits illisible (essai %d/2) : %s", attempt, exc)
                continue
            raw_facts = data.get("facts") or []
            if isinstance(raw_facts, str):
                raw_facts = [raw_facts]
            facts = (
                [str(item).strip() for item in raw_facts if str(item).strip()]
                if isinstance(raw_facts, list)
                else []
            )
            data["facts"] = facts
            data["newsworthy"] = bool(data.get("newsworthy", True))
            if not data["newsworthy"] or facts:
                return data
            last_error = "aucun fait extrait"
        raise AIError(f"Fiche de faits invalide : {last_error}")

    def _validate_article(self, data: dict) -> dict:
        title = " ".join(str(data.get("title", "")).split()).strip(' "\'«»“”')
        body = re.sub(r"\n{3,}", "\n\n", str(data.get("body", "")).strip())
        hashtags = data.get("hashtags") or []

        if not title:
            raise ValueError("titre manquant")
        title_words = len(title.split())
        if not (5 <= title_words <= 16):
            raise ValueError(f"titre de {title_words} mots (attendu 5–16)")

        body_words = len(body.split())
        if not (self.article_min_words <= body_words <= self.article_max_words):
            raise ValueError(
                f"corps de {body_words} mots (attendu {self.article_min_words}–{self.article_max_words})"
            )
        if _arabic_chars(title) < 10 or _arabic_chars(body) < 80:
            raise ValueError("texte non arabe")
        lowered = (title + "\n" + body).lower()
        if "http" in lowered or "www." in lowered:
            raise ValueError("URL interdite dans l'article")

        clean_tags: list[str] = []
        for tag in hashtags if isinstance(hashtags, list) else []:
            candidate = str(tag).strip().replace(" ", "_")
            if not candidate:
                continue
            if not candidate.startswith("#"):
                candidate = "#" + candidate
            if _arabic_chars(candidate) < 2:
                continue
            if candidate not in clean_tags:
                clean_tags.append(candidate)
        clean_tags = clean_tags[:5] or ["#أخبار"]

        return {"title": title, "body": body, "hashtags": clean_tags}

    def write_article(self, facts: dict) -> dict:
        prompt = "Fiche factuelle (JSON) :\n" + json.dumps(facts, ensure_ascii=False, indent=2)
        errors: list[str] = []
        for attempt in range(1, 4):
            raw = self._generate_text(ARTICLE_SYSTEM, prompt, temperature=0.85)
            try:
                data = _parse_json(raw)
                return self._validate_article(data)
            except (AIError, ValueError, json.JSONDecodeError) as exc:
                errors.append(str(exc))
                log.warning("Article arabe invalide (essai %d/3) : %s", attempt, exc)
        raise AIError("Article arabe invalide après 3 essais : " + "; ".join(errors))

    def describe_image(self, image_bytes: bytes, mime_type: str = "image/jpeg") -> str:
        part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type or "image/jpeg")
        for model in self.text_models:
            try:
                response = self.client.models.generate_content(
                    model=model,
                    contents=[part, VISION_PROMPT],
                    config=types.GenerateContentConfig(temperature=0.2, max_output_tokens=2048),
                )
                text = (getattr(response, "text", None) or "").strip()
                if text:
                    return text
            except Exception as exc:  # noqa: BLE001
                log.warning("Échec Gemini Vision (%s) : %s", model, exc)
        return ""

    def generate_image(self, prompt: str) -> bytes | None:
        errors: list[str] = []
        for model in self.image_models:
            try:
                response = self.client.models.generate_content(model=model, contents=prompt)
                data = _first_image_bytes(response)
                if data:
                    return data
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{model} : {exc}")
                log.warning("Échec Gemini Image (%s) : %s", model, exc)
                continue

            try:
                config_kwargs: dict[str, Any] = {"response_modalities": ["IMAGE"]}
                if hasattr(types, "ImageConfig"):
                    try:
                        config_kwargs["image_config"] = types.ImageConfig(aspect_ratio="4:5")
                    except Exception:  # noqa: BLE001
                        pass
                response = self.client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(**config_kwargs),
                )
                data = _first_image_bytes(response)
                if data:
                    return data
                errors.append(f"{model} : aucune image dans la réponse")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{model} (config image) : {exc}")
                log.warning("Échec Gemini Image config (%s) : %s", model, exc)
        if errors:
            log.warning("Génération d'image Gemini impossible : %s", " | ".join(errors))
        return None
