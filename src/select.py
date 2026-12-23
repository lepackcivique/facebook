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
- Une actualité qui se déroule au Maghreb n'est PAS rejetée automatiquement : si elle touche directement les familles, binationaux ou ressortissants vivant en France, elle peut être pertinente et importante.
- À l'inverse, une actualité locale au Maghreb sans conséquence pour les Arabophones vivant en France est hors cible.

THÈMES CŒUR :
1. Immigration et droits : lois immigration, titres de séjour, cartes de résident, OQTF, naturalisation, asile, régularisation, sans-papiers, regroupement familial, ANEF, préfectures, expulsion, rétention.
2. Visas et voyages France ↔ Algérie/Maroc/Tunisie : visas, rendez-vous consulaires, consulats, ambassades, passeports, frontières, MRE, diaspora.
3. Politique française : présidentielle 2027, Jean-Luc Mélenchon, Marine Le Pen, RN, LFI, gouvernement, Assemblée nationale, Sénat, Conseil constitutionnel.
4. Lois et justice impactant directement les étrangers, immigrés, binationaux, Maghrébins ou musulmans de France.
5. Faits divers, sécurité et justice concernant directement la communauté maghrébine, arabe ou musulmane EN FRANCE (pas un fait divers au Maghreb ou en Espagne sans lien direct avec la France).
6. Communauté musulmane de France : mosquées, laïcité, islam de France, voile, halal, discriminations, islamophobie.

GRILLE DE NOTATION /100 :
- Impact direct et conséquences concrètes sur la vie des Arabophones/Maghrébins/Musulmans vivant en France : 30 points
- Importance et intérêt journalistique (décision, enjeu, conséquence, chiffres marquants, histoire humaine forte, conflit, rupture) : 25 points
- Chaleur du sujet : fraîcheur, nombre de médias qui le couvrent (champ "mentions"), présence Google News : 20 points
- Enjeu politique, légal ou institutionnel pour la communauté : 15 points
- Originalité par rapport aux derniers posts et équilibre des thèmes : 10 points

CALIBRAGE DU SCORE :
- 65 à 100 : sujet majeur/fort pour la communauté, priorité.
- 60 à 64 : sujet pertinent mais moins chaud.
- 55 à 59 : intérêt réel et vérifiable uniquement.
- Moins de 55 : à écarter.

CHAMPS OBLIGATOIRES POUR CHAQUE SUJET :
- audience_relevant : true seulement si le sujet intéresse directement les Arabophones/Maghrébins/Musulmans vivant en France.
- relevant : true seulement si le sujet appartient au périmètre strict et aux thèmes cœur.
- real_interest : true si l'information est réelle, précise et vérifiable ; false pour rumeur, buzz, people, pub, contenu anodin.
- france_impact (0-100) : impact direct ou conséquences concrètes pour les Arabophones/Maghrébins/Musulmans vivant en France, y compris via leurs familles/binationaux, même si l'événement se déroule au Maghreb. Un événement local au Maghreb sans lien avec la France ou la diaspora = score bas (< 40).
- interest_level (0-100) : importance et intérêt journalistique (enjeu fort, décision, conséquence, chiffres marquants, histoire humaine, conflit, rupture). Une actualité abstraite, anecdotique, touristique, un classement ou une brève locale = score bas (< 50).
- editorial_value : une valeur exacte parmi ["majeur", "fort", "utile_direct", "anecdotique", "local_hors_cible"]. Seuls "majeur", "fort" et "utile_direct" sont publiables.
- must_know : true UNIQUEMENT pour une actualité exceptionnelle : nouvelle loi immigration, changement majeur des titres de séjour, décision importante OQTF, modification importante des aides sociales, décision gouvernementale concernant les musulmans de France. Sinon false.
- hook_score (0-100) : force de l'envie de lire, commenter ou partager pour un lecteur arabophone en France.
- reader_reason : réponse concrète et spécifique (pas générique) à la question : « Si cette actualité était publiée sur une page Facebook destinée aux Arabophones vivant en France, pourquoi un lecteur aurait-il envie de la lire, de la commenter ou de la partager ? » Une réponse vague comme « sujet important » ou « utile pour la communauté » est refusée.
- editorial_theme : une valeur exacte parmi ["immigration", "visas_voyages", "maghreb", "politique", "lois_justice", "communaute_musulmane", "faits_divers_communaute", "autre"].

VERROUS OBLIGATOIRES :
- audience_relevant = true ET relevant = true ;
- france_impact >= 60 ;
- interest_level >= 60 ;
- hook_score >= 60 ;
- editorial_value dans ["majeur", "fort", "utile_direct"].
Si UN SEUL de ces verrous échoue, le sujet est REJETÉ quel que soit son score et tu dois le noter sous 55.

EXEMPLES DE CALIBRAGE :
- Nouvelle mesure sur les titres de séjour en France : impact 95, intérêt 90 → accepté.
- Commande de nouveaux avions en Algérie : impact 10, intérêt 45 → rejeté.
- Actualité importante en Algérie concernant les familles franco-algériennes en France : impact 75, intérêt 85 → à examiner/accepté si le lien est concret.
- Un nouveau visa étudiant en France, une nouvelle loi immigration, une décision importante sur l'islam de France → acceptés.
- Accident en Algérie sans lien avec la France, fait divers en Espagne visant un Marocain, tourisme, classement de compagnie aérienne, facture télécom, contrebande/rançonne locale → rejetés.
- Événement politique abstrait sans conséquence concrète en France → rejeté ou très bas.

À REFUSER OU NOTER SOUS 55 :
- actualités hors cible (soldes, commerce/consommation générale, BCE/économie générale, cyberattaque générique, people, sport, météo, insolite, horoscopes, publicité) ;
- actualités étrangères sans lien avec la France/le Maghreb (Jordanie, Serbie, Islande, Machrek, Irak…) ;
- tourisme, aéroports, commandes d'avions, classements de compagnies, anecdotes télécom, contrebande/rançons locales, faits divers au Maghreb ou en Espagne sans lien France ;
- rumeurs, buzz, contenus anodins, sujets déjà traités récemment (y compris même événement reformulé par un autre média) ;
- résumés fourre-tout.

Réponds STRICTEMENT en JSON :
{"top": [{"id": "c1", "score": 0, "category": "une catégorie courte en français", "audience_relevant": true, "relevant": true, "real_interest": true, "france_impact": 0, "interest_level": 0, "hook_score": 0, "editorial_value": "majeur", "must_know": false, "reader_reason": "raison concrète liée aux lecteurs", "editorial_theme": "immigration", "reason": "justification courte"}]}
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
    france_impact: float = 0.0
    interest_level: float = 0.0
    hook_score: float = 0.0
    editorial_value: str = ""
    must_know: bool = False
    reader_reason: str = ""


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
    source_cooldown_posts = int(selection_cfg.get("source_cooldown_posts", 5))
    rotation_margin = float(selection_cfg.get("rotation_score_margin", 8))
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
        + "\n\nClasse les candidats selon la grille, le calibrage et les verrous obligatoires, avec audience_relevant, relevant, real_interest, france_impact, interest_level, hook_score, editorial_value, must_know, reader_reason et editorial_theme. "
        "Rappel : cible stricte Maghreb/immigration/visas/lois/politique ciblée/communauté maghrébine et musulmane en France ; "
        "tout sujet hors cible doit avoir relevant=false, audience_relevant=false et un score bas ; pas de répétition des derniers sujets. "
        "Un lecteur arabophone en France doit avoir une raison concrète de lire, commenter ou partager (hook_score >= 60, reader_reason précise)."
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

    # Filtre : verrous éditoriaux stricts + seuils hybrides + doublon lexical
    eligible_rows: list[dict] = []
    for score, candidate, entry in scored:
        audience_relevant = editorial.coerce_bool(entry.get("audience_relevant"))
        relevant = editorial.coerce_bool(entry.get("relevant"))
        real_interest = editorial.coerce_bool(entry.get("real_interest"))
        france_impact = editorial.coerce_score(entry.get("france_impact"))
        interest_level = editorial.coerce_score(entry.get("interest_level"))
        hook_score = editorial.coerce_score(entry.get("hook_score"))
        editorial_value = str(entry.get("editorial_value") or "").strip().lower()
        must_know = editorial.coerce_bool(entry.get("must_know"))
        reader_reason = " ".join(str(entry.get("reader_reason") or "").split())[:240]
        gate_payload = {
            "audience_relevant": audience_relevant,
            "relevant": relevant,
            "france_impact": france_impact,
            "interest_level": interest_level,
            "hook_score": hook_score,
            "editorial_value": editorial_value,
            "reader_reason": reader_reason,
        }
        failures = editorial.evaluation_failures(gate_payload, editorial_cfg)
        if failures:
            log.info(
                "Sélection : [%.0f/100] écarté (verrous éditoriaux : %s) — %s | impact=%.0f intérêt=%.0f hook=%.0f valeur=%s",
                score,
                " ; ".join(failures),
                candidate.title[:80],
                france_impact,
                interest_level,
                hook_score,
                editorial_value or "?",
            )
            continue
        band = _eligible_band(score, relevant, real_interest, selection_cfg, audience_relevant)
        if band is None:
            log.info(
                "Sélection : [%.0f/100] écarté (seuil hybride) — %s | relevant=%s audience=%s real_interest=%s",
                score,
                candidate.title[:80],
                relevant,
                audience_relevant,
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
        eligible_rows.append(
            {
                "score": score,
                "candidate": candidate,
                "entry": entry,
                "band": band,
                "audience_relevant": audience_relevant,
                "relevant": relevant,
                "real_interest": real_interest,
                "france_impact": france_impact,
                "interest_level": interest_level,
                "hook_score": hook_score,
                "editorial_value": editorial_value,
                "must_know": must_know,
                "reader_reason": reader_reason,
            }
        )

    if not eligible_rows:
        log.info("Sélection : aucun candidat éligible (verrous éditoriaux / seuils / doublons).")
        return []

    cooldown_media = (
        {outlet_label(source) for source in recent_sources(entries, source_cooldown_posts)}
        if source_cooldown_posts > 0
        else set()
    )
    for row in eligible_rows:
        row["fresh"] = outlet_label(row["candidate"].source) not in cooldown_media

    min_dt = datetime.min.replace(tzinfo=timezone.utc)

    def _quality(row: dict) -> tuple:
        return (
            row["score"],
            row["interest_level"],
            row["france_impact"],
            row["hook_score"],
            row["candidate"].published_at or min_dt,
        )

    # Rotation : palier must_know prioritaire, puis 1 média distinct par slot,
    # préférence média frais uniquement si son score est à <= rotation_margin du meilleur cooldown.
    ordered_rows: list[dict] = []
    remaining_rows = list(eligible_rows)
    selected_media: set[str] = set()
    use_must_priority = bool(editorial_cfg.get("must_know_priority", True))
    while remaining_rows and len(ordered_rows) < max_eligible:
        must_rows = [row for row in remaining_rows if row["must_know"]] if use_must_priority else []
        tier_rows = must_rows if must_rows else remaining_rows
        unseen_rows = [
            row
            for row in tier_rows
            if outlet_label(row["candidate"].source) not in selected_media
        ]
        pool = unseen_rows or tier_rows
        fresh_rows = [row for row in pool if row["fresh"]]
        cooldown_rows = [row for row in pool if not row["fresh"]]
        best_fresh = max(fresh_rows, key=_quality) if fresh_rows else None
        best_cooldown = max(cooldown_rows, key=_quality) if cooldown_rows else None
        if best_fresh is not None and best_cooldown is not None:
            if best_cooldown["score"] - best_fresh["score"] <= rotation_margin:
                chosen = best_fresh
            else:
                chosen = best_cooldown
        else:
            chosen = best_fresh or best_cooldown
        if chosen is None:
            break
        ordered_rows.append(chosen)
        remaining_rows.remove(chosen)
        selected_media.add(outlet_label(chosen["candidate"].source))

    log.info(
        "Sélection : ordre des essais (rotation %.0f pts, cooldown %d posts = %s) = %s",
        rotation_margin,
        source_cooldown_posts,
        ",".join(sorted(cooldown_media)) or "aucun",
        " > ".join(
            "{source}({score:.0f}{mk}{fresh})".format(
                source=outlet_label(row["candidate"].source),
                score=row["score"],
                mk="/MK" if row["must_know"] else "",
                fresh="/frais" if row["fresh"] else "/cooldown",
            )
            for row in ordered_rows
        ),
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
    for row in ordered_rows:
        score = float(row["score"])
        candidate: SourceItem = row["candidate"]
        entry: dict = row["entry"]
        band = row["band"]
        audience_relevant = row["audience_relevant"]
        relevant = row["relevant"]
        real_interest = row["real_interest"]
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
            diversity_bonus=0.0,
            rank_score=score,
            audience_relevant=audience_relevant,
            editorial_theme=theme,
            themes=local_themes,
            france_impact=float(row["france_impact"]),
            interest_level=float(row["interest_level"]),
            hook_score=float(row["hook_score"]),
            editorial_value=str(row["editorial_value"]),
            must_know=bool(row["must_know"]),
            reader_reason=str(row["reader_reason"]),
        )
        results.append(selection)
        log.info(
            "Sélection : candidat éligible [%.0f/100 · %s · %s] %s — %s (%s, impact=%.0f, intérêt=%.0f, hook=%.0f, valeur=%s, must_know=%s, %s, mentions=%.1f, Google=%d, thèmes=%s)",
            score,
            band,
            theme,
            candidate.title[:90],
            outlet_label(candidate.source),
            candidate.url,
            selection.france_impact,
            selection.interest_level,
            selection.hook_score,
            selection.editorial_value,
            "oui" if selection.must_know else "non",
            "frais" if row["fresh"] else "cooldown",
            selection.mentions,
            selection.google_matches,
            ",".join(local_themes),
        )
    return results
