#!/usr/bin/env python3
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from src import ai as ai_mod
from src import card, config as config_mod, extract, facebook, image_bg, rsshub, state

log = logging.getLogger("main")


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _mark_skipped(state_path: Path, entries: list[dict], post: rsshub.RawPost, reason: str) -> None:
    state.add_entry(
        entries,
        {
            "id": post.id,
            "url": post.url,
            "status": "skipped",
            "reason": reason,
            "processed_at": state.now_iso(),
        },
    )
    state.save_state(state_path, entries)


def run(cfg: dict, dry_run: bool) -> int:
    root = Path(cfg["_root"])
    state_path = root / cfg.get("paths", {}).get("state", "posted.json")
    entries = state.load_state(state_path)
    seen = state.processed_ids(entries)

    log.info("Lecture du flux RSSHub : %s", cfg["source"]["rsshub_url"])
    posts = rsshub.fetch_posts(cfg["source"]["rsshub_url"])
    log.info("%d entrée(s) dans le flux", len(posts))

    post = rsshub.select_next_post(
        posts,
        seen,
        int(cfg.get("source", {}).get("max_age_hours", 24)),
    )
    if post is None:
        log.info("Aucun nouveau post à publier.")
        return 0

    log.info(
        "Post sélectionné : %s | publié le %s | %s",
        post.id,
        post.published_at.isoformat() if post.published_at else "date inconnue",
        post.url,
    )

    ai_client = ai_mod.AIClient(cfg)
    material = extract.collect_material(post)

    if len(material) < 80 and post.image_urls:
        log.info("Matériau textuel court : lecture de l'image source via Gemini Vision")
        fetched = extract.fetch_image_bytes(post.image_urls[0])
        if fetched:
            image_bytes, mime_type = fetched
            description = ai_client.describe_image(image_bytes, mime_type)
            if description:
                material = (material + "\n\n[Description de l'image source]\n" + description).strip()

    if len(material) < 40:
        log.warning("Matériau source insuffisant : post ignoré.")
        if not dry_run:
            _mark_skipped(state_path, entries, post, "matériau source insuffisant")
        return 0

    facts = ai_client.make_facts(material)
    if not facts.get("newsworthy", True) or not facts.get("facts"):
        log.info("Post jugé non publiable par l'IA (newsworthy=false) : ignoré.")
        if not dry_run:
            _mark_skipped(state_path, entries, post, "newsworthy=false")
        return 0

    log.info(
        "Fiche de faits : %d fait(s) | sujet : %s | palette : %s",
        len(facts["facts"]),
        facts.get("topic", "?"),
        facts.get("palette", "classique"),
    )
    article = ai_client.write_article(facts)
    log.info(
        "Titre arabe (%d mots, 2 lignes) : %s | %s",
        len(article["title"].split()),
        article["title_lines"][0],
        article["title_lines"][1] if len(article["title_lines"]) > 1 else "",
    )
    log.info("Article : %d mots | hashtags : %s", len(article["body"].split()), " ".join(article["hashtags"]))
    log.info(
        "Info : %s | passages surlignés : %s",
        article["info_line"],
        " / ".join(article["info_emphasis"]) or "(aucun)",
    )

    out_dir = root / cfg.get("paths", {}).get("outputs", "outputs")
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    bg_path = image_bg.generate_background(ai_client, facts, cfg, out_dir, stamp)
    image_path = card.render_card(article, bg_path, out_dir / f"post_{stamp}.png", cfg)

    message = article["body"].strip() + "\n\n" + " ".join(article["hashtags"])

    if dry_run:
        log.info("[DRY-RUN] Image : %s", image_path)
        log.info("[DRY-RUN] Message qui serait publié :\n%s", message)
        return 0

    fb_post_id = facebook.publish_photo(image_path, message, cfg)
    state.add_entry(
        entries,
        {
            "id": post.id,
            "url": post.url,
            "status": "published",
            "published_at": state.now_iso(),
            "fb_post_id": fb_post_id,
            "title": article["title"],
            "image": str(image_path.relative_to(root)).replace("\\", "/"),
        },
    )
    state.save_state(state_path, entries)
    log.info("Publication réussie : %s", fb_post_id)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Publie automatiquement un article arabe illustré sur une page Facebook."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Génère l'article et l'image sans publier ni modifier posted.json",
    )
    parser.add_argument("--config", default=None, help="Chemin vers config.yaml")
    args = parser.parse_args(argv)

    setup_logging()
    try:
        cfg = config_mod.load_config(args.config)
        return run(cfg, args.dry_run)
    except Exception:  # noqa: BLE001
        logging.getLogger("main").exception("Échec du run")
        return 1


if __name__ == "__main__":
    sys.exit(main())
