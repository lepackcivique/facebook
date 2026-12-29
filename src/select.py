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
from .state import (
    important_slot_due,
    recent_categories,
    recent_sources,
    recent_titles,
    recent_tracks,
)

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

SELECTION_SYSTEM = """Tu es rédacteur en chef de « ghorbalife », page Facebook d'information en arabe destinée aux Arabophones vivant en France (Maghrébins, binationaux, communauté musulmane et tous les Arabophones de France).
Tu dois classer les sujets candidats pour choisir celui à publier maintenant, à partir des articles fournis. Un bon sujet doit être utile, surprenant, marquant ou choquant PAR LES FAITS, et donner une envie réelle de commenter ou partager.

DEUX PISTES ÉDITORIALES :
PISTE 1 — CŒUR (priorité) :
- Immigration et droits : lois immigration, titres de séjour, cartes de résident, OQTF, naturalisation, asile, régularisation, sans-papiers, regroupement familial, ANEF, préfectures, expulsion, rétention.
- Visas et voyages France ↔ Algérie/Maroc/Tunisie : visas, rendez-vous consulaires, consulats, ambassades, passeports, frontières, MRE, diaspora.
- Politique française ciblée : présidentielle 2027, Jean-Luc Mélenchon, Marine Le Pen, RN, LFI, gouvernement, Assemblée nationale, Sénat, Conseil constitutionnel.
- Lois et justice impactant directement les étrangers, immigrés, binationaux, Maghrébins ou musulmans de France.
- Communauté musulmane/maghrébine de France : mosquées, laïcité, islam de France, voile, halal, islamophobie, discriminations visant cette communauté, faits divers en France la concernant directement.
- Une actualité au Maghreb n'est acceptée que si elle touche directement les familles, binationaux ou ressortissants vivant en France.

PISTE 2 — FRANCE QUOTIDIENNE :
- Argent et budget : budget 2027, impôts, pouvoir d'achat, retraites, salaires, aides sociales, inflation, prix, banque, euro, factures.
- Transports et mobilité : péages, autoroutes, trains, carburant, permis, contrôles, sécurité routière.
- Logement, santé, école/famille, travail, consommation, rappels de produits, fraudes et arnaques.
- Société et justice française à fort retentissement national (grandes affaires, procès, enquêtes, décisions de justice, faits de société).
- Culture, histoire, patrimoine, insolite/viral France à portée nationale ou avec une histoire forte.
- Ces sujets sont valables même sans lien communautaire direct : il faut qu'ils soient utiles, concrets, marquants ou surprenants pour un Arabophone vivant en France.

REFUS CATÉGORIQUE :
- Ne retiens JAMAIS le Machrek, l'Irak ni une actualité étrangère sans lien direct avec la France ou le Maghreb.
- Refuse l'actualité locale au Maghreb ou en Espagne sans conséquence pour les Arabophones vivant en France.
- Refuse les infos locales/régionales françaises sans portée nationale ou enjeu pratique (simple marché de Noël, fête locale, petit fait divers local).
- Refuse people, sport, horoscope, publicité, tourisme promotionnel, classements, brèves anodines, concepts abstraits.
- Refuse le sensationnalisme inventé, les rumeurs, le ragebait, les accusations non soutenues et les appels artificiels à la polémique.

GRILLE DE NOTATION /100 :
- Impact/utilité concrète ou portée nationale pour les Arabophones vivant en France : 25 points
- Intérêt/intensité du fait : curieux, surprenant, injuste, révoltant ou important par les faits : 25 points
- Potentiel d'engagement : raison réaliste de commenter ou partager (expérience vécue, avis, argent, famille, injustice à réagir) : 25 points
- Chaleur de l'actualité (fraîcheur, mentions, présence Google News) : 15 points
- Originalité et équilibre par rapport aux derniers posts : 10 points

CALIBRAGE DU SCORE :
- 65 à 100 : sujet fort, priorité.
- 60 à 64 : sujet pertinent et publiable.
- 55 à 59 : seulement si intérêt réel et vérifiable (jamais pour un sujet choquant artificiel).
- Moins de 55 : à écarter.

CHAMPS OBLIGATOIRES POUR CHAQUE SUJET :
- audience_relevant : true seulement si le sujet intéresse, aide ou marque fortement un Arabophone vivant en France (pas seulement un lien communautaire direct).
- relevant : true seulement si le sujet appartient à la PISTE 1 ou à la PISTE 2.
- real_interest : true si l'information est réelle, précise et vérifiable ; false pour rumeur, buzz anodin, people, pub.
- france_impact (0-100) : impact direct/utilité/conséquence concrète ou portée nationale en France. Événement local au Maghreb/étranger sans lien France = < 40.
- interest_level (0-100) : importance et intérêt journalistique (enjeu, décision, conséquence, chiffres, histoire humaine, injustice, rupture). Abstrait, anecdotique, touristique, classement ou brève locale = < 50.
- hook_score (0-100, minimum 65) : capacité du titre/angle à susciter curiosité, surprise, indignation factuelle ou intérêt immédiat.
- engagement_score (0-100, minimum 65) : probabilité réaliste qu'un lecteur arabophone en France commente ou partage (expérience personnelle, avis, utilité à transmettre, injustice à dénoncer).
- engagement_reason : raison CONCRÈTE et spécifique (≥ 25 caractères) pour laquelle les lecteurs vont commenter ou partager. Interdit : « les gens vont commenter », « sujet important », « va créer le débat ».
- reader_reason : raison CONCRÈTE pour laquelle un lecteur voudra lire (≥ 25 caractères), pas générique.
- editorial_value : parmi ["majeur", "fort", "utile_direct", "interessant", "anecdotique", "local_hors_cible"]. "interessant" est réservé à la piste FRANCE QUOTIDIENNE (culture/insolite/société marquante) et exige interest_level ≥ 70, hook_score ≥ 70 et engagement_score ≥ 70.
- must_know : true UNIQUEMENT pour une actualité exceptionnelle de la PISTE 1 (nouvelle loi immigration, changement majeur des titres de séjour, décision importante OQTF, modification importante des aides sociales, décision gouvernementale concernant les musulmans de France). Sinon false. must_know ne dispense jamais des contrôle des faits.
- editorial_track : "coeur" ou "france_quotidienne".
- editorial_theme : une valeur exacte parmi ["immigration", "visas_voyages", "maghreb", "politique", "lois_justice", "communaute_musulmane", "faits_divers_communaute", "economie_quotidien", "transports_mobilite", "logement", "sante", "education_famille", "consommation_arnaques", "societe_justice_france", "culture_patrimoine", "insolite_viral_france", "autre"].

VERROUS OBLIGATOIRES :
- audience_relevant = true ET relevant = true.
- PISTE CŒUR : france_impact ≥ 60, interest_level ≥ 60, hook_score ≥ 65, engagement_score ≥ 65 ; editorial_value dans ["majeur", "fort", "utile_direct"].
- PISTE FRANCE QUOTIDIENNE : france_impact ≥ 55, interest_level ≥ 65, hook_score ≥ 65, engagement_score ≥ 65 ; editorial_value dans ["majeur", "fort", "utile_direct", "interessant"] ; must_know = false.
- engagement_reason et reader_reason concrètes et spécifiques.
Si UN SEUL verrou échoue, le sujet est REJETÉ quel que soit son score.

CRÉNEAU « TRÈS IMPORTANT » (chaque créneau de 4 h, 6 fois par jour 24/24) :
- Un sujet ne mérite ce créneau que s'il est exceptionnel par les FAITS : france_impact ≥ 80, interest_level ≥ 85, hook_score ≥ 75, engagement_score ≥ 75, et editorial_value = "majeur" (ou must_know = true en PISTE CŒUR).
- Ne gonfle JAMAIS les scores pour remplir ce créneau : réserve ces notes aux faits majeurs, décisions lourdes, événements très suivis ou histoires humaines exceptionnelles.
- Les autres sujets restent notés normalement selon les seuils de leur piste.

EXEMPLES DE CALIBRAGE :
- Nouvelle mesure sur les titres de séjour en France : PISTE 1, impact 95, intérêt 90, hook 85, engagement 85 → accepté, must_know possible.
- Budget 2027 : ce qui change pour votre pouvoir d'achat : PISTE 2, impact 85, intérêt 80, hook 75, engagement 80 → accepté utile_direct.
- 10 milliards d'euros de péages : où va l'argent ? : PISTE 2, impact 80, intérêt 80, hook 80, engagement 85 → accepté.
- Nouvelles coupures euro avec les bâtiments de l'UE : PISTE 2, impact 75, intérêt 70, hook 70, engagement 70 → accepté utile_direct.
- Enquête pour abus de biens sociaux chez Pimkie : PISTE 2, impact 65, intérêt 75, hook 75, engagement 75 → accepté fort ou interessant.
- Affaire Thomas Perotto : pourvoi devant la Cour de cassation, procès des accusés : PISTE 2 société/justice si les faits sont précis ; intérêt élevé, engagement élevé, jamais must_know.
- Hamza la Douane rencontre Macron aux Champs-Élysées : PISTE 2 insolite/viral seulement si l'histoire a une portée nationale et un vrai ressort humain ; hook et engagement ≥ 70 ; sinon rejeté comme buzz anodin.
- Commande d'avions en Algérie, tourisme, classement de compagnies, facture télécom locale, contrebande/rançons locales : REJETÉS.
- Accident local en Algérie sans lien France, actualité au Maghreb sans diaspora, Irak/Machrek/politique étrangère : REJETÉS.
- Marché de Noël local, petite fête régionale, fait divers local sans portée nationale : REJETÉS.
- People, sport, horoscope, publicité, rumeur, titre choc non soutenu ou ragebait : REJETÉS.
- Actualité choquante mais fondée sur un fait vérifiable (injustice, décision absurde, abus, contraste fort) : acceptée si les seuils et l'engagement sont atteints.

Réponds STRICTEMENT en JSON :
{"top": [{"id": "c1", "score": 0, "category": "catégorie courte en français", "editorial_track": "coeur", "audience_relevant": true, "relevant": true, "real_interest": true, "france_impact": 0, "interest_level": 0, "hook_score": 0, "engagement_score": 0, "engagement_reason": "raison concrète de commenter/partager", "editorial_value": "majeur", "must_know": false, "reader_reason": "raison concrète de lire", "editorial_theme": "immigration", "reason": "justification courte"}]}
Classe jusqu'à 8 meilleurs candidats de la PISTE CŒUR et jusqu'à 8 meilleurs de la PISTE FRANCE QUOTIDIENNE (16 maximum au total), du meilleur au moins bon, en respectant les deux pistes. N'invente aucun id."""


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
    editorial_track: str = ""
    slot_type: str = "normal"
    important_due: bool = False
    themes: list[str] = field(default_factory=list)
    france_impact: float = 0.0
    interest_level: float = 0.0
    hook_score: float = 0.0
    engagement_score: float = 0.0
    engagement_reason: str = ""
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
    core_quota = max(1, int(editorial_cfg.get("core_pool_quota", 12)))
    daily_quota = max(1, int(editorial_cfg.get("daily_pool_quota", 12)))
    balance_window = max(1, int(editorial_cfg.get("track_balance_window_posts", 10)))
    important_every_posts = max(1, int(editorial_cfg.get("important_slot_every_posts", 4)))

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
        item._track = editorial.match_track(getattr(item, "_themes", []))  # type: ignore[attr-defined]

    candidates.sort(
        key=lambda item: (getattr(item, "_mentions", 1.0), item.published_at or datetime.min.replace(tzinfo=timezone.utc)),
        reverse=True,
    )
    core_items = [item for item in candidates if getattr(item, "_track", "") == editorial.TRACK_CORE]
    daily_items = [item for item in candidates if getattr(item, "_track", "") == editorial.TRACK_DAILY]
    min_dt = datetime.min.replace(tzinfo=timezone.utc)
    core_sorted = sorted(
        core_items,
        key=lambda item: (
            editorial.theme_priority(getattr(item, "_themes", [])),
            getattr(item, "_mentions", 1.0),
            item.published_at or min_dt,
        ),
        reverse=True,
    )
    daily_sorted = sorted(
        daily_items,
        key=lambda item: (
            editorial.theme_priority(getattr(item, "_themes", [])),
            getattr(item, "_mentions", 1.0),
            item.published_at or min_dt,
        ),
        reverse=True,
    )
    log.info(
        "Sélection : %d candidat(s) CŒUR et %d FRANCE QUOTIDIENNE sur %d dans la fenêtre (hors piste : %d)",
        len(core_sorted),
        len(daily_sorted),
        len(candidates),
        len(candidates) - len(core_sorted) - len(daily_sorted),
    )
    if not core_sorted and not daily_sorted:
        log.info("Sélection : aucun candidat reconnu dans les deux pistes éditoriales.")
        return []
    core_pick = core_sorted[:core_quota]
    daily_pick = daily_sorted[:daily_quota]
    missing_core = max(0, core_quota - len(core_pick))
    missing_daily = max(0, daily_quota - len(daily_pick))
    if missing_core:
        daily_pick = daily_sorted[: min(len(daily_sorted), daily_quota + missing_core)]
    if missing_daily:
        core_pick = core_sorted[: min(len(core_sorted), core_quota + missing_daily)]
    ordered_source = core_pick + daily_pick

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
        "Sélection : %d candidat(s) retenus pour l'IA (%d média(x) distinct(s), max %d par média, %d CŒUR, %d FRANCE QUOTIDIENNE)",
        len(candidates),
        len({outlet_label(item.source) for item in candidates}),
        max_per_source,
        sum(1 for item in candidates if getattr(item, "_track", "") == editorial.TRACK_CORE),
        sum(1 for item in candidates if getattr(item, "_track", "") == editorial.TRACK_DAILY),
    )

    payload = []
    for index, item in enumerate(candidates, start=1):
        age_hours = round((now - item.published_at).total_seconds() / 3600, 1) if item.published_at else None
        payload.append(
            {
                "id": f"c{index}",
                "source": item.source,
                "piste": getattr(item, "_track", ""),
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
    track_history = recent_tracks(entries, limit=balance_window)
    core_recent = sum(1 for track in track_history if track == editorial.TRACK_CORE)
    daily_recent = sum(1 for track in track_history if track == editorial.TRACK_DAILY)
    if core_recent < daily_recent:
        preferred_track = editorial.TRACK_CORE
    elif daily_recent < core_recent:
        preferred_track = editorial.TRACK_DAILY
    elif track_history:
        preferred_track = editorial.TRACK_DAILY if track_history[0] == editorial.TRACK_CORE else editorial.TRACK_CORE
    else:
        preferred_track = editorial.TRACK_CORE
    log.info(
        "Sélection : équilibre 50/50 sur les %d derniers posts (%d CŒUR, %d FRANCE QUOTIDIENNE) → piste prioritaire = %s",
        len(track_history),
        core_recent,
        daily_recent,
        preferred_track,
    )
    important_due, normals_since_important = important_slot_due(entries, every_posts=important_every_posts)
    log.info(
        "Sélection : tentative très importante=%s (%d post(s) normal(aux) depuis le dernier important, cycle=%d)",
        "oui" if important_due else "non",
        normals_since_important,
        important_every_posts,
    )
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
        + "\n\nÉquilibre récent : "
        + f"{core_recent} CŒUR / {daily_recent} FRANCE QUOTIDIENNE sur les {len(track_history)} derniers posts"
        + f" — piste prioritaire pour ce créneau : {preferred_track}."
        + "\n\nTitres Google News France du moment (signal de chaleur) :\n"
        + "\n".join(f"- {title}" for title in unique_google)
        + "\n\nArticles candidats :\n"
        + json.dumps(payload, ensure_ascii=False, indent=1)
        + "\n\nClasse les candidats selon les deux pistes, la grille, le calibrage et les verrous obligatoires, avec editorial_track, audience_relevant, relevant, real_interest, france_impact, interest_level, hook_score, engagement_score, engagement_reason, editorial_value, must_know, reader_reason et editorial_theme. "
        "Retourne jusqu'à 8 meilleurs candidats CŒUR et 8 meilleurs FRANCE QUOTIDIENNE (16 maximum), même si une piste semble moins forte. "
        "Tout sujet hors des deux pistes (Machrek/Irak, actualité locale au Maghreb/à l'étranger sans lien France, people/sport/pub, ragebait) doit avoir relevant=false, audience_relevant=false et un score bas. "
        "Chaque sujet retenu doit être utile, surprenant, marquant ou choquant PAR LES FAITS et avoir une raison concrète de faire lire, commenter ou partager (hook_score >= 65, engagement_score >= 65, engagement_reason et reader_reason précises)."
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

    # Filtre : verrous éditoriaux stricts (par piste) + seuils hybrides + doublon lexical
    eligible_rows: list[dict] = []
    for score, candidate, entry in scored:
        audience_relevant = editorial.coerce_bool(entry.get("audience_relevant"))
        relevant = editorial.coerce_bool(entry.get("relevant"))
        real_interest = editorial.coerce_bool(entry.get("real_interest"))
        france_impact = editorial.coerce_score(entry.get("france_impact"))
        interest_level = editorial.coerce_score(entry.get("interest_level"))
        hook_score = editorial.coerce_score(entry.get("hook_score"))
        engagement_score = editorial.coerce_score(entry.get("engagement_score"))
        engagement_reason = " ".join(str(entry.get("engagement_reason") or "").split())[:240]
        editorial_value = str(entry.get("editorial_value") or "").strip().lower()
        must_know = editorial.coerce_bool(entry.get("must_know"))
        reader_reason = " ".join(str(entry.get("reader_reason") or "").split())[:240]
        local_themes = list(getattr(candidate, "_themes", []))
        track = getattr(candidate, "_track", "") or editorial.match_track(local_themes)
        track = editorial.normalize_track(track) or editorial.normalize_track(entry.get("editorial_track"))
        if not track:
            log.info("Sélection : [%.0f/100] écarté (piste inconnue) — %s", score, candidate.title[:80])
            continue
        gate_payload = {
            "editorial_track": track,
            "audience_relevant": audience_relevant,
            "relevant": relevant,
            "france_impact": france_impact,
            "interest_level": interest_level,
            "hook_score": hook_score,
            "engagement_score": engagement_score,
            "engagement_reason": engagement_reason,
            "editorial_value": editorial_value,
            "must_know": must_know,
            "reader_reason": reader_reason,
        }
        failures = editorial.evaluation_failures(gate_payload, editorial_cfg, track=track)
        if must_know and track != editorial.TRACK_CORE:
            failures.append("must_know=true interdit pour france_quotidienne")
        if failures:
            log.info(
                "Sélection : [%.0f/100] écarté (verrous éditoriaux %s : %s) — %s | impact=%.0f intérêt=%.0f hook=%.0f engagement=%.0f valeur=%s",
                score,
                track,
                " ; ".join(failures),
                candidate.title[:80],
                france_impact,
                interest_level,
                hook_score,
                engagement_score,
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
        important_failures = editorial.important_slot_failures(
            gate_payload, editorial_cfg, track=track
        )
        is_important = not important_failures
        eligible_rows.append(
            {
                "score": score,
                "candidate": candidate,
                "entry": entry,
                "band": band,
                "editorial_track": track,
                "important": is_important,
                "audience_relevant": audience_relevant,
                "relevant": relevant,
                "real_interest": real_interest,
                "france_impact": france_impact,
                "interest_level": interest_level,
                "hook_score": hook_score,
                "engagement_score": engagement_score,
                "engagement_reason": engagement_reason,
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

    # Rotation : tentative très importante (chaque créneau 4 h) prioritaire, puis must_know,
    # puis piste prioritaire (équilibre 50/50), 1 média distinct par slot, média frais si possible.
    ordered_rows: list[dict] = []
    remaining_rows = list(eligible_rows)
    selected_media: set[str] = set()
    use_must_priority = bool(editorial_cfg.get("must_know_priority", True))
    while remaining_rows and len(ordered_rows) < max_eligible:
        important_rows = [row for row in remaining_rows if row["important"]] if important_due else []
        must_rows = [row for row in remaining_rows if row["must_know"]] if use_must_priority else []
        if important_rows:
            important_must = [row for row in important_rows if row["must_know"]] if use_must_priority else []
            if important_must:
                tier_rows = important_must
            else:
                preferred_important = [
                    row for row in important_rows if row["editorial_track"] == preferred_track
                ]
                tier_rows = preferred_important or important_rows
        elif must_rows:
            tier_rows = must_rows
        else:
            preferred_rows = [
                row for row in remaining_rows if row["editorial_track"] == preferred_track
            ]
            tier_rows = preferred_rows or remaining_rows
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
        "Sélection : ordre des essais (important dû=%s, piste prioritaire=%s, rotation %.0f pts, cooldown %d posts = %s) = %s",
        "oui" if important_due else "non",
        preferred_track,
        rotation_margin,
        source_cooldown_posts,
        ",".join(sorted(cooldown_media)) or "aucun",
        " > ".join(
            "{source}[{track}{imp}]({score:.0f}{mk}{fresh})".format(
                source=outlet_label(row["candidate"].source),
                track=row["editorial_track"],
                imp="/IMP" if row["important"] else "",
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
        "economie_quotidien",
        "transports_mobilite",
        "logement",
        "sante",
        "education_famille",
        "consommation_arnaques",
        "societe_justice_france",
        "culture_patrimoine",
        "insolite_viral_france",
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
                return "societe_justice_france"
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
        track = row["editorial_track"]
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
            editorial_track=track,
            slot_type="important" if (important_due and row["important"]) else "normal",
            important_due=important_due,
            themes=local_themes,
            france_impact=float(row["france_impact"]),
            interest_level=float(row["interest_level"]),
            hook_score=float(row["hook_score"]),
            engagement_score=float(row["engagement_score"]),
            engagement_reason=str(row["engagement_reason"]),
            editorial_value=str(row["editorial_value"]),
            must_know=bool(row["must_know"]),
            reader_reason=str(row["reader_reason"]),
        )
        results.append(selection)
        log.info(
            "Sélection : candidat éligible [%.0f/100 · %s · %s · %s · %s] %s — %s (%s, impact=%.0f, intérêt=%.0f, hook=%.0f, engagement=%.0f, valeur=%s, must_know=%s, important=%s, %s, mentions=%.1f, Google=%d, thèmes=%s)",
            score,
            band,
            track,
            theme,
            "important" if row["important"] else "normal",
            candidate.title[:90],
            outlet_label(candidate.source),
            candidate.url,
            selection.france_impact,
            selection.interest_level,
            selection.hook_score,
            selection.engagement_score,
            selection.editorial_value,
            "oui" if selection.must_know else "non",
            "oui" if row["important"] else "non",
            "frais" if row["fresh"] else "cooldown",
            selection.mentions,
            selection.google_matches,
            ",".join(local_themes),
        )
    return results
