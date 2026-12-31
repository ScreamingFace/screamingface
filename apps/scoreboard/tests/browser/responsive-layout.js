// Optional browser smoke test. Serve apps/scoreboard/portal on localhost, open it in
// playwright-cli, then run: playwright-cli run-code --filename=apps/scoreboard/tests/browser/responsive-layout.js
// Measure the rendered links after the real fonts load. The DOM alone cannot detect overlaps.
async (page) => {
  const view = await page.context().newPage();
  const origin = new URL(page.url()).origin;
  const benchmark = { id: "demo", display_name: "FrontierScience (demo)" };
  const longName = "FrontierScience_OpenMined_Agent_Benchmark_Research";
  const entry = {
    spec_id: "example", score: 0.912345, rank: 1, submitted_at: "2026-12-01T10:00:00Z",
    authors: ["Example"], ran_with_providers: ["demo"], on_pareto_frontier: true,
  };
  const fixtures = {
    "/v1/benchmarks": { benchmarks: [benchmark] },
    "/v1/leaderboard/demo": { benchmark, entries: [entry] },
    "/v1/leaderboard/demo/revisions": { revisions: [] },
    "/v1/leaderboard/demo/history": { submissions: [] },
    "/v1/homepage": {
      totals: { benchmarks_with_scores: 1, submissions: 1, authors: 1, latest_result: entry.submitted_at },
      latest_submissions: [],
      benchmarks: [
        { id: "demo", display_name: longName, focus: longName, description: longName, best_score: entry.score },
      ],
    },
  };
  try {
    await view.route("**/*", (route) => {
      const url = new URL(route.request().url());
      if (url.origin !== origin) return route.abort();
      if (url.pathname.startsWith("/v1/")) return route.fulfill({ json: fixtures[url.pathname] || {} });
      return route.continue();
    });
    const failures = [];
    for (const path of [
      "spec.html?benchmark=demo&spec=" + "example_".repeat(10),
      "benchmark.html?id=demo", "index.html", "about.html", "data.html", "external-result-history.html",
    ]) {
      await view.goto(origin + "/" + path);
      if (path.startsWith("spec.html")) await view.getByRole("link", { name: benchmark.display_name, exact: true }).waitFor({ timeout: 3000 });
      if (path.startsWith("benchmark.html")) await view.locator(".climb .val").waitFor({ timeout: 3000 });
      if (path === "index.html") await view.locator(".card-title", { hasText: longName }).waitFor({ timeout: 3000 });
      await view.evaluate(() => document.fonts.ready);
      for (const width of [320, 390, 460, 461, 480, 620, 621, 680, 760, 761, 1280]) {
        await view.setViewportSize({ width, height: 800 });
        const problems = await view.evaluate(() => {
          const issues = [];
          const rail = document.querySelector(".rail").getBoundingClientRect();
          const controls = Array.from(document.querySelectorAll(".rail a, .rail button"))
            .filter((node) => node.getClientRects().length);
          const permanent = controls.filter((node) => node.matches(".brand, .rail-link, .toggle"));
          if (permanent.length < 6 || permanent.some((node) => !node.checkVisibility({ visibilityProperty: true }))) {
            issues.push("missing brand, site link or theme control");
          }
          for (const [i, node] of controls.entries()) {
            const a = node.getBoundingClientRect();
            if (a.left < 0 || a.right > innerWidth || a.top < rail.top || a.bottom > rail.bottom) {
              issues.push(node.textContent + " outside header");
            }
            for (const other of controls.slice(i + 1)) {
              const b = other.getBoundingClientRect();
              if (a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom) {
                issues.push(node.textContent + " overlaps " + other.textContent);
              }
            }
          }
          if (document.documentElement.scrollWidth > innerWidth) issues.push("page scrolls sideways");
          for (const card of document.querySelectorAll(".card")) {
            if (card.scrollWidth > card.clientWidth) issues.push("benchmark text exceeds its card");
          }
          for (const value of document.querySelectorAll(".climb .val")) {
            if (value.scrollWidth > value.clientWidth) issues.push("score exceeds its column");
          }
          return issues;
        });
        if (problems.length) failures.push({ path, width, problems });
      }
    }

    // Featured boards get a link. The active non-featured board names the picker button.
    benchmark.display_name = longName;
    fixtures["/v1/benchmarks"].benchmarks.push({ id: "ifeval", display_name: longName + "_Featured" });
    await view.setViewportSize({ width: 320, height: 800 });
    await view.goto(origin + "/benchmark.html?id=demo");
    const tabs = view.locator(".tabstrip");
    await tabs.getByRole("link", { name: longName + "_Featured" }).waitFor({ timeout: 3000 });
    await tabs.getByRole("button", { name: longName }).waitFor({ timeout: 3000 });
    await view.evaluate(() => document.fonts.ready);
    const problems = await tabs.evaluate((strip) => {
      const issues = [];
      if (strip.scrollWidth > strip.clientWidth) issues.push("long benchmark labels exceed the tab strip");
      if (document.documentElement.scrollWidth > innerWidth) issues.push("page scrolls sideways");
      return issues;
    });
    if (problems.length) failures.push({ path: "benchmark.html?id=demo", width: 320, problems });
    if (failures.length) throw new Error(JSON.stringify(failures));
  } finally {
    await view.close();
  }
}
