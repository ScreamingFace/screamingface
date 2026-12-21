const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function render(entry) {
  const document = { createElement(tag) { return {
    tag, children: [], attrs: {}, textContent: '',
    appendChild(n) { this.children.push(n); return n; },
    setAttribute(k,v) { this.attrs[k] = v; },
  }; }};
  const window = {};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../portal/model-details.js'), 'utf8'), {window, document});
  return window.SFModelDetails.create(entry);
}

test('native disclosure shows full exact routes as text, deduplicated in order', () => {
  const routes = ['provider/<img src=x onerror=alert(1)>', 'other/model', 'provider/<img src=x onerror=alert(1)>'];
  const node = render({candidate_kind:'fusion', declared_models:routes});
  assert.equal(node.tag, 'details');
  assert.equal(node.children[0].tag, 'summary');
  assert.equal(node.children[0].textContent, '2 declared models');
  assert.deepEqual(node.children[1].children.map(n => [n.tag, n.children[0].tag, n.children[0].textContent]),
    [['li','code',routes[0]], ['li','code',routes[1]]]);
  assert.equal(node.children[2].textContent, 'Declared by the submitter; not verified execution.');
  assert.equal(Object.hasOwn(node.attrs, 'open'), false);
});
test('repeated single-model fusion is one distinct model, not a solo model', () => {
  const node = render({candidate_kind:'fusion', declared_models:['provider/model','provider/model']});
  assert.equal(node.children[0].textContent, '1 declared model');
});
test('missing or malformed information is unavailable, never inferred', () => {
  for(const declared_models of [undefined, null, [], {}, [null, 1, ' ']]) {
    const node=render({candidate_kind:'fusion', declared_models, spec_id:'gpt-qwen', ran_with_providers:['openai']});
    assert.equal(node.tag,'span');
    assert.equal(node.textContent,'Models unavailable');
  }
});
test('solo, unknown and external results have no fusion disclosure', () => {
  for(const entry of [{candidate_kind:'model'}, {candidate_kind:'unknown'}, {}, {candidate_kind:'fusion',external:true}]) {
    assert.equal(render({...entry, declared_models:['provider/model']}), null);
  }
});
test('long routes and large lineups remain complete rather than silently truncated', () => {
  const routes=Array.from({length:100}, (_,i)=>'provider/'+('model-'.repeat(30))+i);
  const node=render({candidate_kind:'fusion',declared_models:routes});
  assert.deepEqual(node.children[1].children.map(n=>n.children[0].textContent),routes);
});
test('OpenRouter display cleanup retains publishers, exact hover routes and route counts', () => {
  const routes=['openrouter/openai/gpt-6.1-sol','openai/gpt-6.1-sol','provider/openrouter/model','openrouter/mistralai/ministral-14b-2512'];
  const node=render({candidate_kind:'fusion',declared_models:routes});
  const codes=node.children[1].children.map(n=>n.children[0]);
  assert.deepEqual(codes.map(n=>n.textContent),['openai/gpt-6.1-sol','openai/gpt-6.1-sol','provider/openrouter/model','mistralai/ministral-14b-2512']);
  assert.deepEqual(codes.map(n=>n.attrs.title),routes);
  assert.equal(node.children[0].textContent,'4 declared models');
});
