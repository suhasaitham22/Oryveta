import assert from "node:assert/strict";
import {readFileSync, readdirSync} from "node:fs";
import {resolve, join} from "node:path";
import {
  PRODUCTION_PROJECT_REF,
  PublicConfigError,
  describeExecution,
  describeSupabaseTarget,
  resolvePublicConfig,
} from "../src/lib/publicConfig.js";
import {
  BuildEnvironmentError,
  PROFILE_FILE,
  devEnvironment,
  productionEnvironment,
  readProfile,
  resolveTarget,
} from "./vercel-build.mjs";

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

/* Configuration boundaries, exercised through the same functions the build gate, the
   Vercel Git entrypoint and the browser use: what a build must refuse, what identity
   a valid build publishes, and what a shipped bundle is allowed to do. Rejection is
   asserted by behavior, never by message text. */
const SHA = "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567";
const PROD_URL = `https://${PRODUCTION_PROJECT_REF}.supabase.co`;
const DEV_REF = "devabcdefghijklmnopq";
const DEV_URL = `https://${DEV_REF}.supabase.co`;
const LOOPBACK = "http://127.0.0.1:54321";
const PUBLISHABLE = "sb_publishable_abcdefghijklmnopqrstuvwx";
/* Built here rather than pasted, so no key-shaped literal lives in the repository. */
const jwt = (claims) =>
  ["eyJhbGciOiJIUzI1NiJ9", Buffer.from(JSON.stringify(claims)).toString("base64url"), "unverified"].join(".");
const pair = (url, key = PUBLISHABLE) => ({VITE_SUPABASE_URL: url, VITE_SUPABASE_PUBLISHABLE_KEY: key});
const production = (overrides = {}) => ({
  ...pair(PROD_URL),
  VITE_ORYVETA_STAGE: "production",
  VITE_ORYVETA_EXECUTION_ENABLED: "false",
  ...overrides,
});
const published = (overrides) => ({
  schema_version: 2,
  stage: "dev",
  commit: "local",
  supabase_origin: null,
  supabase_project_ref: null,
  auth_configured: false,
  execution_enabled: false,
  ...overrides,
});
const productionRelease = (overrides) => published({
  stage: "production",
  commit: SHA,
  supabase_origin: PROD_URL,
  supabase_project_ref: PRODUCTION_PROJECT_REF,
  auth_configured: true,
  ...overrides,
});
const PREVIEW = {VERCEL: "1", VERCEL_ENV: "preview", VERCEL_GIT_COMMIT_SHA: SHA};
const RELEASED = {ORYVETA_RELEASE_SHA: SHA};

const configurations = [
  // A plain local build is dev, has no backend, borrows no project and runs nothing.
  {name: "unconfigured local build", release: published({})},
  {
    name: "local Supabase keeps the dev integration suites running",
    env: pair(LOOPBACK),
    release: published({supabase_origin: LOOPBACK, auth_configured: true, execution_enabled: true}),
  },
  {
    name: "configured dev told to stop executing",
    env: {...pair(LOOPBACK), VITE_ORYVETA_EXECUTION_ENABLED: "false"},
    release: published({supabase_origin: LOOPBACK, auth_configured: true}),
  },
  {
    name: "local Supabase anon key without a project claim",
    env: pair(LOOPBACK, jwt({role: "anon"})),
    release: published({supabase_origin: LOOPBACK, auth_configured: true, execution_enabled: true}),
  },
  // Execution is a declared two-valued policy, never a guess and never a capability.
  {name: "an execution flag that is neither true nor false", env: {...pair(DEV_URL), VITE_ORYVETA_EXECUTION_ENABLED: "yes"}},
  {name: "execution enabled with no backend to submit to", env: {VITE_ORYVETA_EXECUTION_ENABLED: "true"}},
  {name: "an unconfigured build may still say so", env: {VITE_ORYVETA_EXECUTION_ENABLED: "false"}, release: published({})},
  // Retired stage names fail explicitly; provider terminology is not a product stage.
  ...["preview", "qa", "preprod", "staging", "PRODUCTION"].map((stage) => ({
    name: `retired or unknown stage name ${stage}`,
    env: {...pair(DEV_URL), VITE_ORYVETA_STAGE: stage, VITE_ORYVETA_EXECUTION_ENABLED: "false"},
    source: RELEASED,
  })),
  // The deployed project is a deny target everywhere but an explicit production build.
  {name: "production project in a local dev build", env: pair(PROD_URL)},
  {name: "production project in a Git preview", env: pair(PROD_URL), source: PREVIEW},
  {name: "production build pointed at another project", env: production(pair(DEV_URL)), source: RELEASED},
  // Production is explicit in every dimension: stage, backend, commit and execution.
  {
    name: "production without an execution decision",
    env: {...pair(PROD_URL), VITE_ORYVETA_STAGE: "production"},
    source: RELEASED,
  },
  {name: "production with execution off", env: production(), source: RELEASED, release: productionRelease()},
  {
    name: "production with execution declared on",
    env: production({VITE_ORYVETA_EXECUTION_ENABLED: "true"}),
    source: RELEASED,
    release: productionRelease({execution_enabled: true}),
  },
  {name: "production without a project", env: production({VITE_SUPABASE_URL: "", VITE_SUPABASE_PUBLISHABLE_KEY: ""}), source: RELEASED},
  {name: "production with half a pair", env: production({VITE_SUPABASE_PUBLISHABLE_KEY: ""}), source: RELEASED},
  {name: "production without a commit", env: production()},
  {name: "production with a truncated commit", env: production(), source: {ORYVETA_RELEASE_SHA: SHA.slice(1)}},
  {name: "Vercel commit cannot be overridden", source: {...PREVIEW, ORYVETA_RELEASE_SHA: "f".repeat(40)}},
  {
    name: "a declared release SHA that agrees with the Git commit",
    env: production(),
    source: {VERCEL: "1", VERCEL_ENV: "production", VERCEL_GIT_COMMIT_SHA: SHA.toUpperCase(), ORYVETA_RELEASE_SHA: SHA},
    release: productionRelease(),
  },
  {
    name: "production accepts an uppercase commit",
    env: production(),
    source: {ORYVETA_RELEASE_SHA: SHA.toUpperCase()},
    release: productionRelease(),
  },
  // Production is declared by the operator, never inferred from the deployment host.
  {name: "Vercel production target without a declared stage", env: pair(PROD_URL), source: {VERCEL: "1", VERCEL_ENV: "production", VERCEL_GIT_COMMIT_SHA: SHA}},
  {name: "production stage on a Vercel preview target", env: production(), source: PREVIEW},
  {name: "Vercel build without a known target", source: {VERCEL: "1"}},
  {
    name: "declared Vercel production build",
    env: production(),
    source: {VERCEL: "1", VERCEL_ENV: "production", VERCEL_GIT_COMMIT_SHA: SHA},
    release: productionRelease(),
  },
  // A pull request preview is the dev stage: a guest planning surface by default.
  {name: "ordinary Git preview without credentials", source: PREVIEW, release: published({commit: SHA})},
  {name: "a Git preview that declares dev", env: {VITE_ORYVETA_STAGE: "dev"}, source: PREVIEW, release: published({commit: SHA})},
  // A loopback backend belongs to a local or CI dev build, never to a deployed one.
  {name: "loopback on a deployed preview", env: pair(LOOPBACK), source: PREVIEW},
  {
    name: "loopback under vercel dev",
    env: pair(LOOPBACK),
    source: {VERCEL: "1", VERCEL_ENV: "development"},
    release: published({supabase_origin: LOOPBACK, auth_configured: true, execution_enabled: true}),
  },
  {name: "loopback in a production build", env: production(pair(LOOPBACK)), source: RELEASED},
  {name: "hosted key against loopback", env: pair(LOOPBACK, jwt({role: "anon", ref: DEV_REF}))},
  {name: "hosted custom port", env: pair(`${DEV_URL}:8443`)},
  // Privileged keys, foreign keys and unsafe origins never reach a bundle.
  {name: "secret key", env: pair(DEV_URL, "sb_secret_abcdefghijklmnopqrstuvwx")},
  {name: "service-role JWT", env: pair(DEV_URL, jwt({role: "service_role", ref: DEV_REF}))},
  {name: "anon JWT from another project", env: pair(DEV_URL, jwt({role: "anon", ref: "zabcdefghijklmnopqrs"}))},
  {
    name: "anon JWT from this project",
    env: pair(DEV_URL, jwt({role: "anon", ref: DEV_REF})),
    release: published({supabase_origin: DEV_URL, supabase_project_ref: DEV_REF, auth_configured: true, execution_enabled: true}),
  },
  {name: "plaintext hosted origin", env: pair(`http://${DEV_REF}.supabase.co`)},
  {name: "origin with credentials", env: pair(`https://user:secret@${DEV_REF}.supabase.co`)},
  {name: "origin with a path", env: pair(`${DEV_URL}/rest/v1`)},
  {name: "origin that is not a Supabase project", env: pair("https://supabase.example.com")},
  {name: "key that cannot be decoded", env: pair(DEV_URL, "not.a.key")},
  {name: "truncated publishable key", env: pair(DEV_URL, "sb_publishable_short")},
];
for (const item of configurations) {
  const run = () => resolvePublicConfig(item.env || {}, item.source || {});
  if (item.release) assert.deepStrictEqual(run().release, item.release, item.name);
  else assert.throws(run, PublicConfigError, item.name);
}

/* What the browser reads out of the bundle it was shipped. */
assert.equal(describeSupabaseTarget({}).state, "unconfigured", "an unconfigured bundle has no backend");
assert.equal(describeSupabaseTarget(pair(DEV_URL)).state, "configured", "a configured bundle keeps its project");
assert.equal(describeSupabaseTarget({VITE_SUPABASE_URL: DEV_URL}).state, "invalid", "half a pair is not a backend");

/* Whether a shipped bundle may submit durable runtime work. A disabled bundle always
   carries a reason the interface can state instead of inventing one. */
const executions = [
  {name: "an unconfigured bundle submits nothing", env: {}, enabled: false},
  {name: "a configured dev bundle runs its integration suites", env: pair(DEV_URL), enabled: true},
  {name: "a configured dev bundle told to stop", env: {...pair(DEV_URL), VITE_ORYVETA_EXECUTION_ENABLED: "false"}, enabled: false},
  {name: "the reviewed production bundle", env: production(), enabled: false},
  {name: "production never turns execution on implicitly", env: {...pair(PROD_URL), VITE_ORYVETA_STAGE: "production"}, enabled: false},
  {name: "an unreadable flag is not permission", env: {...pair(DEV_URL), VITE_ORYVETA_EXECUTION_ENABLED: "1"}, enabled: false},
  {name: "a retired stage name grants nothing", env: {...pair(DEV_URL), VITE_ORYVETA_STAGE: "preview"}, enabled: false},
];
for (const item of executions) {
  const state = describeExecution(item.env);
  assert.equal(state.enabled, item.enabled, item.name);
  if (!item.enabled)
    assert.ok(typeof state.reason === "string" && state.reason.length > 0, `${item.name} must state why`);
}

/* The Vercel Git build entrypoint. It holds no token and no project ID: the Git
   metadata Vercel already publishes is the whole admission decision, and only a
   production deployment of the protected branch loads the reviewed public profile. */
checkCredentials(join(base, PROFILE_FILE));
const profileText = readFileSync(join(base, PROFILE_FILE), "utf8");
const profile = readProfile(JSON.parse(profileText));
assert.equal(profile.stage, "production", "the checked-in profile is the production profile");
assert.equal(profile.supabase_project_ref, PRODUCTION_PROJECT_REF, "the profile names the deployed project");
assert.equal(profile.execution_enabled, false, "the reviewed profile keeps production execution off");
const [OWNER, SLUG] = profile.repository.split("/");
const PRODUCTION_SOURCE = {
  VERCEL: "1",
  VERCEL_ENV: "production",
  VERCEL_GIT_PROVIDER: "github",
  VERCEL_GIT_REPO_OWNER: OWNER,
  VERCEL_GIT_REPO_SLUG: SLUG,
  VERCEL_GIT_COMMIT_REF: profile.branch,
  VERCEL_GIT_COMMIT_SHA: SHA,
};

const profiles = [
  {name: "a newer profile schema", overrides: {schema_version: 2}},
  {name: "a retired stage", overrides: {stage: "preview"}},
  {name: "an unreviewed extra field", overrides: {vercel_token: "whatever"}},
  {name: "a missing execution decision", drop: "execution_enabled"},
  {name: "a non-boolean execution decision", overrides: {execution_enabled: "false"}},
  {name: "a repository that is not owner/name", overrides: {repository: "Oryveta"}},
  {name: "a branch name that escapes itself", overrides: {branch: "../main"}},
  {name: "a site origin with a path", overrides: {site_origin: "https://oryveta.vercel.app/studio"}},
  {name: "a plaintext site origin", overrides: {site_origin: "http://oryveta.vercel.app"}},
  {name: "a site origin with a custom port", overrides: {site_origin: "https://oryveta.vercel.app:8443"}},
  {name: "a plaintext loopback backend", overrides: {supabase_origin: LOOPBACK}},
  {name: "an https loopback backend", overrides: {supabase_origin: "https://127.0.0.1"}},
  {name: "a secret key", overrides: {supabase_publishable_key: "sb_secret_abcdefghijklmnopqrstuvwx"}},
  {name: "a service-role key", overrides: {supabase_publishable_key: jwt({role: "service_role", ref: PRODUCTION_PROJECT_REF})}},
  {name: "a project reference that contradicts its origin", overrides: {supabase_project_ref: DEV_REF}},
  {name: "another project entirely", overrides: {supabase_origin: DEV_URL, supabase_project_ref: DEV_REF}},
];
for (const item of profiles) {
  const candidate = {...JSON.parse(profileText), ...(item.overrides || {})};
  if (item.drop) delete candidate[item.drop];
  assert.throws(() => readProfile(candidate), BuildEnvironmentError, item.name);
}

const targets = [
  {name: "a local shell is not a Vercel build", env: {}},
  {name: "an unknown deployment target", env: {VERCEL: "1", VERCEL_ENV: "staging"}},
  {name: "a Vercel production target", env: PRODUCTION_SOURCE, stage: "production"},
  {name: "a Vercel preview target", env: {VERCEL: "1", VERCEL_ENV: "preview"}, stage: "dev"},
  {name: "vercel dev", env: {VERCEL: "1", VERCEL_ENV: "development"}, stage: "dev"},
];
for (const item of targets) {
  if (item.stage) assert.equal(resolveTarget(item.env), item.stage, item.name);
  else assert.throws(() => resolveTarget(item.env), BuildEnvironmentError, item.name);
}

/* A preview build is handed the dev stage and nothing else: no backend, no execution
   permission, and no reason to open the production profile at all. */
assert.deepStrictEqual(
  devEnvironment({VERCEL: "1", VERCEL_ENV: "preview"}),
  {VITE_ORYVETA_STAGE: "dev"},
  "a preview build declares dev and configures nothing",
);
assert.throws(
  () => devEnvironment({VERCEL: "1", VERCEL_ENV: "preview", VITE_ORYVETA_STAGE: "production"}),
  BuildEnvironmentError,
  "a preview deployment may not claim production",
);

const injection = {
  VITE_ORYVETA_STAGE: "production",
  VITE_ORYVETA_EXECUTION_ENABLED: "false",
  VITE_SUPABASE_URL: profile.supabase_origin,
  VITE_SUPABASE_PUBLISHABLE_KEY: profile.supabase_publishable_key,
};
const admitted = productionEnvironment(PRODUCTION_SOURCE, profile);
assert.deepStrictEqual(admitted.inject, injection, "protected-main production is configured from the reviewed profile");
assert.equal(admitted.commit, SHA, "a production build is bound to its own Git commit");
/* Repeating what the profile already says is agreement, not a conflict. */
assert.deepStrictEqual(
  productionEnvironment({...PRODUCTION_SOURCE, ...injection}, profile).inject,
  injection,
  "an environment that agrees with the profile is admitted",
);

const refusals = [
  {name: "no Git provider", drop: "VERCEL_GIT_PROVIDER"},
  {name: "another Git provider", overrides: {VERCEL_GIT_PROVIDER: "gitlab"}},
  {name: "no repository owner", drop: "VERCEL_GIT_REPO_OWNER"},
  {name: "a forked owner", overrides: {VERCEL_GIT_REPO_OWNER: "someone-else"}},
  {name: "another repository", overrides: {VERCEL_GIT_REPO_SLUG: `${SLUG}-fork`}},
  {name: "no branch", drop: "VERCEL_GIT_COMMIT_REF"},
  {name: "an unprotected branch", overrides: {VERCEL_GIT_COMMIT_REF: "feature/ship-it"}},
  {name: "a tag that merely contains the branch name", overrides: {VERCEL_GIT_COMMIT_REF: `refs/heads/${profile.branch}`}},
  {name: "no commit", drop: "VERCEL_GIT_COMMIT_SHA"},
  {name: "a truncated commit", overrides: {VERCEL_GIT_COMMIT_SHA: SHA.slice(1)}},
  {name: "a conflicting source commit", overrides: {ORYVETA_RELEASE_SHA: "f".repeat(40)}},
  {name: "a conflicting backend", overrides: {VITE_SUPABASE_URL: DEV_URL}},
  {name: "a conflicting browser key", overrides: {VITE_SUPABASE_PUBLISHABLE_KEY: PUBLISHABLE}},
  {name: "a conflicting stage", overrides: {VITE_ORYVETA_STAGE: "dev"}},
  {name: "execution switched on behind the profile", overrides: {VITE_ORYVETA_EXECUTION_ENABLED: "true"}},
];
for (const item of refusals) {
  const env = {...PRODUCTION_SOURCE, ...(item.overrides || {})};
  if (item.drop) delete env[item.drop];
  assert.throws(() => productionEnvironment(env, profile), BuildEnvironmentError, item.name);
}

/* The two halves compose: what the entrypoint injects is exactly what the build gate
   accepts, and the identity it publishes is production with execution off. */
assert.deepStrictEqual(
  resolvePublicConfig(injection, PRODUCTION_SOURCE).release,
  productionRelease(),
  "the injected production environment publishes the reviewed production identity",
);
assert.equal(
  describeExecution(injection).enabled,
  false,
  "the shipped production bundle submits no runtime work",
);
assert.deepStrictEqual(
  resolvePublicConfig(devEnvironment(PREVIEW), PREVIEW).release,
  published({commit: SHA}),
  "an unconfigured preview publishes a guest dev identity",
);
console.log(`Validated ${stories.length} story schemas, scene receipts and completion evidence references; no recognized privileged Supabase credentials in browser source or the reviewed production profile; ${configurations.length} public configuration boundaries, ${executions.length} shipped execution states, ${profiles.length} production profile rejections, ${targets.length} deployment targets and ${refusals.length} production admission refusals hold.`);
