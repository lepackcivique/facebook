from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)


def publish_photo(image_path: Path | str, message: str, cfg: dict) -> str:
    page_id = os.getenv("FB_PAGE_ID", "").strip()
    token = os.getenv("FB_PAGE_TOKEN", "").strip()
    if not page_id or not token:
        raise RuntimeError("FB_PAGE_ID et FB_PAGE_TOKEN doivent être définis")

    api_version = cfg.get("facebook", {}).get("api_version", "v23.0")
    url = f"https://graph.facebook.com/{api_version}/{page_id}/photos"
    image_path = Path(image_path)

    last_error = "erreur inconnue"
    for attempt in range(1, 4):
        try:
            with open(image_path, "rb") as handle:
                response = requests.post(
                    url,
                    data={
                        "access_token": token,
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
