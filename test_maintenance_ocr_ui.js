// Isolated DOM/Fetch simulation for the maintenance OCR client. No browser,
// server, actual receipt or user data needed.
"use strict";
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname,"static","maintenance-ocr.js"),"utf8");
const escape = value => String(value).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
class Node {
 constructor(tag) {this.tag=tag;this.children=[];this.listeners={};this.textContent="";this.value="";this.attributes={};this.disabled=false;}
 append(...children){for(const child of children){child.parent=this;this.children.push(child);}}
 before(child){const p=this.parent;child.parent=p;p.children.splice(p.children.indexOf(this),0,child);}
 replaceChildren(...children){this.children=[];this.append(...children);}
 setAttribute(k,v){this.attributes[k]=v;}
 addEventListener(name,fn){this.listeners[name]=fn;}
 async dispatch(name,e={}){if(this.listeners[name])return await this.listeners[name]({target:this,...e});}
 descendants(){return this.children.flatMap(c=>[c,...c.descendants()]);}
 querySelector(sel){
    if(sel==="button[type=\"submit\"]")return this.descendants().find(c=>c.tag==="button"&&c.type==="submit");
    if(sel.startsWith("#"))return this.descendants().find(c=>c.id===sel.slice(1));
    if(sel.startsWith("."))return this.descendants().find(c=>String(c.className).split(" ").includes(sel.slice(1)));
 }
 querySelectorAll(sel){if(sel===".receipt-list button")return this.querySelector(".receipt-list").descendants().filter(c=>c.tag==="button");return [];}
 get outerHTML(){return "<"+this.tag+' class="'+escape(this.className||"")+'"'+(this.href?' href="'+escape(this.href)+'"':"")+">"+escape(this.textContent)+this.children.map(c=>c.outerHTML).join("")+"</"+this.tag+">";}
}
function response(payload,ok=true){return {ok,status:ok?201:400,json:async()=>payload};}
const form=new Node("form"),dialog=new Node("dialog"),grid=new Node("div");
grid.className="form-grid";form.append(grid);dialog.append(form);
for(const id of ["close-maintenance","cancel-maintenance"]){const b=new Node("button");b.id=id;form.append(b);}
const submit=new Node("button");submit.type="submit";form.append(submit);
const fields=Object.fromEntries(["service","date","odometer","cost","details","notes"].map(n=>{const field=new Node("input");field.name=n;return[n,field];}));
form.elements={namedItem:n=>fields[n]};
const requests=[],answers=[];
const window={confirm:()=>true};
const context={console,document:{querySelector:s=>s==="#maintenance-form"?form:s==="#maintenance-dialog"?dialog:null,createElement:t=>new Node(t)},window,fetch:async(url,opts={})=>{
 requests.push([url,opts]);if(opts.method==="DELETE")return response({});
 assert.ok(url.startsWith("/api/maintenance/ocr?name="));
 const answer=answers.shift();assert.ok(answer,"Unexpected request");return await answer;
}};
vm.runInNewContext(source,context);
const picker=form.querySelector("#maintenance-receipt-picker"),ocr=window.maintenanceOCR;
function open(){for(const f of Object.values(fields))f.value="";fields.date.value="2026-12-17";fields.odometer.value="88000";ocr.open();dialog.open=true;}
async function close(){dialog.open=false;await dialog.dispatch("close");}
const file=(name,size=100)=>({name,size,type:"image/jpeg",lastModified:5});
const draft=(id,fields={})=>response({attachment_id:id,filename:"receipt-"+id+".jpg",text:"<untrusted markup>",draft:fields,warnings:["Review the reading."]});
(async()=>{
 open();
 answers.push(draft(1,{service:"Engine oil and filter",date:"2026-01-10",odometer:76543,cost:98.25,details:"Oil and filter"}));
 await picker.dispatch("change",{target:{files:[file("receipt.jpg")]}});
 assert.equal(fields.service.value,"Engine oil and filter");assert.equal(fields.date.value,"2026-01-10");assert.equal(fields.odometer.value,"76543");assert.equal(fields.cost.value,"98.25");
 assert.equal(fields.details.value,"Oil and filter");assert.deepEqual(Array.from(ocr.ids()),[1]);assert.equal(requests.length,1);
 assert.equal(ocr.beginSave(),true);assert.equal(submit.disabled,true);ocr.finishSave(true);await close();assert.equal(requests.length,1,"Committed photo must not be discarded");
 open();
 fields.service.value="Brakes";await form.dispatch("input",{target:fields.service});
 answers.push(draft(2,{service:"Oil change",date:"2026-02-15",details:"Oil"}),draft(3,{service:"Brakes",date:"2026-02-20",cost:110,details:"Brake fluid"}));
 await picker.dispatch("change",{target:{files:[file("page1.jpg"),file("page2.jpg")]}});
 assert.equal(fields.service.value,"Brakes");assert.equal(fields.date.value,"2026-02-15");assert.equal(fields.odometer.value,"","Missing mileage must not use profile default");assert.equal(fields.details.value,"Oil\nBrake fluid");assert.equal(fields.cost.value,"110");
 assert.deepEqual(Array.from(ocr.ids()),[2,3]);await close();
 assert.ok(requests.some(([u,o])=>u.endsWith("/2")&&o.method==="DELETE"));
 assert.ok(requests.some(([u,o])=>u.endsWith("/3")&&o.method==="DELETE"));
 open();
 let release;answers.push(new Promise(resolve=>release=resolve));const pending=picker.dispatch("change",{target:{files:[file("late.jpg")]}});
 assert.equal(submit.disabled,true);await close();open();release(draft(4,{service:"stale"}));await pending;
 assert.equal(fields.service.value,"");assert.deepEqual(Array.from(ocr.ids()),[]);
 assert.ok(requests.some(([u,o])=>u.endsWith("/4")&&o.method==="DELETE"));
 const before=requests.length;await picker.dispatch("change",{target:{files:[file("oversize.jpg",16*1024*1024),{name:"bad.pdf",type:"application/pdf",size:100}]}});assert.equal(requests.length,before);
 const history=window.maintenanceReceiptLinks({attachments:[{id:5,filename:"<img src=x onerror=alert(1)>"}]});
 assert.ok(history.includes("/api/maintenance/attachments/5"));assert.ok(history.includes("&lt;img"));assert.ok(!history.includes("<img src"));
 console.log("Maintenance receipt UI simulation passed: auto-fill, review, save, multiple images, cancel cleanup, stale-response cleanup, size/type checks, escaped history links.");
})().catch(err=>{console.error(err);process.exitCode=1;});
