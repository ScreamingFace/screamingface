const test = require('node:test');
const assert = require('node:assert/strict');
const { clipParts } = require('../../portal/compact-text.js');
for (const limit of [20, 25]) {
  test(`preview boundary and full linked value at ${limit}`, () => {
    const text = 'x'.repeat(limit), href = 'https://example.test/author';
    const exact = [{ text, href }];
    assert.equal(clipParts(exact, limit).truncated, false);
    const parts = [{ text: text + 'y', href }];
    const result = clipParts(parts, limit);
    assert.equal(result.truncated, true);
    assert.equal(result.short.map(p => p.text).join(''), text.slice(0, limit - 1));
    assert.equal(result.short[0].href, href);
    assert.deepEqual(result.full, parts);
    assert.deepEqual(parts, [{ text: text + 'y', href }]);
  });
}
test('one author-list limit spans plain names, separators and linked names', () => {
  const parts = [{text:'a'.repeat(12)}, {text:', '}, {text:'b'.repeat(15),href:'https://example.test/b'}];
  const result = clipParts(parts, 20);
  assert.deepEqual(result.short.map(p => p.text), ['a'.repeat(12), ', ', 'b'.repeat(5)]);
  assert.equal(result.short[2].href, parts[2].href);
  assert.equal(result.short[2].fullLabel, parts[2].text);
});
test('Unicode code points are never cut into surrogate halves', () => {
  const text = '😱'.repeat(26), result = clipParts([{text}],25);
  assert.equal(result.short[0].text, '😱'.repeat(24));
  assert.equal(Array.from(result.short[0].text).length,24);
});

test('truncated author links retain their relationship attributes', () => {
  const part = {text:'author'.repeat(8),href:'https://example.test',rel:'noopener noreferrer nofollow'};
  assert.equal(clipParts([part],20).short[0].rel,part.rel);
});

function disclosureHarness() {
  const fs = require('node:fs'), vm = require('node:vm'), path = require('node:path');
  let focused = null;
  function element(children=[]) {
    const listeners = {};
    return {children,dataset:{},style:{},isConnected:true,open:false,offsetWidth:150,offsetHeight:40,
      contains(n) { return this===n || this.children.some(c=>c.contains(n)); },
      addEventListener(k,f) { (listeners[k] ||= []).push(f); },
      fire(k,e={}) { for(const f of listeners[k] || []) f(e); },
      removeAttribute() {},
      getBoundingClientRect() { return {left:20,top:200,bottom:220,right:180}; },
      focus() { focused=this; },
    };
  }
  const doc=element(),win=element();
  Object.defineProperty(doc,'activeElement',{get:()=>focused});
  Object.assign(win,{innerWidth:390,innerHeight:844,ScorePortal:{ready(){}}});
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../../portal/compact-text.js'),'utf8'),{window:win,document:doc});
  function make() {
    const link=element(),summary=element(),panel=element([link]),details=element([summary,panel]),wrap=element([details]);
    details.querySelector=s=>s==='summary'?summary:panel;
    wrap.querySelector=()=>details;
    const scope={querySelectorAll:()=>[wrap]};
    win.SFCompactText.init(scope);
    return {wrap,summary,panel,details,link,scope};
  }
  return {make,doc,win,api:win.SFCompactText};
}

test('hover disclosure stays open over full content and Escape dismisses it', () => {
  const h=disclosureHarness(),p=h.make();
  p.wrap.fire('pointerenter',{pointerType:'mouse'});
  assert.equal(p.details.open,true);
  p.wrap.fire('pointerleave',{relatedTarget:p.panel});
  assert.equal(p.details.open,true);
  h.doc.fire('keydown',{key:'Escape'});
  assert.equal(p.details.open,false);
});
test('touch pins the disclosure until a second tap or outside press', () => {
  const h=disclosureHarness(),p=h.make(),click={preventDefault(){}};
  p.wrap.fire('pointerenter',{pointerType:'touch'});
  assert.equal(p.details.open,false);
  p.summary.fire('click',click);
  p.wrap.fire('pointerleave',{relatedTarget:null});
  assert.equal(p.details.open,true);
  p.summary.fire('click',click);
  assert.equal(p.details.open,false);
  p.summary.fire('click',click);
  h.doc.fire('pointerdown',{target:h.doc});
  assert.equal(p.details.open,false);
});
test('Escape from a full link restores focus; opening a different name closes the old one', () => {
  const h=disclosureHarness(),a=h.make(),b=h.make();
  a.wrap.fire('focusin');
  a.link.focus();
  h.doc.fire('keydown',{key:'Escape'});
  assert.equal(h.doc.activeElement,a.summary);
  assert.equal(a.details.open,false);
  a.wrap.fire('focusin');
  b.wrap.fire('pointerenter',{pointerType:'mouse'});
  assert.equal(a.details.open,false);
  assert.equal(b.details.open,true);
  h.win.fire('resize');
  assert.equal(b.details.open,false);
});
test('initial HTML can be enhanced twice without duplicate click handlers', () => {
  const h=disclosureHarness(),p=h.make();
  h.api.init(p.scope);
  p.summary.fire('click',{preventDefault(){}});
  assert.equal(p.details.open,true);
});
