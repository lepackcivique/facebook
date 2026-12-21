#!/usr/bin/env python3
from __future__ import annotations

import argparse
import io
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from src import ai as ai_mod
from src import card, collage, config as config_mod, extract, facebook, image_ai, select, sources, state

log = logging.getLogger("main")


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _record_skipped(
    state_path: Path,
    entries: list[dict],
    item: sources.SourceItem,
    reason: str,
    category: str = "",
    score: float | None = None,
) -> None:
    entry = {
        "id": item.id,
        "article_url": item.url,
        "source": item.source,
        "status": "skipped",
        "reason": reason,
        "processed_at": state.now_iso(),
        "title": item.title,
        "category": category,
    }
    if score is not None:
        entry["score"] = score
    state.add_entry(entries, entry)
    state.save_state(state_path, entries)


def _save_article_image(item: sources.SourceItem, article_data: extract.ArticleData, out_dir: Path, stamp: str) -> Path | None:
    for url in (article_data.image_url, item.image_url):
        if not url:
            continue
        fetched = extract.fetch_image_bytes(url)
        if not fetched:
            continue
        data, _mime = fetched
        try:
            with Image.open(io.BytesIO(data)) as probe:
                width, height = probe.size
            if width < 300 or height < 200:
                log.info("Image d'article trop petite (%dx%d) : %s", width, height, url[:90])
                continue
            with Image.open(io.BytesIO(data)) as source_image:
                image = source_image.convert("RGB")
            image.thumbnail((2200, 2200), Image.Resampling.LANCZOS)
            out_path = out_dir / f"article_{stamp}.jpg"
            image.save(out_path, format="JPEG", quality=91, optimize=True)
            log.info("Image article retenue : %dx%d — %s", width, height, url[:100])
            return out_path
        except Exception as exc:  # noqa: BLE001
            log.info("Image d'article illisible (%s) : %s", url[:90], exc)
            continue
    log.info("Aucune image d'article exploitable pour ce sujet.")
    return None


def run(cfg: dict, dry_run: bool) -> int:
    root = Path(cfg["_root"])
    state_path = root / cfg.get("paths", {}).get("state", "posted.json")
    entries = state.load_state(state_path)

    log.info("Lecture des flux RSS français…")
    items, google_titles, errors = sources.fetch_sources(cfg)
    log.info(
        "%d article(s) uniques depuis les flux directs | %d titre(s) Google News | %d flux en erreur",
        len(items),
        len(google_titles),
        len(errors),
    )
    if not items:
        raise RuntimeError("Aucun article récupéré depuis les flux RSS (tous les flux sont en échec ?)")

    ai_client = ai_mod.AIClient(cfg)
    selection = select.choose_topic(ai_client, cfg, items, google_titles, entries)
    if selection is None:
        log.info("Aucun sujet retenu pour ce passage (seuil non atteint ou sujets déjà traités).")
        return 0

    item = selection.item
    article_data = extract.fetch_article(item.url)
    log.info(
        "Article source : %d caractère(s) de texte | image og:%s | %s",
        len(article_data.text),
        "oui" if article_data.image_url else "non",
        item.url,
    )
    material = extract.build_material(item, article_data)
    if len(material) < 80:
        log.warning("Matériau source insuffisant : sujet ignoré.")
        if not dry_run:
            _record_skipped(state_path, entries, item, "matériau source insuffisant", selection.category, selection.score)
        return 0

    facts = ai_client.make_facts(material)
    if not facts.get("newsworthy", True) or not facts.get("facts"):
        log.info("Sujet jugé non publiable par l'IA (newsworthy=false) : ignoré.")
        if not dry_run:
            _record_skipped(state_path, entries, item, "newsworthy=false", selection.category, selection.score)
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

    article_image_path = _save_article_image(item, article_data, out_dir, stamp)
    visual_path = image_ai.generate_visual(ai_client, facts, cfg, out_dir, stamp)

    palette = card.resolve_palette(cfg, article.get("palette"))
    collage_path = collage.build_collage(
        article_image_path,
        visual_path,
        out_dir / f"collage_{stamp}.png",
        cfg,
        palette,
    )
    image_path = card.render_card(article, collage_path, out_dir / f"post_{stamp}.png", cfg)

    log.info(
        "Composition finale : photo article=%s | visuel IA=%s | collage=%s",
        "oui" if article_image_path else "non",
        "oui" if visual_path else "non",
        "oui" if collage_path else "non (dégradé)",
    )
    message = article["body"].strip() + "\n\n" + " ".join(article["hashtags"])

    if dry_run:
        log.info("[DRY-RUN] Image : %s", image_path)
        log.info("[DRY-RUN] Message qui serait publié :\n%s", message)
        return 0

    fb_post_id = facebook.publish_photo(image_path, message, cfg)
    state.add_entry(
        entries,
        {
            "id": item.id,
            "article_url": item.url,
            "source": item.source,
            "status": "published",
            "published_at": state.now_iso(),
            "fb_post_id": fb_post_id,
            "title": article["title"],
            "title_lines": article["title_lines"],
            "category": selection.category,
            "score": selection.score,
            "mentions": selection.mentions,
            "google_matches": selection.google_matches,
            "reason": selection.reason,
            "article_image": bool(article_image_path),
            "ai_visual": bool(visual_path),
            "collage": bool(collage_path),
            "image": str(image_path.relative_to(root)).replace("\\", "/"),
        },
    )
    state.save_state(state_path, entries)
    log.info("Publication réussie : %s", fb_post_id)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Publie automatiquement un article arabe illustré sur une page Facebook à partir de flux RSS français."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Sélectionne, génère l'article et l'image sans publier ni modifier posted.json",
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
