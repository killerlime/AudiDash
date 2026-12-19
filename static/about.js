"use strict";
/* Read-only local dossier. URLs are displayed as ordinary links; this module
 * does not submit the VIN to remote sites or silently refresh source data. */
(() => {
 const safeText = v => String(v ?? "").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
 const array = x => Array.isArray(x) ? x : [];
 const record = x => x !== null && typeof x === "object" && !Array.isArray(x);
 const found = x => x !== null && x !== undefined && x !== "";
 const display = x => Array.isArray(x) ? x.map(display).filter(Boolean).join(", ") : record(x) ? Object.entries(x).map(([k,v])=>`${k}: ${display(v)}`).join("; ") : x === true ? "Yes" : x===false ? "No" : String(x??"");
 function dateText(v){
  if(!found(v))return "";
  const m=String(v).match(/^(\d{4})-(\d\d)-(\d\d)(?:$|T)/);
  if(m){const dt=new Date(+m[1],+m[2]-1,+m[3]);if(!isNaN(dt))return dt.toLocaleDateString("en-US",{year:"numeric",month:"short",day:"numeric"});}
  return String(v);
 }
 function safeURL(v){
  try{const u=new URL(String(v));return u.protocol==="https:"&&!u.username&&!u.password?u.href:null;}catch{return null;}
 }
 const externalIcon='<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13 5h6v6m0-6-9 9"/><path d="M19 13v6H5V5h6"/></svg>';
 function externalLink(url,label){const href=safeURL(url);return href?`<a class="about-source-link" href="${safeText(href)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">${safeText(label||"View source")}${externalIcon}</a>`:"";}
 function scopeType(raw){
  const s=String(raw||"").trim().toLowerCase().replace(/_/g,"-");
  if(/not.?vin|non.?vin|model|generic|general|year\/make/.test(s))return "model";
  if(/owner|local|user.report|garage|self.report|vehicle.log/.test(s))return "owner";
  if(/\bvin\b|vin-specific|exact vehicle|vehicle-specific/.test(s))return "vin";
  return "unknown";
 }
 function scopeBadge(scope){
  if(!scope)return "";
  const kind=scopeType(scope);let text=String(scope).replace(/[_]/g," ");
  if(/^(vin|vin.specific|exact vin|vehicle-specific)$/i.test(text)) text="VIN-specific";
  else if(/^(model|model.level|model.specific)$/i.test(text)) text="Model-level";
  else if(/^(local|owner|owner.reported)$/i.test(text))text="Local / owner";
  return `<span class="about-chip ${kind}">${safeText(text)}</span>`;
 }
 function fieldCase(k){return String(k).replace(/[_-]/g," ").replace(/^./,x=>x.toUpperCase());}
 function lookupSource(value,sources){
  if(record(value))return value;
  return sources.find(s=>String(s.id??"")===String(value??"")||String(s.name??"")===String(value??"")||String(s.url??"")===String(value??""))||null;
 }
 function evidence(item,sources){
  const src=lookupSource(item.source,sources),name=src?.name||(!record(item.source)&&item.source)||item.source_name;
  const url=src?.url||item.url;
  const link=externalLink(url, name||"View source");
  return `<div class="about-evidence">${scopeBadge(item.scope||src?.scope)}${link|| (name?`<span>${safeText(name)}</span>`:"")}</div>`;
 }
 function factsFrom(data){
  const direct=array(data.facts).filter(f=>record(f)&&found(f.label)&&found(f.value)).map(f=>({...f}));
  // The factual array is canonical because it can carry source/scope per field.
  // Support future sparse files' vehicle/build objects without duplicate facts.
  const keys=new Set(direct.map(f=>String(f.label).toLowerCase().replace(/[^a-z0-9]/g,"")));
  [["Vehicle identity",data.vehicle],["Factory build",data.build]].forEach(([group,fields])=>{
   if(!record(fields))return;
   Object.entries(fields).forEach(([label,value])=>{
    if(!found(value))return;
    const wanted=String(label).toLowerCase().replace(/[^a-z0-9]/g,"");
    if(keys.has(wanted)||wanted==="vin")return;
    const detail=record(value)&&found(value.value)?value:{value};
    direct.push({label:fieldCase(label),group,...detail});keys.add(wanted);
   });
  });
  return direct;
 }
 function factCards(facts,sources){
  if(!facts.length)return '<div class="card card-pad"><p class="about-empty">No public build details have been added yet.</p></div>';
  const groups=new Map();for(const fact of facts){let name=String(fact.group||"Other specifications");if(!groups.has(name))groups.set(name,[]);groups.get(name).push(fact);}
  return `<div class="about-sections">${[...groups.entries()].map(([group,list])=>`<section class="card about-build-card"><div class="card-head"><h2>${safeText(group)}</h2><small>${list.length} ${list.length===1?"field":"fields"}</small></div><div class="card-body"><dl class="about-facts">${list.map(f=>`<div class="about-fact"><dt>${safeText(f.label)}</dt><dd><span>${safeText(display(f.value))}</span>${evidence(f,sources)}${f.notes||f.note?`<small class="about-fact-note">${safeText(display(f.notes||f.note))}</small>`:""}</dd></div>`).join("")}</dl></div></section>`).join("")}</div>`;
 }
 function findValue(facts,keys){
  for(const label of keys){const f=facts.find(x=>String(x.label).trim().toLowerCase()===label);if(f&&found(f.value))return display(f.value);}
  return "";
 }
 function finding(item,sources){
  const status=display(item.status),day=dateText(item.date||item.checked_at),number=display(item.number||item.campaign_number||item.id);
  const type=scopeType(item.scope||lookupSource(item.source,sources)?.scope);
  const title=display(item.title||item.name||item.label||"Record");
  const summary=display(item.summary||item.detail||item.description||item.notes||"");
  return `<article class="about-finding"><div class="about-finding-top">${scopeBadge(item.scope||lookupSource(item.source,sources)?.scope)}${day?`<time class="about-finding-label">${safeText(day)}</time>`:""}</div><h3>${safeText(title)}</h3>${number?`<div class="about-finding-label">${safeText(number)}</div>`:""}${status?`<div class="about-finding-label"><strong>Status:</strong> ${safeText(status)}${type==="model"?" · VIN completion not established":""}</div>`:""}${summary?`<p>${safeText(summary)}</p>`:""}<div class="about-finding-bottom">${evidence(item,sources)}</div></article>`;
 }
 function sourceRows(sources){
  if(!sources.length)return '<p class="about-empty">No source records available yet.</p>';
  return `<div class="about-source-list">${sources.map(source=>{const name=source.name||source.id||"Source",date=dateText(source.checked_at||source.as_of),status=display(source.status),notes=display(source.notes||source.note||source.summary);return `<article class="about-source-row"><div class="about-source-top"><div>${externalLink(source.url,name)||`<strong class="about-source-name">${safeText(name)}</strong>`}</div>${scopeBadge(source.scope)}</div>${status||date?`<div class="about-provenance">${status?`<span>${safeText(status)}</span>`:""}${date?`<span>${status?"· ":""}Checked ${safeText(date)}</span>`:""}</div>`:""}${notes?`<p>${safeText(notes)}</p>`:""}</article>`;}).join("")}</div>`;
 }
 function dealerHistory(records,sources,asof,hasSnapshot){
  if(!hasSnapshot)return "";
  const sorted=records.slice().sort((a,b)=>String(b.date||"").localeCompare(String(a.date||"")));
  const source=lookupSource("myaudi_owner",sources);
  const checked=dateText(source?.checked_at||source?.as_of)||asof;
  const sourceName=source?.name||"myAudi (authenticated owner portal)";
  const rows=sorted.map(r=>{
   const date=dateText(r.date)||"Service date not listed";
   const mileage=Number.isSafeInteger(r.odometer)&&r.odometer>=0?`${r.odometer.toLocaleString("en-US")} mi`:"Mileage not listed";
   const dealer=display(r.dealer)||"Audi dealer not listed";
   const consultant=display(r.consultant),services=array(r.services).filter(found).map(display).filter(Boolean);
   return `<article class="about-dealer-entry"><div class="about-dealer-when"><time datetime="${safeText(r.date||"")}">${safeText(date)}</time><strong>${safeText(mileage)}</strong></div><div class="about-dealer-body"><h3>${safeText(dealer)}</h3>${consultant?`<p class="about-dealer-consultant">Service consultant: ${safeText(consultant)}</p>`:""}${services.length?`<ul class="about-service-list">${services.map(v=>`<li>${safeText(v)}</li>`).join("")}</ul>`:'<p class="about-empty">No service description was listed for this visit.</p>'}</div></article>`;
  }).join("");
  return `<div class="section-head"><div><h2>Audi dealer service history</h2><p>Owner-authorized myAudi records, separate from the garage service log.</p></div>${scopeBadge("VIN-specific (authenticated myAudi)")}</div><section class="card about-dealer-card"><div class="card-head"><div><h2>Reported service visits</h2><p class="about-card-desc">${safeText(sourceName)}${checked?` · Snapshot ${safeText(checked)}`:""}</p></div><small>${sorted.length} ${sorted.length===1?"visit":"visits"}</small></div><div class="card-body">${sorted.length?`<div class="about-dealer-timeline">${rows}</div>`:'<p class="about-empty">The authenticated snapshot contains no dealer service entries.</p>'}<div class="about-dealer-limit"><strong>Coverage</strong><p>myAudi reports dealer service visits after January 2015; other shops and unreported work may be missing. These are listed service descriptions, not a complete maintenance record, cost history or specific mechanical diagnosis.</p></div></div></section>`;
 }
 function audiMaintenance(data,sources,asof){
  if(!record(data))return "";
  const groups=[["Minor maintenance · 70,000 mi",array(data.minor_70k).filter(found)],["Standard maintenance · 80,000 mi",array(data.standard_80k).filter(found)],["Time-based maintenance",array(data.time_based).filter(found)]];
  const notes=Array.isArray(data.notes)?data.notes.filter(found):found(data.notes)?[data.notes]:[];
  if(!groups.some(([,rows])=>rows.length)&&!notes.length)return "";
  const source=lookupSource(data.source||"myaudi_owner",sources),checked=dateText(data.as_of||source?.checked_at||source?.as_of)||asof;
  return `<div class="section-head"><div><h2>Audi maintenance schedule reference</h2><p>Intervals shown in the owner-authorized Audi information; not completed work.</p></div></div><section class="card"><div class="card-head"><div><h2>Scheduled maintenance checklist</h2><p class="about-card-desc">${safeText(source?.name||"myAudi")}${checked?` · Checked ${safeText(checked)}`:""}</p></div></div><div class="card-body"><div class="about-audi-schedule">${groups.filter(([,rows])=>rows.length).map(([title,rows])=>`<div class="about-schedule-block"><h3>${safeText(title)}</h3><ul class="about-service-list">${rows.map(v=>`<li>${safeText(display(v))}</li>`).join("")}</ul></div>`).join("")}</div>${notes.length?`<div class="about-dealer-limit"><strong>Schedule notes</strong>${notes.map(v=>`<p>${safeText(display(v))}</p>`).join("")}</div>`:""}<p class="about-disclaimer" style="margin-top:12px">These are interval references, not a determination that a service is currently due or was performed. Confirm the applicable schedule and actual vehicle condition with Audi.</p></div></section>`;
 }
 function render(host,data){
  data=record(data)?data:{};
  const sources=array(data.sources).filter(record),allFacts=factsFrom(data),vin=String(data.vin||"").trim(),asof=dateText(data.as_of||data.checked_at||data.last_checked);
  const title=[findValue(allFacts,["model year","year"]),findValue(allFacts,["make","manufacturer brand","brand"]),findValue(allFacts,["model","model name"])].filter(Boolean).join(" ")||"Vehicle research";
  const dealerRecords=array(data.dealer_history).filter(record),hasDealerSnapshot=Array.isArray(data.dealer_history);
  const unavailable=(data.status==="unavailable"||!vin)&&!allFacts.length&&!sources.length&&!hasDealerSnapshot&&!record(data.audi_maintenance);
  const isCampaignFact=f=>/recall|service campaign/i.test(f.label)&&scopeType(f.scope||lookupSource(f.source,sources)?.scope)==="vin";
  const campaignFacts=allFacts.filter(isCampaignFact),buildFacts=allFacts.filter(f=>!isCampaignFact(f)&&!/^vin$/i.test(f.label));
  const recalls=array(data.recalls).filter(record),history=array(data.history).filter(record),notes=array(data.notes).filter(found);
  const userLinks='<div class="about-card-actions"><a class="btn primary" href="#maintenance">Open maintenance records</a></div>';
  const hero=`<section class="about-hero"><div class="about-hero-main"><div><h1>${safeText(title)}</h1><p>${hasDealerSnapshot?"Vehicle identity, factory build information, public records and your authenticated Audi dealer history.":"Vehicle identity, factory build information and publicly available records."}</p></div>${asof?`<div class="about-provenance"><span class="status-dot"></span>Research checked ${safeText(asof)}</div>`:""}</div>${vin?`<div class="about-vin-block"><div><span class="about-vin-label">Vehicle identification number (VIN)</span><p class="about-vin" id="about-full-vin">${safeText(vin)}</p></div><div class="about-vin-tools"><button type="button" id="about-copy-vin" class="btn small">Copy VIN</button><span id="about-vin-status" role="status" class="about-finding-label"></span></div></div>`:""}</section>`;
  if(unavailable){host.innerHTML=`<div class="about-page"><div class="page-head"><div><h1>About</h1><p>Vehicle identity and history.</p></div></div>${hero}<div class="card card-pad"><h2>Research not available yet</h2><p class="about-card-desc">${safeText(data.message||"No public vehicle research data has been added to this garage.")}</p>${userLinks}</div></div>`;return;}
  let html=`<div class="about-page"><div class="page-head"><div><h1>About</h1><p>Verified vehicle facts are separated from model-level information and unverified history.</p></div></div>${hero}
  ${dealerHistory(dealerRecords,sources,asof,hasDealerSnapshot)}
  ${audiMaintenance(data.audi_maintenance,sources,asof)}
  <div class="section-head"><div><h2>Factory specifications</h2><p>VIN-specific decode and reference specifications, where available.</p></div></div>${factCards(buildFacts,sources)}
  <div class="section-head"><div><h2>Recalls &amp; service campaigns</h2><p>Official open-campaign lookup and model-level safety notices are listed separately.</p></div></div>
  <section class="card"><div class="card-head"><h2>VIN-specific campaign status</h2></div><div class="card-body">${campaignFacts.length?`<dl class="about-facts">${campaignFacts.map(f=>`<div class="about-fact"><dt>${safeText(f.label)}</dt><dd><span>${safeText(display(f.value))}</span>${evidence(f,sources)}${f.notes||f.note?`<small class="about-fact-note">${safeText(display(f.notes||f.note))}</small>`:""}</dd></div>`).join("")}</dl>`:'<p class="about-empty">No confirmed VIN-specific campaign status has been added.</p>'}<p class="about-disclaimer" style="margin-top:13px">This is a dated lookup, not a permanent clearance or proof of past recall repairs. Confirm current status with Audi.</p></div></section>
  ${recalls.length?`<section class="card"><div class="card-head"><h2>Campaign and recall reference</h2><small>${recalls.length} ${recalls.length===1?"record":"records"}</small></div><div class="card-body"><div class="about-card-list">${recalls.map(r=>finding(r,sources)).join("")}</div><p class="about-disclaimer">Model-level notices describe potentially affected production vehicles. Applicability and repair completion for this particular VIN are not established by model-level records alone.</p></div></section>`:""}
  <div class="section-head"><div><h2>Vehicle history &amp; maintenance</h2><p>Public history, authenticated dealer records and your own entries are separate sources.</p></div></div>
  <div class="about-split"><section class="card"><div class="card-head"><h2>Public vehicle history</h2></div><div class="card-body">${history.length?`<div class="about-card-list">${history.map(h=>finding(h,sources)).join("")}</div>`:'<p class="about-empty">No documented VIN-specific ownership, accident or external service entries have been added from the public sources checked.</p>'}<p class="about-disclaimer" style="margin-top:12px">Public source coverage is limited. This is not a CARFAX report or confirmation of an accident-free vehicle.${hasDealerSnapshot?" Authenticated Audi dealer entries are shown separately above.":" Dealer maintenance history is not represented by these public sources."}</p></div></section>
  <section class="card"><div class="card-head"><h2>Your service records</h2></div><div class="card-body"><p class="about-empty">The Maintenance page contains completed work that you have entered and receipts you have verified. These are local garage records, not Audi dealer service history.</p>${userLinks}<div class="about-sublist" style="margin-top:17px"><div><strong>myAudi and Audi dealers</strong><p>${hasDealerSnapshot?"Owner-authorized dealer service entries are shown above. Detailed factory option codes, invoices and missing records may still require an Audi dealer request.":"Detailed factory option codes and dealer service history may require ownership verification, myAudi access, or a request to an authorized Audi dealer."}</p></div><div><strong>Commercial vehicle history</strong><p>Ownership, title, odometer and accident events may be available in a paid history report. No such report is represented here unless actually obtained.</p></div></div></div></section></div>
  <div class="section-head"><div><h2>Sources &amp; provenance</h2><p>Open the original source intentionally to review or refresh its results.</p></div></div><section class="card"><div class="card-body">${sourceRows(sources)}</div></section>
  ${notes.length?`<section class="card"><div class="card-head"><h2>Additional research notes</h2></div><div class="card-body"><div class="about-sublist">${notes.map(note=>`<div><p style="margin:0">${safeText(display(note))}</p></div>`).join("")}</div></div></section>`:""}
  <p class="about-disclaimer">This private page reads a stored research snapshot. It does not automatically submit the VIN to external sites. Source links open independently.</p></div>`;
  host.innerHTML=html;
  const copy=host.querySelector("#about-copy-vin"),status=host.querySelector("#about-vin-status");
  if(copy&&status)copy.addEventListener("click",async()=>{
   try{if(navigator.clipboard&&navigator.clipboard.writeText){await navigator.clipboard.writeText(vin);status.textContent="Copied";return;}}catch{}
   const el=host.querySelector("#about-full-vin");if(el&&window.getSelection){const range=document.createRange();range.selectNodeContents(el);const sel=window.getSelection();sel.removeAllRanges();sel.addRange(range);status.textContent="VIN selected — copy manually";}
  });
 }
 window.SQ5About={render};
})();
