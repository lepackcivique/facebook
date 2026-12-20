from __future__ import annotations

import calendar
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import feedparser
import requests
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)


@dataclass
class RawPost:
    id: str
    url: str
    title: str
    text: str
    links: list[str] = field(default_factory=list)
    image_urls: list[str] = field(default_factory=list)
    published_at: datetime | None = None
    author: str = ""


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
                return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            except ValueError:
                pass
    return None


def parse_entry(entry: dict) -> RawPost:
    guid = str(entry.get("id") or entry.get("guid") or entry.get("link") or "").strip()
    url = str(entry.get("link") or "").strip()

    html = ""
    content = entry.get("content")
    if isinstance(content, list) and content:
        html = " ".join(str(item.get("value", "")) for item in content if isinstance(item, dict))
    if not html:
        html = str(entry.get("summary") or entry.get("description") or "")

    soup = BeautifulSoup(html, "html.parser")

    image_urls: list[str] = []
    for img in soup.find_all("img"):
        src = (img.get("src") or img.get("data-src") or "").strip()
        if src.startswith("//"):
            src = "https:" + src
        if src.startswith("http") and src not in image_urls:
            image_urls.append(src)

    links: list[str] = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if href.startswith("//"):
            href = "https:" + href
        if href.startswith("http") and href not in links:
            links.append(href)

    text = soup.get_text("\n", strip=True)
    title = " ".join(str(entry.get("title") or "").split())
    if not text and title:
        text = title

    if not guid:
        guid = url

    return RawPost(
        id=guid,
        url=url,
        title=title,
        text=text,
        links=links,
        image_urls=image_urls,
        published_at=_parse_date(entry),
        author=str(entry.get("author") or ""),
    )


def fetch_posts(url: str, attempts: int = 3, timeout: int = 60) -> list[RawPost]:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = requests.get(
                url,
                timeout=timeout,
                headers={"User-Agent": "Mozilla/5.0 (compatible; GhorbaLifeBot/1.0)"},
            )
            if not response.ok:
                detail = " ".join(response.text[:400].split())
                raise RuntimeError(f"HTTP {response.status_code} : {detail}")
            feed = feedparser.parse(response.content)
            if not feed.entries and not getattr(feed, "version", ""):
                raise RuntimeError("Le flux reçu n'est pas un RSS/Atom valide")
            return [parse_entry(entry) for entry in feed.entries]
        except Exception as exc:  # noqa: BLE001 - on retente les erreurs réseau/HTTP
            last_error = exc
            log.warning("Lecture RSSHub échouée (essai %d/%d) : %s", attempt, attempts, exc)
            if attempt < attempts:
                time.sleep(5 * attempt)
    raise RuntimeError(f"Impossible de lire le flux RSSHub ({url}) : {last_error}")


def select_next_post(
    posts: list[RawPost],
    seen_ids: set[str],
    max_age_hours: int,
    now: datetime | None = None,
) -> RawPost | None:
    now = now or datetime.now(timezone.utc)
    max_age = timedelta(hours=max_age_hours)
    candidates: list[RawPost] = []
    for post in posts:
        if post.id in seen_ids:
            continue
        if post.published_at is not None and now - post.published_at > max_age:
            continue
        candidates.append(post)
    if not candidates:
        return None
    candidates.sort(key=lambda item: item.published_at or datetime.max.replace(tzinfo=timezone.utc))
    return candidates[0]
