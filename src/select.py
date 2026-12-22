from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import editorial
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

SELECTION_SYSTEM = """Tu es rédacteur en chef de « ghorbalife », page Facebook d'information pour la communauté maghrébine et musulmane arabophone vivant en France.
Tu dois classer les sujets candidats pour choisir celui à publier maintenant, à partir des articles fournis.

PÉRIMÈTRE STRICT : Algérie, Maroc, Tunisie, diaspora maghrébine en France et communauté musulmane de France.
- Ne retiens JAMAIS le Machrek, l'Irak ni une actualité étrangère sans lien direct avec la France ou le Maghreb.
- Ne retiens pas la vie quotidienne française générale si elle ne touche pas directement cette communauté.

THÈMES CŒUR (à privilégier fortement) :
1. Immigration et droits : lois immigration, titres de séjour, cartes de résident, OQTF, naturalisation, asile, régularisation, sans-papiers, regroupement familial, ANEF, préfectures, expulsion, rétention.
2. Visas et voyages France ↔ Algérie/Maroc/Tunisie : visas, rendez-vous consulaires, consulats, ambassades, passeports, frontières, liaisons aériennes, MRE, diaspora.
3. Politique française : présidentielle 2027, Jean-Luc Mélenchon, Marine Le Pen, RN, LFI, gouvernement, Assemblée nationale, Sénat, Conseil constitutionnel.
4. Lois et justice impactant directement les étrangers, immigrés, binationaux, Maghrébins ou musulmans de France.
5. Faits divers, sécurité et justice concernant directement la communauté maghrébine, arabe ou musulmane en France.
6. Communauté musulmane de France : mosquées, laïcité, islam de France, voile, halal, discriminations, islamophobie.

GRILLE DE NOTATION /100 :
- Impact direct sur la communauté maghrébine/musulmane en France : 35 points
- Chaleur du sujet : fraîcheur, nombre de médias qui le couvrent (champ "mentions"), présence Google News : 20 points
- Enjeu politique, légal ou institutionnel pour la communauté : 20 points
- Chiffres, dates, conséquences concrètes exploitables : 10 points
- Originalité par rapport aux derniers posts et équilibre des thèmes : 15 points

CALIBRAGE DU SCORE (important) :
- 65 à 100 : sujet chaud majeur pour la communauté, priorité absolue.
- 60 à 64 : sujet pertinent pour la ligne éditoriale (immigration, visas, lois, politique, communauté) mais moins chaud.
- 55 à 59 : sujet d'intérêt réel et vérifiable touchant directement la communauté.
- Moins de 55 : sujet à écarter.

INDICATEURS OBLIGATOIRES À RETOURNER POUR CHAQUE SUJET :
- audience_relevant : true seulement si le sujet intéresse directement la communauté maghrébine/musulmane arabophone vivant en France.
- relevant : true seulement si le sujet appartient au périmètre strict et aux thèmes cœur ci-dessus ; sinon false.
- real_interest : true si l'information présente un intérêt réel et vérifiable (fait précis, source sérieuse, enjeu concret) ; false pour rumeur, buzz, people, pub, contenu anodin.
- editorial_theme : une valeur exacte parmi ["immigration", "visas_voyages", "maghreb", "politique", "lois_justice", "communaute_musulmane", "faits_divers_communaute", "autre"].
IMPORTANT : si relevant=false OU audience_relevant=false, le sujet est REJETÉ quel que soit son score.

À REFUSER OU NOTER TRÈS BAS :
- toute actualité hors cible : soldes, commerce/consommation générale, BCE/économie générale, cyberattaque générique sans impact sur la communauté, people, sport, météo banale, insolite, horoscopes, publicité ;
- actualités étrangères sans lien direct avec la France ou le Maghreb (Jordanie, Serbie, Islande, Machrek, Irak, etc.) ;
- actualités locales du Maghreb sans lien avec la France, les visas France↔Maghreb, la diaspora en France ou les binationaux (tourisme Maroc-Thaïlande, politique interne algérienne/marocaine/tunisienne sans impact diaspora, sport local) ;
- actualité française générale sans impact direct identifié sur les immigrés, binationaux, Maghrébins ou musulmans de France ;
- rumeurs non confirmées, buzz sans enjeu, contenus anodins ;
- faits divers glauques sans portée utile ou sans lien avec la communauté ;
- sujets déjà traités récemment (liste fournie, y compris le même événement reformulé par un autre média) ;
- résumés fourre-tout (« toute l'info en 2 minutes »).

Réponds STRICTEMENT en JSON :
{"top": [{"id": "c1", "score": 0, "category": "une catégorie courte en français", "audience_relevant": true, "relevant": true, "real_interest": true, "editorial_theme": "immigration", "reason": "justification courte"}]}
Classe uniquement les 8 meilleurs candidats, du meilleur au moins bon. N'invente aucun id."""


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
    audience_relevant: bool = False
    editorial_theme: str = ""
    themes: list[str] = field(default_factory=list)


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


def _eligible_band(
    score: float,
    relevant: bool,
    real_interest: bool,
    cfg: dict,
    audience_relevant: bool = True,
) -> str | None:
    if not relevant or not audience_relevant:
        return None
    high = float(cfg.get("score_high", 65))
    relevant_min = float(cfg.get("score_relevant_min", 60))
    real_min = float(cfg.get("score_real_interest_min", 55))
    reject_below = float(cfg.get("reject_below", 55))
    if score >= high:
        return "priorite"
    if score >= relevant_min:
        return "pertinent"
    if score >= real_min and score >= reject_below and real_interest:
        return "interet_reel"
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
    max_eligible = int(selection_cfg.get("max_eligible_candidates", 8))
    max_per_source = int(selection_cfg.get("max_per_source_candidates", 2))
    diversity_window = int(selection_cfg.get("diversity_window", 5))
    source_cooldown_posts = int(selection_cfg.get("source_cooldown_posts", 5))
    fresh_bonus = float(selection_cfg.get("diversity_fresh_bonus", 8))
    recent_bonus = float(selection_cfg.get("diversity_recent_bonus", 4))
    editorial_cfg = cfg.get("editorial") or {}
    strict_audience = bool(editorial_cfg.get("strict_audience", True))
    thematic_quota = max(1, int(editorial_cfg.get("thematic_pool_quota", 20)))
    min_thematic = max(1, int(editorial_cfg.get("min_thematic_candidates", 8)))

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

    for item in candidates:
        item._themes = editorial.match_themes(item.title, item.summary)  # type: ignore[attr-defined]

    candidates.sort(
        key=lambda item: (getattr(item, "_mentions", 1.0), item.published_at or datetime.min.replace(tzinfo=timezone.utc)),
        reverse=True,
    )
    thematic = [item for item in candidates if editorial.is_core_themes(getattr(item, "_themes", []))]
    non_thematic = [item for item in candidates if not editorial.is_core_themes(getattr(item, "_themes", []))]
    thematic_sorted = sorted(
        thematic,
        key=lambda item: (
            editorial.theme_priority(getattr(item, "_themes", [])),
            getattr(item, "_mentions", 1.0),
            item.published_at or datetime.min.replace(tzinfo=timezone.utc),
        ),
        reverse=True,
    )
    log.info(
        "Sélection : %d candidat(s) cœur de cible Maghreb/immigration/visas/communauté sur %d dans la fenêtre",
        len(thematic),
        len(candidates),
    )
    if strict_audience and len(thematic) >= min_thematic:
        ordered_source = thematic_sorted
    elif strict_audience:
        ordered_source = thematic_sorted + non_thematic
    else:
        ordered_source = thematic_sorted[:thematic_quota] + non_thematic + thematic_sorted[thematic_quota:]

    if max_per_source > 0:
        groups: dict[str, list[SourceItem]] = {}
        group_order: list[str] = []
        for item in ordered_source:
            label = outlet_label(item.source)
            if label not in groups:
                groups[label] = []
                group_order.append(label)
            if len(groups[label]) < max_per_source:
                groups[label].append(item)
        capped: list[SourceItem] = []
        round_index = 0
        while len(capped) < limit:
            added = False
            for label in group_order:
                group = groups[label]
                if round_index < len(group):
                    capped.append(group[round_index])
                    added = True
                    if len(capped) >= limit:
                        break
            if not added:
                break
            round_index += 1
        candidates = capped
    else:
        candidates = ordered_source[:limit]
    log.info(
        "Sélection : %d candidat(s) retenus pour l'IA (%d média(x) distinct(s), max %d par média, %d cœur de cible)",
        len(candidates),
        len({outlet_label(item.source) for item in candidates}),
        max_per_source,
        sum(1 for item in candidates if editorial.is_core_themes(getattr(item, "_themes", []))),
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
                "themes": sorted(getattr(item, "_themes", [])),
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
        + "\n\nClasse les candidats selon la grille et le calibrage, avec audience_relevant, relevant, real_interest et editorial_theme. "
        "Rappel : cible stricte Maghreb/immigration/visas/lois/politique ciblée/communauté maghrébine et musulmane en France ; "
        "tout sujet hors cible doit avoir relevant=false et audience_relevant=false ; pas de répétition des derniers sujets."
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
        audience_relevant = _as_bool(entry.get("audience_relevant"))
        relevant = _as_bool(entry.get("relevant"))
        real_interest = _as_bool(entry.get("real_interest"))
        band = _eligible_band(score, relevant, real_interest, selection_cfg, audience_relevant)
        if band is None:
            log.info(
                "Sélection : [%.0f/100] écarté (seuil hybride/audience) — %s | relevant=%s audience=%s real_interest=%s themes=%s",
                score,
                candidate.title[:80],
                relevant,
                audience_relevant,
                real_interest,
                ",".join(getattr(candidate, "_themes", [])),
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

    # Diversité des médias : cooldown strict (derniers posts) + bonus de fraîcheur
    recent_media = [outlet_label(source) for source in recent_sources(entries, diversity_window)]
    cooldown_media = (
        {outlet_label(source) for source in recent_sources(entries, source_cooldown_posts)}
        if source_cooldown_posts > 0
        else set()
    )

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

    # Tri : médias hors cooldown d'abord, puis score ajusté, bonus, score brut, récence
    ranked: list[tuple[int, float, float, float, SourceItem, dict]] = []
    for score, candidate, entry in eligible_entries:
        label = outlet_label(candidate.source)
        bonus = _source_bonus(candidate.source)
        cooldown_tier = 1 if label in cooldown_media else 0
        ranked.append((cooldown_tier, score + bonus, bonus, score, candidate, entry))
    ranked.sort(
        key=lambda row: (
            -row[0],
            row[1],
            row[2],
            row[3],
            row[4].published_at or datetime.min.replace(tzinfo=timezone.utc),
        ),
        reverse=True,
    )
    ordered: list[tuple[int, float, float, float, SourceItem, dict]] = []
    seen_media: set[str] = set()
    for row in ranked:
        label = outlet_label(row[4].source)
        if label in seen_media:
            continue
        ordered.append(row)
        seen_media.add(label)
        if len(ordered) >= max_eligible:
            break
    # Si moins de médias distincts éligibles que max_eligible, on complète par les meilleurs restants.
    if len(ordered) < max_eligible:
        for row in ranked:
            if row in ordered:
                continue
            ordered.append(row)
            if len(ordered) >= max_eligible:
                break
    log.info(
        "Sélection : ordre des essais médias = %s (cooldown %d posts = %s)",
        " > ".join(outlet_label(row[4].source) for row in ordered),
        source_cooldown_posts,
        ",".join(sorted(cooldown_media)) or "aucun",
    )

    allowed_themes = {
        "immigration",
        "visas_voyages",
        "maghreb",
        "politique",
        "lois_justice",
        "communaute_musulmane",
        "faits_divers_communaute",
        "autre",
    }

    def _normalize_theme(raw_theme: object, local_themes: list[str]) -> str:
        raw = str(raw_theme or "").strip().lower()
        if raw in allowed_themes:
            return raw
        for item in local_themes:
            if item in allowed_themes:
                return item
            if item == "faits_divers":
                return "faits_divers_communaute"
        return "autre"

    results: list[Selection] = []
    for cooldown_tier, rank_score, bonus, score, candidate, entry in ordered:
        audience_relevant = _as_bool(entry.get("audience_relevant"))
        relevant = _as_bool(entry.get("relevant"))
        real_interest = _as_bool(entry.get("real_interest"))
        band = _eligible_band(score, relevant, real_interest, selection_cfg, audience_relevant) or "priorite"
        category = str(entry.get("category") or "autre").strip().lower()[:40] or "autre"
        local_themes = list(getattr(candidate, "_themes", []))
        theme = _normalize_theme(entry.get("editorial_theme"), local_themes)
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
            audience_relevant=audience_relevant,
            editorial_theme=theme,
            themes=local_themes,
        )
        results.append(selection)
        log.info(
            "Sélection : candidat éligible [%.0f/100 · %s · %s] %s — %s (%s, rang=%.1f, bonus=+%.0f, cooldown=%s, mentions=%.1f, Google=%d, thèmes=%s)",
            score,
            band,
            theme,
            candidate.title[:90],
            outlet_label(candidate.source),
            candidate.url,
            rank_score,
            bonus,
            "oui" if cooldown_tier else "non",
            selection.mentions,
            selection.google_matches,
            ",".join(local_themes),
        )
    return results
