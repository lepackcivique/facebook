from __future__ import annotations

import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


def resolve(path_value: str) -> Path:
    path = Path(path_value)
    return path if path.is_absolute() else ROOT / path


def load_config(path: str | Path | None = None) -> dict:
    load_dotenv(ROOT / ".env")
    cfg_path = Path(path) if path else ROOT / "config.yaml"
    with open(cfg_path, "r", encoding="utf-8") as handle:
        cfg = yaml.safe_load(handle) or {}

    if os.getenv("RSSHUB_URL"):
        cfg.setdefault("source", {})["rsshub_url"] = os.environ["RSSHUB_URL"]

    text_override = os.getenv("GEMINI_TEXT_MODEL", "").strip()
    if text_override:
        cfg.setdefault("ai", {})["text_models"] = [text_override]

    image_override = os.getenv("GEMINI_IMAGE_MODEL", "").strip()
    if image_override:
        cfg.setdefault("ai", {})["image_models"] = [image_override]

    cfg["_root"] = str(ROOT)
    return cfg
