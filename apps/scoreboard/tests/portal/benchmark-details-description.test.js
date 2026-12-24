/* INVARIANT: metadata can share the overview host without changing description folding.
 * Exercise the real page loader, renderers and revision selector together; only transport
 * and DOM geometry are simulated. Existing helper-only tests cannot detect this wiring bug.
 */
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const PORTAL = path.join(__dirname, "../../portal");
const BOARD = "/v1/leaderboard/fold-test?top=50";
const DESCRIPTION = "A long benchmark description with detailed evaluation instructions. ".repeat(30);
const SUMMARY = "An authored overview summary that should remain fully visible. ".repeat(8);
const overview = { summary: SUMMARY, sections: [{ title: "Task", points: ["Answer the question."] }] };
const tick = () => new Promise(resolve => setImmediate(resolve));
const walk = root => root.children.flatMap(child => [child, ...walk(child)]);

function element(tag) {
  const node = {
    tag, children: [], attrs: {}, listeners: {}, hidden: false, className: "", ownText: "",
    get textContent() { return this.ownText + this.children.map(child => child.textContent).join(""); },
    set textContent(value) { this.ownText = String(value); this.children = []; },
    get firstChild() { return this.children[0] || null; },
    appendChild(child) { this.children.push(child); child.parentNode = this; return child; },
    insertBefore(child, before) {
      if (!before) return this.appendChild(child);
      this.children.splice(this.children.indexOf(before), 0, child); child.parentNode = this; return child;
    },
    removeChild(child) { this.children.splice(this.children.indexOf(child), 1); child.parentNode = null; },
    setAttribute(name, value) { this.attrs[name] = String(value); },
    addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); },
    querySelector(selector) {
      if (selector === '[data-overview-kind="links"] .board-overview__body') {
        const source = walk(this).find(child => child.attrs["data-overview-kind"] === "links");
        return source && walk(source).find(child => child.className === "board-overview__body");
      }
      return walk(this).find(child => child.className.split(" ").includes(selector.slice(1))) || null;
    },
  };
  node.classList = {
    contains: name => node.className.split(" ").includes(name),
    add(name) { if (!this.contains(name)) node.className = (node.className + " " + name).trim(); },
    remove(name) { node.className = node.className.split(" ").filter(value => value !== name).join(" "); },
  };
  return node;
}

function openPage() {
  const ids = {}, waiting = {}, ready = [];
  const byId = id => ids[id] ||= element("div");
  const fold = byId("benchmark-desc-fold"), desc = byId("benchmark-desc");
  // WHY: Node has no layout engine. Model the existing CSS clamp's measured heights,
  // while all decisions to apply it and show the toggle run through production code.
  Object.defineProperties(desc, {
    scrollHeight: { get: () => desc.textContent ? 400 : 0 },
    clientHeight: { get: () => fold.classList.contains("is-clamped") ? 77 : desc.scrollHeight },
  });
  const nav = element("nav");
  nav.previousElementSibling = element("span");
  nav.appendChild(byId("crumb-benchmark"));
  const location = { pathname: "/benchmarks/fold-test/", search: "", hash: "" };
  const context = {
    URL, URLSearchParams,
    document: {
      readyState: "loading", createElement: element,
      createTextNode(text) { const node = element("#text"); node.textContent = text; return node; },
      getElementById(id) { return ["portal-data", "benchmark-tabs"].includes(id) ? null : byId(id); },
      addEventListener(_name, fn) { ready.push(fn); },
    },
    location,
    history: { replaceState(_state, _title, url) { location.search = new URL(url, "https://board.test").search; } },
    SFRunMenu: { close() {} },
    addEventListener() {},
  };
  context.window = context;
  vm.createContext(context);
  for (const file of ["board-url.js", "leaderboard-logic.js", "main.js", "revision-selector.js", "benchmark-details.js", "benchmark-citation.js"]) {
    vm.runInContext(fs.readFileSync(path.join(PORTAL, file), "utf8"), context, { filename: file });
  }
  context.ScorePortal.fetchJson = url => new Promise(resolve => { waiting[url] = resolve; });
  vm.runInContext(fs.readFileSync(path.join(PORTAL, "benchmark.js"), "utf8"), context, { filename: "benchmark.js" });
  ready.forEach(fn => fn());
  return {
    ids, fold, desc, button: byId("benchmark-desc-toggle"), host: byId("benchmark-overview"),
    async answer(url, data) {
      assert.equal(typeof waiting[url], "function", "the real loader requested " + url);
      const resolve = waiting[url]; delete waiting[url]; resolve(data); await tick();
    },
    choose(revision) { byId("revision-select").value = revision; byId("revision-select").onchange(); },
  };
}

function board(authoredOverview = null, revision = "current", caseCount = 100) {
  return { benchmark: { id: "fold-test", description: DESCRIPTION, overview: authoredOverview,
    revision, case_count: caseCount }, entries: [] };
}
function assertFolded(page) {
  assert.equal(page.desc.textContent, DESCRIPTION);
  assert.equal(page.host.hidden, false, "metadata is still visible");
  assert.equal(page.fold.classList.contains("has-overview"), false);
  assert.equal(page.fold.classList.contains("is-clamped"), true, "ordinary long descriptions stay folded");
  assert.equal(page.button.hidden, false);
  assert.equal(page.button.textContent, "Show more");
  assert.equal(page.button.attrs["aria-expanded"], "false");
}
function assertOverview(page) {
  assert.equal(page.desc.textContent, SUMMARY);
  assert.equal(page.fold.classList.contains("has-overview"), true);
  assert.equal(page.fold.classList.contains("is-clamped"), false, "authored overview summaries remain full");
  assert.equal(page.button.hidden, true);
}

test("loaded metadata without an overview preserves Show more and Show less", async () => {
  const page = openPage();
  await page.answer(BOARD, board());
  assertFolded(page);
  const cases = walk(page.host).find(node => node.attrs["data-benchmark-field"] === "case_count");
  assert.equal(cases.children[1].textContent, "100");
  page.button.listeners.click.forEach(fn => fn());
  assert.equal(page.fold.classList.contains("is-clamped"), false);
  assert.equal(page.button.textContent, "Show less");
  assert.equal(page.button.attrs["aria-expanded"], "true");
  page.button.listeners.click.forEach(fn => fn());
  assertFolded(page);
});

test("loaded authored overview keeps its full summary with metadata", async () => {
  const page = openPage();
  await page.answer(BOARD, board(overview));
  assertOverview(page);
});

test("revision switches reset the fold between descriptions and authored overview summaries", async () => {
  const page = openPage();
  await page.answer(BOARD, board());
  await page.answer("/v1/leaderboard/fold-test/revisions", { revisions: [
    { revision: "current", current: true, case_count: 100, result_count: 0 },
    { revision: "previous", current: false, case_count: 7, result_count: 0 },
  ] });
  assertFolded(page);
  page.button.listeners.click.forEach(fn => fn());
  page.choose("previous");
  assert.equal(page.fold.hidden, true, "switching clears the old description");
  await page.answer(BOARD + "&revision=previous", board(overview, "previous", 7));
  assertOverview(page);
  page.choose("current");
  await page.answer(BOARD, board());
  assertFolded(page);
});
