from __future__ import annotations

import html
import io
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PIL import Image, ImageOps

from . import extract
from .select import similarity
from .sources import SourceItem, normalize_url

log = logging.getLogger(__name__)

WIKIMEDIA_API = "https://commons.wikimedia.org/w/api.php"
WIKIMEDIA_UA = "ghorbalife-news-bot/1.0 (https://github.com/lepackcivique/facebook; editorial photo sourcing)"
BING_URL = "https://www.bing.com/images/search"

KIND_BASE = {"article": 100.0, "cluster": 85.0, "wikimedia": 65.0, "bing": 55.0}
DOCUMENT_WORDS = (
    "certificat", "certificate", "diplom", "décret", "decret", "arrêté", "arrete",
    "attestation", "brevet", "lettre", "letter", "journal", "affiche", "poster", "logo",
    "blason", "coat_of_arms", "coat of arms", "carte_", "map_", "timbre", "stamp",
    "banknote", "billet", "monnaie", "signature", "document", "manuscrit", "manuscript",
    "archive", "ordonnance", "déclaration", "declaration", "formulaire", "reçu", "recu",
    "facture", "award", "seal", "écusson", "ecusson", "insigne", "medaille", "médaille",
)
FIT_IN_RE = re.compile(r"(\d+)x(\d+)/fit-in/(\d+)x(\d+)", re.IGNORECASE)


def _is_document_like(text: str) -> bool:
    lowered = str(text or "").lower().replace("-", "_").replace(" ", "_")
    return any(word.replace(" ", "_") in lowered for word in DOCUMENT_WORDS)


@dataclass
class PhotoCandidate:
    url: str
    kind: str
    path: Path
    width: int
    height: int
    dhash: int
    image_id: str
    padded: bool = False


def _squash(text: str) -> str:
    return " ".join(str(text or "").split())


def _is_padded_url(url: str) -> bool:
    """Repère les images complétées par des bandes floues (filtre fill(blur), fit-in déformé…)."""
    text = str(url or "")
    lowered = text.lower()
    if "fill(blur" in lowered:
        return True
    if "fit-in" not in lowered:
        return False
    match = FIT_IN_RE.search(text)
    if not match:
        return False
    source_width, source_height, target_width, target_height = (int(value) for value in match.groups())
    if min(source_width, source_height, target_width, target_height) <= 0:
        return False
    source_ratio = source_width / float(source_height)
    target_ratio = target_width / float(target_height)
    return max(source_ratio / target_ratio, target_ratio / source_ratio) >= 1.18


def _dhash(image: Image.Image) -> int:
    small = ImageOps.fit(image.convert("L"), (9, 8), method=Image.Resampling.LANCZOS)
    pixels = list(small.getdata())
    value = 0
    for row in range(8):
        offset = row * 9
        for col in range(8):
            value = (value << 1) | (1 if pixels[offset + col] > pixels[offset + col + 1] else 0)
    return value


def _image_key(url: str) -> str:
    """Identifiant du média source (regroupe les recadrages/tailles d'une même photo)."""
    try:
        parts = urlsplit(str(url))
    except ValueError:
        return str(url).lower()
    path = parts.path
    match = re.search(r"/pictures/([^/]+)/", path, re.IGNORECASE)
    if match:
        identifier = match.group(1)
    else:
        tokens = re.findall(r"[A-Za-z0-9_-]{18,}", path)
        identifier = max(tokens, key=len) if tokens else path.rsplit("/", 1)[-1]
    return f"{parts.netloc.lower()}/{identifier.lower()}"


def _hamming(first: int, second: int) -> int:
    return bin(first ^ second).count("1")


def _article_candidates(item: SourceItem, article_data: extract.ArticleData) -> list[str]:
    urls: list[str] = []
    for url in [article_data.image_url, *article_data.images, item.image_url]:
        if url and url.startswith("http") and url not in urls:
            urls.append(url)
    return urls


def _cluster_candidate_urls(items: list[SourceItem], selected: SourceItem, max_articles: int) -> list[str]:
    scored: list[tuple[float, SourceItem]] = []
    for other in items:
        if other.id == selected.id or other.url == selected.url:
            continue
        score = similarity(selected.title, other.title)
        if score >= 0.25:
            scored.append((score, other))
    scored.sort(key=lambda pair: pair[0], reverse=True)

    urls: list[str] = []
    for _score, other in scored[:max_articles]:
        if other.image_url and other.image_url not in urls:
            urls.append(other.image_url)
        og = extract.fetch_og_image(other.url)
        if og and og not in urls:
            urls.append(og)
    return urls


def _wikipedia_pageimage_urls(queries: list[str]) -> list[str]:
    """Image principale (portrait/infobox) des pages Wikipédia correspondant aux requêtes."""
    urls: list[str] = []
    for query in queries[:3]:
        query = _squash(query)
        if not query:
            continue
        for lang in ("fr", "en"):
            params = {
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": query,
                "gsrlimit": 3,
                "prop": "pageimages",
                "piprop": "thumbnail|original",
                "pithumbsize": 1600,
                "redirects": 1,
            }
            try:
                response = requests.get(
                    f"https://{lang}.wikipedia.org/w/api.php",
                    params=params,
                    headers={"User-Agent": WIKIMEDIA_UA},
                    timeout=20,
                )
                response.raise_for_status()
                pages = (response.json().get("query") or {}).get("pages") or {}
                ordered = sorted(pages.values(), key=lambda page: page.get("index", 999))
                for page in ordered:
                    title = str(page.get("title", ""))
                    if _is_document_like(title):
                        continue
                    image = (page.get("thumbnail") or {}).get("source") or (page.get("original") or {}).get("source")
                    if not image or not str(image).startswith("http"):
                        continue
                    if _is_document_like(image):
                        continue
                    if image not in urls:
                        urls.append(str(image))
                    if len(urls) >= 4:
                        return urls
            except Exception as exc:  # noqa: BLE001
                log.info("Wikipédia indisponible (%s) pour « %s » : %s", lang, query[:50], exc)
            if len(urls) >= 2:
                break
    return urls


def _wikimedia_urls(queries: list[str], limit_per_query: int = 6) -> list[str]:
    urls: list[str] = _wikipedia_pageimage_urls(queries)
    if len(urls) >= 3:
        return urls
    for query in queries[:2]:
        query = _squash(query)
        if not query:
            continue
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": query,
            "gsrnamespace": 6,
            "gsrlimit": limit_per_query,
            "prop": "imageinfo",
            "iiprop": "url|size|mime",
            "iiurlwidth": 1800,
        }
        try:
            response = requests.get(WIKIMEDIA_API, params=params, headers={"User-Agent": WIKIMEDIA_UA}, timeout=20)
            response.raise_for_status()
            pages = (response.json().get("query") or {}).get("pages") or {}
            for page in pages.values():
                if _is_document_like(str(page.get("title", ""))):
                    continue
                info_list = page.get("imageinfo") or []
                if not info_list:
                    continue
                info = info_list[0]
                mime = str(info.get("mime", "")).lower()
                if mime not in ("image/jpeg", "image/png", "image/webp"):
                    continue
                width = int(info.get("width") or 0)
                height = int(info.get("height") or 0)
                if width < 700 or height < 500:
                    continue
                ratio = width / float(max(height, 1))
                if ratio < 0.5 or ratio > 2.2:
                    continue
                url = str(info.get("thumburl") or info.get("url") or "")
                if url.startswith("http") and not _is_document_like(url) and url not in urls:
                    urls.append(url)
                if len(urls) >= 8:
                    return urls
        except Exception as exc:  # noqa: BLE001
            log.info("Wikimedia indisponible pour « %s » : %s", query[:50], exc)
    return urls


def _bing_urls(query: str, limit: int = 12) -> list[str]:
    query = _squash(query)
    if not query:
        return []
    try:
        response = requests.get(
            BING_URL,
            params={"q": query, "form": "HDRSC2", "first": 1},
            headers={"User-Agent": extract.USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9"},
            timeout=20,
        )
        response.raise_for_status()
        text = html.unescape(response.text)
        urls: list[str] = []
        for match in re.finditer(r'"murl":"(https?://[^"]+)"', text):
            url = match.group(1).replace("\\/", "/")
            if url not in urls:
                urls.append(url)
            if len(urls) >= limit:
                break
        return urls
    except Exception as exc:  # noqa: BLE001
        log.info("Recherche Bing indisponible pour « %s » : %s", query[:50], exc)
        return []


def _try_download_urls(
    urls: list[str],
    kind: str,
    cfg: dict,
    out_dir: Path,
    stamp: str,
    candidates: list[PhotoCandidate],
    seen_urls: set[str],
    max_new: int,
) -> int:
    photos_cfg = cfg.get("photos", {})
    min_width = int(photos_cfg.get("min_width", 600))
    min_height = int(photos_cfg.get("min_height", 380))
    portrait_min_width = int(photos_cfg.get("portrait_min_width", 400))
    portrait_min_height = int(photos_cfg.get("portrait_min_height", 600))
    timeout = int(photos_cfg.get("download_timeout", 15))
    max_candidates = int(photos_cfg.get("max_candidates", 8))

    added = 0
    for url in urls:
        if added >= max_new or len(candidates) >= max_candidates:
            break
        normalized = normalize_url(url) or url
        if normalized in seen_urls:
            continue
        seen_urls.add(normalized)
        lowered = str(url).lower()
        if any(word in lowered for word in ("logo", "sprite", "placeholder", "avatar", "pixel.gif", "1x1")):
            continue

        padded = _is_padded_url(url)
        fetched = extract.fetch_image_bytes(url, timeout=timeout, max_bytes=12_000_000)
        if not fetched:
            continue
        data, _mime = fetched
        try:
            with Image.open(io.BytesIO(data)) as probe:
                probe.load()
                width, height = probe.size
                image = probe.convert("RGB")
        except Exception:  # noqa: BLE001
            continue

        landscape_ok = width >= min_width and height >= min_height
        portrait_ok = (
            width >= portrait_min_width
            and height >= portrait_min_height
            and height / float(max(width, 1)) >= 1.2
            and not padded
        )
        if not (landscape_ok or portrait_ok):
            log.info("Photo écartée (trop petite %dx%d) : %s", width, height, url[:95])
            continue
        ratio = width / float(height)
        if ratio < 0.45 or ratio > 2.8:
            continue
        fingerprint = _dhash(image)
        if any(
            other.padded == padded and _hamming(fingerprint, other.dhash) <= 8
            for other in candidates
        ):
            log.info("Photo quasi identique écartée : %s", url[:95])
            continue

        image.thumbnail((2200, 2200), Image.Resampling.LANCZOS)
        path = out_dir / f"webphoto_{stamp}_{len(candidates) + 1}_{kind}.jpg"
        image.save(path, format="JPEG", quality=92, optimize=True)
        candidates.append(
            PhotoCandidate(
                url=url,
                kind=kind,
                path=path,
                width=width,
                height=height,
                dhash=fingerprint,
                image_id=_image_key(url),
                padded=padded,
            )
        )
        added += 1
        log.info(
            "Photo web retenue [%s%s] %dx%d : %s",
            kind,
            ", bandes floues" if padded else "",
            width,
            height,
            url[:105],
        )
    return added


def _photo_queries(facts: dict) -> list[str]:
    raw = facts.get("photo_queries") or []
    if isinstance(raw, str):
        raw = [raw]
    queries: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        cleaned = _squash(item)
        if cleaned and cleaned not in queries:
            queries.append(cleaned)
    topic = _squash(facts.get("topic"))
    if topic and topic not in queries:
        queries.append(topic)
    return queries[:3]


def _score(candidate: PhotoCandidate, for_top: bool) -> float:
    base = KIND_BASE.get(candidate.kind, 40.0)
    ratio = candidate.width / float(candidate.height)
    if ratio >= 1.15:
        shape = 30.0
    elif ratio < 0.9:
        shape = -18.0
    else:
        shape = 5.0
    if ratio > 2.4:
        shape -= 6.0
    penalty = -45.0 if candidate.padded else 0.0
    resolution = min(12.0, candidate.width / 180.0)
    return base + shape + penalty + resolution


def _prefer_clean(candidates: list[PhotoCandidate]) -> list[PhotoCandidate]:
    """Si une variante nette existe pour un même média, on écarte sa version à bandes floues."""
    clean_ids = {candidate.image_id for candidate in candidates if not candidate.padded}
    kept: list[PhotoCandidate] = []
    dropped = 0
    for candidate in candidates:
        if candidate.padded and candidate.image_id in clean_ids:
            dropped += 1
            continue
        kept.append(candidate)
    if dropped:
        log.info("Photos web : %d variante(s) à bandes floues écartée(s) au profit de la version nette", dropped)
    return kept


def _pick_pair(candidates: list[PhotoCandidate]) -> tuple[PhotoCandidate | None, PhotoCandidate | None]:
    if not candidates:
        return None, None
    if len(candidates) == 1:
        only = candidates[0]
        if only.width / float(only.height) <= 1.08:
            return None, only
        return only, None
    ranked = sorted(candidates, key=lambda candidate: _score(candidate, for_top=True), reverse=True)
    top = ranked[0]
    remaining = [candidate for candidate in ranked if candidate.image_id != top.image_id]
    if not remaining:
        return top, None
    bottom = max(remaining, key=lambda candidate: _score(candidate, for_top=False))
    return top, bottom


def _needs_more(candidates: list[PhotoCandidate]) -> bool:
    clean = [candidate for candidate in candidates if not candidate.padded]
    has_clean_landscape = any(candidate.width / float(candidate.height) >= 1.15 for candidate in clean)
    return len(clean) < 2 or not has_clean_landscape


def find_photos(
    items: list[SourceItem],
    selected: SourceItem,
    article_data: extract.ArticleData,
    facts: dict,
    cfg: dict,
    out_dir: Path,
    stamp: str,
) -> tuple[Path | None, Path | None]:
    """Trouve jusqu'à 2 photos web nettes et représentatives : une pour le haut, une pour le bas."""
    photos_cfg = cfg.get("photos", {})
    cluster_max = int(photos_cfg.get("cluster_max_articles", 4))
    out_dir.mkdir(parents=True, exist_ok=True)

    candidates: list[PhotoCandidate] = []
    seen_urls: set[str] = set()

    # 1) Photos de l'article choisi
    article_urls = _article_candidates(selected, article_data)
    _try_download_urls(article_urls, "article", cfg, out_dir, stamp, candidates, seen_urls, max_new=6)
    clean_count = sum(1 for candidate in candidates if not candidate.padded)
    log.info(
        "Photos web : %d depuis l'article choisi (%d nettes, %d à bandes floues, %d URL(s) examinée(s))",
        len(candidates),
        clean_count,
        len(candidates) - clean_count,
        len(article_urls),
    )

    # 2) Photos des autres articles du même sujet (cluster) — dès qu'il manque une photo nette ou un paysage net
    if _needs_more(candidates):
        cluster_urls = _cluster_candidate_urls(items, selected, cluster_max)
        _try_download_urls(cluster_urls, "cluster", cfg, out_dir, stamp, candidates, seen_urls, max_new=3)
        log.info("Photos web : %d après le cluster (%d URL(s) examinée(s))", len(candidates), len(cluster_urls))

    queries = _photo_queries(facts)

    # 3) Wikimedia / Wikipédia uniquement si nécessaire
    if _needs_more(candidates) and photos_cfg.get("wikimedia_enabled", True) and queries:
        wiki_urls = _wikimedia_urls(queries)
        _try_download_urls(wiki_urls, "wikimedia", cfg, out_dir, stamp, candidates, seen_urls, max_new=2)
        log.info("Photos web : %d après Wikimedia (%d URL(s))", len(candidates), len(wiki_urls))

    # 4) Bing Images uniquement en dernier recours
    if _needs_more(candidates) and photos_cfg.get("bing_enabled", True) and queries:
        bing_urls: list[str] = []
        for query in queries[:2]:
            bing_urls.extend(url for url in _bing_urls(query) if url not in bing_urls)
            if len(bing_urls) >= 10:
                break
        _try_download_urls(bing_urls, "bing", cfg, out_dir, stamp, candidates, seen_urls, max_new=2)
        log.info("Photos web : %d après Bing (%d URL(s))", len(candidates), len(bing_urls))

    pool = _prefer_clean(candidates)
    top, bottom = _pick_pair(pool)
    for label, photo in (("haut", top), ("bas", bottom)):
        if photo is not None:
            log.info(
                "Photo %s choisie [%s%s] %dx%d : %s",
                label,
                photo.kind,
                ", bandes floues" if photo.padded else "",
                photo.width,
                photo.height,
                photo.url[:110],
            )
        else:
            log.info("Photo %s : aucune photo web retenue", label)
    return (top.path if top else None, bottom.path if bottom else None)
