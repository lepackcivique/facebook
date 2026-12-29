from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

SLOT_TIMEZONE = "Europe/Paris"
SLOT_HOURS = (0, 4, 8, 12, 16, 20)
SLOT_WINDOW_MINUTES = 30
SLOT_MAIN_GRACE_MINUTES = 60


@dataclass(frozen=True)
class SlotWindow:
    slot_key: str
    start: datetime
    gate_end: datetime
    main_end: datetime
    local_now: datetime
    in_gate_window: bool
    in_main_window: bool


def _paris() -> ZoneInfo:
    return ZoneInfo(SLOT_TIMEZONE)


def _slot_start(local_dt: datetime) -> datetime:
    hour = max(item for item in SLOT_HOURS if item <= local_dt.hour)
    return local_dt.replace(hour=hour, minute=0, second=0, microsecond=0)


def parse_timestamp(raw: object) -> datetime | None:
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def slot_key_for_datetime(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    local_dt = value.astimezone(_paris())
    return _slot_start(local_dt).strftime("%Y-%m-%dT%H:%M")


def slot_window(now: datetime | None = None) -> SlotWindow:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local_dt = now.astimezone(_paris())
    start = _slot_start(local_dt)
    slot_key = start.strftime("%Y-%m-%dT%H:%M")
    gate_end = start + timedelta(minutes=SLOT_WINDOW_MINUTES)
    main_end = start + timedelta(minutes=SLOT_MAIN_GRACE_MINUTES)
    return SlotWindow(
        slot_key=slot_key,
        start=start,
        gate_end=gate_end,
        main_end=main_end,
        local_now=local_dt,
        in_gate_window=start <= local_dt < gate_end,
        in_main_window=start <= local_dt < main_end,
    )


def _entry_slot_key(entry: dict) -> str:
    explicit = str(entry.get("slot_key") or "").strip()
    if explicit:
        return explicit
    published = parse_timestamp(entry.get("published_at"))
    return slot_key_for_datetime(published) if published else ""


def slot_guard(entries: list[dict], now: datetime | None = None, mode: str = "gate") -> tuple[bool, str, SlotWindow]:
    window = slot_window(now)
    in_window = window.in_gate_window if mode == "gate" else window.in_main_window
    if not in_window:
        return (
            False,
            f"hors fenêtre du créneau {window.slot_key} "
            f"({window.start.strftime('%H:%M')}–{(window.main_end if mode != 'gate' else window.gate_end).strftime('%H:%M')} heure de Paris)",
            window,
        )
    for entry in reversed(entries):
        if entry.get("status") != "published":
            continue
        if _entry_slot_key(entry) == window.slot_key:
            return False, f"créneau {window.slot_key} déjà publié", window
    return True, f"créneau {window.slot_key} disponible", window
