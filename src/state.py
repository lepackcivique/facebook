from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path


def load_state(path: str | Path) -> list[dict]:
    state_path = Path(path)
    if not state_path.exists():
        return []
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    if isinstance(data, dict):
        data = data.get("posts", [])
    return [entry for entry in data if isinstance(entry, dict)] if isinstance(data, list) else []


def save_state(path: str | Path, entries: list[dict]) -> None:
    state_path = Path(path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps(entries, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def processed_ids(entries: list[dict]) -> set[str]:
    return {str(entry["id"]) for entry in entries if entry.get("id")}


def posted_urls(entries: list[dict]) -> set[str]:
    return {
        str(entry.get("article_url"))
        for entry in entries
        if entry.get("article_url")
    }


def recent_titles(entries: list[dict], limit: int = 12) -> list[str]:
    titles: list[str] = []
    for entry in reversed(entries):
        if entry.get("status") != "published":
            continue
        title = str(entry.get("source_title") or entry.get("title") or "").strip()
        if title and title not in titles:
            titles.append(title)
        if len(titles) >= limit:
            break
    return titles


def last_published_at(entries: list[dict]) -> datetime | None:
    latest: datetime | None = None
    for entry in entries:
        if entry.get("status") != "published":
            continue
        raw = entry.get("published_at")
        if not raw:
            continue
        try:
            value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            continue
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        value = value.astimezone(timezone.utc)
        if latest is None or value > latest:
            latest = value
    return latest


def recent_categories(entries: list[dict], limit: int = 5) -> list[str]:
    categories: list[str] = []
    for entry in reversed(entries):
        if entry.get("status") != "published":
            continue
        category = str(entry.get("category") or "").strip().lower()
        if category and category not in categories:
            categories.append(category)
        if len(categories) >= limit:
            break
    return categories


def _parse_timestamp(raw: object) -> datetime | None:
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def recent_published_posts(
    entries: list[dict],
    hours: int = 168,
    limit: int = 30,
    now: datetime | None = None,
) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=max(1, int(hours)))
    result: list[dict] = []
    for entry in reversed(entries):
        if entry.get("status") != "published":
            continue
        published = _parse_timestamp(entry.get("published_at"))
        if published is None or published < cutoff:
            continue
        payload: dict = {}
        for key in (
            "published_at",
            "title",
            "source_title",
            "source",
            "category",
            "event_key",
            "event_summary",
            "editorial_theme",
            "editorial_track",
        ):
            value = entry.get(key)
            if value:
                payload[key] = value
        result.append(payload)
        if len(result) >= max(1, int(limit)):
            break
    return result


def recent_sources(entries: list[dict], limit: int = 5) -> list[str]:
    sources: list[str] = []
    for entry in reversed(entries):
        if entry.get("status") != "published":
            continue
        source = str(entry.get("source") or "").strip()
        if not source:
            continue
        sources.append(source)
        if len(sources) >= limit:
            break
    return sources


def important_slot_due(entries: list[dict], every_posts: int = 4) -> tuple[bool, int]:
    """Indique si le prochain créneau doit être un post « très important ».

    Après un post important, on publie (every_posts - 1) posts normaux, puis le
    créneau suivant redevient important. Sans post important enregistré (début
    ou échecs répétés), le créneau est considéré comme dû.
    """
    normals_between = max(0, max(1, int(every_posts)) - 1)
    normal_count = 0
    for entry in reversed(entries):
        if entry.get("status") != "published":
            continue
        slot = str(entry.get("slot_type") or "").strip().lower()
        if slot == "important":
            return normal_count >= normals_between, normal_count
        if slot == "normal":
            normal_count += 1
    return True, normal_count


def recent_tracks(entries: list[dict], limit: int = 10) -> list[str]:
    """Retourne les pistes éditoriales des derniers posts publiés (plus récent d'abord)."""
    legacy_core_themes = {
        "immigration", "visas_voyages", "maghreb", "politique",
        "communaute_musulmane", "lois_justice", "faits_divers_communaute",
        "faits_divers",
    }
    daily_themes = {
        "economie_quotidien", "transports_mobilite", "logement", "sante",
        "education_famille", "consommation_arnaques", "societe_justice_france",
        "culture_patrimoine", "insolite_viral_france",
    }
    tracks: list[str] = []
    for entry in reversed(entries):
        if entry.get("status") != "published":
            continue
        raw = str(entry.get("editorial_track") or "").strip().lower()
        if raw in {"coeur", "cœur", "core"}:
            track = "coeur"
        elif raw in {"france_quotidienne", "france_quotidien", "quotidien", "quotidienne", "daily"}:
            track = "france_quotidienne"
        else:
            theme = str(entry.get("editorial_theme") or "").strip().lower()
            themes = {theme} | {
                str(item).strip().lower()
                for item in (entry.get("themes") or [])
                if str(item).strip()
            } if isinstance(entry.get("themes"), list) else {theme}
            if themes & legacy_core_themes:
                track = "coeur"
            elif themes & daily_themes:
                track = "france_quotidienne"
            else:
                continue
        tracks.append(track)
        if len(tracks) >= max(1, int(limit)):
            break
    return tracks


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def add_entry(entries: list[dict], entry: dict, keep_days: int = 90) -> list[dict]:
    entries.append(entry)
    cutoff = datetime.now(timezone.utc) - timedelta(days=keep_days)

    def keep(item: dict) -> bool:
        raw = item.get("published_at") or item.get("processed_at")
        if not raw:
            return True
        try:
            return datetime.fromisoformat(str(raw).replace("Z", "+00:00")) >= cutoff
        except ValueError:
            return True

    entries[:] = [item for item in entries if keep(item)]
    return entries
