from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)


GRAPH = "https://graph.facebook.com"


def _resolve_page_token(page_id: str, token: str, api_version: str, timeout: int = 30) -> str:
    """Échange le jeton System User contre le jeton de Page (nécessaire pour /photos)."""
    try:
        response = requests.get(
            f"{GRAPH}/{api_version}/{page_id}",
            params={"fields": "access_token", "access_token": token},
            timeout=timeout,
        )
        if response.ok:
            page_token = (response.json() or {}).get("access_token")
            if page_token:
                log.info("Jeton de page résolu via /%s?fields=access_token", page_id)
                return str(page_token)

        response = requests.get(
            f"{GRAPH}/{api_version}/me/accounts",
            params={"fields": "id,access_token", "limit": 100, "access_token": token},
            timeout=timeout,
        )
        if response.ok:
            for account in (response.json() or {}).get("data", []):
                if str(account.get("id")) == str(page_id) and account.get("access_token"):
                    log.info("Jeton de page résolu via /me/accounts")
                    return str(account["access_token"])
    except requests.RequestException as exc:
        log.warning("Résolution du jeton de page impossible : %s", exc)
    return token


def publish_photo(image_path: Path | str, message: str, cfg: dict) -> str:
    page_id = os.getenv("FB_PAGE_ID", "").strip()
    token = os.getenv("FB_PAGE_TOKEN", "").strip()
    if not page_id or not token:
        raise RuntimeError("FB_PAGE_ID et FB_PAGE_TOKEN doivent être définis")

    api_version = cfg.get("facebook", {}).get("api_version", "v23.0")
    page_token = _resolve_page_token(page_id, token, api_version)
    url = f"{GRAPH}/{api_version}/{page_id}/photos"
    image_path = Path(image_path)

    last_error = "erreur inconnue"
    for attempt in range(1, 4):
        try:
            with open(image_path, "rb") as handle:
                response = requests.post(
                    url,
                    data={
                        "access_token": page_token,
                        "message": message,
                        "published": "true",
                    },
                    files={"source": (image_path.name, handle, "image/png")},
                    timeout=120,
                )
            if response.ok:
                payload = response.json()
                post_id = payload.get("post_id") or payload.get("id")
                if not post_id:
                    raise RuntimeError(f"Réponse Facebook inattendue : {payload}")
                return str(post_id)

            try:
                error = response.json().get("error", {})
                detail = error.get("message") or response.text[:300]
            except ValueError:
                detail = response.text[:300]
            last_error = f"HTTP {response.status_code} : {detail}"
            log.warning("Publication Facebook échouée (essai %d/3) : %s", attempt, last_error)
            if response.status_code < 500 and response.status_code != 429:
                break
        except requests.RequestException as exc:
            last_error = str(exc)
            log.warning("Publication Facebook échouée (essai %d/3) : %s", attempt, last_error)
        if attempt < 3:
            time.sleep(2 * attempt)

    raise RuntimeError(f"Échec de la publication Facebook : {last_error}")
