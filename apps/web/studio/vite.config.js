import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import path from "node:path";
import { readFileSync } from "node:fs";
import { RELEASE_MANIFEST_FILE, resolvePublicConfig } from "./src/lib/publicConfig.js";

/* Publishes the build's own public identity beside the bundle: stage, source commit,
   the single backend origin it is allowed to reach and whether it may submit durable
   runtime work. The read-only release verifier checks the deployed site against it
   and the stage canary checks the site it is about to exercise. It carries no
   credential, and declaring execution available is not a worker health claim. */
function releaseManifest(release) {
 return {
  name: "oryveta-release-manifest",
  apply: "build",
  generateBundle() {
   this.emitFile({
    type: "asset",
    fileName: RELEASE_MANIFEST_FILE,
    source: `${JSON.stringify(release, null, 2)}\n`,
   });
  },
 };
}
export default defineConfig(({mode}) => {
 /* The build gate. An incomplete, privileged, cross-stage or unsafe configuration
    throws here, before a bundle exists. */
 const { release } = resolvePublicConfig(loadEnv(mode, process.cwd(), "VITE_"), process.env);
 // Every deployment is a Vercel Git deployment and serves the reviewed headers in
 // ../vercel.json, so a configured backend the CSP will not allow is a build error
 // rather than a page that cannot reach its own database.
 if (process.env.VERCEL === "1" && release.auth_configured) {
  const config = JSON.parse(readFileSync(new URL("../vercel.json", import.meta.url), "utf8"));
  const policy = config.headers.flatMap((rule) => rule.headers)
   .find((header) => header.key.toLowerCase() === "content-security-policy")?.value || "";
  const allowed = policy.split(";").map((part) => part.trim())
   .find((part) => part.startsWith("connect-src "))?.split(/\s+/).slice(1) || [];
  if (!allowed.includes(release.supabase_origin))
   throw new Error("Configured Git deployment backend is not allowed by its reviewed CSP.");
 }
 return {
 base: mode === "selfhost" ? "/studio/" : "/",
 plugins: [react(), tailwindcss(), releaseManifest(release)],
 resolve:{alias:{"@":path.resolve(process.cwd(),"src")}},
 build:{outDir: mode === "selfhost" ? "dist-local" : "dist",emptyOutDir:true,cssCodeSplit:true},
 server:{host:"127.0.0.1"}
 };
});
