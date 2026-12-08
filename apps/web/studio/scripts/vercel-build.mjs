/* Vercel Git build entrypoint. Run from the `apps/web` project root as
   `node studio/scripts/vercel-build.mjs`; it needs no Vercel token, no project ID
   and no deploy hook, because the only thing it reads is the Git metadata Vercel
   already puts in the build environment.

   There are exactly two product stages. A production deployment of the protected
   branch is the only build that may load the reviewed public profile beside this
   script; every preview and `vercel dev` build is the dev stage with no implicit
   backend. The stage is never taken from NODE_ENV or Vite's build mode, and
   a production target whose Git identity is missing, unsafe or in conflict with the
   profile fails the build instead of quietly becoming a dev build. */

import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import {
  PRODUCTION_PROJECT_REF,
  describeSupabaseTarget,
} from "../src/lib/publicConfig.js";

export const PROFILE_FILE = "production.json";
export const PROFILE_SCHEMA_VERSION = 1;
/* Reviewed public configuration: the exact key set, so an added or renamed field is
   a build failure rather than a silently ignored one. */
export const PROFILE_FIELDS = [
  "schema_version",
  "stage",
  "repository",
  "branch",
  "site_origin",
  "supabase_origin",
  "supabase_project_ref",
  "supabase_publishable_key",
  "execution_enabled",
];
/* The variables this script is allowed to decide. Anything already set to a
   different value is a conflict: the build environment and the reviewed profile
   disagree about what is being shipped, and guessing which one wins is how a
   production bundle acquires a configuration nobody reviewed. */
export const INJECTED_VARIABLES = [
  "VITE_ORYVETA_STAGE",
  "VITE_ORYVETA_EXECUTION_ENABLED",
  "VITE_SUPABASE_URL",
  "VITE_SUPABASE_PUBLISHABLE_KEY",
];

export class BuildEnvironmentError extends Error {}

const COMMIT = /^[0-9a-f]{40}$/i;
const REPOSITORY = /^[A-Za-z0-9][A-Za-z0-9_.-]*\/[A-Za-z0-9][A-Za-z0-9_.-]*$/;
const BRANCH = /^[A-Za-z0-9][A-Za-z0-9._/-]*$/;

const text = (value) => (typeof value === "string" ? value.trim() : "");

function fail(message) {
  throw new BuildEnvironmentError(message);
}

/* A bare https origin, so a reviewed profile cannot smuggle a path, a query or an
   embedded credential into the identity the verifier later checks. */
function httpsOrigin(field, value) {
  let parsed;
  try {
    parsed = new URL(value);
  } catch {
    fail(`${PROFILE_FILE} ${field} must be an absolute URL.`);
  }
  if (parsed.protocol !== "https:") fail(`${PROFILE_FILE} ${field} must use https.`);
  if (parsed.port) fail(`${PROFILE_FILE} ${field} must not use a custom port.`);
  if (parsed.username || parsed.password)
    fail(`${PROFILE_FILE} ${field} must not carry credentials.`);
  if (parsed.search || parsed.hash || (parsed.pathname && parsed.pathname !== "/"))
    fail(`${PROFILE_FILE} ${field} must be a bare origin.`);
  return parsed.origin;
}

/* Validates the reviewed public profile. It carries the already-public browser key
   for the deployed project, so the checks here are about identity and shape: a
   privileged key, a foreign project, a loopback backend or a stage other than
   production is refused before any bundle is built. */
export function readProfile(value) {
  if (!value || typeof value !== "object" || Array.isArray(value))
    fail(`${PROFILE_FILE} must be a JSON object.`);
  const keys = Object.keys(value).sort();
  if (keys.join(",") !== [...PROFILE_FIELDS].sort().join(","))
    fail(`${PROFILE_FILE} must contain exactly ${PROFILE_FIELDS.join(", ")}.`);
  if (value.schema_version !== PROFILE_SCHEMA_VERSION)
    fail(`${PROFILE_FILE} schema_version must be ${PROFILE_SCHEMA_VERSION}.`);
  if (value.stage !== "production")
    fail(`${PROFILE_FILE} is the production profile and must declare that stage.`);
  if (typeof value.execution_enabled !== "boolean")
    fail(`${PROFILE_FILE} execution_enabled must be true or false.`);
  const repository = text(value.repository);
  if (!REPOSITORY.test(repository))
    fail(`${PROFILE_FILE} repository must be owner/name.`);
  const branch = text(value.branch);
  if (!BRANCH.test(branch) || branch.includes(".."))
    fail(`${PROFILE_FILE} branch must be a plain branch name.`);
  const siteOrigin = httpsOrigin("site_origin", value.site_origin);
  const supabaseOrigin = httpsOrigin("supabase_origin", value.supabase_origin);
  /* The same gate the bundle itself is held to, so the profile cannot describe a
     backend the build would refuse. */
  const target = describeSupabaseTarget({
    VITE_SUPABASE_URL: supabaseOrigin,
    VITE_SUPABASE_PUBLISHABLE_KEY: value.supabase_publishable_key,
  });
  if (target.state !== "configured") fail(`${PROFILE_FILE}: ${target.reason}`);
  if (target.loopback)
    fail(`${PROFILE_FILE} supabase_origin must be the hosted project, not loopback.`);
  if (target.projectRef !== text(value.supabase_project_ref))
    fail(`${PROFILE_FILE} supabase_project_ref does not match supabase_origin.`);
  if (target.projectRef !== PRODUCTION_PROJECT_REF)
    fail(`${PROFILE_FILE} must name the production Supabase project.`);
  return {
    schema_version: PROFILE_SCHEMA_VERSION,
    stage: "production",
    repository,
    branch,
    site_origin: siteOrigin,
    supabase_origin: target.origin,
    supabase_project_ref: target.projectRef,
    supabase_publishable_key: target.publishableKey,
    execution_enabled: value.execution_enabled,
  };
}

/* Which product stage this Vercel build is. `preview` and `development` are Vercel's
   words for a deployment target, and both are the dev stage; neither is a stage name
   a build may declare. */
export function resolveTarget(env) {
  if (text(env?.VERCEL) !== "1")
    fail("This entrypoint only runs inside a Vercel build (VERCEL=1).");
  const target = text(env?.VERCEL_ENV);
  if (target === "production") return "production";
  if (target === "preview" || target === "development") return "dev";
  fail("VERCEL_ENV must be production, preview or development.");
}

/* A preview or `vercel dev` build. It is handed no backend and no execution
   permission: an unconfigured dev bundle is a guest planning surface, which is what
   a pull request preview is for. Whatever Supabase pair an operator deliberately set
   on the deployment is left alone for the build gate to accept or refuse. */
export function devEnvironment(env) {
  const declared = text(env?.VITE_ORYVETA_STAGE);
  if (declared && declared !== "dev")
    fail(
      `A Vercel ${text(env?.VERCEL_ENV)} deployment is the dev stage, so VITE_ORYVETA_STAGE must be dev or unset.`,
    );
  return { VITE_ORYVETA_STAGE: "dev" };
}

/* A production build, admitted only for the reviewed repository and protected
   branch on GitHub with a real commit. Everything the bundle may reach is then
   stated explicitly from the profile, including execution being off. */
export function productionEnvironment(env, profile) {
  if (text(env?.VERCEL_GIT_PROVIDER).toLowerCase() !== "github")
    fail("A production build must come from the reviewed GitHub repository.");
  const owner = text(env?.VERCEL_GIT_REPO_OWNER);
  const slug = text(env?.VERCEL_GIT_REPO_SLUG);
  if (!owner || !slug)
    fail("A production build requires VERCEL_GIT_REPO_OWNER and VERCEL_GIT_REPO_SLUG.");
  if (`${owner}/${slug}`.toLowerCase() !== profile.repository.toLowerCase())
    fail(
      `A production build must come from ${profile.repository}, not ${owner}/${slug}.`,
    );
  const ref = text(env?.VERCEL_GIT_COMMIT_REF);
  if (ref !== profile.branch)
    fail(
      `A production build must come from the ${profile.branch} branch, not ${ref || "an unnamed ref"}.`,
    );
  const commit = text(env?.VERCEL_GIT_COMMIT_SHA).toLowerCase();
  if (!COMMIT.test(commit))
    fail("A production build requires a 40-character VERCEL_GIT_COMMIT_SHA.");
  const declaredCommit = text(env?.ORYVETA_RELEASE_SHA).toLowerCase();
  if (declaredCommit && declaredCommit !== commit)
    fail("ORYVETA_RELEASE_SHA contradicts the Vercel Git commit.");
  const inject = {
    VITE_ORYVETA_STAGE: "production",
    VITE_ORYVETA_EXECUTION_ENABLED: profile.execution_enabled ? "true" : "false",
    VITE_SUPABASE_URL: profile.supabase_origin,
    VITE_SUPABASE_PUBLISHABLE_KEY: profile.supabase_publishable_key,
  };
  for (const name of INJECTED_VARIABLES) {
    const present = text(env?.[name]);
    if (present && present !== inject[name])
      fail(`${name} is already set to a value the reviewed profile contradicts.`);
  }
  return { commit, inject };
}

function main(env) {
  const studio = resolve(dirname(fileURLToPath(import.meta.url)), "..");
  const stage = resolveTarget(env);
  let inject;
  let evidence;
  if (stage === "production") {
    /* Read only on the one target allowed to use it: a preview build never opens
       the production profile, so it cannot ship it by accident. */
    const profile = readProfile(
      JSON.parse(readFileSync(resolve(studio, PROFILE_FILE), "utf8")),
    );
    const resolved = productionEnvironment(env, profile);
    inject = resolved.inject;
    evidence = `commit ${resolved.commit} · ${profile.repository}@${profile.branch} · backend ${profile.supabase_project_ref} · execution ${inject.VITE_ORYVETA_EXECUTION_ENABLED}`;
  } else {
    inject = devEnvironment(env);
    evidence = `Vercel ${text(env.VERCEL_ENV)} target · no production configuration loaded`;
  }
  /* No credential is printed: the publishable key is public, but a build log is not
     where a reader should learn configuration from. */
  console.log(`Building the ${stage} stage · ${evidence}`);
  const result = spawnSync("npm", ["run", "build"], {
    cwd: studio,
    stdio: "inherit",
    env: { ...env, ...inject },
  });
  if (result.error) throw result.error;
  if (result.signal) fail(`The bundle build was terminated by ${result.signal}.`);
  return result.status ?? 1;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    process.exit(main(process.env));
  } catch (error) {
    console.error(
      error instanceof BuildEnvironmentError ? error.message : String(error),
    );
    process.exit(1);
  }
}
