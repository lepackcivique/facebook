from __future__ import annotations

import logging
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from .rsshub import RawPost

log = logging.getLogger(__name__)

BLOCKED_HOSTS = (
    "facebook.com",
    "fb.com",
    "fb.watch",
    "messenger.com",
    "youtube.com",
    "youtu.be",
    "instagram.com",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "threads.com",
    "threads.net",
    "google.com",
    "google.fr",
    "doubleclick.net",
    "goo.gl",
    "bit.ly",
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


def _is_article_candidate(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    return not any(host == blocked or host.endswith("." + blocked) for blocked in BLOCKED_HOSTS)


def fetch_article_text(url: str, max_chars: int = 6000, timeout: int = 25) -> str:
    try:
        response = requests.get(
            url,
            timeout=timeout,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.6"},
        )
        response.raise_for_status()
        if "html" not in response.headers.get("content-type", "").lower():
            return ""
        soup = BeautifulSoup(response.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg"]):
            tag.decompose()

        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        paragraphs = [
            paragraph.get_text(" ", strip=True)
            for paragraph in soup.find_all("p")
        ]
        body = "\n".join(text for text in paragraphs if len(text) >= 40)

        if len(body) < 150:
            meta = soup.find("meta", attrs={"name": "description"}) or soup.find(
                "meta", attrs={"property": "og:description"}
            )
            if meta and meta.get("content"):
                body = str(meta["content"]).strip() + "\n" + body

        combined = (title + "\n" + body).strip()
        return combined[:max_chars]
    except Exception as exc:  # noqa: BLE001 - un article lié inaccessible ne doit pas bloquer
        log.info("Article lié non récupéré (%s) : %s", url, exc)
        return ""


def fetch_image_bytes(url: str, timeout: int = 30, max_bytes: int = 8_000_000) -> tuple[bytes, str] | None:
    try:
        response = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        content = response.content
        if not content or len(content) > max_bytes:
            return None
        if not content_type.startswith("image/") and not content.startswith(b"\xff\xd8") and not content.startswith(b"\x89PNG"):
            return None
        if not content_type.startswith("image/"):
            content_type = "image/jpeg"
        return content, content_type
    except Exception as exc:  # noqa: BLE001
        log.info("Image source non téléchargée : %s", exc)
        return None


def collect_material(post: RawPost, max_links: int = 2) -> str:
    parts: list[str] = []
    text = (post.text or "").strip()
    if text:
        parts.append(text)
    elif post.title:
        parts.append(post.title)

    fetched = 0
    for link in post.links:
        if fetched >= max_links:
            break
        if not _is_article_candidate(link):
            continue
        fetched += 1
        article = fetch_article_text(link)
        if article:
            parts.append(f"[Article lié]\n{article}")

    return "\n\n".join(parts).strip()
