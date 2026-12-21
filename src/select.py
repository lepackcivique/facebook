from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .outlets import outlet_label
from .sources import SourceItem
from .state import recent_categories, recent_sources, recent_titles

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
    "quelles", "voici", "voila", "selon", "face", "tout", "rien",
}

SELECTION_SYSTEM = """Tu es rédacteur en chef de « ghorbalife », page Facebook d'information pour un public arabophone en France et en Europe.
Tu dois classer les sujets candidats pour choisir celui à publier maintenant, à partir des articles fournis.

LIGNE ÉDITORIALE (à privilégier fortement) :
immigration, aides sociales, démarches administratives, lois, gouvernement, faits divers marquants, sécurité/terrorisme en France, pouvoir d'achat, santé, logement, éducation, transport, énergie, emploi — tout sujet chaud qui touche la vie quotidienne en France.
PRIORITÉ ABSOLUE : l'actualité intérieure française. Les sujets internationaux (diplomatie, déplacements de ministres à l'étranger, conflits étrangers) sont secondaires : ne les choisis que si aucun sujet intérieur fort n'est disponible dans la liste.

GRILLE DE NOTATION /100 :
- Utilité et impact concret sur la vie quotidienne en France : 30 points
- Chaleur du sujet : fraîcheur, nombre de médias qui le couvrent (champ "mentions"), présence dans Google News : 20 points
- Personnalité publique / enjeu national / institution : 20 points
- Chiffres, dates, conséquences concrètes exploitables : 15 points
- Originalité par rapport aux derniers posts et équilibre des rubriques : 15 points

CALIBRAGE DU SCORE (important) :
- 65 à 100 : sujet chaud majeur, priorité absolue.
- 60 à 64 : sujet pertinent pour la ligne éditoriale (France / vie quotidienne) mais moins chaud.
- 55 à 59 : sujet d'intérêt réel et vérifiable (fait précis, source sérieuse, enjeu concret).
- Moins de 55 : sujet à écarter.

DEUX INDICATEURS À RETOURNER POUR CHAQUE SUJET :
- relevant : true si le sujet appartient à la ligne éditoriale ci-dessus (France, vie quotidienne), sinon false.
- real_interest : true si l'information présente un intérêt réel et vérifiable (enjeu concret, faits précis, source sérieuse) ; false pour rumeur, buzz, people, pub, contenu anodin.

À REFUSER OU NOTER TRÈS BAS :
- rumeurs non confirmées, buzz sans enjeu, people, publicité, contenus anodins ;
- faits divers glauques sans portée utile/générale ;
- sujets déjà traités récemment (liste fournie, y compris le même événement reformulé) ;
- sujets sportifs ordinaires, météo banale, horoscopes, résumés fourre-tout (« toute l'info en 2 minutes »).

Réponds STRICTEMENT en JSON :
{"top": [{"id": "c1", "score": 0, "category": "une catégorie courte en français", "relevant": true, "real_interest": true, "reason": "justification courte"}]}
Classe uniquement les 6 meilleurs candidats, du meilleur au moins bon. N'invente aucun id."""


@dataclass
class Selection:
    item: SourceItem
    score: float
    category: str
    reason: str
    mentions: float
    google_matches: int
    relevant: bool = False
    real_interest: bool = False
    band: str = "priorite"
    diversity_bonus: float = 0.0
    rank_score: float = 0.0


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


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in ("true", "vrai", "oui", "1", "yes")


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


def _eligible_band(score: float, relevant: bool, real_interest: bool, cfg: dict) -> str | None:
    high = float(cfg.get("score_high", 65))
    relevant_min = float(cfg.get("score_relevant_min", 60))
    real_min = float(cfg.get("score_real_interest_min", 55))
    reject_below = float(cfg.get("reject_below", 55))
    if score >= high:
        return "priorite"
    if score >= relevant_min:
        return "pertinent" if relevant else None
    if score >= real_min and score >= reject_below:
        return "interet_reel" if real_interest else None
    return None


def choose_topics(
    ai_client,
    cfg: dict,
    items: list[SourceItem],
    google_titles: list[str],
    entries: list[dict],
    now: datetime | None = None,
) -> list[Selection]:
    """Classe les sujets (mode hybride) et renvoie jusqu'à N candidats éligibles, ordonnés."""
    now = now or datetime.now(timezone.utc)
    selection_cfg = cfg.get("selection") or {}
    fresh_hours = int(selection_cfg.get("fresh_hours", 8))
    limit = int(selection_cfg.get("max_candidates_for_ai", 24))
    duplicate_similarity = float(selection_cfg.get("duplicate_similarity", 0.35))
    prompt_recent = int(selection_cfg.get("recent_titles_in_prompt", 40))
    prompt_google = int(selection_cfg.get("google_titles_in_prompt", 16))
    max_eligible = int(selection_cfg.get("max_eligible_candidates", 5))
    max_per_source = int(selection_cfg.get("max_per_source_candidates", 3))
    diversity_window = int(selection_cfg.get("diversity_window", 5))
    fresh_bonus = float(selection_cfg.get("diversity_fresh_bonus", 8))
    recent_bonus = float(selection_cfg.get("diversity_recent_bonus", 4))

    posted = {str(entry.get("article_url")) for entry in entries if entry.get("article_url")}
    candidates = [item for item in items if _is_candidate(item, now, fresh_hours, posted)]
    log.info(
        "Sélection : %d article(s) direct(aux) reçu(s), %d dans la fenêtre de %d h",
        len(items),
        len(candidates),
        fresh_hours,
    )
    if not candidates:
        return []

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
    if max_per_source > 0:
        capped: list[SourceItem] = []
        per_source: dict[str, int] = {}
        for item in candidates:
            label = outlet_label(item.source)
            if per_source.get(label, 0) >= max_per_source:
                continue
            per_source[label] = per_source.get(label, 0) + 1
            capped.append(item)
            if len(capped) >= limit:
                break
        candidates = capped
    else:
        candidates = candidates[:limit]
    log.info(
        "Sélection : %d candidat(s) retenus pour l'IA (max %d par média)",
        len(candidates),
        max_per_source,
    )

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

    prompt = (
        "Derniers sujets déjà publiés (NE PAS refaire le même événement, même formulé autrement) : "
        + json.dumps(recent_topics, ensure_ascii=False)
        + "\nDernières rubriques publiées : "
        + json.dumps(recent_cats, ensure_ascii=False)
        + "\n\nTitres Google News France du moment (signal de chaleur) :\n"
        + "\n".join(f"- {title}" for title in unique_google)
        + "\n\nArticles candidats :\n"
        + json.dumps(payload, ensure_ascii=False, indent=1)
        + "\n\nClasse les candidats selon la grille et le calibrage, avec relevant et real_interest. "
        "Rappel : impact France/vie quotidienne d'abord, pas de répétition des derniers sujets."
    )

    data = ai_client.complete_json(SELECTION_SYSTEM, prompt, temperature=0.2)
    top = data.get("top")
    if not isinstance(top, list) or not top:
        log.warning("Sélection : réponse IA sans classement exploitable (%s)", str(data)[:200])
        return []

    by_id = {f"c{index}": item for index, item in enumerate(candidates, start=1)}
    scored: list[tuple[float, SourceItem, dict]] = []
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
        scored.append((score, candidate, entry))

    # Filtre : éligibilité hybride + doublon déterministe + doublon sémantique signalé par l'IA
    eligible_entries: list[tuple[float, SourceItem, dict]] = []
    for score, candidate, entry in scored:
        relevant = _as_bool(entry.get("relevant"))
        real_interest = _as_bool(entry.get("real_interest"))
        band = _eligible_band(score, relevant, real_interest, selection_cfg)
        if band is None:
            log.info(
                "Sélection : [%.0f/100] écarté (seuil hybride) — %s | relevant=%s real_interest=%s",
                score,
                candidate.title[:80],
                relevant,
                real_interest,
            )
            continue
        duplicate = False
        for previous in recent_topics:
            if similarity(candidate.title, previous) >= duplicate_similarity:
                log.info(
                    "Sélection : [%.0f/100] écarté (doublon probable de « %s ») — %s",
                    score,
                    previous[:70],
                    candidate.title[:70],
                )
                duplicate = True
                break
        if duplicate:
            continue
        eligible_entries.append((score, candidate, entry))

    if not eligible_entries:
        log.info("Sélection : aucun candidat éligible (seuils hybrides / doublons).")
        return []

    # Diversité des médias : bonus si la source n'a pas été publiée dans les derniers posts
    recent_media = [outlet_label(source) for source in recent_sources(entries, diversity_window)]

    def _source_bonus(source: str) -> float:
        label = outlet_label(source)
        if not recent_media:
            return 0.0
        if label == recent_media[0]:
            return 0.0
        occurrences = recent_media.count(label)
        if occurrences == 0:
            return fresh_bonus
        if occurrences == 1:
            return recent_bonus
        return 0.0

    # Tri : score ajusté (score + bonus diversité), puis bonus, puis score brut, puis récence
    ranked: list[tuple[float, float, float, SourceItem, dict]] = []
    for score, candidate, entry in eligible_entries:
        bonus = _source_bonus(candidate.source)
        ranked.append((score + bonus, bonus, score, candidate, entry))
    ranked.sort(
        key=lambda row: (
            row[0],
            row[1],
            row[2],
            row[3].published_at or datetime.min.replace(tzinfo=timezone.utc),
        ),
        reverse=True,
    )
    ordered = ranked[:max_eligible]

    results: list[Selection] = []
    for rank_score, bonus, score, candidate, entry in ordered:
        relevant = _as_bool(entry.get("relevant"))
        real_interest = _as_bool(entry.get("real_interest"))
        band = _eligible_band(score, relevant, real_interest, selection_cfg) or "priorite"
        category = str(entry.get("category") or "autre").strip().lower()[:40] or "autre"
        reason = " ".join(str(entry.get("reason") or "").split())[:240]
        selection = Selection(
            item=candidate,
            score=score,
            category=category,
            reason=reason,
            mentions=float(getattr(candidate, "_mentions", 1.0)),
            google_matches=int(getattr(candidate, "_google", 0)),
            relevant=relevant,
            real_interest=real_interest,
            band=band,
            diversity_bonus=bonus,
            rank_score=rank_score,
        )
        results.append(selection)
        log.info(
            "Sélection : candidat éligible [%.0f/100 · %s] %s — %s (%s, rang=%.1f, bonus=+%.0f, mentions=%.1f, Google=%d)",
            score,
            band,
            candidate.title[:90],
            outlet_label(candidate.source),
            candidate.url,
            rank_score,
            bonus,
            selection.mentions,
            selection.google_matches,
        )
    return results
