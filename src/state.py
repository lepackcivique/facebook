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
