from __future__ import annotations

import html
import json
import logging
import re
from dataclasses import dataclass, field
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
    images: list[str] = field(default_factory=list)


KNOWN_OUTLETS = (
    "franceinfo", "france 24", "france24", "rfi", "20 minutes", "bfmtv", "cnews",
    "le figaro", "le parisien", "france bleu", "midi libre", "la depeche",
)


def _squash(text: str) -> str:
    return " ".join(str(text or "").split())


def clean_article_title(raw_title: str, source: str = "", site: str = "") -> str:
    """Titre réel de l'article, débarrassé du suffixe du média (« - Le Figaro », « | Franceinfo »)."""
    title = _squash(html.unescape(str(raw_title or "")))
    match = re.search(r"^(.*?)\s+[-–—|]\s+([^-–—|]{1,35})$", title)
    if match:
        suffix = match.group(2).strip().lower()
        source_low = str(source or "").strip().lower()
        site_low = str(site or "").strip().lower()
        brand_match = any(outlet in suffix or suffix in outlet for outlet in KNOWN_OUTLETS)
        source_match = bool(source_low and (source_low in suffix or suffix in source_low))
        site_match = bool(site_low and (site_low.split(".")[0] in suffix))
        if brand_match or source_match or site_match:
            title = match.group(1).strip()
    return title.strip().strip('"').strip("'").strip()


def _absolute(base_url: str, candidate: str) -> str:
    candidate = str(candidate or "").strip()
    if not candidate:
        return ""
    if candidate.startswith("//"):
        candidate = "https:" + candidate
    absolute = urljoin(base_url, candidate)
    return absolute if absolute.startswith("http") else ""


def _jsonld_images(node, output: list[str]) -> None:
    if isinstance(node, dict):
        node_type = node.get("@type")
        types = {str(item).lower() for item in (node_type if isinstance(node_type, list) else [node_type])}
        if "person" in types:
            return
        for key, value in node.items():
            lowered_key = str(key).lower()
            if lowered_key in {"author", "creator", "publisher", "editor"}:
                continue
            if lowered_key == "image":
                if isinstance(value, str):
                    output.append(value)
                elif isinstance(value, list):
                    for item in value:
                        if isinstance(item, str):
                            output.append(item)
                        elif isinstance(item, dict):
                            url = item.get("url") or item.get("contentUrl") or item.get("@id")
                            if url:
                                output.append(str(url))
                elif isinstance(value, dict):
                    url = value.get("url") or value.get("contentUrl") or value.get("@id")
                    if url:
                        output.append(str(url))
            else:
                _jsonld_images(value, output)
    elif isinstance(node, list):
        for item in node:
            _jsonld_images(item, output)


def _srcset_best(srcset: str) -> str:
    best_url = ""
    best_width = -1
    for part in str(srcset or "").split(","):
        bits = part.strip().split()
        if not bits:
            continue
        url = bits[0]
        width = 0
        if len(bits) > 1 and bits[1].endswith("w"):
            try:
                width = int(bits[1][:-1])
            except ValueError:
                width = 0
        if width > best_width:
            best_width = width
            best_url = url
    return best_url


def _collect_images(soup: BeautifulSoup, base_url: str) -> list[str]:
    raw_candidates: list[str] = []
    primary = _meta_image(soup, base_url)
    if primary:
        raw_candidates.append(primary)

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except (json.JSONDecodeError, TypeError):
            continue
        jsonld: list[str] = []
        _jsonld_images(data, jsonld)
        raw_candidates.extend(jsonld)

    for img in soup.find_all("img"):
        classes = " ".join(str(item) for item in (img.get("class") or [])).lower()
        if str(img.get("aria-hidden") or "").lower() == "true":
            continue
        parent_classes = " ".join(
            " ".join(str(item) for item in (parent.get("class") or []))
            for parent in list(img.parents)[:4]
        ).lower()
        noise_context = classes + " " + parent_classes
        if any(token in noise_context for token in ("card-shuffle", "related", "recommend", "teaser", "promo", "sidebar")):
            continue
        for attr in ("src", "data-src", "data-lazy-src", "data-original", "data-full-url"):
            value = str(img.get(attr) or "").strip()
            if value:
                raw_candidates.append(value)
        srcset = img.get("srcset") or img.get("data-srcset")
        if srcset:
            best = _srcset_best(str(srcset))
            if best:
                raw_candidates.append(best)

    primary_date = _dated_image_date(primary)
    seen: set[str] = set()
    images: list[str] = []
    for candidate in raw_candidates:
        absolute = _absolute(base_url, candidate)
        if not absolute or absolute in seen:
            continue
        candidate_date = _dated_image_date(absolute)
        if primary_date and candidate_date and candidate_date != primary_date:
            continue
        lowered = absolute.lower().split("?")[0]
        if any(word in lowered for word in ("logo", "sprite", "placeholder", "avatar", "pixel.gif", "1x1")):
            continue
        if not re.search(r"\.(jpe?g|png|webp|avif)(?:$)|[?&](?:w|width|auto)=|/cms/|/media/|/images?/", lowered + absolute.lower()):
            # pas d'extension ni de motif image reconnaissable : on garde quand même les URLs og:image
            if absolute != primary and "/" not in absolute:
                continue
        seen.add(absolute)
        images.append(absolute)
        if len(images) >= 14:
            break
    return images


def _dated_image_date(url: str) -> str:
    path = urlsplit(str(url or "")).path
    match = re.search(r"/20\d{2}/\d{2}/\d{2}/[0-9a-fA-F]{16,}(?:\.[^/]*)?$", path)
    if not match:
        return ""
    return match.group(0).rsplit("/", 1)[0]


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
    images = _collect_images(soup, base_url)
    image_url = images[0] if images else ""
    site = urlsplit(base_url).netloc.lower()

    title = ""
    title_tag = soup.find("meta", attrs={"property": "og:title"}) or soup.title
    if title_tag is not None:
        title = " ".join(str(title_tag.get("content") or title_tag.get_text(" ", strip=True)).split())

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

    return ArticleData(title=title, text=body[:max_chars], image_url=image_url, site=site, images=images)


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


def fetch_og_image(url: str, timeout: int = 12) -> str:
    """Récupération légère (sans navigateur) de l'image principale d'un article lié."""
    try:
        response = requests.get(url, timeout=timeout, headers=BROWSER_HEADERS)
        response.raise_for_status()
        if "html" not in response.headers.get("content-type", "").lower():
            return ""
        soup = BeautifulSoup(response.text, "html.parser")
        return _meta_image(soup, response.url or url)
    except Exception:  # noqa: BLE001
        return ""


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
