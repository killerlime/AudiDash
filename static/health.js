"use strict";
/* Read-only diagnostic and usage screens. All observations and status decisions
   come from the API; presentation never interprets unavailable signals as zero. */
(() => {
 const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
 const obj=v=>v!==null&&typeof v==="object"&&!Array.isArray(v)?v:{};
 const list=v=>Array.isArray(v)?v:[];
 const has=v=>v!==null&&v!==undefined&&v!=="";
 const num=v=>typeof v==="number"&&Number.isFinite(v)?v:null;
 const fmt=(v,d=2)=>new Intl.NumberFormat("en-US",{maximumFractionDigits:d}).format(v);
 const readable=s=>String(s??"").replace(/[_-]+/g," ").replace(/^./,c=>c.toUpperCase());
 const text=v=>typeof v==="string"?v:typeof v==="number"&&Number.isFinite(v)?String(v):typeof v==="boolean"?v?"Yes":"No":"";
 const strings=v=>(Array.isArray(v)?v:has(v)?[v]:[]).map(text).filter(Boolean);
 function date(v){
  if(!has(v))return "";
  const raw=String(v);
  if(/^\d{4}-\d{2}-\d{2}$/.test(raw)){
   const [y,m,d]=raw.split("-").map(Number);const a=new Date(y,m-1,d);
   if(!Number.isNaN(+a))return a.toLocaleDateString("en-US",{month:"short",day:"numeric",year:"numeric"});
  }
  const a=new Date(raw);
  return Number.isNaN(+a)?raw:a.toLocaleString("en-US",{month:"short",day:"numeric",year:"numeric",hour:"numeric",minute:"2-digit"});
 }
 function time(v){
  if(num(v)===null||v<0)return "Not available";
  let s=Math.round(v),h=Math.floor(s/3600),m=Math.floor((s%3600)/60);
  return [h?h+"h":"",m?m+"m":"",s%60||!h&&!m?(s%60)+"s":""].filter(Boolean).join(" ");
 }
 function metric(v,unit="",d=2){
  if(num(v)!==null)return fmt(v,d)+(unit?" "+unit:"");
  return has(v)&&typeof v==="string"?v+(unit?" "+unit:""):"Not available";
 }
 function status(s,custom){
  const raw=String(s??"").toLowerCase();
  let klass="",label=readable(raw||"Unavailable");
  if(raw==="observed"){label="Observed";}
  else if(raw==="review"||raw==="warning"||raw==="warn"||raw==="limited"||raw==="due"||raw==="soon"){klass="ga-review";label="Review";}
  else if(/^(attention|critical|error|bad|overdue)$/.test(raw)){klass="ga-bad";label=readable(raw);}
  else if(/^(ok|ready|current|logged|available|completed|complete)$/.test(raw)){klass="ga-good";}
  else if(raw==="insufficient"){label="Insufficient evidence";}
  else if(raw==="not_applicable"){label="Not applicable";}
  else if(raw==="collecting"){label="Collecting baseline";}
  else if(raw==="info"){label="Information";}
  return {klass,label:custom||label};
 }
 function badge(s,custom){
  const p=status(s,custom);return `<span class="ga-pill ${p.klass}">${esc(p.label)}</span>`;
 }
 function heading(title,sub="",action=""){
  return `<div class="section-head"><div><h2>${esc(title)}</h2>${sub?`<p>${esc(sub)}</p>`:""}</div>${action}</div>`;
 }
 function hero(title,sub,action){
  return `<header class="ga-hero"><div><h1>${esc(title)}</h1><p>${esc(sub)}</p></div>${action||""}</header>`;
 }
 function empty(title,detail){
  return `<div class="ga-empty"><strong>${esc(title)}</strong><p>${esc(detail)}</p></div>`;
 }
 function note(title,content){
  const vals=strings(content);
  if(!vals.length&&!title)return "";
  return `<aside class="ga-notes">${title?`<strong>${esc(title)}</strong>`:""}${vals.map(x=>`<p>${esc(x)}</p>`).join("")}</aside>`;
 }
 function stats(label,value,detail="",kind="",unit="",digits=0){
  const raw=has(value)?(num(value)!==null?fmt(value,digits):text(value)):"Not available";
  const missing=!has(value)||!raw;
  return `<article class="ga-stat ${kind}${missing?" ga-mini-missing":""}"><small>${esc(label)}</small><strong class="${missing?"ga-value-missing":""}">${esc(missing?"Not available":raw)}${unit&&!missing?` <span class="ga-unit">${esc(unit)}</span>`:""}</strong>${detail?`<span class="ga-caption">${esc(detail)}</span>`:""}</article>`;
 }
 function pairs(items){
  const rows=items.filter(([k,v])=>has(k)&&has(v));
  return rows.length?`<dl class="ga-pairs">${rows.map(([k,v])=>`<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>`:"";
 }
 function chart(id,keys,label="View recorded trends"){
  if(!has(id)||!(typeof id==="string"||num(id)!==null))return "";
  const k=[...new Set(list(keys).filter(x=>typeof x==="string"&&x.length>0&&!x.includes(",")))].slice(0,6);
  return `<button type="button" class="btn small ga-chart-button" data-action="tuning-session" data-id="${esc(id)}"${k.length?` data-keys="${esc(k.join(","))}"`:""}>${esc(label)}</button>`;
 }
 function sourceKeys(keys){
  const out=list(keys).filter(x=>typeof x==="string");
  return out.length?`<div class="ga-source-keys" title="Car Scanner source keys">${esc(out.join(" · "))}</div>`:"";
 }
 function baselineHTML(input){
  const b=obj(input);
  if(!has(b.status))return "";
  const lab=b.status==="ready"?"Historical baseline":b.status==="collecting"?"Baseline collecting":"Baseline not applicable";
  const details=[];
  if(num(b.prior_sessions)!==null)details.push(["Eligible prior recordings",fmt(b.prior_sessions,0)]);
  if(num(b.prior_days)!==null)details.push(["Prior recorded days",fmt(b.prior_days,0)]);
  if(has(b.reference))details.push(["Historical median",metric(b.reference,b.unit)]);
  if(has(b.spread))details.push(["Median absolute deviation",metric(b.spread,b.unit)]);
  if(has(b.context))details.push(["Operating context",text(b.context)]);
  return `<div class="ga-notes"><strong>${esc(lab)}</strong>${pairs(details)}${b.detail?`<p>${esc(b.detail)}</p>`:""}</div>`;
 }
 function checkCard(c){
  const latest=obj(c.latest),p=status(c.status),items=[];
  if(num(c.eligible_sessions)!==null)items.push(["Eligible recordings",fmt(c.eligible_sessions,0)]);
  if(num(c.eligible_samples)!==null)items.push(["Eligible samples",fmt(c.eligible_samples,0)]);
  if(has(latest.value))items.push([latest.label||"Latest observation",metric(latest.value,latest.unit)]);
  if(num(latest.samples)!==null)items.push(["Latest sample count",fmt(latest.samples,0)]);
  const when=[text(latest.session_name),date(latest.started_at)].filter(Boolean).join(" · ");
  return `<article class="card ga-check ${p.klass}"><div class="ga-check-head"><h3>${esc(c.title||readable(c.key)||"Recorded signal")}</h3>${badge(c.status)}</div>${c.detail?`<p>${esc(c.detail)}</p>`:""}${pairs(items)}${when?`<p class="ga-caption">${esc(when)}</p>`:""}${baselineHTML(c.baseline)}${sourceKeys(c.source_keys)}${chart(latest.session_id,c.source_keys)}</article>`;
 }
 function eventRow(e){
  const p=status(e.severity);
  const clock=date(e.recorded_at||e.started_at),seek=num(e.elapsed_s)!==null&&e.elapsed_s>=0?time(e.elapsed_s)+" from start":"";
  const meta=[clock,text(e.session_name),seek].filter(Boolean).join(" · ");
  const items=[];
  if(has(e.value))items.push(["Reported value",metric(e.value,e.unit)]);
  if(num(e.duration_s)!==null)items.push(["Observed duration",time(e.duration_s)]);
  if(num(e.samples)!==null)items.push(["Eligible samples",fmt(e.samples,0)]);
  if(has(e.confidence))items.push(["Evidence",readable(e.confidence)]);
  return `<li class="ga-event ${p.klass}"><span class="ga-event-marker" aria-hidden="true"><i></i></span><article class="ga-event-content"><div class="ga-item-head"><h3>${esc(e.title||"Recorded event")}</h3>${badge(e.severity)}</div>${meta?`<small class="ga-caption">${esc(meta)}</small>`:""}${e.detail?`<p>${esc(e.detail)}</p>`:""}${pairs(items)}${sourceKeys(e.source_keys)}${chart(e.session_id,e.source_keys)}</article></li>`;
 }
 function eventRows(events,filter){
  const visible=events.filter(e=>filter==="all"||String(e.severity)===filter);
  return visible.length?`<ol class="ga-timeline">${visible.map(eventRow).join("")}</ol>`:empty(filter==="all"?"No recorded events":"No matching events",filter==="all"?"No event met the screening criteria in the eligible log portions. Missing signals or incomplete operating conditions can prevent a finding.":"Select another event type to see the rest of the available timeline.");
 }
 function legacyHTML(data,events){
  const d=obj(data);
  const known=new Set(events.map(e=>String(e.session_id)+"::"+String(e.title)));
  const findings=list(d.findings).filter(f=>f&&typeof f==="object"&&!known.has(String(f.session_id)+"::"+String(f.title)));
  const q=obj(d.quality),m=Object.entries(obj(q.signals)).filter(([k,v])=>v&&typeof v==="object").slice(0,50);
  if(!findings.length&&!m.length)return "";
  return `<details class="ga-details"><summary>Additional diagnostic summaries and signal sampling</summary><div>${findings.length?`<ol class="ga-timeline">${findings.map(eventRow).join("")}</ol>`:""}${m.length?`<div class="ga-data-table"><table class="data-table"><thead><tr><th>Latest signal</th><th>Samples</th><th>Median gap</th><th>Approx. Hz</th></tr></thead><tbody>${m.map(([k,v])=>`<tr><td>${esc(readable(k))}</td><td>${esc(metric(v.samples,"",0))}</td><td>${esc(metric(v.median_gap_s,"s",3))}</td><td>${esc(metric(v.approx_hz,"",2))}</td></tr>`).join("")}</tbody></table></div>`:""}</div></details>`;
 }
 function render(host,data){
  const d=obj(data),s=obj(d.scope),c=obj(d.coverage),checks=list(d.checks).filter(x=>x&&typeof x==="object"),events=list(d.events).filter(x=>x&&typeof x==="object");
  const grouped=new Map();checks.forEach(x=>{const cat=x.category||"Other checks";if(!grouped.has(cat))grouped.set(cat,[]);grouped.get(cat).push(x);});
  const scope=[num(s.total_sessions)!==null?`${fmt(s.total_sessions,0)} total recordings`:"",num(s.completed_sessions)!==null?`${fmt(s.completed_sessions,0)} completed`:"",num(s.skipped_sessions)!==null?`${fmt(s.skipped_sessions,0)} skipped`:"",num(s.session_limit)!==null?`Analysis window: up to ${fmt(s.session_limit,0)} recordings.`:""].filter(Boolean).join(" · ");
  const coverageDetail=num(c.checks_total)!==null?`${fmt(c.checks_total,0)} configured checks`:"";
  host.innerHTML=`<div class="garage-analysis">${hero("Health & events","Review telemetry-supported observations, historical baselines and noteworthy events. Not a fault diagnosis or a general health clearance.",'<a class="btn" href="#sessions">Review logs</a>')}
    <div class="ga-evidence-grid">${stats("Analyzed recordings",s.analyzed_sessions,scope)}${stats("Checks observed",c.checks_observed,coverageDetail)}${stats("Checks for review",c.checks_review,"Screening findings, not fault diagnoses","ga-review")}${stats("Insufficient evidence",c.checks_insufficient,"Not enough valid telemetry for a check")}${stats("Baselines ready",c.baseline_ready,"Eligible prior-session context available")}</div>
    ${note("Coverage, not a health score","Observed indicates that a check had eligible data, not that a component is healthy. A finding indicates recorded behavior to investigate, not a diagnosed failure. An unobserved check does not count as a pass.")}
    ${heading("Event timeline","Qualified events in the analyzed recordings. Review the relevant original signals.")}
    <section class="card"><div class="card-body"><div class="ga-filterbar"><small id="ga-event-count">${fmt(events.length,0)} event${events.length===1?"":"s"}</small><label>Event type <select id="ga-event-filter"><option value="all">All events</option><option value="review">Review</option><option value="info">Information</option></select></label></div><div id="ga-event-list">${eventRows(events,"all")}</div></div></section>
    ${heading("Monitoring by system","Review eligible telemetry and historical context, where supported.")}
    ${grouped.size?[...grouped.entries()].map(([category,rows])=>`<section class="ga-system"><h3 style="margin-bottom:10px">${esc(category)}</h3><div class="ga-checks">${rows.map(checkCard).join("")}</div></section>`).join(""):empty("No health checks available","Import a compatible recording to populate monitoring coverage.")}
    ${legacyHTML(d.basic,events)}${note("Analysis notes",d.notes)}
  </div>`;
  const filter=host.querySelector?.("#ga-event-filter");
  if(filter)filter.addEventListener("change",()=>{
   const val=filter.value,count=events.filter(e=>val==="all"||String(e.severity)===val).length;
   const target=host.querySelector("#ga-event-list"),counter=host.querySelector("#ga-event-count");
   if(target)target.innerHTML=eventRows(events,val);
   if(counter)counter.textContent=`${fmt(count,0)} of ${fmt(events.length,0)} events`;
  });
 }
 const tripSpecs={
  distance_mi:{label:"Captured distance",unit:"mi",digits:2},recorded_s:{label:"Recording duration",time:true},
  engine_on_s:{label:"Observed engine-on",time:true},idle_s:{label:"Observed idle",time:true},
  boost_s:{label:"Positive boost",time:true},cold_starts:{label:"Observed cold starts",digits:0},
  fuel_gal:{label:"Captured fuel use",unit:"gal",digits:2},fuel_economy_mpg:{label:"Captured fuel economy",unit:"mpg",digits:2},
  max_coolant_f:{label:"Max coolant",unit:"°F",digits:1},max_oil_f:{label:"Max engine oil",unit:"°F",digits:1},
  max_iat_f:{label:"Max intake air",unit:"°F",digits:1},max_atf_f:{label:"Max ATF",unit:"°F",digits:1}
 };
 const primaryTrip=["distance_mi","recorded_s","engine_on_s","idle_s","boost_s","cold_starts","fuel_gal","fuel_economy_mpg"];
 function tripValue(key,value){
  const spec=tripSpecs[key]||{};
  return spec.time?time(value):metric(value,spec.unit||"",spec.digits??2);
 }
 function tripStat(key,value,count,coverage,total){
  const spec=tripSpecs[key];if(!spec)return "";
  let detail=[];
  if(num(count)!==null)detail.push(`${fmt(count,0)} of ${num(total)!==null?fmt(total,0):"?"} recordings`);
  if(num(coverage)!==null)detail.push(time(coverage)+" eligible coverage");
  return stats(spec.label,value==null?null:spec.time?time(value):value,detail.join(" · "),"",spec.time?"":spec.unit||"",spec.digits??2);
 }
 function tripCard(s){
  const m=obj(s.metrics),cov=obj(s.coverage_s);
  const keys=Object.keys(tripSpecs).filter(k=>has(m[k])||["distance_mi","engine_on_s","idle_s","boost_s"].includes(k));
  const when=date(s.started_at),names=[when,num(s.duration_s)!==null?time(s.duration_s)+" session span":"",text(s.context)].filter(Boolean).join(" · ");
  return `<article class="card ga-trip"><div class="ga-item-head"><h3>${esc(s.name||"Recorded session")}</h3>${badge(s.status)}</div><p class="ga-caption">${esc(names)}</p><div class="ga-evidence-grid">${keys.map(k=>tripStat(k,m[k],null,cov[k],null)).join("")}</div>${note("",s.notes)}${chart(s.id,s.chart_keys)}</article>`;
 }
 function periodsTable(rows){
  if(!rows.length)return empty("No period totals available","There are no dated recording summaries for this period grouping.");
  const keys=primaryTrip.filter(k=>rows.some(r=>has(obj(r.metrics)[k])));
  const cols=keys.length?keys:["distance_mi","engine_on_s","idle_s"];
  return `<div class="ga-data-table"><table class="data-table"><thead><tr><th scope="col">Period</th><th scope="col">Logs</th>${cols.map(k=>`<th scope="col">${esc(tripSpecs[k].label)}</th>`).join("")}</tr></thead><tbody>${rows.map(r=>`<tr><th scope="row">${esc(r.period||"Undated")}</th><td class="ga-nowrap">${esc(metric(r.recordings,"",0))}</td>${cols.map(k=>`<td class="ga-nowrap">${esc(tripValue(k,obj(r.metrics)[k]))}${num(obj(r.counts)[k])!==null?`<span class="sub">${fmt(obj(r.counts)[k],0)} log${obj(r.counts)[k]===1?"":"s"}</span>`:""}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
 }
 function usageCard(u){
  return `<article class="card ga-usage"><div class="ga-item-head"><h3>${esc(u.title||"Maintenance consideration")}</h3>${u.status?badge(u.status):""}</div><p>${esc(u.detail||"")}</p>${chart(u.session_id,u.chart_keys)}</article>`;
 }
 function question(q){
  const answers=strings(q.answer);
  return `<details class="ga-details"><summary>${esc(q.question||"Diagnostic question")}</summary><div>${answers.length?answers.map(a=>`<p>${esc(a)}</p>`).join(""):"<p>There is not enough qualified telemetry to answer this question.</p>"}${chart(q.session_id,q.chart_keys)}</div></details>`;
 }
 function renderInsights(host,data){
  const d=obj(data),s=obj(d.summary),m=obj(s.metrics),counts=obj(s.counts),cover=obj(s.coverage_s),periods=obj(d.periods);
  const logs=list(d.sessions).filter(x=>x&&typeof x==="object"),maint=list(d.maintenance).filter(x=>x&&typeof x==="object"),questions=list(d.questions).filter(x=>x&&typeof x==="object");
  const range=num(d.total)!==null&&num(s.recordings)!==null?`${fmt(s.recordings,0)} recordings in this analysis window · ${fmt(d.total,0)} stored recordings`:"Recording window only";
  const essentials=["distance_mi","recorded_s","engine_on_s","idle_s","boost_s","cold_starts","fuel_gal"];
  if(has(m.fuel_economy_mpg))essentials.push("fuel_economy_mpg");
  const extra=["max_coolant_f","max_oil_f","max_iat_f","max_atf_f"];
  host.innerHTML=`<div class="garage-analysis">${hero("Trips & insights","Explore captured driving and engine activity, usage-based maintenance considerations, and local diagnostic answers.",'<a class="btn" href="#maintenance">Service history</a>')}
    ${heading("Captured activity",range)}<div class="ga-evidence-grid">${stats("Recordings included",s.recordings,range)}${essentials.map(k=>tripStat(k,m[k],counts[k],cover[k],s.recordings)).join("")}</div>
    ${note("Partial recordings only","These totals cover eligible portions of imported recordings, not every mile, fill-up, or engine-running interval. Missing or unqualified signals stay unavailable. Captures that overlap in time can overlap in totals.")}
    ${heading("Temperature observations","Maximum eligible temperatures in the analyzed recording window.")}<div class="ga-evidence-grid">${extra.map(k=>tripStat(k,m[k],counts[k],cover[k],s.recordings)).join("")}</div>
    ${heading("Activity by period","Summaries from dated recordings within the analysis window.")}<section class="card"><div class="card-body"><div class="ga-filterbar"><label>Group by <select id="ga-period"><option value="daily">Day</option><option value="weekly">Week</option><option value="monthly">Month</option><option value="annual">Year</option></select></label></div><div id="ga-period-table">${periodsTable(list(periods.daily))}</div></div></section>
    ${heading("Garage diagnostic Q&A","Select a question to see a deterministic answer generated from available telemetry. It is not an external AI diagnosis.")}
    ${questions.length?`<div class="ga-answer-list">${questions.map(question).join("")}</div>`:empty("No answers available","The garage provides evidence-based answers once eligible signals are analyzed.")}
    ${heading("Usage-based maintenance considerations","Supplementary observations, not Audi factory service intervals.",'<a href="#maintenance" class="btn small">Maintenance</a>')}
    ${maint.length?`<div class="ga-usage-grid">${maint.map(usageCard).join("")}</div>`:empty("No supplemental considerations","Existing factory interval reminders remain on the Maintenance page.")}
    ${heading("Recording summaries","Inspect recorded portions and open their original signals.",'<a href="#sessions" class="btn small">All logs</a>')}
    ${logs.length?`<div class="ga-trip-grid">${logs.map(tripCard).join("")}</div>`:empty("No recorded trip data","Import a recording with valid, labeled signals to populate the trip breakdown.")}
    ${note("Usage analysis notes",d.notes)}</div>`;
  const select=host.querySelector?.("#ga-period");
  if(select)select.addEventListener("change",()=>{
   const target=host.querySelector("#ga-period-table");
   if(target)target.innerHTML=periodsTable(list(periods[select.value]));
  });
 }
 window.SQ5Health={render,renderInsights};
})();
