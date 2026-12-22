from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path


def _load(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _canonical(entry: object) -> str:
    return json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _merge_posted(remote: list, local: list) -> list:
    merged = list(remote)
    seen = {_canonical(entry) for entry in merged}
    for entry in local:
        key = _canonical(entry)
        if key not in seen:
            merged.append(entry)
            seen.add(key)
    return merged


def _parse_ts(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def split_local_args(argv: list[str]) -> tuple[Path, Path]:
    if len(argv) < 3:
        raise SystemExit("usage: merge_state.py <local_posted.json> <local_attempt.json>")
    return Path(argv[1]), Path(argv[2])


def main(argv: list[str] | None = None) -> int:
    local_posted_path, local_attempt_path = split_local_args(list(argv or sys.argv))
    remote_posted = _load(Path("posted.json"))
    local_posted = _load(local_posted_path)
    if not isinstance(remote_posted, list) or not isinstance(local_posted, list):
        raise SystemExit("posted.json illisible (distant ou local)")
    merged = _merge_posted(remote_posted, local_posted)
    Path("posted.json").write_text(
        json.dumps(merged, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    remote_attempt = _load(Path("attempt.json"))
    local_attempt = _load(local_attempt_path)
    timestamps = []
    for payload in (remote_attempt, local_attempt):
        if isinstance(payload, dict):
            parsed = _parse_ts(payload.get("last_attempt_at"))
            if parsed is not None:
                timestamps.append(parsed)
    if timestamps:
        latest = max(timestamps).isoformat(timespec="seconds")
        Path("attempt.json").write_text(
            json.dumps({"last_attempt_at": latest}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(
        f"État fusionné : {len(remote_posted)} entrée(s) distante(s) + "
        f"{len(merged) - len(remote_posted)} nouvelle(s) = {len(merged)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
