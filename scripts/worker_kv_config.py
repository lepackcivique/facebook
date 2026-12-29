#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


def _load_namespaces(raw: str) -> list[dict]:
    start = raw.find("[")
    end = raw.rfind("]")
    if start < 0 or end < start:
        raise ValueError("sortie wrangler KV illisible (tableau JSON introuvable)")
    data = json.loads(raw[start : end + 1])
    if isinstance(data, dict):
        data = data.get("result") or data.get("data") or []
    return [item for item in data if isinstance(item, dict)]


def find_namespace(path: Path, title: str) -> str:
    namespaces = _load_namespaces(path.read_text(encoding="utf-8"))
    for item in namespaces:
        if str(item.get("title") or item.get("name") or "") == title:
            namespace_id = str(item.get("id") or "").strip()
            if namespace_id:
                print(namespace_id)
                return namespace_id
    raise LookupError(f"namespace KV '{title}' introuvable")


def build_config(config_path: Path, list_path: Path, output_path: Path, title: str, binding: str) -> None:
    namespace_id = find_namespace(list_path, title)
    text = config_path.read_text(encoding="utf-8").rstrip()
    text = re.sub(r"\n?\[\[kv_namespaces\]\][\s\S]*?(?=\n\[{1,2}|\Z)", "", text).rstrip()
    text += (
        "\n\n[[kv_namespaces]]\n"
        f'binding = "{binding}"\n'
        f'id = "{namespace_id}"\n'
    )
    output_path.write_text(text, encoding="utf-8")
    print(f"Configuration Worker générée : {output_path} (binding {binding})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prépare la liaison KV du Worker Cloudflare.")
    sub = parser.add_subparsers(dest="command", required=True)
    find = sub.add_parser("find")
    find.add_argument("list_path", type=Path)
    find.add_argument("title")
    build = sub.add_parser("build")
    build.add_argument("config_path", type=Path)
    build.add_argument("list_path", type=Path)
    build.add_argument("output_path", type=Path)
    build.add_argument("title")
    build.add_argument("--binding", default="COMMENTS_KV")
    args = parser.parse_args(argv)
    try:
        if args.command == "find":
            find_namespace(args.list_path, args.title)
        else:
            build_config(args.config_path, args.list_path, args.output_path, args.title, args.binding)
    except (OSError, ValueError, json.JSONDecodeError, LookupError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
