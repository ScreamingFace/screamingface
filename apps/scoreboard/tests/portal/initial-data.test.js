"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function portal(initial) {
  const requests = [];
  const context = {
    window: { location: { protocol: "https:", origin: "https://board.test" } },
    document: {
      readyState: "loading", addEventListener() {},
      getElementById(id) { return id === "portal-data" ? { textContent: initial } : null; },
    },
    fetch(url) { requests.push(url); return Promise.resolve({ ok: true, text: () => Promise.resolve('{"source":"network"}') }); },
    URLSearchParams,
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../../portal/main.js"), "utf8"), context);
  return { P: context.window.ScorePortal, requests, context };
}

test("the initial response avoids one exact-path request, then refreshes use the network", async () => {
  const { P, requests } = portal(JSON.stringify({ "/v1/leaderboard/demo?top=50": { entries: [{ score: 0.5 }] } }));
  const first = await P.fetchJson("/v1/leaderboard/demo?top=50");
  assert.equal(first.entries[0].score, 0.5);
  assert.deepEqual(requests, []);
  assert.equal((await P.fetchJson("/v1/leaderboard/demo?top=50&revision=old")).source, "network");
  assert.equal((await P.fetchJson("/v1/leaderboard/demo?top=50")).source, "network");
  assert.equal(requests.length, 2);
});

test("missing or malformed initial data retains the existing fetch path", async () => {
  for (const data of ["", "broken", "null"]) {
    const { P, requests } = portal(data);
    assert.equal((await P.fetchJson("/v1/benchmarks/summary")).source, "network");
    assert.deepEqual(requests, ["https://board.test/v1/benchmarks/summary"]);
  }
});

test("an explicit alternate API does not reuse the page origin's data", async () => {
  const { P, requests, context } = portal(JSON.stringify({ "/v1/demo": { source: "page" } }));
  context.window.SCOREBOARD_API_BASE = "https://alternate.example";
  assert.equal((await P.fetchJson("/v1/demo")).source, "network");
  assert.deepEqual(requests, ["https://alternate.example/v1/demo"]);
});
