"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");

function node(tag, value = "") {
  return {
    tagName: tag.toUpperCase(), nodeType: tag === "#text" ? 3 : 1,
    children: [], attrs: {}, className: "", dataset: {}, value,
    get childNodes() { return this.children; },
    get textContent() { return this.value + this.children.map(n => n.textContent).join(""); },
    set textContent(v) {
      this.value = this.nodeType === 3 ? String(v) : "";
      this.children = this.nodeType === 3 || v === "" ? [] : [node("#text", String(v))];
    },
    appendChild(n) { this.children.push(n); return n; },
    setAttribute(k,v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k] || null; },
    removeAttribute(k) { delete this.attrs[k]; },
    querySelector() { return null; },
    addEventListener() {},
  };
}
function walk(n) { return [n, ...n.children.flatMap(walk)]; }
function load(compact = true) {
  const document = { readyState: "loading", addEventListener() {}, createElement: node,
    createTextNode: s => node("#text", s) };
  const window = { location: {href: "https://board.test/"} };
  const context = {window,document,URL};
  for (const file of ["main.js", ...(compact ? ["compact-text.js"] : [])]) {
    vm.runInNewContext(fs.readFileSync(path.join(__dirname,"../../portal",file),"utf8"),context);
  }
  return window.ScorePortal;
}
for (const kind of ["model","fusion","unknown",undefined,"future-kind"]) {
  test(`credit preserves names and safe links without inferring a role for ${kind}`, () => {
    const p = load(), entry = {candidate_kind:kind,authors:["alice","bob"],authors_metadata:{alice:{full_name:"Alice",website:"https://alice.example/"}}};
    const before = JSON.stringify(entry), rendered = p.formatCredit(entry);
    const role=walk(rendered).find(n=>n.className==="credit-role");
    assert.equal(role,undefined);
    assert.equal(rendered.textContent,"Alice, bob");
    const link = walk(rendered).find(n=>n.tagName==="A");
    assert.equal(link.attrs.href,"https://alice.example/");
    assert.equal(link.attrs.rel,"noopener noreferrer nofollow");
    assert.equal(JSON.stringify(entry),before);
  });
}
for (const authors of [[],null,undefined]) {
  test(`empty credit has no role ${JSON.stringify(authors)}`, () => {
    const rendered = load().formatCredit({candidate_kind:"model",authors});
    assert.equal(rendered.textContent,"—");
    assert.equal(walk(rendered).some(n=>n.className==="credit-role"),false);
  });
}
test("full names remain accessible and linked outside the visible name budget", () => {
  const name="Long contributor name with <markup> & research";
  const rendered=load().formatCredit({candidate_kind:"model",authors:[name],authors_metadata:{[name]:{website:"https://example.test/"}}});
  const details=walk(rendered).find(n=>n.tagName==="DETAILS");
  assert.ok(details);
  assert.equal(walk(rendered).some(n=>n.className==="credit-role"),false);
  assert.equal(details.children[0].attrs["aria-label"],"Show full credit list");
  const link=walk(details).find(n=>n.tagName==="A");
  assert.equal(link.textContent,name);
  assert.equal(link.attrs.href,"https://example.test/");
});
test("unavailable compact enhancement and unsafe URLs retain plain full credit", () => {
  const name="a very long evaluator name";
  const rendered=load(false).formatCredit({candidate_kind:"model",authors:[name],authors_metadata:{[name]:{website:"javascript:alert(1)"}}});
  assert.equal(rendered.textContent,name);
  assert.equal(walk(rendered).some(n=>n.tagName==="A"),false);
});

test("explicit credit is not replaced by the submitter or labelled as evaluation", () => {
  const rendered=load().formatCredit({candidate_kind:"model",submitted_by:"bob",authors:["alice"]});
  assert.equal(rendered.textContent,"alice");
  assert.equal(rendered.tagName,"SPAN");
  assert.equal(walk(rendered).some(n=>n.className==="credit-role"),false);
});
