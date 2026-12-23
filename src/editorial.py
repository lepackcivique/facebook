from __future__ import annotations

import re
import unicodedata
from typing import Any

CORE_THEMES = {
    "immigration",
    "visas_voyages",
    "maghreb",
    "politique",
    "lois_justice",
    "communaute_musulmane",
}

THEME_PRIORITY = {
    "immigration": 5,
    "visas_voyages": 4,
    "maghreb": 4,
    "politique": 4,
    "communaute_musulmane": 4,
    "lois_justice": 2,
    "faits_divers": 1,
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
        "islamophobie", "discriminations", "racisme", "foulard",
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


def evaluation_failures(payload: dict, editorial_cfg: dict | None = None) -> list[str]:
    cfg = editorial_cfg or {}
    failures: list[str] = []
    if not coerce_bool(payload.get("relevant")):
        failures.append("relevant=false")
    if not coerce_bool(payload.get("audience_relevant")):
        failures.append("audience_relevant=false")

    impact = coerce_score(payload.get("france_impact"))
    min_impact = float(cfg.get("min_france_impact", 60))
    if impact < min_impact:
        failures.append(f"france_impact {impact:.0f} < {min_impact:.0f}")

    interest = coerce_score(payload.get("interest_level"))
    min_interest = float(cfg.get("min_interest_level", 60))
    if interest < min_interest:
        failures.append(f"interest_level {interest:.0f} < {min_interest:.0f}")

    hook = coerce_score(payload.get("hook_score"))
    min_hook = float(cfg.get("min_hook_score", 60))
    if hook < min_hook:
        failures.append(f"hook_score {hook:.0f} < {min_hook:.0f}")

    allowed = {
        str(item).strip().lower()
        for item in (cfg.get("allowed_editorial_values") or DEFAULT_ALLOWED_EDITORIAL_VALUES)
        if str(item).strip()
    }
    editorial_value = str(payload.get("editorial_value") or "").strip().lower()
    if editorial_value not in allowed:
        failures.append(f"editorial_value '{editorial_value or '?'}' non autorisée")

    reader_reason = " ".join(str(payload.get("reader_reason") or "").split())
    reader_key = _normalize(reader_reason)
    if len(reader_reason) < 25 or (reader_key and reader_key in GENERIC_READER_REASONS):
        failures.append("reader_reason vague ou absente")
    return failures


def evaluation_passes(payload: dict, editorial_cfg: dict | None = None) -> bool:
    return not evaluation_failures(payload, editorial_cfg)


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
