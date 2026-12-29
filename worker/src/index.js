import { processComments } from "./comments.js";

const GITHUB_API = "https://api.github.com";
const RETRYABLE_STATUS = new Set([429, 500, 502, 503, 504]);

async function dispatchWorkflow(env) {
  const required = ["GITHUB_PAT", "GITHUB_OWNER", "GITHUB_REPO", "GITHUB_REF", "WORKFLOW_FILE"];
  const missing = required.filter((key) => !env[key]);
  if (missing.length > 0) {
    throw new Error(`Variables Worker manquantes : ${missing.join(", ")}`);
  }

  const url =
    `${GITHUB_API}/repos/${encodeURIComponent(env.GITHUB_OWNER)}/${encodeURIComponent(env.GITHUB_REPO)}` +
    `/actions/workflows/${encodeURIComponent(env.WORKFLOW_FILE)}/dispatches`;

  let lastError = null;
  for (let attempt = 1; attempt <= 3; attempt += 1) {
    let response;
    try {
      response = await fetch(url, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${env.GITHUB_PAT}`,
          Accept: "application/vnd.github+json",
          "X-GitHub-Api-Version": "2022-11-28",
          "User-Agent": "ghorbalife-worker-scheduler",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ ref: env.GITHUB_REF }),
      });
    } catch (err) {
      lastError = err;
      if (attempt < 3) continue;
      throw err;
    }

    if (response.status === 204) {
      console.log(`Dispatch OK : ${env.GITHUB_OWNER}/${env.GITHUB_REPO}/${env.WORKFLOW_FILE}@${env.GITHUB_REF}`);
      return;
    }

    const body = (await response.text()).slice(0, 300);
    const message = `Dispatch GitHub échoué (${response.status}) : ${body}`;
    if (RETRYABLE_STATUS.has(response.status) && attempt < 3) {
      lastError = new Error(message);
      continue;
    }
    throw new Error(message);
  }
  throw lastError || new Error("Dispatch GitHub impossible");
}

export default {
  async scheduled(event, env, ctx) {
    const tasks = [
      { name: "dispatch", promise: dispatchWorkflow(env) },
      { name: "comments", promise: processComments(env) },
    ];
    const results = await Promise.allSettled(tasks.map((task) => task.promise));
    results.forEach((result, index) => {
      if (result.status === "rejected") {
        const err = result.reason;
        console.error(
          `Échec ${tasks[index].name} (cron ${event.cron}) : ${err && err.message ? err.message : String(err)}`,
        );
      }
    });
    if (results[0]?.status === "rejected") throw results[0].reason;
  },
};
