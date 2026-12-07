import assert from "node:assert/strict";
import {readFileSync, readdirSync} from "node:fs";
import {resolve, join} from "node:path";
import {
  PRODUCTION_PROJECT_REF,
  PublicConfigError,
  describeSupabaseTarget,
  resolvePublicConfig,
} from "../src/lib/publicConfig.js";

const base = resolve(import.meta.dirname, "..");
const stories = JSON.parse(readFileSync(join(base, "public/demo-stories.json"), "utf8"));
if (!Array.isArray(stories) || stories.length === 0) throw new Error("The storyboard manifest must contain stories.");
const ids = new Set();
const requiredText = (value) => typeof value === "string" && value.trim().length > 0;
for (const story of stories) {
  if (!requiredText(story.id) || !/^[a-z][a-z0-9-]*$/.test(story.id) || ids.has(story.id)) {
    throw new Error("Story IDs must be unique, nonempty Remotion composition identifiers.");
  }
  ids.add(story.id);
  if (!["title", "description"].every(key => requiredText(story[key])) || !Number.isInteger(story.version) || story.version < 1) {
    throw new Error(`Invalid story metadata: ${story.id}`);
  }
  if (!["storyboard", "complete"].includes(story.state) || !Array.isArray(story.scenes) || story.scenes.length < 3) {
    throw new Error(`Every story needs a known state and at least three scenes: ${story.id}`);
  }
  for (const [index, scene] of story.scenes.entries()) {
    if (!["eyebrow", "headline", "body", "receipt"].every(key => requiredText(scene[key]))) {
      throw new Error(`Scene ${index + 1} needs narration and a proof/limitation receipt: ${story.id}`);
    }
  }
  if (story.state === "complete" && (!Array.isArray(story.evidence) || story.evidence.length === 0 || !story.evidence.every(requiredText))) {
    throw new Error(`Completed stories require a nonempty list of evidence references: ${story.id}`);
  }
}

function checkCredentials(path) {
  const text = readFileSync(path, "utf8");
  if (/\bsb_secret_[A-Za-z0-9_-]{20,}/.test(text)) throw new Error(`Privileged Supabase credential in browser source: ${path}`);
  for (const match of text.matchAll(/\beyJ[A-Za-z0-9_-]+\.([A-Za-z0-9_-]+)\.[A-Za-z0-9_-]+/g)) {
    let payload;
    try {payload = JSON.parse(Buffer.from(match[1], "base64url").toString("utf8"));} catch {continue;}
    if (payload.role === "service_role") throw new Error(`Service-role JWT in browser source: ${path}`);
  }
}

// A narrow credential check, not a general security audit or an auth-config assertion.
function scan(directory) {
  for (const entry of readdirSync(directory, {withFileTypes: true})) {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) {scan(path); continue;}
    if (!/\.(jsx?|tsx?|json|html)$/.test(entry.name)) continue;
    checkCredentials(path);
  }
}
scan(join(base, "src"));
scan(join(base, "public"));
for (const entry of readdirSync(join(base, ".."), {withFileTypes: true})) {
  if (entry.isFile() && /\.(js|json|html)$/.test(entry.name))
    checkCredentials(join(base, "..", entry.name));
}

/* Configuration boundaries, exercised through the same functions the build gate and
   the browser use: what a build must refuse, and what identity a valid build
   publishes. Rejection is asserted by behavior, never by message text. */
const SHA = "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567";
const PROD_URL = `https://${PRODUCTION_PROJECT_REF}.supabase.co`;
const QA_URL = "https://qabcdefghijklmnopqrs.supabase.co";
const LOOPBACK = "http://127.0.0.1:54321";
const PUBLISHABLE = "sb_publishable_abcdefghijklmnopqrstuvwx";
/* Built here rather than pasted, so no key-shaped literal lives in the repository. */
const jwt = (claims) =>
  ["eyJhbGciOiJIUzI1NiJ9", Buffer.from(JSON.stringify(claims)).toString("base64url"), "unverified"].join(".");
const pair = (url, key = PUBLISHABLE) => ({VITE_SUPABASE_URL: url, VITE_SUPABASE_PUBLISHABLE_KEY: key});
const published = (overrides) => ({
  schema_version: 1,
  stage: "dev",
  commit: "local",
  supabase_origin: null,
  supabase_project_ref: null,
  auth_configured: false,
  ...overrides,
});

const configurations = [
  // A plain local build is dev, has no backend, and borrows no project.
  {name: "unconfigured local build", release: published({})},
  {
    name: "local Supabase for dev",
    env: pair(LOOPBACK),
    release: published({supabase_origin: LOOPBACK, auth_configured: true}),
  },
  {
    name: "local Supabase anon key without a project claim",
    env: pair(LOOPBACK, jwt({role: "anon"})),
    release: published({supabase_origin: LOOPBACK, auth_configured: true}),
  },
  {name: "loopback outside dev", env: {...pair(LOOPBACK), VITE_ORYVETA_STAGE: "preprod"}, source: {ORYVETA_RELEASE_SHA: SHA}},
  {name: "hosted key against loopback", env: pair(LOOPBACK, jwt({role: "anon", ref: "qabcdefghijklmnopqrs"}))},
  {name: "hosted custom port", env: pair(`${QA_URL}:8443`)},
  // The deployed project is a deny target everywhere but an explicit production build.
  {name: "production project in a dev build", env: pair(PROD_URL)},
  {name: "production project in a preview build", env: {...pair(PROD_URL), VITE_ORYVETA_STAGE: "preview"}},
  {
    name: "production project in a qa build",
    env: {...pair(PROD_URL), VITE_ORYVETA_STAGE: "qa"},
    source: {ORYVETA_RELEASE_SHA: SHA},
  },
  {
    name: "production build pointed at another project",
    env: {...pair(QA_URL), VITE_ORYVETA_STAGE: "production"},
    source: {ORYVETA_RELEASE_SHA: SHA},
  },
  {
    name: "explicit production build",
    env: {...pair(PROD_URL), VITE_ORYVETA_STAGE: "production"},
    source: {ORYVETA_RELEASE_SHA: SHA},
    release: published({
      stage: "production",
      commit: SHA,
      supabase_origin: PROD_URL,
      supabase_project_ref: PRODUCTION_PROJECT_REF,
      auth_configured: true,
    }),
  },
  // Release stages need a complete isolated configuration and a real commit.
  {name: "qa without a project", env: {VITE_ORYVETA_STAGE: "qa"}, source: {ORYVETA_RELEASE_SHA: SHA}},
  {
    name: "qa with half a pair",
    env: {VITE_ORYVETA_STAGE: "qa", VITE_SUPABASE_URL: QA_URL},
    source: {ORYVETA_RELEASE_SHA: SHA},
  },
  {name: "qa without a commit", env: {...pair(QA_URL), VITE_ORYVETA_STAGE: "qa"}},
  {
    name: "qa with a truncated commit",
    env: {...pair(QA_URL), VITE_ORYVETA_STAGE: "qa"},
    source: {ORYVETA_RELEASE_SHA: SHA.slice(1)},
  },
  {
    name: "qa on its own project",
    env: {...pair(QA_URL), VITE_ORYVETA_STAGE: "qa"},
    source: {ORYVETA_RELEASE_SHA: SHA.toUpperCase()},
    release: published({
      stage: "qa",
      commit: SHA,
      supabase_origin: QA_URL,
      supabase_project_ref: "qabcdefghijklmnopqrs",
      auth_configured: true,
    }),
  },
  {name: "unknown stage", env: {VITE_ORYVETA_STAGE: "staging"}},
  // Production is declared by the operator, never inferred from the deployment host.
  {
    name: "Vercel production target without a declared stage",
    env: pair(PROD_URL),
    source: {VERCEL: "1", VERCEL_ENV: "production", VERCEL_GIT_COMMIT_SHA: SHA},
  },
  {
    name: "production stage on a Vercel preview target",
    env: {...pair(PROD_URL), VITE_ORYVETA_STAGE: "production"},
    source: {VERCEL: "1", VERCEL_ENV: "preview", VERCEL_GIT_COMMIT_SHA: SHA},
  },
  {name: "Vercel build without a known target", source: {VERCEL: "1"}},
  {
    name: "declared Vercel production build",
    env: {...pair(PROD_URL), VITE_ORYVETA_STAGE: "production"},
    source: {VERCEL: "1", VERCEL_ENV: "production", VERCEL_GIT_COMMIT_SHA: SHA},
    release: published({
      stage: "production",
      commit: SHA,
      supabase_origin: PROD_URL,
      supabase_project_ref: PRODUCTION_PROJECT_REF,
      auth_configured: true,
    }),
  },
  {
    name: "ordinary Git preview without credentials",
    source: {VERCEL: "1", VERCEL_ENV: "preview", VERCEL_GIT_COMMIT_SHA: SHA},
    release: published({stage: "preview", commit: SHA}),
  },
  // Privileged keys, foreign keys and unsafe origins never reach a bundle.
  {name: "secret key", env: pair(QA_URL, "sb_secret_abcdefghijklmnopqrstuvwx")},
  {name: "service-role JWT", env: pair(QA_URL, jwt({role: "service_role", ref: "qabcdefghijklmnopqrs"}))},
  {name: "anon JWT from another project", env: pair(QA_URL, jwt({role: "anon", ref: "zabcdefghijklmnopqrs"}))},
  {
    name: "anon JWT from this project",
    env: pair(QA_URL, jwt({role: "anon", ref: "qabcdefghijklmnopqrs"})),
    release: published({
      supabase_origin: QA_URL,
      supabase_project_ref: "qabcdefghijklmnopqrs",
      auth_configured: true,
    }),
  },
  {name: "plaintext hosted origin", env: pair("http://qabcdefghijklmnopqrs.supabase.co")},
  {name: "origin with credentials", env: pair("https://user:secret@qabcdefghijklmnopqrs.supabase.co")},
  {name: "origin with a path", env: pair(`${QA_URL}/rest/v1`)},
  {name: "origin that is not a Supabase project", env: pair("https://supabase.example.com")},
  {name: "key that cannot be decoded", env: pair(QA_URL, "not.a.key")},
  {name: "truncated publishable key", env: pair(QA_URL, "sb_publishable_short")},
];
for (const item of configurations) {
  const run = () => resolvePublicConfig(item.env || {}, item.source || {});
  if (item.release) assert.deepStrictEqual(run().release, item.release, item.name);
  else assert.throws(run, PublicConfigError, item.name);
}
/* What the browser reads out of the bundle it was shipped. */
assert.equal(describeSupabaseTarget({}).state, "unconfigured", "an unconfigured bundle has no backend");
assert.equal(describeSupabaseTarget(pair(QA_URL)).state, "configured", "a configured bundle keeps its project");
assert.equal(describeSupabaseTarget({VITE_SUPABASE_URL: QA_URL}).state, "invalid", "half a pair is not a backend");
console.log(`Validated ${stories.length} story schemas, scene receipts and completion evidence references; no recognized privileged Supabase credentials in browser source; ${configurations.length} public configuration boundaries hold.`);
