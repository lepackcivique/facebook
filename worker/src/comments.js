const GRAPH = "https://graph.facebook.com";
const DEFAULT_API_VERSION = "v23.0";
const DEFAULT_REPLY_TEXT = "شكراً على تعليقك";
const DEFAULT_MAX_PER_RUN = 30;
const KV_TTL_SECONDS = 90 * 24 * 60 * 60;
const MAX_ACTION_ATTEMPTS = 3;
const RETRYABLE_STATUS = new Set([429, 500, 502, 503, 504]);

const COMMENT_FIELDS = [
  "id",
  "message",
  "from",
  "created_time",
  "is_hidden",
  "can_like",
  "can_comment",
  "user_likes",
  "parent",
].join(",");

const SPAM_PATTERNS = [
  /https?:\/\//i,
  /\bwww\./i,
  /\b(?:t\.me|wa\.me|bit\.ly|linktr\.ee)\//i,
  /\b(?:whatsapp|telegram|telegramme|bitcoin|crypto|forex|binary\s*option)\b/i,
  /(?:gagner?\s+de\s+l.?argent|gagnez\s+de\s+l.?argent|argent\s+rapide|revenu\s+passif|investissement\s+rentable|investir\s+dans|voyance|abonnez.?vous|abonne.?toi|suivez\s+ma\s+page|cliquez\s+ici|lien\s+en\s+bio|message\s+priv[eé]|en\s+priv[eé])/i,
  /(?:ربح\s+المال|ربح\s+سريع|ارباح\s+سريعة|أرباح\s+سريعة|مال\s+سريع|استثمار\s+مربح|الكريبتو|بيتكوين|فوركس|قرض\s+سريع|قروض|واتساب|تلغرام|تيليغرام|الرابط\s+في\s+البايو|في\s+البايو|اضغط\s+هنا|اشترك\s+في|تابعونا|تابعني|رسالة\s+خاصة|بيع\s+متابعين|شراء\s+متابعين)/i,
];

const INSULT_PATTERNS = [
  /\b(?:connard|connasse|salaud|salope|pute|putain|fdp|ntm|encul[eé]|nique\s+ta\s+m[eè]re|va\s+te\s+faire\s+foutre|ferme\s+ta\s+gueule|ta\s+gueule|ordure|b[oâ]tard)\b/i,
  /\b(?:sale\s+(?:arabe|noir|juif|musulman|maghr[eé]bin|immigr[eé])|arabe\s+de\s+merde|noir\s+de\s+merde|musulman\s+de\s+merde|mort\s+aux|retourne\s+dans\s+ton\s+pays|bougnoule|bicot|n[eè]gre)\b/i,
  /(?:ابن\s+كلب|كلب|حقير|حمار|أحمق|احمق|ملعون|قذر|وسخ|خنزير|حيوان|إرهابي|ارهابي|زنديق|كافر|ملحد|منحرف|عاهرة|شرموطة|قحبة|ديوث|خول|قرد)/i,
];

function coerceInt(value, fallback) {
  const parsed = Number.parseInt(String(value ?? ""), 10);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function coerceBool(value, fallback = false) {
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return value !== 0;
  const raw = String(value ?? "").trim().toLowerCase();
  if (!raw) return fallback;
  if (["true", "1", "yes", "oui"].includes(raw)) return true;
  if (["false", "0", "no", "non"].includes(raw)) return false;
  return fallback;
}

function normalizeText(text) {
  return String(text || "")
    .normalize("NFKC")
    .replace(/[\u064B-\u0652\u0670]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase();
}

function parseFbDate(value) {
  if (!value) return null;
  let text = String(value).trim();
  text = text.replace(/([+-]\d{2})(\d{2})$/, "$1:$2");
  const ms = Date.parse(text);
  return Number.isFinite(ms) ? ms : null;
}

function parentIdOf(comment) {
  const parent = comment?.parent;
  if (!parent) return "";
  if (typeof parent === "string") return parent;
  return String(parent.id || "");
}

function authorIdOf(comment) {
  const id = comment?.from?.id;
  return id !== undefined && id !== null ? String(id) : "";
}

function moderationReason(message) {
  const text = normalizeText(message);
  if (!text) return "";
  for (const pattern of SPAM_PATTERNS) {
    if (pattern.test(text)) return "spam";
  }
  for (const pattern of INSULT_PATTERNS) {
    if (pattern.test(text)) return "insulte";
  }
  return "";
}

function shouldProcessComment(comment, pageId, activationMs) {
  if (!comment || !comment.id) return { ok: false, reason: "commentaire invalide" };
  const authorId = authorIdOf(comment);
  if (!authorId) return { ok: false, reason: "auteur inconnu" };
  if (String(pageId) && authorId === String(pageId)) return { ok: false, reason: "commentaire de la Page" };
  if (comment.is_hidden === true || String(comment.is_hidden).toLowerCase() === "true") {
    return { ok: false, reason: "commentaire caché" };
  }
  const createdMs = parseFbDate(comment.created_time);
  if (activationMs && createdMs !== null && createdMs < activationMs) {
    return { ok: false, reason: "antérieur à l'activation" };
  }
  if (Boolean(comment.is_private)) return { ok: false, reason: "commentaire privé" };
  const moderation = moderationReason(comment.message);
  if (moderation) return { ok: false, reason: moderation };
  return { ok: true, reason: "" };
}

function flattenPostsComments(posts) {
  const comments = [];
  const seen = new Set();
  const visit = (list) => {
    for (const comment of Array.isArray(list) ? list : []) {
      if (!comment || typeof comment !== "object") continue;
      const id = String(comment.id || "");
      if (id && !seen.has(id)) {
        seen.add(id);
        comments.push(comment);
      }
      const nested = comment.comments?.data;
      if (Array.isArray(nested)) visit(nested);
    }
  };
  for (const post of Array.isArray(posts) ? posts : []) {
    if (post?.comments?.data) visit(post.comments.data);
  }
  return comments;
}

function pageReplyTargetIds(comments, pageId) {
  const result = new Set();
  for (const comment of comments) {
    if (authorIdOf(comment) === String(pageId)) {
      const parentId = parentIdOf(comment);
      if (parentId) result.add(parentId);
    }
  }
  return result;
}

function buildReplyMessage(env) {
  const configured = String(env?.COMMENTS_REPLY_TEXT || "").trim();
  return configured || DEFAULT_REPLY_TEXT;
}

function apiUrl(path, version, token, params = {}) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null) search.set(key, String(value));
  }
  search.set("access_token", token);
  return `${GRAPH}/${encodeURIComponent(version)}/${path}?${search.toString()}`;
}

async function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function fetchJson(url, options = {}, retries = 2) {
  let lastError = null;
  for (let attempt = 1; attempt <= retries; attempt += 1) {
    try {
      const response = await fetch(url, options);
      const text = await response.text();
      let payload = {};
      try {
        payload = text ? JSON.parse(text) : {};
      } catch {
        payload = {};
      }
      if (response.ok) return { ok: true, status: response.status, payload };
      const detail = payload?.error?.message || text.slice(0, 300);
      lastError = { ok: false, status: response.status, error: detail, payload };
      if (!RETRYABLE_STATUS.has(response.status) || attempt >= retries) return lastError;
    } catch (error) {
      lastError = { ok: false, status: 0, error: error?.message || String(error), payload: {} };
      if (attempt >= retries) return lastError;
    }
    await sleep(400 * attempt);
  }
  return lastError || { ok: false, status: 0, error: "erreur réseau", payload: {} };
}

async function resolvePageToken(env, version, token) {
  const pageId = String(env.FB_PAGE_ID || "").trim();
  if (!pageId || !token) throw new Error("FB_PAGE_ID ou FB_PAGE_TOKEN manquant");
  const direct = await fetchJson(apiUrl(`${encodeURIComponent(pageId)}`, version, token, { fields: "access_token" }), {}, 1);
  if (direct.ok && direct.payload?.access_token) return String(direct.payload.access_token);
  const accounts = await fetchJson(apiUrl("me/accounts", version, token, { fields: "id,access_token", limit: 100 }), {}, 1);
  if (accounts.ok) {
    for (const account of accounts.payload?.data || []) {
      if (String(account.id) === pageId && account.access_token) return String(account.access_token);
    }
  }
  return token;
}

async function fetchRecentComments(env, pageId, token, version) {
  const postLimit = Math.min(25, Math.max(1, coerceInt(env.COMMENTS_POST_LIMIT, 20)));
  const commentLimit = Math.min(100, Math.max(1, coerceInt(env.COMMENTS_FETCH_LIMIT, 100)));
  const fields = `id,created_time,comments.filter(stream).fields(${COMMENT_FIELDS}).limit(${commentLimit})`;
  const url = apiUrl(encodeURIComponent(pageId) + "/posts", version, token, {
    limit: postLimit,
    fields,
  });
  const primary = await fetchJson(url, {}, 2);
  if (primary.ok) {
    const comments = flattenPostsComments(primary.payload?.data || []);
    return { ok: true, comments, mode: "expanded" };
  }

  console.warn(`Lecture étendue des commentaires indisponible (${primary.status} ${primary.error}) — repli post par post`);
  const postsUrl = apiUrl(encodeURIComponent(pageId) + "/posts", version, token, {
    limit: Math.min(10, postLimit),
    fields: "id,created_time",
  });
  const posts = await fetchJson(postsUrl, {}, 2);
  if (!posts.ok) return { ok: false, comments: [], error: posts.error, status: posts.status };
  const allComments = [];
  for (const post of posts.payload?.data || []) {
    if (!post?.id) continue;
    const commentsUrl = apiUrl(encodeURIComponent(post.id) + "/comments", version, token, {
      filter: "stream",
      fields: COMMENT_FIELDS,
      limit: commentLimit,
    });
    const result = await fetchJson(commentsUrl, {}, 1);
    if (result.ok) {
      for (const comment of result.payload?.data || []) allComments.push(comment);
    } else {
      console.warn(`Commentaires du post ${post.id} indisponibles (${result.status} ${result.error})`);
    }
    await sleep(100);
  }
  return { ok: true, comments: allComments, mode: "per_post" };
}

async function kvGetJson(kv, key) {
  try {
    const raw = await kv.get(key);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

async function kvPutJson(kv, key, value) {
  await kv.put(key, JSON.stringify(value), { expirationTtl: KV_TTL_SECONDS });
}

async function likeComment(env, version, token, commentId) {
  const url = apiUrl(`${encodeURIComponent(commentId)}/likes`, version, token);
  const result = await fetchJson(url, { method: "POST" }, 1);
  if (result.ok) {
    if (result.payload && result.payload.success === false) {
      return { ok: false, status: result.status, error: "réponse success=false" };
    }
    return { ok: true, status: result.status };
  }
  return { ok: false, status: result.status, error: result.error || "like refusé" };
}

async function replyToComment(env, version, token, commentId) {
  const message = buildReplyMessage(env);
  const body = JSON.stringify({ message });
  const url = apiUrl(`${encodeURIComponent(commentId)}/comments`, version, token);
  let result = await fetchJson(
    url,
    { method: "POST", headers: { "Content-Type": "application/json" }, body },
    1,
  );
  if (result.ok && result.payload?.id) return { ok: true, status: result.status };
  if (result.ok && !result.payload?.error) {
    // Certaines réponses Graph renvoient un objet sans id : considérer OK si HTTP 2xx.
    return { ok: true, status: result.status };
  }
  if ([400, 404, 405].includes(result.status)) {
    const fallbackUrl = apiUrl(encodeURIComponent(commentId), version, token);
    result = await fetchJson(
      fallbackUrl,
      { method: "POST", headers: { "Content-Type": "application/json" }, body },
      1,
    );
    if (result.ok) return { ok: true, status: result.status };
  }
  return { ok: false, status: result.status, error: result.error || "réponse refusée" };
}

function isPermanentLikeFailure(result) {
  if (result.status === 400 || result.status === 403 || result.status === 404) return true;
  const message = normalizeText(result.error || "");
  return (message.includes("unsupported") || message.includes("not supported") || message.includes("permission"));
}

async function getActivationMs(env, nowMs) {
  const override = String(env.COMMENTS_ACTIVATED_AT || "").trim();
  if (override) {
    const parsed = parseFbDate(override);
    if (parsed !== null) return parsed;
  }
  const kv = env.COMMENTS_KV;
  if (!kv) throw new Error("Binding KV COMMENTS_KV manquant");
  const key = "meta:activated_at";
  const existing = await kv.get(key);
  if (existing) {
    const parsed = parseFbDate(existing);
    if (parsed !== null) return parsed;
  }
  const stamp = new Date(nowMs).toISOString();
  await kv.put(key, stamp);
  return nowMs;
}

export async function processComments(env, options = {}) {
  const pageId = String(env.FB_PAGE_ID || "").trim();
  const rawToken = String(env.FB_PAGE_TOKEN || "").trim();
  if (!pageId || !rawToken) {
    console.error("Commentaires : FB_PAGE_ID ou FB_PAGE_TOKEN manquant");
    return { ok: false, error: "configuration Facebook manquante" };
  }
  const kv = env.COMMENTS_KV;
  if (!kv) {
    console.error("Commentaires : binding KV COMMENTS_KV manquant");
    return { ok: false, error: "binding KV manquant" };
  }
  const version = String(env.FACEBOOK_API_VERSION || DEFAULT_API_VERSION).trim();
  const nowMs = options.nowMs || Date.now();
  const maxPerRun = Math.min(100, Math.max(1, coerceInt(env.COMMENTS_MAX_PER_RUN, DEFAULT_MAX_PER_RUN)));
  const likeEnabled = coerceBool(env.COMMENTS_LIKE_ENABLED, true);
  const activationMs = await getActivationMs(env, nowMs);
  const token = await resolvePageToken(env, version, rawToken);
  const fetched = await fetchRecentComments(env, pageId, token, version);
  if (!fetched.ok) {
    console.error(`Commentaires : lecture impossible (${fetched.status || 0} ${fetched.error})`);
    return { ok: false, error: fetched.error || "lecture impossible" };
  }

  const comments = fetched.comments;
  const pageReplies = pageReplyTargetIds(comments, pageId);
  const actionable = [];
  for (const comment of comments) {
    const check = shouldProcessComment(comment, pageId, activationMs);
    if (check.ok) actionable.push(comment);
  }
  actionable.sort((a, b) => {
    const left = parseFbDate(a.created_time) ?? 0;
    const right = parseFbDate(b.created_time) ?? 0;
    return left - right;
  });

  const stats = { fetched: comments.length, actionable: actionable.length, replied: 0, liked: 0, skipped: 0, errors: 0 };
  let processed = 0;
  let likeDisabledForRun = false;
  for (const comment of actionable) {
    if (processed >= maxPerRun) break;
    const commentId = String(comment.id);
    const stateKey = `comment:${commentId}`;
    let state = (await kvGetJson(kv, stateKey)) || {};
    let changed = false;

    if (pageReplies.has(commentId) && !state.replied) {
      state.replied = true;
      changed = true;
    }
    if (comment.user_likes === true && !state.liked) {
      state.liked = true;
      changed = true;
    }
    const replyAlreadyDone = state.replied === true;
    const likeAlreadyDone = state.liked === true || Boolean(state.likeSkipped);
    if (replyAlreadyDone && likeAlreadyDone) {
      if (changed) await kvPutJson(kv, stateKey, state);
      continue;
    }
    processed += 1;

    if (!replyAlreadyDone) {
      if (comment.can_comment === false) {
        state.replySkipped = "can_comment=false";
        state.replied = true;
        changed = true;
      } else if ((state.replyAttempts || 0) < MAX_ACTION_ATTEMPTS) {
        const reply = await replyToComment(env, version, token, commentId);
        if (reply.ok) {
          state.replied = true;
          state.repliedAt = new Date(nowMs).toISOString();
          stats.replied += 1;
          changed = true;
        } else {
          state.replyAttempts = (state.replyAttempts || 0) + 1;
          state.lastReplyError = `${reply.status}: ${String(reply.error || "").slice(0, 180)}`;
          if (state.replyAttempts >= MAX_ACTION_ATTEMPTS) state.replySkipped = "max_attempts";
          stats.errors += 1;
          changed = true;
          console.warn(`Commentaire ${commentId} : réponse échouée (${reply.status})`);
        }
      }
    }

    if (likeEnabled && !likeDisabledForRun && !state.liked && !state.likeSkipped) {
      if (comment.can_like === false) {
        state.likeSkipped = "can_like=false";
        changed = true;
      } else if ((state.likeAttempts || 0) < MAX_ACTION_ATTEMPTS) {
        const like = await likeComment(env, version, token, commentId);
        if (like.ok) {
          state.liked = true;
          state.likedAt = new Date(nowMs).toISOString();
          stats.liked += 1;
          changed = true;
        } else {
          state.likeAttempts = (state.likeAttempts || 0) + 1;
          state.lastLikeError = `${like.status}: ${String(like.error || "").slice(0, 180)}`;
          if (isPermanentLikeFailure(like)) {
            state.likeSkipped = "like_non_supporte_ou_permission";
            likeDisabledForRun = like.status === 403 || like.status === 401;
          } else if (state.likeAttempts >= MAX_ACTION_ATTEMPTS) {
            state.likeSkipped = "max_attempts";
          }
          stats.errors += 1;
          changed = true;
          console.warn(`Commentaire ${commentId} : like échoué (${like.status})`);
        }
      }
    }

    if (changed) await kvPutJson(kv, stateKey, state);
    await sleep(250);
  }

  console.log(
    `Commentaires : ${stats.fetched} lus, ${stats.actionable} actionnables, ` +
    `${stats.replied} réponse(s), ${stats.liked} like(s), ${stats.errors} erreur(s), mode=${fetched.mode}`,
  );
  return { ok: true, ...stats, mode: fetched.mode };
}

export {
  DEFAULT_REPLY_TEXT,
  buildReplyMessage,
  flattenPostsComments,
  moderationReason,
  normalizeText,
  pageReplyTargetIds,
  parseFbDate,
  shouldProcessComment,
};
