import assert from "node:assert/strict";
import { readFile, mkdir } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { chromium } from "playwright-core";
import { build, preview } from "vite";

// Run against the production bundle, with a loopback-only preview and no live accounts.
await build({ mode: "selfhost", logLevel: "error" });
const server = await preview({
  mode: "selfhost",
  preview: { host: "127.0.0.1", port: 0 },
  logLevel: "error",
});
let browser;
try {
  browser = await chromium.launch({
    channel: process.env.BROWSER_CHANNEL || "chrome",
  });
  const page = await browser.newPage({ reducedMotion: "reduce" });
  const errors = [];
  page.setDefaultTimeout(5000);
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("response", (r) => {
    if (
      r.status() >= 400 &&
      !(r.status() === 401 && r.url().endsWith("/api/me"))
    )
      errors.push(r.url());
  });
  const base = new URL("/studio/", server.resolvedUrls.local[0]);
  let signedIn = false;
  await page.route("**/*", (r) => {
    const url = new URL(r.request().url());
    if (url.origin !== base.origin) return r.abort();
    if (url.pathname === "/api/config")
      return r.fulfill({ json: { name: "Oryveta", local_demo_enabled: true } });
    if (url.pathname === "/api/me")
      return signedIn
        ? r.fulfill({
            json: {
              id: "ui-test",
              display_name: "Test account",
              csrf_token: "local-test",
            },
          })
        : r.fulfill({ status: 401, json: { detail: "Sign in required" } });
    if (url.pathname === "/auth/local-demo") {
      signedIn = true;
      return r.fulfill({ status: 204 });
    }
    if (url.pathname === "/auth/logout") {
      signedIn = false;
      return r.fulfill({ status: 204 });
    }
    if (url.pathname === "/api/projects") return r.fulfill({ json: [] });
    return r.continue();
  });
  const go = async (route) => {
    await page.goto(new URL(route.slice(1), base).href);
    await page.locator("main h1").first().waitFor();
    await page.evaluate(() => document.fonts.ready);
  };
  // CPU throttling exercises a cold first render without simulating network conditions.
  const session = await page.context().newCDPSession(page);
  await session.send("Emulation.setCPUThrottlingRate", { rate: 4 });
  await page.addInitScript(() => {
    window.shifts = 0;
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries())
        if (!entry.hadRecentInput) window.shifts += entry.value;
    }).observe({ type: "layout-shift", buffered: true });
  });
  await page.setViewportSize({ width: 375, height: 812 });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await go("/");
  await page.waitForFunction(
    () => performance.getEntriesByName("first-contentful-paint").length > 0,
  );
  await page.evaluate(() =>
    Promise.all(
      document
        .getAnimations()
        .filter(
          (a) =>
            Number.isFinite(a.effect.getTiming().iterations) &&
            a.timeline === document.timeline,
        )
        .map((a) => a.finished.catch(() => {})),
    ),
  );
  const metrics = await page.evaluate(() => ({
    firstPaintMs: Math.round(
      performance.getEntriesByName("first-contentful-paint")[0].startTime,
    ),
    shift: window.shifts,
  }));
  console.log("Local homepage at 4x CPU slowdown", metrics);
  assert(metrics.shift < 0.1, "Visible shift during first render");
  assert(metrics.firstPaintMs < 2500, "Local first paint exceeded 2.5s");
  await session.send("Emulation.setCPUThrottlingRate", { rate: 1 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  const routes = [
    "/",
    "/about",
    "/what-we-do",
    "/pricing",
    "/sign-in",
    "/missing",
    "/workspace",
    ...[
      "new",
      "evolve",
      "projects",
      "chats",
      "settings",
      "activity",
      "new?tab=demo",
      "new?tab=local",
      "evolve?tab=demo",
      "evolve?tab=local",
    ].map((x) => "/workspace/" + x),
  ];
  const widths = [320, 375, 430, 768, 851, 1024, 1280, 1920, 2560];
  const shots = process.env.UI_SCREENSHOTS;
  if (shots) await mkdir(shots, { recursive: true });
  for (const route of routes) {
    if (route === "/workspace") {
      await go("/workspace/new?tab=demo");
      await page.getByRole("button", { name: "Sign in to local demo" }).click();
      await page.waitForURL(
        (url) =>
          url.pathname === "/studio/workspace/new" &&
          url.searchParams.get("tab") === "demo",
      );
    }
    await go(route);
    if (route === "/sign-in") {
      assert.equal(new URL(page.url()).pathname, "/studio/sign-in");
      const hosted = new URL(
        await page
          .getByRole("link", { name: "Sign in with GitHub or email" })
          .getAttribute("href"),
      );
      assert.equal(hosted.origin, "https://oryveta.vercel.app");
      assert.equal(hosted.pathname, "/sign-in");
      assert.equal(hosted.searchParams.get("next"), "/workspace");
    }
    if (route === "/workspace") {
      assert.equal(
        await page
          .locator(".workspace-sidebar a[href='/studio/workspace/projects']")
          .count(),
        0,
      );
      assert.equal(await page.locator(".demo-links a").count(), 2);
    }
    if (route.startsWith("/workspace"))
      assert(await page.locator("main.workspace-main").isVisible());
    assert.equal(await page.locator("main h1").count(), 1, route);
    if (route === "/") {
      const size = await page.evaluate(() =>
        performance
          .getEntriesByType("resource")
          .filter((r) => r.name.endsWith(".js"))
          .reduce((n, r) => n + r.decodedBodySize, 0),
      );
      console.log("Initial JS", size, "bytes");
      assert(size < 420000, "Unexpected initial JS growth");
      assert(!(await page.locator(".production button").isVisible()));
    }
    for (const width of widths) {
      await page.setViewportSize({ width, height: width === 851 ? 390 : 850 });
      const layout = await page.evaluate(() => {
        const overflow = document.documentElement.scrollWidth - innerWidth;
        const clipped = [
          ...document.querySelectorAll("button, a, [role=tab],h1,h2"),
        ]
          .filter(
            (e) =>
              e.offsetWidth &&
              e.scrollWidth > e.clientWidth + 2 &&
              getComputedStyle(e).display !== "inline" &&
              !e.closest(".sr-only"),
          )
          .map((e) => e.textContent.slice(0, 30));
        return { overflow, clipped };
      });
      if (layout.overflow || layout.clipped.length)
        errors.push([route, width, layout]);
      if (shots && [375, 1280].includes(width))
        await page.screenshot({
          path: join(
            shots,
            (route.slice(1) || "home").replace(/\W/g, "-") + width + ".png",
          ),
          fullPage: true,
        });
      if ([375, 1280].includes(width)) {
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
          ).violations.map((v) => [
            v.id,
            ...v.nodes.slice(0, 3).map((n) => n.target.join(" ")),
          ]),
        );
        if (violations.length) errors.push([route, width, violations]);
      }
    }
  }
  console.log(
    routes.length * widths.length,
    "responsive layouts checked",
    JSON.stringify(errors).slice(0, 2400),
  );
  await page.setViewportSize({ width: 375, height: 700 });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await go("/");
  const pause = page.getByRole("button", { name: "Pause animation" });
  await pause.click();
  assert.equal(
    await page
      .locator(".production .plate-3")
      .evaluate((el) => getComputedStyle(el).animationPlayState),
    "paused",
  );
  await page.getByRole("button", { name: "Play animation" }).click();
  for (const selector of [
    ".workflow-story h2",
    ".home-stage h2",
    ".example-record-head h2",
    ".finish h2",
  ]) {
    const heading = page.locator(selector).first();
    await heading.evaluate((el) =>
      el.scrollIntoView({ behavior: "instant", block: "center" }),
    );
    await page.waitForFunction(
      (s) => getComputedStyle(document.querySelector(s)).opacity === "1",
      selector,
    );
    assert.equal(
      await heading.evaluate((el) => getComputedStyle(el).animationName),
      "headline-reveal",
    );
  }
  await page.locator(".streams").scrollIntoViewIfNeeded();
  await page.waitForFunction(
    () =>
      scrollY > 0 &&
      getComputedStyle(document.querySelector(".reading-progress"))
        .transform !== "none",
  );
  await page.getByRole("button", { name: "Open navigation" }).click();
  await page.keyboard.press("Escape");
  assert(
    await page.getByRole("button", { name: "Open navigation" }).isVisible(),
  );
  assert(
    await page
      .getByRole("button", { name: "Open navigation" })
      .evaluate((e) => document.activeElement === e),
  );
  await page.getByRole("button", { name: "Code review", exact: true }).click();
  await page
    .locator(".product-scene")
    .getByText("Review a source snapshot.")
    .waitFor();
  await go("/about");
  await page.getByRole("link", { name: "Inspect a recorded repair" }).click();
  await page.waitForFunction(
    () => document.activeElement.id === "local-example",
  );
  await page.locator(".example-record-side summary").click();
  await page.locator(".example-facts").waitFor();
  await go("/workspace");
  await page.locator(".demo-links a").first().click();
  await page.waitForURL(
    (url) =>
      url.pathname === "/studio/workspace/evolve" &&
      url.searchParams.get("tab") === "demo",
  );
  for (const workflow of ["evolve", "new"]) {
    await go("/");
    await page
      .locator('.launch-actions a[href="/studio/workspace/' + workflow + '"]')
      .first()
      .click();
    await page.locator("main.workspace-main:focus").waitFor();
    await page.getByRole("tab", { name: "Brief" }).focus();
    await page.keyboard.press("ArrowRight");
    await page
      .locator('[role="tab"]:focus')
      .filter({ hasText: "Local run" })
      .waitFor();
    await page.keyboard.press("Enter");
    await page.waitForURL((url) => url.searchParams.get("tab") === "local");
    await page.getByRole("tab", { name: "Brief" }).click();
    const title = "Example " + workflow;
    await page.locator(".brief-form input").fill(title);
    await page
      .locator(".brief-form textarea")
      .fill("Create an accessible workspace.");
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "Export brief" }).click(),
    ]);
    const brief = JSON.parse(await readFile(await download.path(), "utf8"));
    assert.equal(brief.title, title);
    assert.equal(brief.workflow, workflow === "new" ? "start-new" : "evolve");
    assert.equal(brief.status, "not-executed");
    await page.getByRole("tab", { name: "Demo Studio" }).click();
    await page.getByRole("tab", { name: "Local run" }).click();
    await page.getByRole("tab", { name: "Brief" }).click();
    assert.equal(await page.locator(".brief-form input").inputValue(), title);
    assert(
      !(await page
        .getByRole("button", { name: "Open navigation" })
        .isVisible()),
    );
    await page.getByRole("button", { name: "Open workspace menu" }).click();
    await page
      .getByRole("dialog")
      .getByText("Overview", { exact: true })
      .click();
    await page
      .locator(".open-work")
      .getByText(title, { exact: true })
      .waitFor();
  }
  await page.setViewportSize({ width: 1280, height: 800 });
  await page
    .locator(".workspace-streams")
    .getByRole("link", { name: "Modernize code" })
    .click();
  await page.waitForURL("**/workspace/evolve");
  await page
    .locator(".workspace-sidebar")
    .getByText("Overview", { exact: true })
    .click();
  await page
    .locator(".workspace-streams")
    .getByRole("link", { name: "Build from scratch" })
    .click();
  await page.waitForURL("**/workspace/new");
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.waitForURL(base.href);
  await page.locator(".launch-actions").waitFor();
  await go("/workspace");
  await page.getByRole("button", { name: "Sign in to local demo" }).waitFor();
  assert.equal(await page.locator(".workspace-shell").count(), 0);
  assert.equal(errors.length, 0, JSON.stringify(errors).slice(0, 900));
  console.log(
    "Navigation, motion, browser errors, accessibility, drafts and exports passed.",
  );
} finally {
  await browser?.close();
  await new Promise((resolve) => server.httpServer.close(resolve));
}
