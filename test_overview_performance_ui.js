"use strict";
const assert=require("node:assert/strict"),vm=require("node:vm"),fs=require("node:fs"),path=require("node:path");
const nodes=new Map(),requests=[],timers=[];
function node(key){if(!nodes.has(key))nodes.set(key,{innerHTML:"",textContent:"",isConnected:true,querySelector:()=>null,addEventListener(){},setAttribute(k,v){this[k]=v;}});return nodes.get(key);}
let resolveHealth;
const overview={vehicle:{name:"Test Audi",odometer:50001},stats:{sessions:15,samples:190256},latest:[],findings:null,maintenance:[],due:[],sync:{}};
const ctx=vm.createContext({document:{querySelector:node,querySelectorAll:()=>[],addEventListener(){}},window:{addEventListener(){},scrollTo(){}},location:{hash:""},fetch:async p=>{requests.push(p);return {ok:true,text:async()=>JSON.stringify(p==="/api/health"?await new Promise(r=>resolveHealth=r):p.startsWith("/api/overview")?overview:{})};},requestAnimationFrame:f=>timers.push(f),setTimeout:f=>timers.push(f),setInterval(){},console});
const tick=()=>new Promise(r=>setImmediate(r));
(async()=>{
 vm.runInContext(fs.readFileSync(path.join(__dirname,"static/app.js"),"utf8"),ctx);
 await tick();await tick();
 assert.equal(requests.filter(p=>p.startsWith("/api/overview")).length,1);
 assert(requests.includes("/api/overview?include_findings=0"));
 assert(!requests.includes("/api/health"));
 assert([...nodes.values()].some(n=>n.innerHTML.includes("Checking diagnostic findings")&&n.innerHTML.includes("Test Audi")));
 while(timers.length)timers.shift()();
 await tick();assert(requests.includes("/api/health"));
 resolveHealth({findings:[{title:"Review rail pressure",detail:"Test data",severity:"review"}]});
 await tick();await tick();
 const target=node("#overview-findings");
 assert(target.innerHTML.includes("Review rail pressure"));
 assert.equal(target["aria-busy"],"false");
 const next=vm.runInContext('loadOverviewFindings(document.querySelector("#overview-findings"))',ctx);
 await tick();resolveHealth({});await next;
 assert(target.innerHTML.includes("Diagnostic findings unavailable"));
 assert(!target.innerHTML.includes("No findings to display"));
 console.log("PASS: one fast startup request; primary content precedes health; findings and error states render.");
})().catch(e=>{console.error(e);process.exitCode=1;});
