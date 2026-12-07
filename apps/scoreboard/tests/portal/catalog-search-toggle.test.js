/* OME-2071: visible search replaces OME-1917's disclosure by owner decision.
 * Keep filtering and focus behaviour covered with the existing lightweight DOM harness. */
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const logic = require("../../portal/leaderboard-logic.js");

function element(tag) {
  return {
    tag, children: [], attrs: {}, listeners: {}, hidden: false, value: "", checked: false,
    textContent: "", focused: false,
    get firstChild() { return this.children[0] || null; },
    appendChild(child) { this.children.push(child); return child; },
    removeChild(child) { this.children.splice(this.children.indexOf(child), 1); },
    setAttribute(k, v) { this.attrs[k] = v; },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; },
    addEventListener(k, fn) { (this.listeners[k] ||= []).push(fn); },
    fire(k) { (this.listeners[k] || []).forEach((fn) => fn()); },
    focus() { this.focused = true; },
  };
}

// A one-benchmark catalog is enough: this suite is about immediately available search, not the
// filtering/paging that catalog.test.js already covers.
const catalog = [{ id: "mmlu", display_name: "MMLU", best_score: 0.9 }];

async function page() {
  const nodes = Object.fromEntries(
    ["status", "cards", "more", "search", "scored", "count", "controls", "search-toggle", "search-wrap"]
      .map((k) => [`benchmark-${k}`, element("div")]),
  );
  nodes["benchmark-scored"].checked = true;
  const context = {
    window: { SFLeaderboardLogic: logic, location: { protocol: "http:", origin: "http://test" } },
    SFLeaderboardLogic: logic,
    document: {
      readyState: "complete", createElement: element,
      getElementById(id) { return nodes[id] || null; },
      addEventListener() {},
    },
    fetch: async () => ({ ok: true, text: async () => JSON.stringify({ benchmarks: catalog }) }),
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../../portal/main.js"), "utf8"), context);
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../../portal/catalog.js"), "utf8"), context);
  await new Promise(setImmediate);
  return nodes;
}

// OME-2071: the owner chose an always-visible field over the old disclosure.
test("search is visible immediately without moving keyboard focus", async () => {
  const nodes = await page();
  assert.equal(nodes["benchmark-search-wrap"].hidden, false);
  assert.equal(nodes["benchmark-search"].focused, false);
});

test("typing filters immediately without a disclosure click", async () => {
  const nodes = await page();
  nodes["benchmark-search"].value = "missing";
  nodes["benchmark-search"].fire("input");
  assert.equal(nodes["benchmark-cards"].children.length, 0);
  nodes["benchmark-search"].value = "mmlu";
  nodes["benchmark-search"].fire("input");
  assert.equal(nodes["benchmark-cards"].children.length, 1);
});

test("clearing a search restores cards and keeps the field visible", async () => {
  const nodes = await page();
  nodes["benchmark-search"].value = "missing";
  nodes["benchmark-search"].fire("input");
  nodes["benchmark-search"].value = "";
  nodes["benchmark-search"].fire("input");
  assert.equal(nodes["benchmark-cards"].children.length, 1);
  assert.equal(nodes["benchmark-search-wrap"].hidden, false);
});

test("a DOM fixture without the toggle/wrap nodes does not throw (defensive lookup)", async () => {
  const nodes = {};
  for (const key of ["status", "cards", "more", "search", "scored", "count", "controls"]) {
    nodes["benchmark-" + key] = element("div");
  }
  nodes["benchmark-scored"].checked = true;
  const context = {
    window: { SFLeaderboardLogic: logic, location: { protocol: "http:", origin: "http://test" } },
    SFLeaderboardLogic: logic,
    document: {
      readyState: "complete", createElement: element,
      getElementById(id) { return nodes[id] || null; },
      addEventListener() {},
    },
    fetch: async () => ({ ok: true, text: async () => JSON.stringify({ benchmarks: catalog }) }),
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../../portal/main.js"), "utf8"), context);
  assert.doesNotThrow(() => {
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../../portal/catalog.js"), "utf8"), context);
  });
  await new Promise(setImmediate);
  assert.equal(nodes["benchmark-cards"].hidden, false);
});
