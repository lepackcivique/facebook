from __future__ import annotations

import calendar
import concurrent.futures
import hashlib
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import requests
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
TRACKING_PREFIXES = ("utm_", "at_", "fbclid", "gclid", "mc_", "xtor", "ito", "__twitter")


@dataclass
class SourceItem:
    id: str
    title: str
    url: str
    source: str
    summary: str
    published_at: datetime | None
    image_url: str = ""
    from_google: bool = False


def normalize_url(url: str) -> str:
    url = str(url or "").strip()
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=False)
        if not key.lower().startswith(TRACKING_PREFIXES)
    ]
    query.sort()
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, urlencode(query), ""))


def _squash(text: str) -> str:
    return " ".join(str(text or "").split())


def _parse_date(entry: dict) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        value = entry.get(key)
        if value:
            try:
                return datetime.fromtimestamp(calendar.timegm(value), tz=timezone.utc)
            except (TypeError, ValueError, OverflowError):
                pass
    for key in ("published", "updated"):
        value = entry.get(key)
        if value:
            try:
                parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed.astimezone(timezone.utc)
            except ValueError:
                pass
    return None


def _entry_html(entry: dict) -> str:
    content = entry.get("content")
    if isinstance(content, list) and content:
        html = " ".join(str(item.get("value", "")) for item in content if isinstance(item, dict))
        if html.strip():
            return html
    return str(entry.get("summary") or entry.get("description") or "")


def _entry_image(entry: dict, html: str) -> str:
    for key in ("media_content", "media_thumbnail"):
        for media in entry.get(key) or []:
            if isinstance(media, dict):
                candidate = str(media.get("url") or "").strip()
                if candidate.startswith("http"):
                    return candidate
    for enclosure in entry.get("enclosures") or []:
        if isinstance(enclosure, dict):
            candidate = str(enclosure.get("href") or enclosure.get("url") or "").strip()
            if candidate.startswith("http") and str(enclosure.get("type", "")).startswith("image"):
                return candidate
    if html:
        soup = BeautifulSoup(html, "html.parser")
        for img in soup.find_all("img"):
            candidate = str(img.get("src") or img.get("data-src") or "").strip()
            if candidate.startswith("//"):
                candidate = "https:" + candidate
            if candidate.startswith("http"):
                return candidate
    return ""


def _parse_direct_feed(source_name: str, url: str, timeout: int = 25) -> list[SourceItem]:
    response = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    feed = feedparser.parse(response.content)
    if not feed.entries:
        log.warning("Flux vide ou invalide : %s (%s)", source_name, url)
        return []

    items: list[SourceItem] = []
    for entry in feed.entries:
        link = normalize_url(str(entry.get("link") or "").strip())
        title = _squash(entry.get("title", ""))
        if not link or not title or not link.startswith("http"):
            continue

        html = _entry_html(entry)
        summary = ""
        if html:
            soup = BeautifulSoup(html, "html.parser")
            summary = _squash(soup.get_text(" ", strip=True))
        if not summary:
            summary = _squash(entry.get("summary") or "")

        entry_id = str(entry.get("id") or entry.get("guid") or "").strip()
        if not entry_id:
            entry_id = hashlib.sha1(link.encode("utf-8")).hexdigest()[:16]

        items.append(
            SourceItem(
                id=entry_id,
                title=title[:220],
                url=link,
                source=source_name,
                summary=summary[:700],
                published_at=_parse_date(entry),
                image_url=_entry_image(entry, html),
            )
        )
    return items


def _parse_google_feed(url: str, timeout: int = 25) -> list[str]:
    last_error: Exception | None = None
    for attempt in range(1, 4):
        try:
            response = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
            response.raise_for_status()
            feed = feedparser.parse(response.content)
            titles: list[str] = []
            for entry in feed.entries:
                title = _squash(entry.get("title", ""))
                if title:
                    titles.append(title[:220])
            return titles
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else 0
            last_error = exc
            if status in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(1.5 * attempt)
                continue
            raise
        except requests.RequestException as exc:
            last_error = exc
            if attempt < 3:
                time.sleep(1.5 * attempt)
                continue
            raise
    raise last_error or RuntimeError("Google News RSS indisponible")


GOOGLE_CONSENT_COOKIE = "CAESHAgBEhJnd3NfMjAyMzA4MTAtMF9SQzIaAmVuIAEaBgiA_LyaBg"


def _decode_google_news_urls(links: list[str]) -> dict[str, str]:
    if not links:
        return {}
    try:
        from googlenewsdecoder import GoogleDecoder
    except ImportError:
        log.warning("googlenewsdecoder indisponible : impossible de résoudre les liens Google Actualités")
        return {}
    decoded: dict[str, str] = {}
    try:
        with GoogleDecoder(timeout=15, user_agent=USER_AGENT) as decoder:
            decoder.client.cookies.set("SOCS", GOOGLE_CONSENT_COOKIE, domain=".google.com")
            decoder.client.cookies.set("CONSENT", "YES+", domain=".google.com")
            results = decoder.decode_google_news_urls(links)
        for link, result in zip(links, results):
            if isinstance(result, dict) and result.get("success") and result.get("decoded_url"):
                decoded[link] = str(result["decoded_url"])
    except Exception as exc:  # noqa: BLE001
        log.warning("Résolution des liens Google Actualités impossible : %s", exc)
    return decoded


def _parse_google_candidate_feed(source_name: str, url: str, timeout: int = 25) -> list[SourceItem]:
    response = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    feed = feedparser.parse(response.content)
    entries = list(feed.entries[:10])
    if not entries:
        return []

    to_decode: list[str] = []
    for entry in entries:
        link = str(entry.get("link") or "").strip()
        if link.startswith("http") and "news.google.com/" in link and link not in to_decode:
            to_decode.append(link)
    decoded = _decode_google_news_urls(to_decode)

    items: list[SourceItem] = []
    seen: set[str] = set()
    for entry in entries:
        raw_link = str(entry.get("link") or "").strip()
        direct_url = decoded.get(raw_link) or (raw_link if raw_link.startswith("http") and "news.google.com/" not in raw_link else "")
        if not direct_url.startswith("http") or direct_url in seen:
            continue
        title = _squash(entry.get("title", ""))
        source_obj = entry.get("source") or {}
        publisher = _squash(source_obj.get("title") if isinstance(source_obj, dict) else "")
        if publisher and title.lower().endswith(" - " + publisher.lower()):
            title = title[: -(len(publisher) + 3)].strip()
        if not title:
            continue
        summary_html = _entry_html(entry)
        summary = ""
        if summary_html:
            summary = _squash(BeautifulSoup(summary_html, "html.parser").get_text(" ", strip=True))
        if not summary:
            summary = _squash(entry.get("summary") or "")
        if title and summary == title:
            summary = ""
        seen.add(direct_url)
        items.append(
            SourceItem(
                id=f"gnews:{hashlib.sha1(direct_url.encode('utf-8')).hexdigest()[:16]}",
                title=title[:220],
                url=direct_url,
                source=source_name,
                summary=summary[:700],
                published_at=_parse_date(entry),
                image_url=_entry_image(entry, summary_html),
            )
        )
    log.info(
        "Google Actualités ciblé %-24s : %d entrée(s), %d lien(s) résolu(s)",
        source_name,
        len(entries),
        len(decoded),
    )
    return items


def fetch_sources(cfg: dict) -> tuple[list[SourceItem], list[str], list[str]]:
    """Lit tous les flux configurés.

    Retourne (articles des flux directs, titres Google News pour le signal de chaleur, erreurs).
    """
    sources = cfg.get("sources") or {}
    feeds = sources.get("feeds") or []
    google_feeds = sources.get("google_feeds") or []
    google_candidate_feeds = sources.get("google_candidate_feeds") or []
    timeout = int(sources.get("fetch_timeout_seconds", 25))

    direct_items: list[SourceItem] = []
    google_titles: list[str] = []
    errors: list[str] = []

    def run_direct(feed: dict) -> tuple[str, list[SourceItem], str | None]:
        name = str(feed.get("name") or "source")
        url = str(feed.get("url") or "")
        try:
            return name, _parse_direct_feed(name, url, timeout=timeout), None
        except Exception as exc:  # noqa: BLE001
            return name, [], f"{name} : {exc}"

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        direct_futures = [executor.submit(run_direct, feed) for feed in feeds]
        for future in direct_futures:
            name, items, error = future.result()
            if error:
                errors.append(error)
                log.warning("Flux %s en échec : %s", name, error)
            else:
                log.info("Flux %-24s : %d entrées", name, len(items))
                direct_items.extend(items)

    # Google News RSS est limité en débit : appels séquentiels espacés + reprises sur 429/503.
    for feed in google_feeds:
        name = str(feed.get("name") or "Google News")
        url = str(feed.get("url") or "")
        try:
            titles = _parse_google_feed(url, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            error = f"{name} : {exc}"
            errors.append(error)
            log.warning("Flux %s en échec : %s", name, error)
        else:
            log.info("Flux %-24s : %d titres (signal chaleur)", name, len(titles))
            google_titles.extend(titles)
        time.sleep(0.8)

    for feed in google_candidate_feeds:
        name = str(feed.get("name") or "Google Actualités ciblé")
        url = str(feed.get("url") or "")
        try:
            items = _parse_google_candidate_feed(name, url, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            error = f"{name} : {exc}"
            errors.append(error)
            log.warning("Flux %s en échec : %s", name, error)
        else:
            log.info("Flux %-24s : %d article(s) (Google Actualités ciblé)", name, len(items))
            direct_items.extend(items)
        time.sleep(0.8)

    # Dédoublonnage par URL normalisée (les sections Franceinfo peuvent se recouper)
    seen: set[str] = set()
    unique_items: list[SourceItem] = []
    for item in direct_items:
        key = normalize_url(item.url)
        if key in seen:
            continue
        seen.add(key)
        unique_items.append(item)

    return unique_items, google_titles, errors
