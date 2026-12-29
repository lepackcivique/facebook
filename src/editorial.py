from __future__ import annotations

import re
import unicodedata
from typing import Any

CORE_THEMES = {
    "immigration",
    "visas_voyages",
    "maghreb",
    "politique",
    "communaute_musulmane",
}

DAILY_THEMES = {
    "economie_quotidien",
    "transports_mobilite",
    "logement",
    "sante",
    "education_famille",
    "consommation_arnaques",
    "societe_justice_france",
    "culture_patrimoine",
    "insolite_viral_france",
}

DAILY_TRACK_THEMES = DAILY_THEMES | {"lois_justice", "faits_divers"}

TRACK_CORE = "coeur"
TRACK_DAILY = "france_quotidienne"

THEME_PRIORITY = {
    "immigration": 5,
    "visas_voyages": 4,
    "maghreb": 4,
    "politique": 4,
    "communaute_musulmane": 4,
    "lois_justice": 2,
    "faits_divers": 1,
    "economie_quotidien": 2,
    "transports_mobilite": 2,
    "logement": 2,
    "sante": 2,
    "education_famille": 2,
    "consommation_arnaques": 2,
    "societe_justice_france": 2,
    "culture_patrimoine": 1,
    "insolite_viral_france": 1,
}

THEME_KEYWORDS: dict[str, tuple[str, ...]] = {
    "immigration": (
        "immigration", "immigre", "immigres", "immigree", "immigrees",
        "titre de sejour", "titres de sejour", "carte de sejour", "cartes de sejour",
        "carte de resident", "carte de residente", "carte pluriannuelle",
        "oqtf", "obligation de quitter", "obligation de quitter le territoire",
        "naturalisation", "naturalisations", "decret de naturalisation",
        "asile", "droit d asile", "demandeur d asile", "demandeurs d asile",
        "demandeuse d asile", "demandeuses d asile", "demande d asile",
        "protection subsidiaire", "refugie", "refugies", "refugiee", "refugiees",
        "sans papier", "sans papiers", "sans papiers", "regularisation", "regularisations",
        "regroupement familial", "reunification familiale", "anef",
        "prefecture", "prefectures", "expulsion", "expulsions", "expulse", "expulsee",
        "retention administrative", "centre de retention", "eloignement",
        "etranger en situation", "ressortissant etranger", "ressortissants etrangers",
        "ressortissante etrangere", "ressortissantes etrangeres",
        "entree sur le territoire", "sejour irregulier", "ceseda", "code de l entree",
        "loi immigration", "loi sur l immigration", "loi asile", "loi asile et immigration",
        "aide au retour", "prime au retour", "titre de voyage", "document de voyage",
        "apatride", "apatrides", "regulier", "regularises", "regularisee",
    ),
    "visas_voyages": (
        "visa", "visas", "demande de visa", "rendez vous visa", "rendez vous consulaire",
        "consulat", "consulats", "consulaire", "ambassade", "ambassades",
        "passeport", "passeports", "titre de voyage",
        "frontiere", "frontieres", "voyage", "voyages", "voyager", "voyageurs",
        "vol", "vols", "liaison aerienne", "liaisons aeriennes", "desserte",
        "air algerie", "royal air maroc", "tunisair", "transavia", "ryanair",
        "billet d avion", "billets d avion", "retour au pays", "retour au maroc",
        "retour en algerie", "retour en tunisie", "estivage", "vacances",
        "vacanciers", "vacancieres", "mre", "marocains du monde",
    ),
    "maghreb": (
        "algerie", "algerien", "algerienne", "algeriens", "algeriennes",
        "maroc", "marocain", "marocaine", "marocains", "marocaines",
        "tunisie", "tunisien", "tunisienne", "tunisiens", "tunisiennes",
        "maghreb", "maghrebin", "maghrebine", "maghrebins", "maghrebines",
        "nord africain", "nord africaine", "nord africains", "nord africaines",
        "franco algerien", "franco algerienne", "franco algeriens", "franco algeriennes",
        "franco marocain", "franco marocaine", "franco marocains", "franco marocaines",
        "franco tunisien", "franco tunisienne", "franco tunisiens", "franco tunisiennes",
        "diaspora maghrebine", "diaspora algerienne", "diaspora marocaine", "diaspora tunisienne",
        "communautes maghrebines", "communaute maghrebine",
        "algeriens de france", "marocains de france", "tunisiens de france",
        "travailleurs algeriens", "travailleurs marocains", "travailleurs tunisiens",
    ),
    "politique": (
        "melenchon", "jean luc melenchon",
        "marine le pen", "le pen", "rassemblement national", "front national",
        "lfi", "la france insoumise",
        "presidentielle", "election presidentielle", "presidentielle 2027",
        "candidats presidentielle", "candidate presidentielle",
        "ministre de l interieur", "ministre de la justice",
    ),
    "lois_justice": (
        "loi", "lois", "projet de loi", "proposition de loi", "decret", "decrets",
        "ordonnance", "assemblee nationale", "senat", "parlement",
        "conseil constitutionnel", "conseil d etat", "qpc", "ceseda",
        "code civil", "code penal", "code du travail", "code de la nationalite",
        "justice", "tribunal", "tribunaux", "cour d appel", "cour de cassation",
        "procureur", "parquet", "juge", "jugement", "arret", "condamnation",
        "condamne", "condamnee", "mis en examen", "mise en examen",
        "garde a vue", "instruction", "proces", "jurisprudence",
    ),
    "communaute_musulmane": (
        "communaute musulmane", "communautes musulmanes", "musulmans de france",
        "musulman", "musulmane", "musulmans", "musulmanes",
        "islam", "islam de france", "culte musulman", "cfcm",
        "mosquee", "mosquees", "imam", "imams", "salle de priere",
        "laicite", "halal", "voile", "voiles", "hijab", "abaya", "burqa", "niqab",
        "ramadan", "aid el fitr", "aid el kebir", "aid el adha",
        "islamophobie", "foulard",
    ),
    "faits_divers": (
        "agression", "agressions", "agresse", "agressee",
        "meurtre", "meurtres", "assassinat", "assassinats",
        "viol", "viols", "violence", "violences", "rixe", "fusillade",
        "coups de couteau", "couteau", "attentat", "attentats", "terrorisme",
        "trafic", "trafics", "drogue", "stupefiants", "braquage", "cambriolage",
        "enlevement", "sequestration", "homicide", "mort", "blesse", "blessee",
        "urgence absolue", "hospitalise", "hospitalisee", "garde a vue",
        "condamne", "condamnation", "proces", "enquete", "police", "gendarmerie",
        "incendie", "accident", "chute", "intoxication", "bagarre",
    ),
    "economie_quotidien": (
        "budget", "budget 2027", "budget de l etat", "pouvoir d achat",
        "impot", "impots", "fiscalite", "impot sur le revenu",
        "retraite", "retraites", "pension", "pensions", "salaire", "salaires", "smic",
        "aides sociales", "allocations", "prime d activite", "apl",
        "inflation", "prix", "euro", "euros", "billets", "coupures",
        "banque", "banques", "epargne", "livret a", "credit", "taux",
        "assurance", "assurances", "mutuelle", "facture", "factures",
        "electricite", "gaz", "taxe", "taxes", "prelevement", "prelevements",
        "deficit public", "dette publique",
    ),
    "transports_mobilite": (
        "peage", "peages", "autoroute", "autoroutes", "carburant", "essence", "diesel",
        "train", "trains", "sncf", "rer", "metro", "tramway", "bus",
        "greve des transports", "transport", "transports", "mobilite",
        "permis de conduire", "permis", "controle technique", "zfe",
        "zone a faibles emissions", "malus ecologique", "voiture", "voitures",
        "radar", "radars", "amende", "amendes", "securite routiere", "bison fute",
        "covoiturage", "velo", "piste cyclable", "taxi", "taxis",
    ),
    "logement": (
        "logement", "logements", "loyer", "loyers", "immobilier", "hlm",
        "logement social", "dpe", "diagnostic de performance energetique",
        "encadrement des loyers", "gel des loyers", "expulsion locative",
        "proprietaire", "proprietaires", "locataire", "locataires", "copropriete",
        "taxe fonciere", "construction", "urbanisme", "habitat",
        "sans abri", "hebergement d urgence",
    ),
    "sante": (
        "sante", "hopital", "hopitaux", "medecin", "medecins", "medecin traitant",
        "desert medical", "urgences", "securite sociale", "assurance maladie",
        "remboursement", "medicament", "medicaments", "pharmacie", "mutuelle",
        "vaccin", "carte vitale", "samu", "ehpad", "handicap", "arret maladie",
        "soins", "patient", "patients",
    ),
    "education_famille": (
        "ecole", "ecoles", "college", "lycee", "universite", "parcoursup",
        "cantine", "cantines", "enseignant", "enseignants", "professeur", "professeurs",
        "education nationale", "rentree scolaire", "vacances scolaires",
        "bourse", "bourses", "creche", "creches", "garde d enfants",
        "allocation de rentree", "famille monoparentale", "petite enfance",
        "aide sociale a l enfance", "protection de l enfance",
    ),
    "consommation_arnaques": (
        "consommation", "consommateur", "consommateurs", "consommatrice", "consommatrices",
        "rappel produit", "rappel de produit", "rappels produits", "rappel conso",
        "arnaque", "arnaques", "fraude", "fraudes", "contrefacon", "contrefacons",
        "litige", "litiges", "surfacturation", "dgccrf", "pimkie", "garantie",
        "remboursement", "dropshipping", "demarchage", "spam",
    ),
    "societe_justice_france": (
        "fait de societe", "faits de societe", "societe francaise", "debats de societe",
        "affaire", "scandale", "polemique", "abus de biens sociaux",
        "violences conjugales", "feminicide", "feminicides", "harcelement",
        "racisme", "discriminations", "discrimination", "victime", "victimes",
        "prevenu", "prevenus", "accuse", "accuses", "avocat", "avocats",
        "cour d assises", "assises", "cour de cassation", "cour d appel",
        "pourvoi", "prison", "peine", "peines",
    ),
    "culture_patrimoine": (
        "culture", "culturel", "culturelle", "patrimoine", "histoire", "historique",
        "musee", "musees", "cinema", "film", "films", "festival", "festivals",
        "livre", "livres", "litterature", "theatre", "exposition", "expositions",
        "monument", "monuments", "chateau", "chateaux", "cathedrale", "notre dame",
        "louvre", "commemoration", "anniversaire", "tradition", "traditions",
        "art", "arts", "peinture", "musique", "spectacle", "spectacles",
    ),
    "insolite_viral_france": (
        "insolite", "viral", "viraux", "buzz", "phenomene", "incroyable",
        "surprenant", "surprenante", "etonnant", "etonnante", "meme", "memes",
        "reseau social", "reseaux sociaux", "video virale", "videos virales",
        "tiktok", "influenceur", "influenceurs",
    ),
}

STOPWORDS = {
    "les", "des", "une", "aux", "par", "pour", "avec", "sans", "dans", "sur", "sous",
    "chez", "vers", "entre", "contre", "depuis", "pendant", "avant", "apres", "lors",
    "dont", "quoi", "cet", "cette", "ces", "son", "ses", "leur", "leurs", "nos", "vos",
    "ils", "elles", "nous", "vous", "pas", "plus", "moins", "mais", "donc", "car",
    "tout", "tous", "toute", "toutes", "etre", "avoir", "ont", "sont", "ete", "fait",
    "faire", "vont", "peuvent", "doit", "doivent", "encore", "deja", "aussi", "tres",
    "bien", "cela", "deux", "trois", "premier", "premiere", "nouveau", "nouvelle",
    "info", "infos", "video", "direct", "live", "selon", "face", "apres", "cest",
    "qu", "quil", "quelle", "quels", "quelles", "voici", "voila", "dit", "elle", "lui",
}


def _strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(char for char in normalized if not unicodedata.combining(char))


def _normalize(text: Any) -> str:
    value = _strip_accents(str(text or "")).lower()
    value = value.replace("’", " ").replace("'", " ").replace("-", " ").replace("_", " ")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def _compile(keywords: tuple[str, ...]) -> re.Pattern[str]:
    variants = sorted({_normalize(item) for item in keywords if _normalize(item)}, key=len, reverse=True)
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(re.escape(item) for item in variants) + r")(?![a-z0-9])")


THEME_PATTERNS = {theme: _compile(keywords) for theme, keywords in THEME_KEYWORDS.items()}


def match_themes(title: str, summary: str = "") -> list[str]:
    text = _normalize(f"{title or ''} {summary or ''}")
    if not text:
        return []
    matched = [theme for theme, pattern in THEME_PATTERNS.items() if pattern.search(text)]
    return sorted(matched)


def is_core_themes(themes: list[str] | tuple[str, ...] | set[str]) -> bool:
    return bool(set(themes) & CORE_THEMES)


def normalize_track(value: Any) -> str:
    raw = str(value or "").strip().lower()
    if raw in {"coeur", "cœur", "core"}:
        return TRACK_CORE
    if raw in {"france_quotidienne", "france_quotidien", "quotidien", "quotidienne", "daily"}:
        return TRACK_DAILY
    return ""


def match_track(themes: list[str] | tuple[str, ...] | set[str]) -> str:
    matched = set(themes or [])
    if matched & CORE_THEMES:
        return TRACK_CORE
    if matched & DAILY_TRACK_THEMES:
        return TRACK_DAILY
    return ""


def theme_priority(themes: list[str] | tuple[str, ...] | set[str]) -> int:
    return sum(THEME_PRIORITY.get(theme, 0) for theme in set(themes))


def event_tokens(text: str) -> set[str]:
    tokens = set()
    for token in _normalize(text).split():
        if token in STOPWORDS or len(token) < 3:
            continue
        if len(token) >= 5 and token.endswith(("s", "x")):
            token = token[:-1]
        tokens.add(token)
    return tokens


def event_signature(title: str) -> str:
    tokens = sorted(event_tokens(title))
    return "-".join(tokens[:10])[:120] or "evenement"


def coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in ("true", "vrai", "oui", "yes", "1")


def coerce_score(value: Any, default: float = 0.0) -> float:
    if isinstance(value, (int, float)):
        score = float(value)
    else:
        match = re.search(r"-?\d+(?:[.,]\d+)?", str(value or ""))
        if not match:
            return float(default)
        try:
            score = float(match.group(0).replace(",", "."))
        except ValueError:
            return float(default)
    return max(0.0, min(100.0, score))


DEFAULT_ALLOWED_EDITORIAL_VALUES = ("majeur", "fort", "utile_direct")
DEFAULT_DAILY_ALLOWED_EDITORIAL_VALUES = ("majeur", "fort", "utile_direct", "interessant")
GENERIC_READER_REASONS = {
    "sujet important",
    "actualite importante",
    "information importante",
    "utile pour la communaute",
    "interessant",
    "tres important",
    "pour informer",
    "actualite chaude",
    "sujet pertinent",
}
GENERIC_ENGAGEMENT_REASONS = {
    "sujet important",
    "actualite importante",
    "information importante",
    "utile pour la communaute",
    "les gens vont commenter",
    "les lecteurs vont reagir",
    "va creer le debat",
    "sujet qui fait reagir",
    "attire l engagement",
    "suscite l interet",
    "va faire parler",
    "tres interessant",
    "actualite chaude",
    "sujet pertinent",
}


def evaluation_failures(payload: dict, editorial_cfg: dict | None = None, track: str | None = None) -> list[str]:
    cfg = editorial_cfg or {}
    resolved_track = normalize_track(track or payload.get("editorial_track")) or TRACK_CORE
    daily = resolved_track == TRACK_DAILY
    failures: list[str] = []
    if not coerce_bool(payload.get("relevant")):
        failures.append("relevant=false")
    if not coerce_bool(payload.get("audience_relevant")):
        failures.append("audience_relevant=false")

    impact = coerce_score(payload.get("france_impact"))
    min_impact = float(cfg.get("daily_min_france_impact", 55) if daily else cfg.get("min_france_impact", 60))
    if impact < min_impact:
        failures.append(f"france_impact {impact:.0f} < {min_impact:.0f}")

    interest = coerce_score(payload.get("interest_level"))
    min_interest = float(
        cfg.get("daily_min_interest_level", 65) if daily else cfg.get("min_interest_level", 60)
    )
    if interest < min_interest:
        failures.append(f"interest_level {interest:.0f} < {min_interest:.0f}")

    hook = coerce_score(payload.get("hook_score"))
    min_hook = float(cfg.get("daily_min_hook_score", 65) if daily else cfg.get("min_hook_score", 65))
    if hook < min_hook:
        failures.append(f"hook_score {hook:.0f} < {min_hook:.0f}")

    engagement = coerce_score(payload.get("engagement_score"))
    min_engagement = float(
        cfg.get("daily_min_engagement_score", 65) if daily else cfg.get("min_engagement_score", 65)
    )
    if engagement < min_engagement:
        failures.append(f"engagement_score {engagement:.0f} < {min_engagement:.0f}")

    if daily:
        allowed = {
            str(item).strip().lower()
            for item in (
                cfg.get("daily_allowed_editorial_values") or DEFAULT_DAILY_ALLOWED_EDITORIAL_VALUES
            )
            if str(item).strip()
        }
    else:
        allowed = {
            str(item).strip().lower()
            for item in (cfg.get("allowed_editorial_values") or DEFAULT_ALLOWED_EDITORIAL_VALUES)
            if str(item).strip()
        }
    editorial_value = str(payload.get("editorial_value") or "").strip().lower()
    if editorial_value not in allowed:
        failures.append(f"editorial_value '{editorial_value or '?'}' non autorisée pour {resolved_track}")
    elif editorial_value == "interessant":
        if not daily:
            failures.append("editorial_value 'interessant' réservée à la piste france_quotidienne")
        else:
            min_marked_interest = float(cfg.get("interessant_min_interest_level", 70))
            min_marked_hook = float(cfg.get("interessant_min_hook_score", 70))
            min_marked_engagement = float(cfg.get("interessant_min_engagement_score", 70))
            if interest < min_marked_interest:
                failures.append(f"interessant : interest_level {interest:.0f} < {min_marked_interest:.0f}")
            if hook < min_marked_hook:
                failures.append(f"interessant : hook_score {hook:.0f} < {min_marked_hook:.0f}")
            if engagement < min_marked_engagement:
                failures.append(
                    f"interessant : engagement_score {engagement:.0f} < {min_marked_engagement:.0f}"
                )

    reader_reason = " ".join(str(payload.get("reader_reason") or "").split())
    reader_key = _normalize(reader_reason)
    if len(reader_reason) < 25 or (reader_key and reader_key in GENERIC_READER_REASONS):
        failures.append("reader_reason vague ou absente")

    engagement_reason = " ".join(str(payload.get("engagement_reason") or "").split())
    engagement_key = _normalize(engagement_reason)
    if len(engagement_reason) < 25 or (engagement_key and engagement_key in GENERIC_ENGAGEMENT_REASONS):
        failures.append("engagement_reason vague ou absente")
    return failures


def evaluation_passes(payload: dict, editorial_cfg: dict | None = None, track: str | None = None) -> bool:
    return not evaluation_failures(payload, editorial_cfg, track=track)


def important_slot_failures(
    payload: dict,
    editorial_cfg: dict | None = None,
    track: str | None = None,
) -> list[str]:
    """Verrous exceptionnels d'un créneau « très important » (toutes les 4 h)."""
    cfg = editorial_cfg or {}
    resolved_track = normalize_track(track or payload.get("editorial_track")) or TRACK_CORE
    failures: list[str] = []
    if not evaluation_passes(payload, cfg, track=resolved_track):
        failures.append("ne passe pas les verrous normaux")
    impact = coerce_score(payload.get("france_impact"))
    interest = coerce_score(payload.get("interest_level"))
    hook = coerce_score(payload.get("hook_score"))
    engagement = coerce_score(payload.get("engagement_score"))
    min_impact = float(cfg.get("important_min_france_impact", 80))
    min_interest = float(cfg.get("important_min_interest_level", 85))
    min_hook = float(cfg.get("important_min_hook_score", 75))
    min_engagement = float(cfg.get("important_min_engagement_score", 75))
    if impact < min_impact:
        failures.append(f"important : france_impact {impact:.0f} < {min_impact:.0f}")
    if interest < min_interest:
        failures.append(f"important : interest_level {interest:.0f} < {min_interest:.0f}")
    if hook < min_hook:
        failures.append(f"important : hook_score {hook:.0f} < {min_hook:.0f}")
    if engagement < min_engagement:
        failures.append(f"important : engagement_score {engagement:.0f} < {min_engagement:.0f}")
    must_know = coerce_bool(payload.get("must_know"))
    editorial_value = str(payload.get("editorial_value") or "").strip().lower()
    if resolved_track == TRACK_DAILY and must_know:
        failures.append("important : must_know interdit pour france_quotidienne")
    if editorial_value != "majeur" and not (resolved_track == TRACK_CORE and must_know):
        failures.append("important : editorial_value doit être 'majeur' (ou must_know=true en CŒUR)")
    return failures


def fallback_duplicate(title: str, recent_posts: list[dict]) -> dict | None:
    current = event_tokens(title)
    if not current:
        return None
    for post in recent_posts:
        previous_title = str(post.get("title") or post.get("source_title") or "")
        previous = event_tokens(previous_title)
        if not previous:
            continue
        overlap = len(current & previous)
        union = len(current | previous)
        ratio = overlap / union if union else 0.0
        if ratio >= 0.42 or (overlap >= 2 and ratio >= 0.28):
            return post
    return None
