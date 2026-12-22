"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const L = require("../../portal/leaderboard-logic.js");

function walk(root) { return root.children.flatMap(n => [n, ...walk(n)]); }
function element(tag) {
  const n = { tag, children: [], attrs: {}, hidden: false, ownText: "",
    get textContent() { return this.ownText + this.children.map(c => c.textContent).join(""); },
    set textContent(value) { this.ownText = String(value); this.children = []; },
    className: "", listeners: {},
    get firstChild() { return this.children[0] || null; },
    appendChild(child) { this.children.push(child); child.parentNode = this; return child; },
    insertBefore(child, before) {
      if (!before) return this.appendChild(child);
      this.children.splice(this.children.indexOf(before), 0, child); child.parentNode = this; return child;
    },
    removeChild(child) { this.children.splice(this.children.indexOf(child), 1); child.parentNode = null; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    addEventListener(k, fn) { (this.listeners[k] ||= []).push(fn); },
    set innerHTML(_) { throw Error("Metadata must be text"); },
    querySelector(selector) {
      if (selector === '[data-overview-kind="links"] .board-overview__body') {
        const source = walk(this).find(x => x.attrs["data-overview-kind"] === "links");
        return source && walk(source).find(x => x.className === "board-overview__body");
      }
      return walk(this).find(x => x.className.split(" ").includes(selector.slice(1))) || null;
    },
  };
  n.classList = {
    add(c) { n.className = [...new Set(n.className.split(" ").filter(Boolean).concat(c))].join(" "); },
    remove(c) { n.className = n.className.split(" ").filter(x => x !== c).join(" "); },
  };
  return n;
}
function page(logic = L) {
  const overview = element("div"), citation = element("section"), copied = [];
  const window = { SFLeaderboardLogic: logic, SFRunMenu: { close() {} }, addEventListener() {} };
  const document = { body: element("body"), readyState: "loading", createElement: element,
    addEventListener() {}, getElementById(id) { return id === "benchmark-citation" ? citation : null; } };
  const context = { window, document, URL, setTimeout() {},
    navigator: { clipboard: { writeText(text) { copied.push(text); return Promise.resolve(); } } } };
  for (const file of ["main.js", "benchmark-details.js", "benchmark-citation.js", "benchmark.js"]) {
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../../portal", file), "utf8"), context);
  }
  return { overview, citation, copied,
    render(b) { window.SFBenchmarkPage.showBenchmarkText(b, element("p"), element("div"), overview); },
    nodes() { return [...walk(overview), ...walk(citation)]; },
    fields() { return this.nodes().filter(n => n.attrs["data-benchmark-field"]).map(n => n.attrs["data-benchmark-field"]); },
  };
}
function full(withOverview = false) {
  return { id: "b", display_name: "Benchmark", case_count: 11, saturation: "saturated",
    dataset_url: "https://example.org/data",
    overview: withOverview ? { summary: "Summary", sections: [{ title: "Task", points: ["Fact"] }] } : null,
    provenance: { authors: "Authors", contributors: ["alice"], inspect_contributors: ["bob"],
      license: "MIT", license_note: "Dataset terms differ", content_warning: "Sensitive examples",
      paper_url: "https://example.org/paper", harness_url: "https://example.org/code",
      homepage_url: "https://example.org/home", citation: "\n@misc{test}\n",
      human_baseline: { score: 0, source_url: "https://example.org/humans" },
      frontier_score: { score: 0.9182, source_url: "https://example.org/frontier", model: "Model", as_of: "2026-09" },
    } };
}
for (const withOverview of [false, true]) {
  test(`full metadata integrates with one Sources and citation; overview=${withOverview}`, async () => {
    const p = page(); p.render(full(withOverview));
    assert.deepEqual(p.fields(), [
      ...(!withOverview ? ["case_count"] : []), "authors", "contributors", "inspect_contributors",
      "license", "license_note", "human_baseline", "frontier_score", "saturation",
    ]);
    const nodes = p.nodes();
    assert.equal(nodes.filter(n => n.className === "board-overview__title" && n.textContent === "Sources").length, 1);
    assert.equal(nodes.filter(n => n.tag === "code").length, 1);
    assert.equal(nodes.find(n => n.tag === "code").textContent, full().provenance.citation);
    assert.equal(nodes.filter(n => n.className === "board-details__scope").length, 1);
    assert.equal(nodes.filter(n => n.attrs["data-benchmark-warning"]).length, 1);
    assert.equal(nodes.find(n => n.attrs["data-overview-kind"] === "links").attrs.open, undefined);
    assert.deepEqual(nodes.filter(n => n.tag === "a").map(n => n.attrs.href), [
      "https://example.org/paper", "https://example.org/code", "https://example.org/home", "https://example.org/data",
      "https://example.org/humans", "https://example.org/frontier",
    ]);
    const button = nodes.find(n => n.tag === "button");
    button.listeners.click.forEach(fn => fn()); await Promise.resolve();
    assert.deepEqual(p.copied, [full().provenance.citation]);
    assert.equal(p.overview.hidden, false); assert.equal(p.citation.hidden, true);
  });
}
test("empty or unusable metadata adds no section or placeholders", () => {
  const p = page();
  for (const b of [null, {}, { provenance: null }, { case_count: 0, saturation: "unknown", provenance: {
    authors: " ", license: {}, license_note: "", contributors: [], inspect_contributors: [null, ""],
    content_warning: "\n", paper_url: "javascript:alert(1)", human_baseline: { score: "0" },
  } }]) {
    p.render(b); assert.equal(p.overview.hidden, true); assert.equal(p.citation.hidden, true);
    assert.deepEqual(p.nodes(), []);
  }
});
test("partial details show independently, without a citation or overview", () => {
  const p = page();
  for (const key of ["authors", "license", "license_note", "contributors", "inspect_contributors"]) {
    p.render({ provenance: { [key]: key.endsWith("contributors") ? ["Alice", "", 42] : "Value" } });
    assert.deepEqual(p.fields(), [key]);
    assert.equal(p.nodes().filter(n => n.tag === "button").length, 0);
  }
  p.render({ provenance: { paper_url: "https://example.org/paper" } });
  assert.deepEqual(p.nodes().filter(n => n.tag === "a").map(n => n.attrs.href), ["https://example.org/paper"]);
});
test("unknown saturation, malformed counts and scores are omitted, zero is retained", () => {
  const p = page();
  for (const value of [null, undefined, "0.5", NaN, Infinity, -0.1, 1.1, true]) {
    p.render({ saturation: "future", case_count: -1, provenance: { human_baseline: { score: value } } });
    assert.deepEqual(p.fields(), []); assert.equal(p.overview.hidden, true);
  }
  for (const count of ["11", 0, -1, 0.5, Infinity, NaN]) {
    p.render({ case_count: count }); assert.deepEqual(p.fields(), []);
  }
  for (const score of [0, 1]) {
    p.render({ provenance: { human_baseline: { score, source_url: "javascript:alert(1)" } } });
    assert.deepEqual(p.fields(), ["human_baseline"]);
    assert.equal(p.nodes().find(n => n.className === "board-details__value").textContent, String(score));
    assert.equal(p.nodes().filter(n => n.tag === "a").length, 0);
  }
});
test("a warning alone is visible without an empty Sources fold", () => {
  const p = page(); p.render({ provenance: { content_warning: "Warning" } });
  assert.equal(p.overview.hidden, false);
  assert.equal(p.nodes().filter(n => n.tag === "details").length, 0);
  assert.equal(p.nodes().find(n => n.attrs["data-benchmark-warning"]).textContent, "Warning");
});
test("revision replacement and clearing cannot retain old values", () => {
  const p = page(); p.render(full(true));
  p.render({ revision: "old", case_count: 7, provenance: { license: "New licence" } });
  assert.deepEqual(p.fields(), ["case_count", "license"]);
  assert.equal(p.nodes().find(n => n.attrs["data-benchmark-field"] === "case_count").children[1].textContent, "7");
  assert.equal(p.nodes().filter(n => n.className === "board-details__scope")[0].textContent, "Current benchmark metadata");
  p.render(null); assert.deepEqual(p.nodes(), []); assert.equal(p.overview.hidden, true);
});
test("unsafe links and supplied markup stay inert; absent score details create no empty labels", () => {
  const p = page(); const literal = '</dd><script>alert(1)</script>';
  p.render({ provenance: { authors: literal, citation: literal, paper_url: "data:text/html,test",
    homepage_url: "https://trusted@example.org", harness_url: "/relative",
    frontier_score: { score: 0.5, model: " ", as_of: "2026-99", source_url: "javascript:alert(1)" } } });
  assert.equal(p.nodes().filter(n => n.tag === "script" || n.tag === "a").length, 0);
  assert.equal(p.nodes().find(n => n.attrs["data-benchmark-field"] === "authors").children[1].textContent, literal);
  assert.equal(p.nodes().filter(n => n.className === "board-details__extra").length, 0);
});

test("a cached logic asset without source support retains citation fallback", () => {
  const older = { ...L }; delete older.sourcesFold;
  const p = page(older); p.render(full());
  assert.equal(p.citation.hidden, false);
  assert.equal(p.nodes().find(n => n.tag === "code").textContent, full().provenance.citation);
});
