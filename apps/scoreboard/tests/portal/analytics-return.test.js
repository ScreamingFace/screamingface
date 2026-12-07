/* Tests for the team opt-out return (analytics.js, `&return=1`).
 *
 * Runs on Node's built-in runner, named explicitly in CI and .claude/sdlc.local.md.
 *
 * WHY these are pinned: OpenMined's team opt-out page (tools.openmined.org/exclude/) walks every
 * measured site in one click and relies on each one coming back with the result. The address is
 * fixed here so a crafted link can never send a teammate elsewhere, and only the production host
 * returns, so dev and preview pages stay out of the walk.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const A = require("../../portal/analytics.js");

test("wantsReturn only from production, only for 1 and 0, only when asked", () => {
  assert.equal(A.wantsReturn("?plausible_ignore=1&return=1", "leaderboard.screamingface.ai"), true);
  assert.equal(A.wantsReturn("?plausible_ignore=0&return=1", "leaderboard.screamingface.ai"), true);
  assert.equal(A.wantsReturn("?plausible_ignore=1&return=1", "leaderboard.dev.screamingface.ai"), false);
  assert.equal(A.wantsReturn("?plausible_ignore=1&return=1", "localhost"), false);
  assert.equal(A.wantsReturn("?plausible_ignore=1&return=yes", "leaderboard.screamingface.ai"), false);
  assert.equal(A.wantsReturn("?plausible_ignore=yes&return=1", "leaderboard.screamingface.ai"), false);
  assert.equal(A.wantsReturn("?return=1", "leaderboard.screamingface.ai"), false);
  assert.equal(A.wantsReturn("?plausible_ignore=1", "leaderboard.screamingface.ai"), false);
});

test("return wins over hop", () => {
  assert.equal(A.selfExclusion("?plausible_ignore=1&return=1&hop=1", "leaderboard.screamingface.ai").next, null);
  assert.equal(A.selfExclusion("?plausible_ignore=1&return=1&hop=1", "leaderboard.screamingface.ai").ignore, "1");
});

test("returnUrl is the fixed tools page, never taken from the URL", () => {
  assert.equal(
    A.returnUrl("leaderboard.screamingface.ai", "1", true),
    "https://tools.openmined.org/exclude/?done=leaderboard.screamingface.ai&v=1&ok=1",
  );
  assert.equal(
    A.returnUrl("leaderboard.screamingface.ai", "0", false),
    "https://tools.openmined.org/exclude/?done=leaderboard.screamingface.ai&v=0&ok=0",
  );
});

test("applySelfExclusion goes back with the result, and reports blocked storage as ok=0", () => {
  function fakeRoot(search, hostname, blocked) {
    const store = new Map();
    const fail = () => { throw new Error("blocked"); };
    const root = {
      location: { search, hostname, replaced: null, replace(url) { this.replaced = url; } },
      localStorage: blocked
        ? { setItem: fail, removeItem: fail, getItem: () => null }
        : { setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k), getItem: (k) => store.get(k) ?? null },
    };
    return { root, store };
  }
  let f = fakeRoot("?plausible_ignore=1&return=1&hop=1&next=https://evil.example/", "leaderboard.screamingface.ai", false);
  A.applySelfExclusion(f.root);
  assert.equal(f.store.get("plausible_ignore"), "true");
  assert.equal(f.root.location.replaced, "https://tools.openmined.org/exclude/?done=leaderboard.screamingface.ai&v=1&ok=1");

  f = fakeRoot("?plausible_ignore=0&return=1", "leaderboard.screamingface.ai", false);
  f.store.set("plausible_ignore", "true");
  A.applySelfExclusion(f.root);
  assert.equal(f.store.has("plausible_ignore"), false);
  assert.equal(f.root.location.replaced, "https://tools.openmined.org/exclude/?done=leaderboard.screamingface.ai&v=0&ok=1");

  f = fakeRoot("?plausible_ignore=1&return=1", "leaderboard.screamingface.ai", true);
  A.applySelfExclusion(f.root);
  assert.equal(f.root.location.replaced, "https://tools.openmined.org/exclude/?done=leaderboard.screamingface.ai&v=1&ok=0");

  f = fakeRoot("?plausible_ignore=1&hop=1", "leaderboard.screamingface.ai", true);
  A.applySelfExclusion(f.root);
  assert.equal(f.root.location.replaced, null);

  f = fakeRoot("?plausible_ignore=1&return=1", "leaderboard.dev.screamingface.ai", false);
  A.applySelfExclusion(f.root);
  assert.equal(f.store.get("plausible_ignore"), "true");
  assert.equal(f.root.location.replaced, null);
});
