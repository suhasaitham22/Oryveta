import { createClient } from "@supabase/supabase-js";
import { describeSupabaseTarget } from "./publicConfig.js";
/* Public browser configuration only; never a secret/service-role key. There is no
   default project: a build that was not given a Supabase pair has no backend, so it
   creates no client and sends no requests instead of borrowing someone else's. */
/* Static member reads, so the bundler substitutes the values it validated at build. */
const target = describeSupabaseTarget({
  VITE_SUPABASE_URL: import.meta.env.VITE_SUPABASE_URL,
  VITE_SUPABASE_PUBLISHABLE_KEY: import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
});
const unavailable = target.state === "configured" ? "" : target.reason;
const instance =
  target.state === "configured"
    ? createClient(target.origin, target.publishableKey, {
        auth: {
          flowType: "pkce",
          detectSessionInUrl: true,
          persistSession: true,
          autoRefreshToken: true,
          // Shared browser storage lets an emailed PKCE link open in a new tab.
          storage: window.localStorage,
        },
      })
    : null;
/* The configured client, or a refusal naming why there is none. Callers go through
   this accessor so an unconfigured build cannot reach a half-initialized backend. */
export function client() {
  if (!instance) throw Error(unavailable);
  return instance;
}
/* Provider availability is read from the project's own auth settings, never declared
   by a hard-coded flag. Resolves to the GoTrue "external" map; rejects when the real
   configuration cannot be confirmed so the UI can say so instead of guessing. */
let providerRequest = null;
export function authProviders() {
  if (!instance) return Promise.reject(Error(unavailable));
  if (!providerRequest)
    providerRequest = fetch(`${target.origin}/auth/v1/settings`, {
      headers: { apikey: target.publishableKey },
      credentials: "omit",
    })
      .then((response) =>
        response.ok
          ? response.json()
          : Promise.reject(
              Error(
                `Sign-in providers could not be confirmed (HTTP ${response.status})`,
              ),
            ),
      )
      .then((settings) => {
        const external = settings?.external;
        if (!external || typeof external !== "object")
          throw Error("Sign-in providers could not be confirmed");
        return external;
      })
      .catch((error) => {
        providerRequest = null;
        throw error;
      });
  return providerRequest;
}
export async function providerEnabled(name) {
  const external = await authProviders();
  return external[name] === true;
}
export async function verifiedUser() {
  const auth = client().auth;
  const { error: initializationError } = await auth.initialize();
  const {
    data: { session },
    error: e1,
  } = await auth.getSession();
  if (e1) throw e1;
  if (!session) {
    if (initializationError || new URLSearchParams(window.location.search).has("code"))
      throw Error("Sign-in did not complete. Request a new link in this browser.");
    return null;
  }
  const { data, error } = await auth.getUser();
  if (error) throw error;
  return data.user || null;
}
export async function sendEmailLink(email) {
  const clean = email.trim().toLowerCase();
  if (clean.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(clean))
    throw Error("Enter a valid email address");
  const { error } = await client().auth.signInWithOtp({
    email: clean,
    options: {
      emailRedirectTo: window.location.origin + "/",
      shouldCreateUser: true,
    },
  });
  if (error) throw error;
}
export async function signInWithGitHub() {
  if (!(await providerEnabled("github")))
    throw Error(
      "GitHub sign-in is not enabled for this Supabase project. Use the email link instead.",
    );
  const { error } = await client().auth.signInWithOAuth({
    provider: "github",
    options: {
      redirectTo: window.location.origin + "/",
      scopes: "read:user user:email",
    },
  });
  if (error) throw error;
}
export async function listWorkspaces() {
  const { data, error } = await client()
    .from("workspaces")
    .select("id,name,slug,description,created_by,created_at,updated_at")
    .order("created_at", { ascending: false });
  if (error) throw error;
  return data || [];
}
export async function createWorkspace(user, { name, slug, description }) {
  if (!user) throw Error("Not authenticated");
  const { data, error } = await client()
    .from("workspaces")
    .insert({ created_by: user.id, name, slug, description })
    .select("id,name,slug,description,created_by,created_at,updated_at")
    .single();
  if (error) throw error;
  return data;
}
export async function updateWorkspace(id, { name, description }) {
  const { data, error } = await client()
    .from("workspaces")
    .update({ name, description })
    .eq("id", id)
    .select("id,name,slug,description,created_by,created_at,updated_at")
    .single();
  if (error) throw error;
  return data;
}
