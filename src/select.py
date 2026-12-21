from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .sources import SourceItem
from .state import recent_categories, recent_titles

log = logging.getLogger(__name__)

STOPWORDS = {
    "les", "des", "une", "aux", "par", "pour", "avec", "sans", "dans", "sur", "sous",
    "chez", "vers", "entre", "contre", "depuis", "pendant", "avant", "apres", "lors",
    "dont", "quoi", "cet", "cette", "ces", "son", "ses", "leur", "leurs", "nos", "vos",
    "ils", "elles", "nous", "vous", "pas", "plus", "moins", "mais", "donc", "car",
    "tout", "tous", "toute", "toutes", "etre", "avoir", "ont", "sont", "ete", "fait",
    "faire", "vont", "peuvent", "doit", "doivent", "encore", "deja", "aussi", "tres",
    "bien", "lorsque", "quand", "comment", "pourquoi", "cela", "cet", "deux", "trois",
    "premier", "premiere", "premiers", "premieres", "nouveau", "nouvelle", "nouveaux",
    "nouvelles", "info", "infos", "video", "videos", "direct", "live", "exclusif",
    "exclusive", "apres", "avec", "sans", "cest", "qu", "quil", "quelle", "quels",
    "quelles", "cest", "voici", "voila", "selon", "face", "tout", "rien",
}

CATEGORY_HINTS = (
    "immigration", "aides", "démarches", "demarches", "loi", "gouvernement", "politique",
    "société", "societe", "économie", "economie", "faits divers", "sécurité", "securite",
    "santé", "sante", "logement", "éducation", "education", "transport", "emploi",
    "international", "justice", "pouvoir d'achat", "retraites", "énergie", "energie",
)

SELECTION_SYSTEM = """Tu es rédacteur en chef de « ghorbalife », page Facebook d'information pour un public arabophone en France et en Europe.
Tu dois choisir LE meilleur sujet à publier maintenant (un seul), à partir des articles candidats fournis.

LIGNE ÉDITORIALE (à privilégier fortement) :
immigration, aides sociales, démarches administratives, lois, gouvernement, faits divers marquants, sécurité/terrorisme en France, pouvoir d'achat, santé, logement, éducation, transport, énergie, emploi — tout sujet chaud qui touche la vie quotidienne en France.
PRIORITÉ ABSOLUE : l'actualité intérieure française. Les sujets internationaux (diplomatie, déplacements de ministres à l'étranger, conflits étrangers) sont secondaires : ne les choisis que si aucun sujet intérieur fort n'est disponible dans la liste.

GRILLE DE NOTATION /100 :
- Utilité et impact concret sur la vie quotidienne en France : 30 points
- Chaleur du sujet : fraîcheur, nombre de médias qui le couvrent (champ "mentions"), présence dans Google News : 20 points
- Personnalité publique / enjeu national / institution : 20 points
- Chiffres, dates, conséquences concrètes exploitables : 15 points
- Originalité par rapport aux derniers posts et équilibre des rubriques : 15 points

À REFUSER OU NOTER TRÈS BAS :
- rumeurs non confirmées, buzz sans enjeu, people, publicité, contenus anodins ;
- faits divers glauques sans portée utile/générale ;
- sujets déjà traités récemment (liste fournie) ;
- sujets sportifs ordinaires, météo banale, horoscopes, résumés fourre-tout (« toute l'info en 2 minutes »).

Réponds STRICTEMENT en JSON :
{"top": [{"id": "c1", "score": 0, "category": "une catégorie courte en français", "reason": "justification courte"}]}
Classe uniquement les 5 meilleurs candidats, du meilleur au moins bon. N'invente aucun id."""


@dataclass
class Selection:
    item: SourceItem
    score: float
    category: str
    reason: str
    mentions: float
    google_matches: int


def _strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text or "")
    return "".join(char for char in normalized if not unicodedata.combining(char))


def tokens(text: str) -> set[str]:
    lowered = _strip_accents(str(text or "")).lower()
    result: set[str] = set()
    for token in re.findall(r"[a-z0-9]+", lowered):
        if token in STOPWORDS:
            continue
        if len(token) < 3 and not token.isdigit():
            continue
        if len(token) >= 5 and token.endswith(("s", "x")):
            token = token[:-1]
        result.add(token)
    return result


def similarity(first: str, second: str) -> float:
    left = tokens(first)
    right = tokens(second)
    if not left or not right:
        return 0.0
    intersection = len(left & right)
    union = len(left | right)
    return intersection / union if union else 0.0


def _is_candidate(item: SourceItem, now: datetime, fresh_hours: int, posted: set[str]) -> bool:
    if not item.title or len(item.title) < 18:
        return False
    if item.url in posted:
        return False
    if item.published_at is None:
        return False
    age = now - item.published_at
    if age > timedelta(hours=fresh_hours):
        return False
    if age < timedelta(hours=-1):
        return False
    lowered = item.title.lower()
    if "toute l'info en 2 minutes" in lowered or "horoscope" in lowered:
        return False
    return True


def choose_topic(
    ai_client,
    cfg: dict,
    items: list[SourceItem],
    google_titles: list[str],
    entries: list[dict],
    now: datetime | None = None,
) -> Selection | None:
    now = now or datetime.now(timezone.utc)
    selection_cfg = cfg.get("selection") or {}
    fresh_hours = int(selection_cfg.get("fresh_hours", 6))
    limit = int(selection_cfg.get("max_candidates_for_ai", 24))
    min_score = float(selection_cfg.get("min_score", 65))
    duplicate_similarity = float(selection_cfg.get("duplicate_similarity", 0.35))
    prompt_recent = int(selection_cfg.get("recent_titles_in_prompt", 12))
    prompt_google = int(selection_cfg.get("google_titles_in_prompt", 16))

    posted = {str(entry.get("article_url")) for entry in entries if entry.get("article_url")}
    candidates = [item for item in items if _is_candidate(item, now, fresh_hours, posted)]
    log.info(
        "Sélection : %d article(s) direct(aux) reçu(s), %d dans la fenêtre de %d h",
        len(items),
        len(candidates),
        fresh_hours,
    )
    if not candidates:
        return None

    # Signal de chaleur : articles qui parlent du même événement + couverture Google News
    for item in candidates:
        direct_mentions = 1
        for other in candidates:
            if other is item:
                continue
            if similarity(item.title, other.title) >= 0.30:
                direct_mentions += 1
        google_matches = sum(1 for title in google_titles if similarity(item.title, title) >= 0.28)
        item._mentions = float(round(1 + (direct_mentions - 1) + google_matches * 0.6, 1))  # type: ignore[attr-defined]
        item._google = int(google_matches)  # type: ignore[attr-defined]

    candidates.sort(
        key=lambda item: (getattr(item, "_mentions", 1.0), item.published_at or datetime.min.replace(tzinfo=timezone.utc)),
        reverse=True,
    )
    candidates = candidates[:limit]

    payload = []
    for index, item in enumerate(candidates, start=1):
        age_hours = round((now - item.published_at).total_seconds() / 3600, 1) if item.published_at else None
        payload.append(
            {
                "id": f"c{index}",
                "source": item.source,
                "age_h": age_hours,
                "mentions": getattr(item, "_mentions", 1.0),
                "google": getattr(item, "_google", 0),
                "titre": item.title,
                "extrait": item.summary[:260],
            }
        )

    recent_topics = recent_titles(entries, limit=prompt_recent)
    recent_cats = recent_categories(entries, limit=5)
    unique_google = []
    seen_g = set()
    for title in google_titles:
        key = _strip_accents(title).lower()
        if key in seen_g:
            continue
        seen_g.add(key)
        unique_google.append(title)
        if len(unique_google) >= prompt_google:
            break

    import json

    prompt = (
        "Derniers sujets déjà publiés (à ne pas refaire) : "
        + json.dumps(recent_topics, ensure_ascii=False)
        + "\nDernières rubriques publiées : "
        + json.dumps(recent_cats, ensure_ascii=False)
        + "\n\nTitres Google News France du moment (signal de chaleur) :\n"
        + "\n".join(f"- {title}" for title in unique_google)
        + "\n\nArticles candidats :\n"
        + json.dumps(payload, ensure_ascii=False, indent=1)
        + "\n\nChoisis le meilleur sujet maintenant. Rappel : impact France/vie quotidienne d'abord, pas de répétition des derniers sujets."
    )

    data = ai_client.complete_json(SELECTION_SYSTEM, prompt, temperature=0.2)
    top = data.get("top")
    if not isinstance(top, list) or not top:
        log.warning("Sélection : réponse IA sans classement exploitable (%s)", str(data)[:200])
        return None

    by_id = {f"c{index}": item for index, item in enumerate(candidates, start=1)}
    parsed: list[tuple[float, dict]] = []
    for entry in top:
        if not isinstance(entry, dict):
            continue
        candidate = by_id.get(str(entry.get("id")))
        if candidate is None:
            continue
        try:
            score = float(entry.get("score", 0))
        except (TypeError, ValueError):
            score = 0.0
        parsed.append((score, entry))
    parsed.sort(key=lambda pair: pair[0], reverse=True)

    for score, entry in parsed:
        candidate = by_id[str(entry.get("id"))]
        if score < min_score:
            log.info("Sélection : score %.0f < seuil %.0f (meilleur candidat ignoré)", score, min_score)
            break
        if any(similarity(candidate.title, previous) >= duplicate_similarity for previous in recent_topics):
            log.info("Sélection : '%s' ignoré (proche d'un sujet déjà publié)", candidate.title[:70])
            continue

        category = str(entry.get("category") or "autre").strip().lower()[:40] or "autre"
        reason = " ".join(str(entry.get("reason") or "").split())[:240]
        log.info(
            "Sujet retenu : [%.0f/100] %s | %s — %s (%s, mentions=%.1f, Google=%d)",
            score,
            category,
            candidate.title[:90],
            candidate.source,
            candidate.url,
            getattr(candidate, "_mentions", 1.0),
            getattr(candidate, "_google", 0),
        )
        return Selection(
            item=candidate,
            score=score,
            category=category,
            reason=reason,
            mentions=float(getattr(candidate, "_mentions", 1.0)),
            google_matches=int(getattr(candidate, "_google", 0)),
        )

    log.info("Sélection : aucun candidat au-dessus du seuil ou tous déjà traités.")
    return None
