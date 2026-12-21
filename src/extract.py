from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from .sources import SourceItem

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


@dataclass
class ArticleData:
    title: str = ""
    text: str = ""
    image_url: str = ""
    site: str = ""


def _meta_image(soup: BeautifulSoup, base_url: str) -> str:
    candidates: list[str] = []
    for attrs in (
        {"property": "og:image"},
        {"name": "og:image"},
        {"name": "twitter:image"},
        {"property": "twitter:image"},
        {"name": "twitter:image:src"},
    ):
        for tag in soup.find_all("meta", attrs=attrs):
            content = str(tag.get("content") or "").strip()
            if content:
                candidates.append(content)
    for link in soup.find_all("link", attrs={"rel": "image_src"}):
        href = str(link.get("href") or "").strip()
        if href:
            candidates.append(href)

    for candidate in candidates:
        if candidate.startswith("//"):
            candidate = "https:" + candidate
        absolute = urljoin(base_url, candidate)
        if absolute.startswith("http"):
            return absolute
    return ""


def fetch_article(url: str, timeout: int = 25, max_chars: int = 8000) -> ArticleData:
    """Récupère le texte utile et l'image principale (og:image) d'un article."""
    try:
        response = requests.get(
            url,
            timeout=timeout,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.6"},
        )
        response.raise_for_status()
        if "html" not in response.headers.get("content-type", "").lower():
            return ArticleData()

        soup = BeautifulSoup(response.text, "html.parser")
        image_url = _meta_image(soup, response.url or url)
        title = ""
        title_tag = soup.find("meta", attrs={"property": "og:title"}) or soup.title
        if title_tag is not None:
            title = " ".join(str(title_tag.get("content") or title_tag.get_text(" ", strip=True)).split())
        site = urlsplit(response.url or url).netloc.lower()

        for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg", "figure"]):
            tag.decompose()

        container = soup.find("article") or soup.find("main") or soup
        paragraphs = [
            paragraph.get_text(" ", strip=True)
            for paragraph in container.find_all("p")
        ]
        body = "\n".join(text for text in paragraphs if len(text) >= 35)
        if len(body) < 150:
            meta = soup.find("meta", attrs={"name": "description"}) or soup.find(
                "meta", attrs={"property": "og:description"}
            )
            if meta and meta.get("content"):
                body = str(meta["content"]).strip() + "\n" + body

        return ArticleData(title=title, text=body[:max_chars], image_url=image_url, site=site)
    except Exception as exc:  # noqa: BLE001 - un article inaccessible ne doit pas bloquer
        log.info("Article non récupéré (%s) : %s", url, exc)
        return ArticleData()


def fetch_image_bytes(url: str, timeout: int = 30, max_bytes: int = 10_000_000) -> tuple[bytes, str] | None:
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
        log.info("Image non téléchargée (%s) : %s", url, exc)
        return None


def build_material(item: SourceItem, article: ArticleData) -> str:
    parts: list[str] = []
    if article.text or article.title:
        parts.append(f"[Titre] {article.title or item.title}")
    if item.summary:
        parts.append(f"[Résumé RSS] {item.summary}")
    if article.text:
        parts.append(f"[Article]\n{article.text}")
    if not parts:
        parts.append(item.title)
    material = "\n\n".join(parts).strip()
    return material[:14000]
