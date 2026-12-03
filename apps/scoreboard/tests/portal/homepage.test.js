"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const logic = require("../../portal/leaderboard-logic.js");
function element(tag) {
  return {tag, children:[], attrs:{}, listeners:{}, hidden:false, textContent:"", value:"",
    get firstChild(){return this.children[0] || null;},
    appendChild(n){this.children.push(n);return n;},
    removeChild(n){this.children.splice(this.children.indexOf(n),1);},
    setAttribute(k,v){this.attrs[k]=v;},
    addEventListener(k,f){(this.listeners[k] ||= []).push(f);},
    fire(k){(this.listeners[k] || []).forEach(f=>f());}
  };
}
const sample={benchmarks:[{id:"b",display_name:"Board",best_score:1}],
  best_holders:{b:{spec_id:"<winning fusion>",submitted_by:"alice",score:1}},
  totals:{benchmarks_with_scores:1,submissions:15,authors:3,latest_result:"2026-12-03T14:02:09Z"},
  latest_submissions:[{id:"s",benchmark_id:"b",benchmark_name:"Board",benchmark_revision:"r0",spec_id:"<fusion>",submitted_by:"alice",submitted_at:"2026-12-03T14:02:09Z",score:1,run_cost_usd:null,rank:null,new_best:false}]
};
async function page(data=sample, fail=false, initial=null) {
  const nodes=Object.fromEntries(["status","cards","more","search","scored","count","controls","search-wrap"].map(k=>["benchmark-"+k,element("div")]));
  for(const id of ["homepage-activity","activity-status","activity-totals","activity-recent","activity-rows","total-benchmarks","total-submissions","total-authors","total-latest"])nodes[id]=element("div");
  if (initial !== null) {
    nodes["portal-data"]=element("script");
    nodes["portal-data"].textContent=JSON.stringify(initial);
  }
  const requests=[];
  const context={window:{SFLeaderboardLogic:logic,location:{protocol:"http:",origin:"http://test"}},SFLeaderboardLogic:logic,URL,URLSearchParams,
    document:{readyState:"complete",getElementById:id=>nodes[id]||null,createElement:element,addEventListener(){}},
    fetch:async url=>{requests.push(url);if(fail)throw Error("offline");return {ok:true,text:async()=>JSON.stringify(data)};}};
  for(const file of ["main.js","homepage.js","catalog.js"])vm.runInNewContext(fs.readFileSync(path.join(__dirname,"../../portal",file),"utf8"),context);
  await new Promise(setImmediate);return {nodes,requests,context};
}
test("one homepage request renders totals, rows, card holder and visible search",async()=>{
  const {nodes,requests}=await page();assert.deepEqual(requests,["http://test/v1/homepage"]);
  assert.equal(nodes["total-authors"].textContent,"3");assert.equal(nodes["total-submissions"].textContent,"15");
  assert.equal(nodes["benchmark-search-wrap"].hidden,false);assert.equal(nodes["activity-rows"].children.length,1);
  const cells=nodes["activity-rows"].children[0].children;
  assert.equal(cells[4].textContent,"1.0000");assert.equal(cells[5].textContent,"—");assert.equal(cells[6].textContent,"—");
  assert.equal(cells[2].textContent,"<fusion>");
  const href=new URL(cells[3].children[0].attrs.href,"http://test");assert.equal(href.searchParams.get("id"),"b");assert.equal(href.searchParams.get("revision"),null);assert.equal(cells[3].children[0].textContent,"Board");
  const time=cells[0].children[0];assert.equal(time.attrs.datetime,"2026-12-03T14:02:09Z");assert.equal(time.attrs.title,"2026-12-03 14:02:09 UTC");
  const holder=nodes["benchmark-cards"].children[0].children.at(-1);
  assert.equal(holder.children[0].textContent,"<winning fusion>");assert.equal(holder.children[1].textContent,"by alice");
});
test("zero score and cost are real values; historical record is separate from current rank",async()=>{
  const data=structuredClone(sample);Object.assign(data.latest_submissions[0],{score:0,run_cost_usd:"0.000000",rank:2,new_best:true});
  const {nodes}=await page(data);const cells=nodes["activity-rows"].children[0].children;
  assert.equal(cells[4].textContent,"0.0000");assert.equal(cells[5].textContent,"$0.00");
  assert.equal(cells[6].textContent,"#2");assert.equal(cells[6].children[0].className,"activity-new-best");
});
test("empty and failed activity never display fabricated totals",async()=>{
  const empty=await page({...sample,totals:{benchmarks_with_scores:0,submissions:0,authors:0,latest_result:null},latest_submissions:[]});
  assert.equal(empty.nodes["total-authors"].textContent,"0");assert.equal(empty.nodes["total-latest"].textContent,"—");assert.equal(empty.nodes["activity-recent"].hidden,true);
  assert.equal(empty.nodes["activity-status"].className,"state state-empty");
  const failed=await page(sample,true);assert.equal(failed.nodes["activity-totals"].hidden,true);assert.equal(failed.nodes["activity-recent"].hidden,true);assert.equal(failed.nodes["activity-status"].className,"state state-error");
});

test("reported reproduction cost is displayed as currency", async()=>{
  const data=structuredClone(sample);data.latest_submissions[0].run_cost_usd="0.300000";
  const {nodes}=await page(data);
  assert.equal(nodes["activity-rows"].children[0].children[5].textContent,"$0.30");
});

test("server homepage snapshot renders cards and activity without a second request", async()=>{
  const {nodes,requests,context}=await page(sample,true,{"/v1/homepage":sample});
  assert.deepEqual(requests,[]);
  assert.equal(nodes["benchmark-cards"].hidden,false);
  assert.equal(nodes["benchmark-cards"].children.length,1);
  assert.equal(nodes["total-submissions"].textContent,"15");
  assert.equal(nodes["activity-rows"].children.length,1);
  assert.equal(context.window.ScorePortal.hasInitialData("/v1/homepage"),false);
  assert.equal(nodes["benchmark-cards"].children[0].children.at(-1).children[0].textContent,"<winning fusion>");
});

test("an older summary bootstrap still fetches activity once", async()=>{
  const {requests,nodes}=await page(sample,false,{"/v1/benchmarks/summary":{benchmarks:sample.benchmarks}});
  assert.deepEqual(requests,["http://test/v1/homepage"]);
  assert.equal(nodes["activity-rows"].children.length,1);
});
