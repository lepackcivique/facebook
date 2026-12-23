from __future__ import annotations

import html
import io
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

import cv2
import numpy as np
import requests
from PIL import Image, ImageOps

from . import extract
from .image_quality import is_nearly_black
from .select import similarity
from .sources import SourceItem, normalize_url

log = logging.getLogger(__name__)

BING_URL = "https://www.bing.com/images/search"
GOOGLE_URL = "https://www.google.com/search"
SIFT_FEATURES = cv2.SIFT_create(nfeatures=1200)

KIND_BASE = {"article": 100.0, "cluster": 85.0, "google": 70.0, "bing": 65.0}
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
    features: tuple[list, object] | None = None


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
    dated_hash = re.search(r"/20\d{2}/\d{2}/\d{2}/([0-9a-fA-F]{16,})(?:\.[^/]*)?$", path)
    if dated_hash:
        identifier = dated_hash.group(1)
    else:
        match = re.search(r"/pictures/([^/]+)/", path, re.IGNORECASE)
        if match:
            identifier = match.group(1)
        else:
            tokens = re.findall(r"[A-Za-z0-9_-]{18,}", path)
            identifier = max(tokens, key=len) if tokens else path.rsplit("/", 1)[-1]
    host = parts.netloc.lower().split("@")[-1].split(":")[0]
    labels = [label for label in host.split(".") if label]
    base_host = ".".join(labels[-2:]) if len(labels) >= 2 else host
    return f"{base_host}/{identifier.lower()}"


def _hamming(first: int, second: int) -> int:
    return bin(first ^ second).count("1")


def _visual_features(image: Image.Image) -> tuple[list, object] | None:
    try:
        work = image.convert("RGB")
        if max(work.size) > 900:
            work.thumbnail((900, 900), Image.Resampling.LANCZOS)
        gray = cv2.cvtColor(np.asarray(work), cv2.COLOR_RGB2GRAY)
        keypoints, descriptors = SIFT_FEATURES.detectAndCompute(gray, None)
    except Exception as exc:  # noqa: BLE001
        log.warning("Extraction de caractéristiques visuelles impossible : %s", exc)
        return None
    if descriptors is None or len(keypoints) < 8:
        return None
    return keypoints, descriptors


def _same_visual_photo(first: tuple[list, object] | None, second: tuple[list, object] | None) -> bool:
    """Détecte deux recadrages/tailles d'une même photo via appariement géométrique SIFT."""
    if not first or not second:
        return False
    kp1, des1 = first
    kp2, des2 = second
    if des1 is None or des2 is None or len(kp1) < 8 or len(kp2) < 8:
        return False
    matcher = cv2.BFMatcher(cv2.NORM_L2)
    raw = matcher.knnMatch(des1, des2, k=2)
    good = [pair[0] for pair in raw if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance]
    if len(good) < 12:
        return False
    src = np.float32([kp1[match.queryIdx].pt for match in good]).reshape(-1, 1, 2)
    dst = np.float32([kp2[match.trainIdx].pt for match in good]).reshape(-1, 1, 2)
    homography, mask = cv2.findHomography(src, dst, cv2.RANSAC, 4.0)
    if homography is None or mask is None:
        return False
    inliers = int(mask.sum())
    if inliers < 12:
        return False
    ratio = inliers / float(max(1, min(len(kp1), len(kp2))))
    determinant = float(np.linalg.det(homography[:2, :2]))
    return ratio >= 0.025 and 0.1 <= determinant <= 10.0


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


def _bing_urls(query: str, limit: int = 14) -> list[str]:
    query = _squash(query)
    if not query:
        return []
    try:
        response = requests.get(
            BING_URL,
            params={
                "q": query,
                "form": "HDRSC2",
                "first": 1,
                "qft": "+filterui:imagesize-large",
            },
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


def _google_urls(query: str, limit: int = 14) -> list[str]:
    query = _squash(query)
    if not query:
        return []
    try:
        response = requests.get(
            GOOGLE_URL,
            params={"q": query, "tbm": "isch", "hl": "fr", "gl": "fr"},
            headers={"User-Agent": extract.USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9"},
            timeout=20,
        )
        response.raise_for_status()
        text = html.unescape(response.text)
        for escaped, plain in (
            ("\\u003d", "="),
            ("\\u0026", "&"),
            ("\\u002F", "/"),
            ("\\u003F", "?"),
            ("\\/", "/"),
        ):
            text = text.replace(escaped, plain)
        urls: list[str] = []
        for match in re.finditer(r'https?://[^"\s<>\\]+?\.(?:jpe?g|png|webp|avif)(?:\?[^"\s<>\\]*)?', text, re.IGNORECASE):
            url = match.group(0)
            host = urlsplit(url).netloc.lower()
            if any(blocked in host for blocked in ("gstatic.com", "google.com", "googleusercontent.com")):
                continue
            if url not in urls:
                urls.append(url)
            if len(urls) >= limit:
                break
        return urls
    except Exception as exc:  # noqa: BLE001
        log.info("Recherche Google Images indisponible pour « %s » : %s", query[:50], exc)
        return []


def _make_relevance_checker(
    ai_client,
    facts: dict,
    source_title: str,
    min_score: int = 60,
) -> Callable[[Image.Image, str], bool] | None:
    if ai_client is None:
        return None

    def check(image: Image.Image, url: str) -> bool:
        try:
            preview = image.convert("RGB").copy()
            preview.thumbnail((512, 512), Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            preview.save(buffer, format="JPEG", quality=82)
            report = ai_client.check_photo_relevance(
                buffer.getvalue(),
                facts,
                source_title=source_title,
                mime_type="image/jpeg",
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("Contrôle de pertinence photo indisponible (%s) : %s — photo acceptée par défaut", url[:80], exc)
            return True
        if not isinstance(report, dict):
            return True
        try:
            score = int(round(float(report.get("score", 0))))
        except (TypeError, ValueError):
            score = 0
        relevant = bool(report.get("relevant"))
        subject = " ".join(str(report.get("subject") or "").split())[:80]
        reason = " ".join(str(report.get("reason") or "").split())[:120]
        if relevant and score >= min_score:
            log.info("Photo pertinente [%d/100] (%s) : %s", score, subject or "sujet", url[:95])
            return True
        log.info(
            "Photo écartée (hors sujet, %d/100%s) : %s — %s",
            score,
            (", " + subject) if subject else "",
            url[:95],
            reason,
        )
        return False

    return check


def _try_download_urls(
    urls: list[str],
    kind: str,
    cfg: dict,
    out_dir: Path,
    stamp: str,
    candidates: list[PhotoCandidate],
    seen_urls: set[str],
    max_new: int,
    relevance_check: Callable[[Image.Image, str], bool] | None = None,
    rejected_media: set[str] | None = None,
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
        if kind in ("bing", "google"):
            host = urlsplit(str(url)).netloc.lower()
            blocked = [str(domain).lower() for domain in photos_cfg.get("bing_blocked_domains", [])]
            if any(domain and domain in host for domain in blocked):
                log.info("Photo %s écartée (banque d'images) : %s", kind.capitalize(), url[:95])
                continue

        media_key = _image_key(url)
        if rejected_media and media_key in rejected_media:
            log.info("Photo du même média déjà écartée (hors sujet) : %s", url[:95])
            continue
        if any(candidate.image_id == media_key and not candidate.padded for candidate in candidates):
            log.info("Photo du même média (autre recadrage) écartée : %s", url[:95])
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
        if is_nearly_black(image):
            log.info("Photo écartée (image quasi noire) : %s", url[:95])
            continue
        fingerprint = _dhash(image)
        if any(
            other.padded == padded and _hamming(fingerprint, other.dhash) <= 8
            for other in candidates
        ):
            log.info("Photo quasi identique écartée : %s", url[:95])
            continue

        features = _visual_features(image)
        visual_duplicate = next(
            ((index, other) for index, other in enumerate(candidates) if _same_visual_photo(features, other.features)),
            None,
        )
        if visual_duplicate is not None:
            index, other = visual_duplicate
            if other.padded and not padded:
                log.info("Photo nette retenue à la place de la variante floue du même visuel : %s", url[:95])
                candidates.pop(index)
            else:
                log.info("Photo visuellement identique (même photo recadrée) écartée : %s", url[:95])
                continue

        if relevance_check is not None and not relevance_check(image, url):
            if rejected_media is not None:
                rejected_media.add(media_key)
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
                image_id=media_key,
                padded=padded,
                features=features,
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


QUERY_STOPWORDS = {
    "les", "des", "une", "dans", "avec", "pour", "apres", "après", "sur", "par",
    "aux", "pour", "son", "ses", "leur", "leurs", "qui", "que", "quoi", "dont",
    "cette", "ces", "cet", "entre", "contre", "sans", "sous", "vers", "chez",
    "depuis", "pendant", "avant", "apres", "était", "sont", "ont", "avec",
}


def _compact_query(text: str, max_words: int = 5) -> str:
    words = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9\u0600-\u06FF]+", str(text or ""))
    kept: list[str] = []
    seen: set[str] = set()
    for word in words:
        lowered = word.lower()
        if len(lowered) < 3 or lowered in QUERY_STOPWORDS or lowered in seen:
            continue
        seen.add(lowered)
        kept.append(word)
        if len(kept) >= max_words:
            break
    return " ".join(kept)


def _photo_queries(facts: dict, extra_titles: tuple[str, ...] = ()) -> list[str]:
    raw = facts.get("photo_queries") or []
    if isinstance(raw, str):
        raw = [raw]
    queries: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        cleaned = _squash(item)
        if cleaned and cleaned not in queries:
            queries.append(cleaned)
        if len(queries) >= 2:
            break
    topic = _squash(facts.get("topic"))
    if topic and topic not in queries:
        queries.append(topic)
    for title in extra_titles:
        if len(queries) >= 4:
            break
        compact = _compact_query(title)
        if len(compact.split()) >= 2 and compact not in queries:
            queries.append(compact)
    if len(queries) < 4 and facts.get("facts"):
        compact_facts = _compact_query(" ".join(str(x) for x in (facts.get("facts") or [])[:2]))
        if len(compact_facts.split()) >= 2 and compact_facts not in queries:
            queries.append(compact_facts)
    return queries[:4]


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
    remaining = [
        candidate
        for candidate in ranked
        if candidate.image_id != top.image_id
        and not _same_visual_photo(candidate.features, top.features)
    ]
    if not remaining:
        return top, None
    bottom = max(remaining, key=lambda candidate: _score(candidate, for_top=False))
    return top, bottom


def _needs_more(candidates: list[PhotoCandidate]) -> bool:
    clean = [candidate for candidate in candidates if not candidate.padded]
    clean_ids = {candidate.image_id for candidate in clean}
    has_clean_landscape = any(candidate.width / float(candidate.height) >= 1.15 for candidate in clean)
    return len(clean_ids) < 2 or not has_clean_landscape


def find_photos(
    items: list[SourceItem],
    selected: SourceItem,
    article_data: extract.ArticleData,
    facts: dict,
    cfg: dict,
    out_dir: Path,
    stamp: str,
    ai_client=None,
    source_title: str = "",
) -> tuple[Path | None, Path | None]:
    """Trouve jusqu'à 2 photos web nettes, pertinentes et représentatives : une pour le haut, une pour le bas."""
    photos_cfg = cfg.get("photos", {})
    cluster_max = int(photos_cfg.get("cluster_max_articles", 4))
    out_dir.mkdir(parents=True, exist_ok=True)

    relevance_check = None
    if ai_client is not None and photos_cfg.get("vision_check", True):
        min_score = int(photos_cfg.get("relevance_min_score", 60))
        relevance_check = _make_relevance_checker(ai_client, facts, source_title, min_score)
    rejected_media: set[str] = set()

    candidates: list[PhotoCandidate] = []
    seen_urls: set[str] = set()

    # 1) Photos de l'article choisi
    article_urls = _article_candidates(selected, article_data)
    _try_download_urls(
        article_urls,
        "article",
        cfg,
        out_dir,
        stamp,
        candidates,
        seen_urls,
        max_new=6,
        relevance_check=relevance_check,
        rejected_media=rejected_media,
    )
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
        _try_download_urls(
            cluster_urls,
            "cluster",
            cfg,
            out_dir,
            stamp,
            candidates,
            seen_urls,
            max_new=3,
            relevance_check=relevance_check,
            rejected_media=rejected_media,
        )
        log.info("Photos web : %d après le cluster (%d URL(s) examinée(s))", len(candidates), len(cluster_urls))

    queries = _photo_queries(facts, (selected.title, article_data.title))

    # 3) Google Images puis Bing Images uniquement si nécessaire
    if _needs_more(candidates) and queries:
        if photos_cfg.get("google_images_enabled", True):
            max_google = int(photos_cfg.get("google_max_queries", 2))
            google_urls: list[str] = []
            for query in queries[:max_google]:
                google_urls.extend(url for url in _google_urls(query) if url not in google_urls)
                if len(google_urls) >= 16:
                    break
            if google_urls:
                _try_download_urls(
                    google_urls,
                    "google",
                    cfg,
                    out_dir,
                    stamp,
                    candidates,
                    seen_urls,
                    max_new=3,
                    relevance_check=relevance_check,
                    rejected_media=rejected_media,
                )
            log.info("Photos web : %d après Google Images (%d URL(s) examinée(s))", len(candidates), len(google_urls))

        if _needs_more(candidates) and photos_cfg.get("bing_enabled", True):
            max_queries = int(photos_cfg.get("bing_max_queries", 2))
            bing_urls: list[str] = []
            for query in queries[:max_queries]:
                bing_urls.extend(url for url in _bing_urls(query) if url not in bing_urls)
                if len(bing_urls) >= 16:
                    break
            _try_download_urls(
                bing_urls,
                "bing",
                cfg,
                out_dir,
                stamp,
                candidates,
                seen_urls,
                max_new=3,
                relevance_check=relevance_check,
                rejected_media=rejected_media,
            )
            log.info("Photos web : %d après Bing (%d URL(s) examinée(s))", len(candidates), len(bing_urls))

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
