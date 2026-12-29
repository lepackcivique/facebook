#!/usr/bin/env python3
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from src import ai as ai_mod
from src import card, config as config_mod, editorial, extract, facebook, image_ai, schedule, select, sources, state, web_images
from src.outlets import outlet_label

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
    selection: select.Selection,
    reason: str,
    source_title: str = "",
) -> None:
    item = selection.item
    entry = {
        "id": item.id,
        "article_url": item.url,
        "source": outlet_label(item.source),
        "source_feed": item.source,
        "status": "skipped",
        "reason": reason,
        "processed_at": state.now_iso(),
        "title": item.title,
        "source_title": source_title or item.title,
        "category": selection.category,
        "score": selection.score,
        "band": selection.band,
        "relevant": selection.relevant,
        "real_interest": selection.real_interest,
        "editorial_theme": selection.editorial_theme,
        "editorial_track": selection.editorial_track,
        "slot_type": selection.slot_type,
        "important_due": bool(selection.important_due),
        "hook_score": selection.hook_score,
        "engagement_score": selection.engagement_score,
        "engagement_reason": selection.engagement_reason,
    }
    state.add_entry(entries, entry)
    state.save_state(state_path, entries)


def _source_title(item: sources.SourceItem, article_data: extract.ArticleData) -> str:
    primary = extract.clean_article_title(article_data.title, item.source, article_data.site)
    fallback = extract.clean_article_title(item.title, item.source, article_data.site)
    if primary and len(primary) >= 12:
        return primary
    return fallback or primary or item.title


def run(cfg: dict, dry_run: bool, force: bool = False) -> int:
    root = Path(cfg["_root"])
    state_path = root / cfg.get("paths", {}).get("state", "posted.json")
    entries = state.load_state(state_path)
    now = datetime.now(timezone.utc)
    window = schedule.slot_window(now)

    # Garde-fou des créneaux fixes (toutes les 4 h, 24/24) : un seul post par créneau.
    if not dry_run and not force:
        allowed, reason, _slot = schedule.slot_guard(entries, now, mode="main")
        if not allowed:
            log.info("Garde-fou créneau 4 h : %s — créneau ignoré.", reason)
            return 0
        log.info(
            "Créneau 4 h actif : %s (heure de Paris %s, post unique)",
            window.slot_key,
            window.local_now.strftime("%Y-%m-%d %H:%M"),
        )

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
    selections = select.choose_topics(ai_client, cfg, items, google_titles, entries, now=now)
    if not selections:
        log.info("Aucun sujet éligible pour ce créneau (seuils hybrides / doublons / file vide).")
        return 0

    log.info(
        "%d candidat(s) éligible(s) à essayer (pistes : %s)",
        len(selections),
        ", ".join(
            f"{sel.editorial_track}/{sel.slot_type}/{sel.band}:{sel.score:.0f}" for sel in selections[:8]
        ),
    )
    editorial_cfg = cfg.get("editorial") or {}
    duplicate_hours = int(editorial_cfg.get("duplicate_event_window_hours", 168))
    duplicate_limit = int(editorial_cfg.get("duplicate_event_history_limit", 30))
    published_history = state.recent_published_posts(
        entries, hours=duplicate_hours, limit=duplicate_limit, now=now
    )
    log.info(
        "Anti-doublon événementiel : %d post(s) publié(s) dans les %d dernières heures",
        len(published_history),
        duplicate_hours,
    )
    had_error = False

    for attempt, selection in enumerate(selections, start=1):
        item = selection.item
        log.info(
            "Essai %d/%d : [%.0f/100 · %s · %s · %s · slot=%s%s] %s — %s (%s)",
            attempt,
            len(selections),
            selection.score,
            selection.band,
            selection.editorial_track or "?",
            selection.editorial_theme or "autre",
            selection.slot_type,
            " (important dû)" if selection.important_due else "",
            item.title[:100],
            item.source,
            item.url,
        )
        event_key = editorial.event_signature(item.title)
        event_summary = item.title[:160]
        candidate_payload = {
            "title": item.title,
            "source": outlet_label(item.source),
            "summary": item.summary[:700],
            "published_at": item.published_at.isoformat() if item.published_at else None,
            "editorial_theme": selection.editorial_theme,
            "editorial_track": selection.editorial_track,
            "themes": getattr(item, "_themes", []),
        }
        try:
            duplicate = ai_client.judge_event_duplicate(candidate_payload, published_history)
            event_key = str(duplicate.get("event_key") or "").strip() or event_key
            event_summary = str(duplicate.get("event_summary") or "").strip()[:160] or event_summary
            if duplicate.get("same_event") and not duplicate.get("new_development"):
                matched = str(duplicate.get("matched_post_title") or "").strip() or "post récent"
                reason = f"doublon événement (déjà publié : {matched[:100]})"
                log.info(
                    "Doublon événement bloqué : %s — %s",
                    item.title[:90],
                    duplicate.get("reason", ""),
                )
                if not dry_run:
                    _record_skipped(state_path, entries, selection, reason)
                continue
            if duplicate.get("same_event") and duplicate.get("new_development"):
                log.info(
                    "Même événement mais nouveau développement confirmé : %s",
                    duplicate.get("reason", ""),
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("Juge de doublon indisponible (%s) — contrôle lexical de secours", exc)
            fallback = editorial.fallback_duplicate(
                f"{item.title} {item.summary[:200]}",
                published_history,
            )
            if fallback is not None:
                matched = str(fallback.get("title") or fallback.get("source_title") or "")[:100]
                reason = f"doublon probable (secours lexical) : {matched}"
                log.info("Doublon événement bloqué (secours) : %s", reason)
                if not dry_run:
                    _record_skipped(state_path, entries, selection, reason)
                continue
        try:
            article_data = extract.fetch_article(item.url)
            log.info(
                "Article source : %d caractère(s) de texte | %d image(s) repérée(s) | %s",
                len(article_data.text),
                len(article_data.images),
                item.url,
            )
            material = extract.build_material(item, article_data)
            if len(material) < 80:
                log.warning("Matériau source insuffisant : candidat ignoré.")
                if not dry_run:
                    _record_skipped(state_path, entries, selection, "matériau source insuffisant")
                continue
            source_title = _source_title(item, article_data)

            facts = ai_client.make_facts(material)
            if not facts.get("newsworthy", True) or not facts.get("facts"):
                log.info("Sujet jugé non publiable par l'IA (newsworthy=false) : candidat ignoré.")
                if not dry_run:
                    _record_skipped(state_path, entries, selection, "newsworthy=false")
                continue

            if selection.band == "interet_reel" and len(facts["facts"]) < 3:
                log.info(
                    "Bande 55–59 : fiche de %d fait(s) (<3) — intérêt réel non confirmé, candidat suivant.",
                    len(facts["facts"]),
                )
                if not dry_run:
                    _record_skipped(
                        state_path,
                        entries,
                        selection,
                        "intérêt réel non confirmé (moins de 3 faits solides)",
                    )
                continue

            log.info("Titre source officiel : %s", source_title)
            log.info(
                "Fiche de faits : %d fait(s) | sujet : %s | palette : %s",
                len(facts["facts"]),
                facts.get("topic", "?"),
                facts.get("palette", "classique"),
            )

            verify_payload = {
                "title": item.title,
                "source": outlet_label(item.source),
                "summary": item.summary[:700],
                "source_title": source_title,
                "published_at": item.published_at.isoformat() if item.published_at else None,
                "editorial_theme": selection.editorial_theme,
                "editorial_track": selection.editorial_track,
                "themes": getattr(item, "_themes", []),
            }
            final_editorial = {
                "audience_relevant": selection.audience_relevant,
                "relevant": selection.relevant,
                "real_interest": selection.real_interest,
                "france_impact": selection.france_impact,
                "interest_level": selection.interest_level,
                "hook_score": selection.hook_score,
                "engagement_score": selection.engagement_score,
                "engagement_reason": selection.engagement_reason,
                "editorial_value": selection.editorial_value,
                "must_know": selection.must_know,
                "reader_reason": selection.reader_reason,
                "editorial_track": selection.editorial_track,
            }
            slot_type = selection.slot_type
            try:
                verdict = ai_client.verify_editorial_story(verify_payload, facts)
                failures = editorial.evaluation_failures(
                    verdict, editorial_cfg, track=selection.editorial_track
                )
                if selection.editorial_track == editorial.TRACK_DAILY and verdict.get("must_know"):
                    failures.append("must_know=true interdit pour france_quotidienne")
                if selection.slot_type == "important":
                    important_failures = editorial.important_slot_failures(
                        verdict, editorial_cfg, track=selection.editorial_track
                    )
                    if important_failures:
                        if selection.important_due:
                            failures.extend(important_failures)
                        else:
                            slot_type = "normal"
                if failures:
                    reason = "vérification éditoriale avant rédaction : " + " ; ".join(failures)
                    log.info(
                        "Candidat écarté après fiche de faits (%s) — %s",
                        " ; ".join(failures),
                        item.title[:90],
                    )
                    if not dry_run:
                        _record_skipped(state_path, entries, selection, reason)
                    continue
                verdict["editorial_track"] = selection.editorial_track
                final_editorial = verdict
                log.info(
                    "Vérification éditoriale avant rédaction (%s, slot=%s%s) : impact=%.0f intérêt=%.0f hook=%.0f engagement=%.0f valeur=%s must_know=%s",
                    selection.editorial_track,
                    slot_type,
                    " dû" if selection.important_due else "",
                    float(verdict.get("france_impact", 0)),
                    float(verdict.get("interest_level", 0)),
                    float(verdict.get("hook_score", 0)),
                    float(verdict.get("engagement_score", 0)),
                    verdict.get("editorial_value", "?"),
                    "oui" if verdict.get("must_know") else "non",
                )
            except Exception as exc:  # noqa: BLE001
                log.warning(
                    "Vérification éditoriale indépendante indisponible (%s) — verrous de sélection conservés",
                    exc,
                )

            article = ai_client.write_article(facts, source_title)
        except ai_mod.AIError as exc:
            had_error = True
            log.warning("Échec IA pour ce candidat (essai %d/%d) : %s", attempt, len(selections), exc)
            continue
        except Exception as exc:  # noqa: BLE001
            had_error = True
            log.warning("Échec technique pour ce candidat (essai %d/%d) : %s", attempt, len(selections), exc)
            continue

        log.info(
            "Titre arabe (%d ligne(s), %d mots) : %s",
            len(article["title_lines"]),
            len(article["title"].split()),
            " | ".join(article["title_lines"]),
        )
        log.info("Article : %d mots | hashtags : %s", len(article["body"].split()), " ".join(article["hashtags"]))

        final_gate = {
            "audience_relevant": final_editorial.get("audience_relevant", selection.audience_relevant),
            "relevant": final_editorial.get("relevant", selection.relevant),
            "france_impact": final_editorial.get("france_impact", selection.france_impact),
            "interest_level": final_editorial.get("interest_level", selection.interest_level),
            "hook_score": final_editorial.get("hook_score", selection.hook_score),
            "engagement_score": final_editorial.get("engagement_score", selection.engagement_score),
            "engagement_reason": final_editorial.get("engagement_reason", selection.engagement_reason),
            "editorial_value": final_editorial.get("editorial_value", selection.editorial_value),
            "must_know": final_editorial.get("must_know", selection.must_know),
            "reader_reason": final_editorial.get("reader_reason", selection.reader_reason),
        }
        final_failures = editorial.evaluation_failures(
            final_gate, editorial_cfg, track=selection.editorial_track
        )
        if slot_type == "important":
            final_failures.extend(
                editorial.important_slot_failures(
                    final_gate, editorial_cfg, track=selection.editorial_track
                )
            )
        if final_failures:
            reason = "vérification éditoriale avant publication : " + " ; ".join(final_failures)
            log.info("Publication annulée avant rendu (%s) — %s", " ; ".join(final_failures), item.title[:90])
            if not dry_run:
                _record_skipped(state_path, entries, selection, reason)
            continue

        out_dir = root / cfg.get("paths", {}).get("outputs", "outputs")
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

        photo_top, photo_bottom = web_images.find_photos(
            items,
            item,
            article_data,
            facts,
            cfg,
            out_dir,
            stamp,
            ai_client=ai_client,
            source_title=source_title,
        )
        visual_paths: list[Path] = []
        if photo_top is None or photo_bottom is None:
            max_ai_images = max(1, int(cfg.get("image", {}).get("max_ai_images_per_post", 2)))
            missing_slots = int(photo_top is None) + int(photo_bottom is None)
            to_generate = min(missing_slots, max_ai_images)
            log.info(
                "Moins de 2 photos web pertinentes : génération de %d visuel(s) IA de secours",
                to_generate,
            )
            for variant in range(to_generate):
                visual_path = image_ai.generate_visual(
                    ai_client, facts, cfg, out_dir, stamp, variant=variant
                )
                if visual_path is None:
                    log.warning("Visuel IA de secours indisponible (variante %d)", variant + 1)
                    continue
                visual_paths.append(visual_path)
                if photo_top is None:
                    photo_top = visual_path
                elif photo_bottom is None:
                    photo_bottom = visual_path

        source_label = outlet_label(item.source)
        image_path = card.render_card(
            article,
            photo_top,
            photo_bottom,
            source_label,
            out_dir / f"post_{stamp}.png",
            cfg,
        )

        log.info(
            "Composition finale : photo haut=%s | photo bas=%s | visuel IA=%s | source=%s",
            "oui" if photo_top else "non",
            "oui" if photo_bottom else "non",
            "oui" if visual_paths else "non",
            source_label,
        )
        source_line = f"* المصدر: \u2066{source_label}\u2069"
        message = article["body"].strip() + "\n\n" + " ".join(article["hashtags"]) + "\n\n" + source_line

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
                "source": source_label,
                "source_feed": item.source,
                "status": "published",
                "published_at": state.now_iso(),
                "fb_post_id": fb_post_id,
                "title": article["title"],
                "title_lines": article["title_lines"],
                "source_title": source_title,
                "category": selection.category,
                "score": selection.score,
                "band": selection.band,
                "relevant": final_editorial.get("relevant", selection.relevant),
                "real_interest": final_editorial.get("real_interest", selection.real_interest),
                "audience_relevant": final_editorial.get("audience_relevant", selection.audience_relevant),
                "france_impact": final_editorial.get("france_impact", selection.france_impact),
                "interest_level": final_editorial.get("interest_level", selection.interest_level),
                "hook_score": final_editorial.get("hook_score", selection.hook_score),
                "engagement_score": final_editorial.get("engagement_score", selection.engagement_score),
                "engagement_reason": final_editorial.get("engagement_reason", selection.engagement_reason),
                "editorial_value": final_editorial.get("editorial_value", selection.editorial_value),
                "must_know": final_editorial.get("must_know", selection.must_know),
                "reader_reason": final_editorial.get("reader_reason", selection.reader_reason),
                "editorial_theme": selection.editorial_theme,
                "editorial_track": selection.editorial_track,
                "slot_key": window.slot_key,
                "slot_type": slot_type,
                "important_due": bool(selection.important_due),
                "important_fallback": bool(selection.important_due and slot_type != "important"),
                "themes": selection.themes,
                "story_hook": facts.get("story_hook", ""),
                "engagement_angle": facts.get("engagement_angle", ""),
                "event_key": event_key,
                "event_summary": event_summary,
                "mentions": selection.mentions,
                "google_matches": selection.google_matches,
                "reason": selection.reason,
                "photo_top": str(photo_top.relative_to(root)).replace("\\", "/") if photo_top else None,
                "photo_bottom": str(photo_bottom.relative_to(root)).replace("\\", "/") if photo_bottom else None,
                "ai_visual": bool(visual_paths),
                "image": str(image_path.relative_to(root)).replace("\\", "/"),
            },
        )
        state.save_state(state_path, entries)
        log.info("Publication réussie : %s", fb_post_id)
        return 0

    log.warning(
        "Aucun candidat n'a pu être publié sur ce créneau (%d essayé(s)).%s",
        len(selections),
        " Erreurs IA/techniques rencontrées." if had_error else "",
    )
    return 1 if had_error else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Publie automatiquement un article arabe illustré sur une page Facebook à partir de flux RSS français (6 créneaux/jour, toutes les 4 h, 24/24)."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Sélectionne et génère l'article et l'image sans publier ni modifier posted.json",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore le garde-fou des créneaux 4 h (tests manuels)",
    )
    parser.add_argument("--config", default=None, help="Chemin vers config.yaml")
    args = parser.parse_args(argv)

    setup_logging()
    try:
        cfg = config_mod.load_config(args.config)
        return run(cfg, args.dry_run, args.force)
    except Exception:  # noqa: BLE001
        logging.getLogger("main").exception("Échec du run")
        return 1


if __name__ == "__main__":
    sys.exit(main())
