"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const L = require("../../portal/leaderboard-logic.js");

function node(tag) {
  const classes = new Set();
  return {
    tag, children: [], attrs: {}, hidden: false, textContent: "", className: "", listeners: {},
    classList: { add: x => classes.add(x), remove: x => classes.delete(x) },
    get firstChild() { return this.children[0] || null; },
    appendChild(child) { this.children.push(child); child.parentNode = this; return child; },
    removeChild(child) { this.children.splice(this.children.indexOf(child), 1); },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    addEventListener(k, fn) { this.listeners[k] = fn; },
    set innerHTML(_) { throw new Error("Citation must be text"); },
    querySelector(selector) {
      if (selector === '[data-overview-kind="links"] .board-overview__body') {
        const source = walk(this).find(n => n.attrs["data-overview-kind"] === "links");
        return source && walk(source).find(n => n.className === "board-overview__body");
      }
      return walk(this).find(n => n.className.split(" ").includes(selector.slice(1))) || null;
    },
  };
}
function walk(root) { return root.children.flatMap(n => [n, ...walk(n)]); }
function page(outcome = "success") {
  const host = node("section"), overview = node("div"), body = node("body");
  const copied = [], timers = [];
  const window = { SFLeaderboardLogic: L, SFRunMenu: { close() {} }, addEventListener() {} };
  const document = { body, readyState: "loading", createElement: node,
    addEventListener() {}, getElementById(id) { return id === "benchmark-citation" ? host : null; } };
  const context = { window, document, URL, setTimeout(fn, delay) { timers.push({fn, delay}); },
    navigator: { clipboard: outcome === "unavailable" ? undefined : { writeText(text) {
      copied.push(text);
      return outcome === "denied" ? Promise.reject(new Error("denied")) : Promise.resolve();
    } } } };
  for (const file of ["main.js", "benchmark-citation.js", "benchmark.js"]) {
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../../portal", file), "utf8"), context);
  }
  return { host, overview, copied, body, timers,
    render(b) { window.SFBenchmarkPage.showBenchmarkText(b, node("p"), node("div"), overview); },
    all() { return [...walk(host), ...walk(overview)]; } };
}
function benchmark(citation, overview = false) {
  return { id: "b", display_name: "Benchmark", revision: "old-r1", description: "Description",
    provenance: { citation, paper_url: "https://example.org/paper" },
    overview: overview ? { summary: "Summary", sections: [{ title: "Task", points: ["Fact"] }] } : null };
}
for (const overview of [false, true]) {
  test(`one full citation preview, with overview=${overview}`, () => {
    const p = page();
    const citation = "\n@article{test,\n title={</code><script>alert(1)</script> & research}\n}\n";
    p.render(benchmark(citation, overview));
    const nodes = p.all();
    assert.deepEqual(nodes.filter(n => n.tag === "code").map(n => n.textContent), [citation]);
    assert.equal(nodes.filter(n => n.tag === "button").length, 1);
    assert.equal(nodes.filter(n => n.className === "board-overview__title" && n.textContent === "Sources").length, 1);
    assert.equal(nodes.filter(n => n.className === "board-citation__label")[0].textContent, "Current benchmark citation");
    assert.equal(nodes.find(n => n.tag === "pre").attrs.tabindex, "0");
    assert.equal(nodes.some(n => n.tag === "script"), false);
    assert.equal(p.host.hidden, overview);
    p.render(benchmark(citation, overview));
    assert.equal(p.all().filter(n => n.tag === "code").length, 1);
  });
}
for (const citation of [null, undefined, "", " \n ", 42, {}]) {
  test(`no citation controls for ${JSON.stringify(citation)}`, () => {
    const p = page(); p.render(benchmark(citation, true));
    assert.equal(p.all().filter(n => n.tag === "button").length, 0);
    assert.equal(p.all().filter(n => n.tag === "code").length, 0);
    assert.equal(p.all().filter(n => n.tag === "a").length, 1);
    assert.equal(p.host.hidden, true);
  });
}
for (const outcome of ["success", "denied", "unavailable"]) {
  test(`copy preserves long text and reports ${outcome}`, async () => {
    const p = page(outcome), citation = "\n@article{long,\n" + "author & name, ".repeat(2000) + "\n}\n";
    p.render(benchmark(citation));
    const button = p.all().find(n => n.tag === "button");
    button.listeners.click(); await Promise.resolve();
    assert.deepEqual(p.copied, outcome === "unavailable" ? [] : [citation]);
    assert.equal(button.textContent, outcome === "success" ? "Copied" : "copy failed");
    assert.equal(p.all().find(n => n.tag === "code").textContent, citation);
    assert.equal(p.all().find(n => n.tag === "details" && n.className === "board-citation__preview").attrs.open, undefined);
  });
}
test("replacing or clearing the board removes the previous citation", () => {
  const p = page(); p.render(benchmark("old citation", true));
  p.render(benchmark("new current citation", true));
  assert.deepEqual(p.all().filter(n => n.tag === "code").map(n => n.textContent), ["new current citation"]);
  p.render(null);
  assert.equal(p.all().filter(n => n.tag === "code").length, 0);
  assert.equal(p.host.hidden, true);
});
