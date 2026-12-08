/* Public build configuration for the browser bundle. Secrets never belong in this
   module, and neither does a default project: an unconfigured build has no backend.

   The same rules run in two places, so a bundle can only talk to what its build
   accepted. `resolvePublicConfig` is the Vite build gate; `describeSupabaseTarget`
   and `describeExecution` are what the browser reads out of the bundle it was
   given. */

/* The only two product stages. Vercel's own `preview` and `development` targets are
   deployment terminology, not stages: both are the dev stage. */
export const STAGES = ["dev", "production"];
/* The deployed Oryveta project. A deny target for the dev stage, and never a
   fallback: an explicit production build is the only thing allowed to select it. */
export const PRODUCTION_PROJECT_REF = "nydtmiseclkwauiepqxn";
export const AUTH_UNAVAILABLE_REASON =
  "Hosted sign-in is not configured in this build.";
/* One browser-facing sentence for every way execution can be off, so the interface
   never has to explain a build decision it cannot see. */
export const EXECUTION_UNAVAILABLE_REASON =
  "Cloud code execution is turned off in this build.";
export const RELEASE_MANIFEST_FILE = "release.json";
export const RELEASE_MANIFEST_SCHEMA_VERSION = 2;

/* Rejection is part of the contract, so it has a type callers can assert on. */
export class PublicConfigError extends Error {}

const LOOPBACK_HOSTS = ["127.0.0.1", "localhost", "[::1]"];
const COMMIT = /^[0-9a-f]{40}$/i;
const PROJECT_HOST = /^([a-z0-9]{20})\.supabase\.co$/;
const PUBLISHABLE_KEY = /^sb_publishable_[A-Za-z0-9_-]{16,}$/;

const text = (value) => (typeof value === "string" ? value.trim() : "");

function reject(message) {
  throw new PublicConfigError(message);
}

/* Base64url without a Node or DOM dependency: this runs in the build and in the
   browser. A payload that will not decode is simply not an inspectable key. */
function jwtPayload(segment) {
  const padded = segment.replace(/-/g, "+").replace(/_/g, "/");
  try {
    /* atob rejects a segment that is not base64 at all, which is also "not a key". */
    const binary =
      typeof globalThis.atob === "function"
        ? globalThis.atob(padded + "=".repeat((4 - (padded.length % 4)) % 4))
        : Buffer.from(padded, "base64").toString("binary");
    const value = JSON.parse(binary);
    return value && typeof value === "object" ? value : null;
  } catch {
    return null;
  }
}

/* An origin, not a base URL: a path, query, fragment or embedded credential means
   the operator configured something other than a Supabase project endpoint. */
function describeOrigin(value) {
  let parsed;
  try {
    parsed = new URL(value);
  } catch {
    return { reason: "VITE_SUPABASE_URL must be an absolute URL." };
  }
  if (parsed.username || parsed.password)
    return { reason: "VITE_SUPABASE_URL must not carry credentials." };
  if (parsed.search || parsed.hash || (parsed.pathname && parsed.pathname !== "/"))
    return {
      reason:
        "VITE_SUPABASE_URL must be a bare origin, without a path, query or fragment.",
    };
  if (LOOPBACK_HOSTS.includes(parsed.hostname)) {
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:")
      return { reason: "VITE_SUPABASE_URL must use http or https." };
    return { origin: parsed.origin, projectRef: null, loopback: true };
  }
  if (parsed.protocol !== "https:")
    return {
      reason:
        "VITE_SUPABASE_URL must use https outside a loopback development origin.",
    };
  if (parsed.port)
    return { reason: "Hosted Supabase must use its HTTPS origin without a custom port." };
  const ref = PROJECT_HOST.exec(parsed.hostname)?.[1];
  if (!ref)
    return {
      reason:
        "VITE_SUPABASE_URL must be https://<project-ref>.supabase.co or a loopback development origin.",
    };
  return { origin: parsed.origin, projectRef: ref, loopback: false };
}

/* Only an anonymous browser key may ship. Legacy anon JWTs also name their project,
   so a key issued for another project is caught here rather than at first request. */
function keyReason(key, projectRef) {
  if (/^sb_secret_/.test(key))
    return "VITE_SUPABASE_PUBLISHABLE_KEY is a secret key and must never reach a browser bundle.";
  if (PUBLISHABLE_KEY.test(key)) return null;
  const segments = key.split(".");
  const payload = segments.length === 3 ? jwtPayload(segments[1]) : null;
  if (!payload)
    return "VITE_SUPABASE_PUBLISHABLE_KEY must be a publishable key or an anonymous key, never a secret or user token.";
  if (payload.role !== "anon")
    return "VITE_SUPABASE_PUBLISHABLE_KEY carries a privileged role; only an anonymous browser key may be published.";
  const ref = text(payload.ref);
  if (ref && !projectRef)
    return "VITE_SUPABASE_PUBLISHABLE_KEY was issued for a hosted Supabase project and cannot be used with a loopback origin.";
  if (ref && ref !== projectRef)
    return "VITE_SUPABASE_PUBLISHABLE_KEY was issued for a different Supabase project than VITE_SUPABASE_URL.";
  return null;
}

/* What the browser may connect to, read from the bundle's own public variables.
   `unconfigured` is a supported state: no client, no requests, no guessing.
   `invalid` cannot reach a shipped bundle, because the build gate below rejects it
   first; the state exists so a hand-assembled bundle still refuses to connect. */
export function describeSupabaseTarget(env) {
  const url = text(env?.VITE_SUPABASE_URL);
  const key = text(env?.VITE_SUPABASE_PUBLISHABLE_KEY);
  if (!url && !key)
    return { state: "unconfigured", reason: AUTH_UNAVAILABLE_REASON };
  if (!url || !key)
    return {
      state: "invalid",
      reason:
        "VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY must both be set; half a pair is not a backend.",
    };
  const origin = describeOrigin(url);
  if (origin.reason) return { state: "invalid", reason: origin.reason };
  const reason = keyReason(key, origin.projectRef);
  if (reason) return { state: "invalid", reason };
  return {
    state: "configured",
    origin: origin.origin,
    projectRef: origin.projectRef,
    loopback: origin.loopback,
    publishableKey: key,
  };
}

/* Execution availability is declared like the stage, and it states policy rather
   than evidence that a worker exists. One decision serves both sides: the build gate
   rejects a flag it cannot read, while the browser treats anything it cannot read as
   unavailable instead of guessing. */
function decideExecution(stage, configured, raw) {
  if (raw && raw !== "true" && raw !== "false")
    return {
      reject: "VITE_ORYVETA_EXECUTION_ENABLED must be exactly true or false.",
    };
  if (raw === "true" && !configured)
    return {
      reject:
        "VITE_ORYVETA_EXECUTION_ENABLED=true needs a Supabase backend to submit work to.",
    };
  if (!raw && stage !== "dev")
    return {
      reject: `A ${stage} build must declare VITE_ORYVETA_EXECUTION_ENABLED; execution is never implied.`,
    };
  /* A configured dev build keeps its real integration suites running by default; an
     explicit false still turns execution off. */
  return { enabled: configured && raw !== "false" };
}

/* Whether this bundle may submit durable runtime work, read from the bundle's own
   public variables. Disabled is a supported state: the panels that would queue work
   or poll for it are never mounted, while sign-in, projects, collaboration and the
   separate local engine are untouched. */
export function describeExecution(env) {
  const stage = text(env?.VITE_ORYVETA_STAGE) || "dev";
  const decision = STAGES.includes(stage)
    ? decideExecution(
        stage,
        describeSupabaseTarget(env).state === "configured",
        text(env?.VITE_ORYVETA_EXECUTION_ENABLED),
      )
    : {};
  return decision.enabled
    ? { enabled: true }
    : { enabled: false, reason: EXECUTION_UNAVAILABLE_REASON };
}

/* Stages are declared, never inferred from NODE_ENV or Vite's build mode. A Vercel
   production target must say so, and no other target may claim production. */
function resolveStage(env, source) {
  const declared = text(env?.VITE_ORYVETA_STAGE);
  if (declared && !STAGES.includes(declared))
    reject(`VITE_ORYVETA_STAGE must be one of ${STAGES.join(", ")}.`);
  if (text(source?.VERCEL) !== "1") return declared || "dev";
  const target = text(source?.VERCEL_ENV);
  if (target === "production") {
    if (declared !== "production")
      reject(
        "A Vercel production build must set VITE_ORYVETA_STAGE=production explicitly; production is never inferred.",
      );
    return "production";
  }
  if (target !== "preview" && target !== "development")
    reject(
      "VERCEL_ENV must be production, preview or development on a Vercel build.",
    );
  if (declared === "production")
    reject(
      `VITE_ORYVETA_STAGE=production does not match the Vercel ${target} deployment target.`,
    );
  return "dev";
}

function resolveCommit(stage, source) {
  const declared = text(source?.ORYVETA_RELEASE_SHA);
  const git = text(source?.VERCEL_GIT_COMMIT_SHA);
  if (text(source?.VERCEL) === "1" && declared && git &&
      declared.toLowerCase() !== git.toLowerCase())
    reject("ORYVETA_RELEASE_SHA must match the Vercel Git commit.");
  const raw = declared || git;
  if (!raw) {
    if (stage === "production")
      reject(
        "A production build requires ORYVETA_RELEASE_SHA (or VERCEL_GIT_COMMIT_SHA) to identify its source commit.",
      );
    return "local";
  }
  if (!COMMIT.test(raw))
    reject(
      "ORYVETA_RELEASE_SHA must be a 40-character hexadecimal commit hash.",
    );
  return raw.toLowerCase();
}

/* The build gate. `env` holds the bundle's VITE_ variables; `source` holds the build
   host's own variables (VERCEL, VERCEL_ENV, ORYVETA_RELEASE_SHA,
   VERCEL_GIT_COMMIT_SHA), which are never published to the browser.

   Throws PublicConfigError before a bundle exists. Returns the resolved stage, the
   target the browser will be allowed to reach, whether the bundle may submit durable
   runtime work, and the release manifest to publish beside the bundle. */
export function resolvePublicConfig(env, source) {
  const stage = resolveStage(env, source);
  const commit = resolveCommit(stage, source);
  /* A Vercel preview or production deployment is reachable from the internet, so a
     loopback backend there names a database nobody can serve. A local or CI dev
     build, including `vercel dev`, may still use one. */
  const deployed =
    text(source?.VERCEL) === "1" && text(source?.VERCEL_ENV) !== "development";
  const target = describeSupabaseTarget(env);
  if (target.state === "invalid") reject(target.reason);
  if (target.state === "unconfigured" && stage === "production")
    reject(
      "A production build requires VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY for its reviewed Supabase project.",
    );
  if (target.state === "configured") {
    if (target.loopback && (stage !== "dev" || deployed))
      reject(
        "A loopback Supabase origin is only reachable from a local or CI dev build, never from a deployed one.",
      );
    if (stage === "production") {
      if (target.projectRef !== PRODUCTION_PROJECT_REF)
        reject(
          "A production build must select the production Supabase project.",
        );
    } else if (target.projectRef === PRODUCTION_PROJECT_REF) {
      reject(
        "The production Supabase project must not be wired into a dev build.",
      );
    }
  }
  const configured = target.state === "configured";
  const execution = decideExecution(
    stage,
    configured,
    text(env?.VITE_ORYVETA_EXECUTION_ENABLED),
  );
  if (execution.reject) reject(execution.reject);
  return {
    stage,
    commit,
    target,
    execution: execution.enabled,
    /* Published at the distribution root. Public identity of the build only: stage,
       source commit, the backend it is allowed to reach and whether it may submit
       runtime work. No credentials, and not a claim that a worker is healthy. */
    release: {
      schema_version: RELEASE_MANIFEST_SCHEMA_VERSION,
      stage,
      commit,
      supabase_origin: configured ? target.origin : null,
      supabase_project_ref: configured ? target.projectRef : null,
      auth_configured: configured,
      execution_enabled: execution.enabled,
    },
  };
}
