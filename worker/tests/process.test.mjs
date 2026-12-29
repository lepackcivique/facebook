import test from "node:test";
import assert from "node:assert/strict";

import { processComments } from "../src/comments.js";

const PAGE_ID = "111342185251791";
const PAGE_TOKEN = "page-token";
const USER_TOKEN = "user-token";
const ACTIVATED_AT = "2026-12-29T12:00:00Z";
const NOW_MS = Date.parse("2026-12-29T12:15:00Z");

function jsonResponse(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
  };
}

test("processComments répond en arabe, like et filtre sans état KV", async () => {
  const calls = [];
  const initialComments = [
    {
      id: "c1",
      message: "شكراً على الخبر، هل القرار رسمي؟",
      from: { id: "user1", name: "User 1" },
      created_time: "2026-12-29T12:05:00+0000",
      is_hidden: false,
      can_like: true,
      can_comment: true,
      user_likes: false,
    },
    {
      id: "c2",
      message: "Gagnez de l'argent https://spam.example",
      from: { id: "user2" },
      created_time: "2026-12-29T12:06:00+0000",
    },
    {
      id: "c3",
      message: "Commentaire caché",
      from: { id: "user3" },
      created_time: "2026-12-29T12:07:00+0000",
      is_hidden: true,
    },
    {
      id: "c4",
      message: "Commentaire de la Page",
      from: { id: PAGE_ID },
      created_time: "2026-12-29T12:08:00+0000",
    },
    {
      id: "c5",
      message: "Très utile, merci pour les explications",
      from: { id: "user5" },
      created_time: "2026-12-29T12:09:00+0000",
      can_like: true,
    },
  ];
  const updatedComments = [
    ...initialComments.map((comment) =>
      comment.id === "c1" || comment.id === "c5" ? { ...comment, user_likes: true } : comment
    ),
    {
      id: "r1",
      message: "شكراً على تعليقك",
      from: { id: PAGE_ID },
      parent: { id: "c1" },
      created_time: "2026-12-29T12:16:00+0000",
    },
    {
      id: "r5",
      message: "شكراً على تعليقك",
      from: { id: PAGE_ID },
      parent: { id: "c5" },
      created_time: "2026-12-29T12:16:00+0000",
    },
  ];
  let servedUpdated = false;

  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    const parsed = new URL(url);
    const method = String(options.method || "GET").toUpperCase();
    calls.push({ method, path: parsed.pathname, body: options.body || "" });
    if (method === "GET" && parsed.pathname.endsWith(`/${PAGE_ID}`) && parsed.searchParams.get("fields") === "access_token") {
      return jsonResponse({ access_token: PAGE_TOKEN });
    }
    if (method === "GET" && parsed.pathname.endsWith(`/${PAGE_ID}/posts`)) {
      return jsonResponse({
        data: [{ id: "post1", comments: { data: servedUpdated ? updatedComments : initialComments } }],
      });
    }
    if (method === "POST" && parsed.pathname.endsWith("/c1/comments")) return jsonResponse({ id: "reply1" });
    if (method === "POST" && parsed.pathname.endsWith("/c5/comments")) return jsonResponse({ id: "reply5" });
    if (method === "POST" && parsed.pathname.endsWith("/c1/likes")) return jsonResponse({ success: true });
    if (method === "POST" && parsed.pathname.endsWith("/c5/likes")) return jsonResponse({ success: true });
    throw new Error(`appel inattendu : ${method} ${parsed.pathname}`);
  };

  try {
    const env = {
      FB_PAGE_ID: PAGE_ID,
      FB_PAGE_TOKEN: USER_TOKEN,
      FACEBOOK_API_VERSION: "v23.0",
      COMMENTS_ACTIVATED_AT: ACTIVATED_AT,
      COMMENTS_REPLY_TEXT: "شكراً على تعليقك",
      COMMENTS_MAX_PER_RUN: "30",
      COMMENTS_LIKE_ENABLED: "true",
    };
    const first = await processComments(env, { nowMs: NOW_MS });
    assert.equal(first.ok, true);
    assert.equal(first.actionable, 2); // c1 et c5
    assert.equal(first.replied, 2);
    assert.equal(first.liked, 2);
    assert.equal(first.errors, 0);

    const replyCalls = calls.filter((call) => call.method === "POST" && call.path.endsWith("/comments"));
    assert.equal(replyCalls.length, 2);
    for (const call of replyCalls) {
      assert.equal(JSON.parse(call.body).message, "شكراً على تعليقك");
    }
    const likeCalls = calls.filter((call) => call.method === "POST" && call.path.endsWith("/likes"));
    assert.equal(likeCalls.length, 2);

    calls.length = 0;
    servedUpdated = true;
    const second = await processComments(env, { nowMs: NOW_MS + 5 * 60 * 1000 });
    assert.equal(second.actionable, 2);
    assert.equal(second.replied, 0);
    assert.equal(second.liked, 0);
    assert.equal(second.skipped, 2);
    assert.equal(calls.filter((call) => call.method === "POST").length, 0);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("un échec de like n'empêche pas la réponse et est signalé", async () => {
  const calls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    const parsed = new URL(url);
    const method = String(options.method || "GET").toUpperCase();
    calls.push({ method, path: parsed.pathname });
    if (method === "GET" && parsed.pathname.endsWith(`/${PAGE_ID}`)) {
      return jsonResponse({ access_token: PAGE_TOKEN });
    }
    if (method === "GET" && parsed.pathname.endsWith(`/${PAGE_ID}/posts`)) {
      return jsonResponse({
        data: [{
          id: "post1",
          comments: {
            data: [{
              id: "c9",
              message: "Question très pertinente",
              from: { id: "user9" },
              created_time: "2026-12-29T12:05:00+0000",
              can_like: true,
            }],
          },
        }],
      });
    }
    if (method === "POST" && parsed.pathname.endsWith("/c9/likes")) {
      return jsonResponse({ error: { message: "Unsupported post request" } }, 400);
    }
    if (method === "POST" && parsed.pathname.endsWith("/c9/comments")) return jsonResponse({ id: "reply9" });
    throw new Error(`appel inattendu : ${method} ${parsed.pathname}`);
  };
  try {
    const env = {
      FB_PAGE_ID: PAGE_ID,
      FB_PAGE_TOKEN: PAGE_TOKEN,
      COMMENTS_ACTIVATED_AT: ACTIVATED_AT,
      COMMENTS_LIKE_ENABLED: "true",
    };
    const result = await processComments(env, { nowMs: NOW_MS });
    assert.equal(result.replied, 1);
    assert.equal(result.liked, 0);
    assert.equal(result.errors, 1);
    assert.equal(calls.filter((call) => call.method === "POST").length, 2);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("sans date d'activation, aucun commentaire n'est traité", async () => {
  const env = {
    FB_PAGE_ID: PAGE_ID,
    FB_PAGE_TOKEN: PAGE_TOKEN,
    COMMENTS_ACTIVATED_AT: "",
  };
  const result = await processComments(env, { nowMs: NOW_MS });
  assert.equal(result.ok, false);
  assert.match(result.error, /activation/i);
});
