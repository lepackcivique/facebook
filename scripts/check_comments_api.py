#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

GRAPH = "https://graph.facebook.com"
VERSION = os.getenv("FACEBOOK_API_VERSION", "v23.0").strip() or "v23.0"
PAGE_ID = os.getenv("FB_PAGE_ID", "").strip()
TOKEN = os.getenv("FB_PAGE_TOKEN", "").strip()


def graph_get(path: str, params: dict[str, str]) -> tuple[int, dict]:
    query = urllib.parse.urlencode({**params, "access_token": TOKEN})
    url = f"{GRAPH}/{VERSION}/{path}?{query}"
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            payload = {"error": {"message": body[:300]}}
        return exc.code, payload


def clean_error(payload: dict, token: str) -> str:
    message = str((payload.get("error") or {}).get("message") or payload)[:400]
    return message.replace(token, "[redacted]")


def resolve_page_token() -> tuple[str, int, dict]:
    global TOKEN
    if not PAGE_ID or not TOKEN:
        raise RuntimeError("FB_PAGE_ID et FB_PAGE_TOKEN doivent être définis")
    status, payload = graph_get(f"{PAGE_ID}", {"fields": "access_token"})
    if status == 200 and payload.get("access_token"):
        return str(payload["access_token"]), status, payload
    status, payload = graph_get("me/accounts", {"fields": "id,access_token", "limit": "100"})
    if status == 200:
        for account in payload.get("data", []):
            if str(account.get("id")) == PAGE_ID and account.get("access_token"):
                return str(account["access_token"]), status, payload
    return TOKEN, status, payload


def main() -> int:
    try:
        page_token, _status, _payload = resolve_page_token()
    except Exception as exc:  # noqa: BLE001
        print(f"Échec préflight commentaires : {exc}", file=sys.stderr)
        return 1
    global TOKEN
    original_token = TOKEN
    TOKEN = page_token
    try:
        status, payload = graph_get(f"{PAGE_ID}/posts", {"limit": "1", "fields": "id,created_time"})
        if status != 200:
            print(f"Lecture des posts impossible (HTTP {status}) : {clean_error(payload, page_token)}", file=sys.stderr)
            return 1
        posts = payload.get("data") or []
        if not posts:
            print("Préflight commentaires OK : aucun post sur la Page (lecture posts OK).")
            return 0
        post_id = str(posts[0].get("id"))
        fields = "id,from,message,created_time,is_hidden,can_like,can_comment,user_likes,parent"
        status, payload = graph_get(f"{post_id}/comments", {"filter": "stream", "limit": "5", "fields": fields})
        if status != 200:
            print(
                f"Lecture des commentaires impossible (HTTP {status}) : {clean_error(payload, page_token)} "
                "— vérifier pages_read_user_content / pages_read_engagement / pages_manage_engagement.",
                file=sys.stderr,
            )
            return 1
        comments = payload.get("data") or []
        keys = sorted(comments[0].keys()) if comments else []
        print(
            f"Préflight commentaires OK : lecture du dernier post et de {len(comments)} commentaire(s)."
            + (f" Champs disponibles : {', '.join(keys)}" if keys else "")
        )
        return 0
    finally:
        TOKEN = original_token


if __name__ == "__main__":
    sys.exit(main())
