"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const logic = require("../../portal/leaderboard-logic.js");

function element(tag) {
  return { tag, children: [], attrs: {}, textContent: "",
    appendChild(n) { this.children.push(n); return n; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
  };
}
function card(fields, holder) {
  const context = { window: { location: { href: "http://test/" } }, URL,
    SFLeaderboardLogic: logic, document: { createElement: element } };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../../portal/main.js"), "utf8"), context);
  return context.window.ScorePortal.benchmarkCard(
    { id: "b", display_name: "Board", description: "Description", ...fields },
    { best: 0.5, holder });
}
function facts(node) { return node.children.filter(n => n.className === "card-facts"); }

test("card adds compact current facts before the existing score and holder", () => {
  const result = card({ case_count: 1319, saturation: "saturated" },
    { score: 0.5, spec_id: "Fusion", submitted_by: "alice" });
  assert.deepEqual(result.children.map(n => n.className),
    ["card-head", "card-desc", "card-facts", "card-best", "card-holder"]);
  assert.deepEqual(facts(result)[0].children.map(n => [n.className, n.textContent]),
    [["card-case-count", "1,319 cases"], ["card-saturation", "Saturated"]]);
  assert.equal(result.children.at(-1).children[0].textContent, "Fusion");
  assert.equal(new URL(result.attrs.href, "http://test").searchParams.get("id"), "b");
});

test("a case count or known verdict can appear independently", () => {
  assert.deepEqual(facts(card({ case_count: 1 }))[0].children.map(n => n.textContent), ["1 case"]);
  assert.deepEqual(facts(card({ saturation: "open" }))[0].children.map(n => n.textContent), ["Open"]);
});

test("missing, invalid or unknown values add no empty row", () => {
  for (const fields of [{}, { case_count: null, saturation: null },
    { case_count: 0, saturation: "unknown" }, { case_count: -1, saturation: "future" },
    { case_count: "12", saturation: "Open" }, { case_count: true, saturation: {} },
    { case_count: NaN }, { case_count: Infinity }, { case_count: 1.5 },
    { case_count: 2 ** 53 }, { saturation: "<img src=x onerror=alert(1)>" }]) {
    assert.equal(facts(card(fields)).length, 0);
  }
});

test("invalid metadata does not hide the other usable fact", () => {
  assert.deepEqual(facts(card({ case_count: "bad", saturation: "open" }))[0].children
    .map(n => n.textContent), ["Open"]);
  assert.deepEqual(facts(card({ case_count: 10, saturation: ["open"] }))[0].children
    .map(n => n.textContent), ["10 cases"]);
});
