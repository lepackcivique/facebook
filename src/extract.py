from __future__ import annotations

import logging
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from .sources import SourceItem

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BROWSER_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.7",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}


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


def _parse_article_html(html_text: str, base_url: str, max_chars: int = 8000) -> ArticleData:
    soup = BeautifulSoup(html_text, "html.parser")
    image_url = _meta_image(soup, base_url)

    title = ""
    title_tag = soup.find("meta", attrs={"property": "og:title"}) or soup.title
    if title_tag is not None:
        title = " ".join(str(title_tag.get("content") or title_tag.get_text(" ", strip=True)).split())
    site = urlsplit(base_url).netloc.lower()

    for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg", "figure"]):
        tag.decompose()

    container = soup.find("article") or soup.find("main") or soup
    boilerplate = (
        "pour afficher ce contenu youtube",
        "extension de votre navigateur",
        "cookies de mesure",
        "abonnez-vous",
        "inscrivez-vous",
        "recevez l'essentiel",
    )
    paragraphs = [
        paragraph.get_text(" ", strip=True)
        for paragraph in container.find_all("p")
    ]
    body = "\n".join(
        text
        for text in paragraphs
        if len(text) >= 35 and not any(snippet in text.lower() for snippet in boilerplate)
    )
    if len(body) < 150:
        meta = soup.find("meta", attrs={"name": "description"}) or soup.find(
            "meta", attrs={"property": "og:description"}
        )
        if meta and meta.get("content"):
            body = str(meta["content"]).strip() + "\n" + body

    return ArticleData(title=title, text=body[:max_chars], image_url=image_url, site=site)


def _fetch_html_with_browser(url: str, timeout_ms: int = 28000) -> tuple[str, str] | None:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
            try:
                page = browser.new_page(user_agent=USER_AGENT, locale="fr-FR")
                response = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                if response is not None and response.status >= 400:
                    log.info("Navigateur : HTTP %s pour %s", response.status, url[:100])
                    return None
                try:
                    page.wait_for_load_state("networkidle", timeout=4000)
                except Exception:  # noqa: BLE001
                    pass
                page.wait_for_timeout(400)
                return page.content(), page.url or url
            finally:
                browser.close()
    except Exception as exc:  # noqa: BLE001
        log.info("Navigateur indisponible pour %s : %s", url[:100], exc)
        return None


def fetch_article(url: str, timeout: int = 25, max_chars: int = 8000) -> ArticleData:
    """Récupère le texte utile et l'image principale (og:image) d'un article."""
    try:
        response = requests.get(
            url,
            timeout=timeout,
            headers=BROWSER_HEADERS,
        )
        response.raise_for_status()
        if "html" not in response.headers.get("content-type", "").lower():
            return ArticleData()
        return _parse_article_html(response.text, response.url or url, max_chars=max_chars)
    except requests.HTTPError as exc:
        log.info("Article refusé en HTTP (%s) : %s — tentative navigateur", exc.response.status_code if exc.response is not None else "?", url[:100])
    except Exception as exc:  # noqa: BLE001
        log.info("Article non récupéré par requête (%s) : tentative navigateur sur %s", exc, url[:100])

    fetched = _fetch_html_with_browser(url)
    if fetched:
        html_text, final_url = fetched
        return _parse_article_html(html_text, final_url, max_chars=max_chars)
    return ArticleData()


def fetch_image_bytes(url: str, timeout: int = 30, max_bytes: int = 10_000_000) -> tuple[bytes, str] | None:
    try:
        response = requests.get(url, timeout=timeout, headers=BROWSER_HEADERS)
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
