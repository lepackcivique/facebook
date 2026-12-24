from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.state import last_published_at, load_state


def _read_int_setting(name: str, default: int, root: Path = ROOT) -> int:
    try:
        text = (root / "config.yaml").read_text(encoding="utf-8")
    except OSError:
        return default
    match = re.search(rf"^\s*{re.escape(name)}:\s*(\d+)\s*(?:#.*)?$", text, re.MULTILINE)
    return int(match.group(1)) if match else default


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


def decide(now: datetime | None = None, root: Path = ROOT) -> tuple[bool, str]:
    now = now or datetime.now(timezone.utc)
    if os.getenv("DRY_RUN_INPUT", "").strip().lower() == "true":
        return True, "dry-run : garde-fou ignoré"
    if os.getenv("FORCE_INPUT", "").strip().lower() == "true":
        return True, "force : garde-fou ignoré"

    entries = load_state(root / "posted.json")
    last_pub = last_published_at(entries)
    min_gap = _read_int_setting("min_gap_minutes", 56, root)
    if last_pub is not None:
        elapsed = (now - last_pub).total_seconds() / 60.0
        if elapsed < min_gap:
            return False, f"dernière publication il y a {elapsed:.1f} min (< {min_gap} min)"

    attempt_path = root / "attempt.json"
    if attempt_path.exists():
        try:
            payload = json.loads(attempt_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            payload = {}
        last_attempt = _parse_timestamp(payload.get("last_attempt_at") if isinstance(payload, dict) else None)
        retry_gap = _read_int_setting("retry_after_failed_minutes", 10, root)
        if last_attempt is not None:
            elapsed = (now - last_attempt).total_seconds() / 60.0
            if elapsed < retry_gap:
                return False, f"dernière tentative il y a {elapsed:.1f} min (< {retry_gap} min)"

    return True, "créneau disponible"


def record_attempt(now: datetime | None = None, root: Path = ROOT) -> str:
    now = now or datetime.now(timezone.utc)
    stamp = now.astimezone(timezone.utc).isoformat(timespec="seconds")
    (root / "attempt.json").write_text(
        json.dumps({"last_attempt_at": stamp}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return stamp


def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv
    command = argv[1] if len(argv) > 1 else "check"
    if command == "check":
        run, reason = decide()
        print(f"[garde-fou] {reason}", file=sys.stderr)
        print(f"run={'true' if run else 'false'}")
        return 0
    if command == "record":
        if os.getenv("DRY_RUN_INPUT", "").strip().lower() == "true":
            print("[garde-fou] dry-run : tentative non enregistrée", file=sys.stderr)
            return 0
        stamp = record_attempt()
        print(f"[garde-fou] tentative enregistrée : {stamp}", file=sys.stderr)
        return 0
    print(f"Commande inconnue : {command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
