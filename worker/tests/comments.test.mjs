import test from "node:test";
import assert from "node:assert/strict";

import {
  buildReplyMessage,
  flattenPostsComments,
  moderationReason,
  normalizeText,
  pageReplyTargetIds,
  parseFbDate,
  shouldProcessComment,
} from "../src/comments.js";

const PAGE_ID = "111342185251791";

test("normalisation et dates Facebook", () => {
  assert.equal(normalizeText("  سَلامٌ   عليكم  "), "سلام عليكم");
  assert.equal(parseFbDate("2026-12-29T12:00:00+0000"), Date.parse("2026-12-29T12:00:00Z"));
  assert.equal(parseFbDate("bad-date"), null);
});

test("modération : spam, insultes et commentaires normaux", () => {
  assert.equal(moderationReason("Gagnez de l'argent avec ce lien https://spam.example"), "spam");
  assert.equal(moderationReason("ربح المال السريع عبر واتساب"), "spam");
  assert.equal(moderationReason("Télégramme : contactez-moi en privé"), "spam");
  assert.equal(moderationReason("sale arabe, retourne dans ton pays"), "insulte");
  assert.equal(moderationReason("يا كلب، اخرج من هنا"), "insulte");
  assert.equal(moderationReason("شكراً على الخبر، هل القرار رسمي؟"), "");
  assert.equal(moderationReason("Bonjour, cette réforme change quoi pour les titres de séjour ?"), "");
});

test("filtre d'activation, Page, commentaires cachés et privés", () => {
  const activation = Date.parse("2026-12-29T12:00:00Z");
  const base = {
    id: "c1",
    message: "Très bonne information, merci.",
    from: { id: "user1", name: "User" },
    created_time: "2026-12-29T12:05:00+0000",
    is_hidden: false,
  };
  assert.equal(shouldProcessComment(base, PAGE_ID, activation).ok, true);
  assert.equal(
    shouldProcessComment({ ...base, created_time: "2026-12-29T11:59:59+0000" }, PAGE_ID, activation).ok,
    false,
  );
  assert.equal(shouldProcessComment({ ...base, from: { id: PAGE_ID } }, PAGE_ID, activation).ok, false);
  assert.equal(shouldProcessComment({ ...base, is_hidden: true }, PAGE_ID, activation).ok, false);
  assert.equal(shouldProcessComment({ ...base, is_private: true }, PAGE_ID, activation).ok, false);
  assert.equal(shouldProcessComment({ ...base, message: "ya3tik saha" }, PAGE_ID, activation).ok, true);
  assert.equal(shouldProcessComment({ ...base, message: "https://scam.example" }, PAGE_ID, activation).ok, false);
});

test("extraction et déduplication des commentaires imbriqués", () => {
  const posts = [
    {
      id: "p1",
      comments: {
        data: [
          {
            id: "c1",
            message: "Commentaire principal",
            comments: { data: [{ id: "c2", message: "Réponse" }] },
          },
        ],
      },
    },
    {
      id: "p2",
      comments: { data: [{ id: "c1", message: "Doublon" }] },
    },
  ];
  const comments = flattenPostsComments(posts);
  assert.deepEqual(comments.map((item) => item.id), ["c1", "c2"]);
});

test("détection des réponses déjà publiées par la Page", () => {
  const comments = [
    { id: "c1", message: "Question", from: { id: "user1" }, parent: null },
    { id: "r1", message: "Merci", from: { id: PAGE_ID }, parent: { id: "c1" } },
    { id: "c2", message: "Autre question", from: { id: "user2" }, parent: { id: "" } },
  ];
  const replied = pageReplyTargetIds(comments, PAGE_ID);
  assert.equal(replied.has("c1"), true);
  assert.equal(replied.has("c2"), false);
});

test("message de réponse arabe configurable", () => {
  assert.equal(buildReplyMessage({}), "شكراً على تعليقك");
  assert.equal(buildReplyMessage({ COMMENTS_REPLY_TEXT: "شكراً لتفاعلك" }), "شكراً لتفاعلك");
});
