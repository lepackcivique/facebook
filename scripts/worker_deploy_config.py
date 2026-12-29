#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timezone
from pathlib import Path


def build_config(config_path: Path, output_path: Path, activated_at: str) -> None:
    stamp = str(activated_at or "").strip()
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"date d'activation invalide : {stamp!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    normalized = parsed.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    text = config_path.read_text(encoding="utf-8")
    line = f'COMMENTS_ACTIVATED_AT = "{normalized}"'
    pattern = re.compile(r"(?m)^\s*COMMENTS_ACTIVATED_AT\s*=.*$")
    if pattern.search(text):
        text = pattern.sub(lambda _match: line, text, count=1)
    elif re.search(r"(?m)^\[vars\]\s*$", text):
        text = re.sub(r"(?m)^\[vars\]\s*$", "[vars]\n" + line, text, count=1)
    else:
        text = text.rstrip() + "\n\n[vars]\n" + line + "\n"
    output_path.write_text(text.rstrip() + "\n", encoding="utf-8")
    print(f"Configuration Worker générée : {output_path} (activation commentaires {normalized})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prépare la configuration de déploiement du Worker.")
    parser.add_argument("config_path", type=Path)
    parser.add_argument("output_path", type=Path)
    parser.add_argument("activated_at")
    args = parser.parse_args(argv)
    try:
        build_config(args.config_path, args.output_path, args.activated_at)
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
