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
function card(fields, holder, best = 0.5) {
  const context = { window: { location: { href: "http://test/" } }, URL,
    SFLeaderboardLogic: logic, document: { createElement: element } };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../../portal/main.js"), "utf8"), context);
  return context.window.ScorePortal.benchmarkCard(
    { id: "b", display_name: "Board", description: "Description", ...fields },
    { best, holder });
}
function facts(node) { return node.children.filter(n => n.className === "card-facts"); }

test("card adds compact score indicator before existing score and holder", () => {
  const result = card({ case_count: 1319, score_status: "near_ceiling", saturation: "open" },
    { score: 0.5, spec_id: "Fusion", submitted_by: "alice" });
  assert.deepEqual(result.children.map(n => n.className),
    ["card-head", "card-desc", "card-facts", "card-best", "card-holder"]);
  assert.deepEqual(facts(result)[0].children.map(n => [n.className, n.textContent]),
    [["card-case-count", "1,319 cases"], ["card-score-status", "Near ceiling"]]);
  assert.equal(result.children.at(-1).children[0].textContent, "Fusion");
  assert.equal(new URL(result.attrs.href, "http://test").searchParams.get("id"), "b");
});
test("card rounding preserves score boundaries and the raw score for holder attribution", () => {
  for (const [best, status, display] of [
    [0.8999999, "below_90", "<0.9"], [0.9, "near_ceiling", "0.9"],
    [1, "near_ceiling", "1"], [1.0000001, "not_assessed", ">1"],
    [0.87654321, "below_90", "0.876543"], [null, "not_assessed", "—"],
  ]) {
    const result = card({ score_status: status }, { score: best, spec_id: "Fusion" }, best);
    const footer = result.children.find(n => n.className === "card-best");
    assert.equal(footer.children[1].textContent, display);
    assert.equal(result.children.some(n => n.className === "card-holder"), best !== null);
  }
});
test("all score states appear with an explanatory tooltip", () => {
  for (const [status, label] of [["near_ceiling", "Near ceiling"],
    ["below_90", "Below 90%"], ["not_assessed", "Not assessed"]]) {
    const badge = facts(card({ score_status: status }))[0].children[0];
    assert.equal(badge.textContent, label);
    assert.equal(typeof badge.attrs.title, "string");
    assert.ok(badge.attrs.title.length > 30);
  }
  assert.deepEqual(facts(card({ case_count: 1 }))[0].children.map(n => n.textContent),
    ["1 case", "Not assessed"]);
});
test("missing and invalid metadata explicitly remain not assessed", () => {
  for (const fields of [{}, { case_count: null, score_status: null },
    { case_count: 0, score_status: "unknown" }, { case_count: -1, score_status: "future" },
    { case_count: "12", score_status: "Open" }, { case_count: true, score_status: {} },
    { case_count: NaN }, { case_count: Infinity }, { case_count: 1.5 },
    { case_count: 2 ** 53 }, { score_status: "<img src=x onerror=alert(1)>" },
    { saturation: "saturated" }, { best_score: 0.99 }]) {
    assert.deepEqual(facts(card(fields))[0].children.map(n => n.textContent), ["Not assessed"]);
  }
});
test("invalid metadata does not hide the other usable fact", () => {
  assert.deepEqual(facts(card({ case_count: "bad", score_status: "below_90" }))[0].children
    .map(n => n.textContent), ["Below 90%"]);
  assert.deepEqual(facts(card({ case_count: 10, score_status: ["near_ceiling"] }))[0].children
    .map(n => n.textContent), ["10 cases", "Not assessed"]);
});
