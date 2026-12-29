import test from "node:test";
import assert from "node:assert/strict";

import { processComments } from "../src/comments.js";

const PAGE_ID = "111342185251791";
const PAGE_TOKEN = "page-token";
const USER_TOKEN = "user-token";

class MemoryKV {
  constructor(initial = {}) {
    this.data = new Map(Object.entries(initial));
    this.puts = [];
  }
  async get(key) {
    return this.data.get(key) ?? null;
  }
  async put(key, value, options) {
    this.data.set(key, value);
    this.puts.push({ key, value, options });
  }
}

function jsonResponse(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
  };
}

test("processComments répond en arabe, like, filtre et ne répète pas", async () => {
  const kv = new MemoryKV({ "meta:activated_at": "2026-12-29T12:00:00Z" });
  const calls = [];
  const comments = [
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

  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    const parsed = new URL(url);
    const method = String(options.method || "GET").toUpperCase();
    calls.push({ method, path: parsed.pathname, body: options.body || "" });
    if (method === "GET" && parsed.pathname.endsWith(`/${PAGE_ID}`) && parsed.searchParams.get("fields") === "access_token") {
      return jsonResponse({ access_token: PAGE_TOKEN });
    }
    if (method === "GET" && parsed.pathname.endsWith(`/${PAGE_ID}/posts`)) {
      return jsonResponse({ data: [{ id: "post1", comments: { data: comments } }] });
    }
    if (method === "POST" && parsed.pathname.endsWith("/c1/comments")) {
      return jsonResponse({ id: "reply1" });
    }
    if (method === "POST" && parsed.pathname.endsWith("/c5/comments")) {
      return jsonResponse({ id: "reply5" });
    }
    if (method === "POST" && parsed.pathname.endsWith("/c1/likes")) {
      return jsonResponse({ success: true });
    }
    if (method === "POST" && parsed.pathname.endsWith("/c5/likes")) {
      return jsonResponse({ error: { message: "Unsupported post request" } }, 400);
    }
    throw new Error(`appel inattendu : ${method} ${parsed.pathname}`);
  };

  try {
    const env = {
      FB_PAGE_ID: PAGE_ID,
      FB_PAGE_TOKEN: USER_TOKEN,
      FACEBOOK_API_VERSION: "v23.0",
      COMMENTS_KV: kv,
      COMMENTS_REPLY_TEXT: "شكراً على تعليقك",
      COMMENTS_MAX_PER_RUN: "30",
      COMMENTS_LIKE_ENABLED: "true",
    };
    const first = await processComments(env, { nowMs: Date.parse("2026-12-29T12:15:00Z") });
    assert.equal(first.ok, true);
    assert.equal(first.actionable, 2); // c1 et c5
    assert.equal(first.replied, 2);
    assert.equal(first.liked, 1);
    assert.equal(first.errors, 1);

    const replyCalls = calls.filter((call) => call.method === "POST" && call.path.endsWith("/comments"));
    assert.equal(replyCalls.length, 2);
    assert.equal(JSON.parse(replyCalls[0].body).message, "شكراً على تعليقك");
    const likeCalls = calls.filter((call) => call.method === "POST" && call.path.endsWith("/likes"));
    assert.equal(likeCalls.length, 2);

    const c1State = JSON.parse(await kv.get("comment:c1"));
    assert.equal(c1State.replied, true);
    assert.equal(c1State.liked, true);
    const c5State = JSON.parse(await kv.get("comment:c5"));
    assert.equal(c5State.replied, true);
    assert.equal(c5State.likeSkipped, "like_non_supporte_ou_permission");
    assert.equal(await kv.get("comment:c2"), null);
    assert.equal(await kv.get("comment:c3"), null);
    assert.equal(await kv.get("comment:c4"), null);

    calls.length = 0;
    const second = await processComments(env, { nowMs: Date.parse("2026-12-29T12:20:00Z") });
    assert.equal(second.actionable, 2);
    assert.equal(second.replied, 0);
    assert.equal(second.liked, 0);
    assert.equal(calls.filter((call) => call.method === "POST").length, 0);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("un commentaire déjà liké et déjà répondu par la Page n'est pas retraité", async () => {
  const kv = new MemoryKV({ "meta:activated_at": "2026-12-29T12:00:00Z" });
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
            data: [
              {
                id: "c6",
                message: "Question intéressante",
                from: { id: "user6" },
                created_time: "2026-12-29T12:05:00+0000",
                user_likes: true,
              },
              {
                id: "r6",
                message: "شكراً على تعليقك",
                from: { id: PAGE_ID },
                parent: { id: "c6" },
                created_time: "2026-12-29T12:06:00+0000",
              },
            ],
          },
        }],
      });
    }
    throw new Error(`appel inattendu : ${method} ${parsed.pathname}`);
  };
  try {
    const env = {
      FB_PAGE_ID: PAGE_ID,
      FB_PAGE_TOKEN: PAGE_TOKEN,
      COMMENTS_KV: kv,
      COMMENTS_LIKE_ENABLED: "true",
    };
    const result = await processComments(env, { nowMs: Date.parse("2026-12-29T12:15:00Z") });
    assert.equal(result.replied, 0);
    assert.equal(result.liked, 0);
    assert.equal(calls.filter((call) => call.method === "POST").length, 0);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
