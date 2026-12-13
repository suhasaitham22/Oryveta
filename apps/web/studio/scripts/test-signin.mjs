import assert from "node:assert/strict";
import { createServer } from "vite";
import { chromium } from "playwright-core";
import { createRequire } from "node:module";
import { join } from "node:path";

// Local test fixture. Never contact a real identity service.
const origin = "http://127.0.0.1:54321";
const server = await createServer({
  logLevel: "error",
  define: {
    "import.meta.env.VITE_SUPABASE_URL": JSON.stringify(origin),
    "import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY": JSON.stringify(
      "sb_publishable_oryveta_test_fixture_only",
    ),
  },
  server: { host: "127.0.0.1", port: 5199, hmr: false, open: false },
});
let browser;
try {
  await server.listen();
  const base = server.resolvedUrls.local[0];
  browser = await chromium.launch({
    channel: process.env.BROWSER_CHANNEL || "chrome",
  });
  const page = await browser.newPage({ reducedMotion: "reduce" });
  page.setDefaultTimeout(8000);
  let providers = { email: true, github: false };
  let submissions = 0;
  const identity = {
    id: "test-member",
    email: "member@example.test",
    aud: "authenticated",
    role: "authenticated",
  };
  const session = {
    access_token: "fixture-token",
    refresh_token: "fixture-refresh",
    token_type: "bearer",
    expires_in: 3600,
    user: identity,
  };
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.href.startsWith(base)) return route.continue();
    if (url.origin === origin) {
      const headers = { "access-control-allow-origin": "*" };
      if (url.pathname === "/auth/v1/token")
        return route.fulfill({ headers, json: session });
      if (url.pathname === "/auth/v1/user")
        return route.fulfill({ headers, json: identity });
      if (url.pathname === "/rest/v1/workspaces")
        return route.fulfill({ headers, json: [] });
      if (url.pathname === "/auth/v1/logout")
        return route.fulfill({ headers, status: 204 });
      if (url.pathname === "/auth/v1/settings")
        return route.fulfill({ headers, json: { external: providers } });
      if (url.pathname === "/auth/v1/otp") {
        submissions++;
        return route.fulfill({ headers, json: {} });
      }
    }
    errors.push(url.pathname);
    return route.abort();
  });
  await page.goto(base);
  await page.locator("header").getByText("Sign in", { exact: true }).click();
  await page.locator("#login-email").waitFor();
  for (const width of [320, 375, 768, 1280]) {
    await page.setViewportSize({ width, height: 800 });
    assert(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    );
    if (process.env.UI_SCREENSHOTS)
      await page.screenshot({
        path: join(process.env.UI_SCREENSHOTS, "auth-" + width + ".png"),
      });
  }
  await page.addScriptTag({
    path: createRequire(import.meta.url).resolve("axe-core/axe.min.js"),
  });
  const violations = await page.evaluate(async () =>
    (
      await window.axe.run({
        runOnly: {
          type: "tag",
          values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"],
        },
      })
    ).violations.map((v) => v.id),
  );
  assert.deepEqual(violations, []);
  assert.equal(
    await page.getByRole("button", { name: "Continue with GitHub" }).count(),
    0,
  );
  await page.goto(base + "#error=access_denied&error_code=otp_expired");
  await page.waitForURL((url) => url.pathname === "/sign-in");
  await page
    .getByRole("alert")
    .filter({ hasText: "Sign-in did not finish" })
    .waitFor();
  await page.goto(base + "workspace/evolve?tab=demo");
  await page.locator("#login-email").waitFor();
  assert.equal(new URL(page.url()).pathname, "/sign-in");
  assert.equal(await page.locator(".workspace-shell").count(), 0);
  assert.equal(await page.getByText("Continue as a guest").count(), 0);
  await page.locator("#login-email").fill("member@example.test");
  await page.getByRole("button", { name: "Continue with email" }).click();
  await page.getByText(/Check your inbox/).waitFor();
  assert.equal(submissions, 1);
  await page.goto(base + "?code=fixture-code");
  await page.waitForURL(
    (url) =>
      url.pathname === "/workspace/evolve" &&
      url.searchParams.get("tab") === "demo",
  );
  await page.locator(".workspace-main").waitFor();
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.locator(".launch-actions").waitFor();
  providers = { email: false, github: true };
  await page.goto(base + "sign-in");
  await page.getByRole("button", { name: "Continue with GitHub" }).waitFor();
  assert(
    await page
      .getByRole("button", { name: "Continue with email" })
      .isDisabled(),
  );
  assert.deepEqual(errors, []);
  console.log(
    "Mocked sign-in, provider switching, protected routes, callback and sign-out and accessible form passed.",
  );
} finally {
  await browser?.close();
  await server.close();
}
