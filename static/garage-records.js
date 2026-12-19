"use strict";
/* Owner-entered records; unknown, measured and estimated values stay distinct. */
(() => {
 const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
 const object=x=>x!==null&&typeof x==="object"&&!Array.isArray(x);
 const arr=x=>Array.isArray(x)?x.filter(object):[];
 const number=x=>typeof x==="number"&&Number.isFinite(x)?x:null;
 const fmt=(x,places=2)=>number(x)===null?"—":new Intl.NumberFormat("en-US",{maximumFractionDigits:places}).format(x);
 const usd=(x,digits=2)=>number(x)===null?"—":new Intl.NumberFormat("en-US",{style:"currency",currency:"USD",minimumFractionDigits:digits,maximumFractionDigits:digits}).format(x);
 const units=(x,u,places=2)=>number(x)===null?"—":fmt(x,places)+" "+u;
 const percent=x=>number(x)===null?"—":fmt(x,1)+"%";
 const today=()=>{const d=new Date();return [d.getFullYear(),String(d.getMonth()+1).padStart(2,"0"),String(d.getDate()).padStart(2,"0")].join("-");};
 function dateFmt(v){if(!v)return "Date not recorded";const d=String(v).match(/^(\d{4})-(\d\d)-(\d\d)$/);if(!d)return String(v);return new Date(+d[1],+d[2]-1,+d[3]).toLocaleDateString("en-US",{month:"short",day:"numeric",year:"numeric"});}
 const headings={tested_tank:"Tank test",estimated_blend:"Blend estimate",unknown:"Not recorded"};
 const categories={modification:"Modification",software:"Software / tune",part:"Part",expense:"Expense",warranty:"Warranty",note:"Note"};
 const sourceLabel=s=>s==="tested"?"tested":s==="estimated"?"estimated":"source not recorded";
 const methodLabel=s=>headings[s]||headings.unknown;
 const card=(title,body,sub="")=>`<section class="card records-card"><div class="card-head"><div><h2>${esc(title)}</h2>${sub?`<p class="records-caption">${esc(sub)}</p>`:""}</div></div><div class="card-body">${body}</div></section>`;
 const hero=(title,sub)=>`<section class="records-hero"><h1>${esc(title)}</h1><p>${esc(sub)}</p></section>`;
 const metric=(label,value,note,highlight=false)=>`<article class="records-metric${highlight?" accent":""}"><span>${esc(label)}</span><strong>${esc(value)}</strong><small>${esc(note)}</small></article>`;
 const note=(label,body)=>`<aside class="records-note"><strong>${esc(label)}</strong><p>${esc(body)}</p></aside>`;
 const option=(key,text)=>`<option value="${esc(key)}">${esc(text)}</option>`;
 function input(name,label,type,attributes="",hint=""){
  return `<label>${esc(label)}<input name="${esc(name)}" type="${esc(type)}" ${attributes}>${hint?`<small class="records-caption">${esc(hint)}</small>`:""}</label>`;
 }
 const sourceSelect=(name,label)=>`<label>${esc(label)}<select name="${esc(name)}"><option value="">Select if % is entered</option><option value="tested">Physically tested</option><option value="estimated">Estimated</option></select></label>`;
 const formEnd=label=>`<div class="records-actions"><p class="records-form-status" role="status" aria-live="polite"></p><button class="btn primary" type="submit">${esc(label)}</button></div>`;
 const blank=message=>`<div class="records-empty"><p>${esc(message)}</p></div>`;
 const table=(head,rows)=>`<div class="table-wrap records-table-wrap"><table class="data-table records-table"><thead><tr>${head.map(x=>`<th scope="col">${esc(x)}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table></div>`;
 function fuelHistory(data){
  const fills=arr(data.fillups),summary=data.summary||{};
  if(fills.length===0)return blank("No fill-ups recorded yet. Add a purchase to begin tracking fuel quantity, blend estimates and expenses.");
  const body=fills.map(r=>{
   const method=methodLabel(r.blend_method),tank=number(r.blend_ethanol_pct)!==null;
   const detail=[];
   if(number(r.fuel_ethanol_pct)!==null)detail.push(`${percent(r.fuel_ethanol_pct)} added fuel (${sourceLabel(r.fuel_ethanol_source)})`);
   if(number(r.remaining_gallons)!==null)detail.push(`${units(r.remaining_gallons,"gal")} remaining${number(r.remaining_ethanol_pct)!==null?` at ${percent(r.remaining_ethanol_pct)} (${sourceLabel(r.remaining_ethanol_source)})`:""}`);
   if(number(r.tank_ethanol_pct)!==null)detail.push(`${percent(r.tank_ethanol_pct)} post-fill tank test`);
   return `<tr><td><strong>${esc(dateFmt(r.date))}</strong>${number(r.odometer)!==null?`<span class="sub">${esc(units(r.odometer,"mi",0))}</span>`:""}${r.notes?`<p class="records-entry-note">${esc(r.notes)}</p>`:""}</td><td>${esc(units(r.gallons,"gal",3))}<span class="sub">${r.full_tank===true?"Full tank":"Partial / not marked full"}</span></td><td>${esc(usd(r.cost))}${number(r.price_per_gallon)!==null?`<span class="sub">${esc(usd(r.price_per_gallon,3))}/gal</span>`:""}</td><td><strong>${esc(tank?percent(r.blend_ethanol_pct):"—")}</strong><span class="sub">${esc(method)}</span>${detail.length?`<details class="records-row-details"><summary>Blend inputs</summary>${detail.map(s=>`<p>${esc(s)}</p>`).join("")}</details>`:""}</td><td>${esc(units(r.mpg,"MPG",1))}${number(r.cost_per_mile)!==null?`<span class="sub">${esc(usd(r.cost_per_mile,3))}/mi</span>`:""}</td></tr>`;
  }).join("");
  return `${table(["Date / odometer","Fuel added","Cost","Tank ethanol","Full-to-full economy"],body)}${number(summary.fillup_count)!==null&&summary.fillup_count>fills.length?`<p class="records-caption records-truncated">Showing the latest ${esc(fmt(fills.length,0))} of ${esc(fmt(summary.fillup_count,0))} fill-ups.</p>`:""}`;
 }
 function renderFuel(host,data,context={}){
  data=object(data)?data:{};const s=data.summary||{};
  const latest=number(s.latest_tank_ethanol_pct),knownCost=number(s.known_cost);
  const date=s.latest_fillup_date?dateFmt(s.latest_fillup_date):"No fill-ups yet";
  const fillForm=`<form id="garage-fuel-form" class="records-form"><div class="form-grid">
   ${input("date","Fill-up date","date",`value="${today()}" max="${today()}" required`)}
   ${input("odometer","Actual odometer (mi)","number",'min="0" max="10000000" step="1" placeholder="Optional"')}
   ${input("gallons","Gallons added","number",'min="0.001" max="200" step="0.001" required placeholder="Receipt volume"')}
   ${input("cost","Total paid ($)","number",'min="0" max="10000000" step="0.01" placeholder="Optional"')}
   <label class="checkbox-label span-2"><input name="full_tank" type="checkbox"> Filled the tank to full</label>
   </div><details class="records-disclosure" open><summary>Ethanol tracking</summary><p class="records-caption">Optional. Enter your test result for added fuel, or explicitly label an estimate; a pump's E85 marking alone is not a measured percentage.</p><div class="form-grid">
   ${input("fuel_ethanol_pct","Added fuel ethanol (%)","number",'min="0" max="100" step="0.1" placeholder="Unknown"')}
   ${sourceSelect("fuel_ethanol_source","Added fuel source")}
   ${input("remaining_gallons","Gallons already in tank","number",'min="0" max="200" step="0.001" placeholder="Unknown"',"Enter 0 only if known to be empty.")}
   ${input("remaining_ethanol_pct","Remaining fuel ethanol (%)","number",'min="0" max="100" step="0.1" placeholder="Unknown"')}
   ${sourceSelect("remaining_ethanol_source","Remaining fuel source")}
   ${input("tank_ethanol_pct","Post-fill tank test (%)","number",'min="0" max="100" step="0.1" placeholder="Only if physically tested"')}
   </div><p class="records-caption">A tank test takes precedence over a calculated blend. Without a tank test or sufficient volume and ethanol inputs, tank ethanol stays unknown.</p></details>
   <div class="form-grid"><label class="span-2">Notes<textarea name="notes" maxlength="2500" rows="2" placeholder="Station, physical test, receipt notes"></textarea></label></div>${formEnd("Save fill-up")}</form>`;
  const calcForm=`<form id="garage-blend-form" class="records-form"><div class="form-grid">
   ${input("remaining","Gallons in tank","number",'required min="0" max="200" step="0.001" placeholder="e.g. 4"')}
   ${input("remaining_pct","Ethanol already in tank (%)","number",'min="0" max="100" step="0.1" placeholder="e.g. 70"')}
   ${input("added","Gallons to add","number",'required min="0.001" max="200" step="0.001" placeholder="e.g. 12"')}
   ${input("added_pct","Added fuel ethanol (%)","number",'required min="0" max="100" step="0.1" placeholder="e.g. 75"')}
   </div><div class="records-calc-result" id="garage-blend-result" aria-live="polite"><small>Estimated resulting ethanol</small><strong>—</strong><p>Enter volume and ethanol content for both fuels; if the tank is empty, only the added fuel is needed.</p></div>
   <p class="records-caption">Volume-weighted estimate only. It is not a sensor reading or a fuel test. The calculator does not save a fill-up or recommend a calibration.</p><p><a href="#tuning" class="records-link">Review APR fuel references</a></p></form>`;
  host.innerHTML=`<div class="records-page">${hero("Fuel & E85","Track fill-ups, physically tested ethanol content, calculated blends and recorded fuel expenses.")}
   <div class="records-metrics">${metric("Latest recorded tank ethanol",percent(latest),latest===null?"Tank ethanol unknown":methodLabel(s.latest_tank_ethanol_method)+" · "+date,true)}${metric("Last documented economy",units(s.latest_mpg,"MPG",1),number(s.latest_mpg)!==null&&s.latest_mpg_date?dateFmt(s.latest_mpg_date)+" · Full-to-full interval":"Full-to-full logged interval")}${metric("Last fuel cost per mile",number(s.latest_cost_per_mile)!==null?usd(s.latest_cost_per_mile,3)+"/mi":"—",number(s.latest_cost_per_mile)!==null&&s.latest_cost_per_mile_date?dateFmt(s.latest_cost_per_mile_date)+" · Full-to-full priced interval":"Full-to-full priced interval")}${metric("Recorded fuel spend",usd(knownCost),number(s.priced_fillups)!==null?fmt(s.priced_fillups,0)+" priced fill-ups":"No known costs")}</div>
   <div class="records-grid">${card("Log a fill-up",fillForm)}${card("Ethanol blend calculator",calcForm,"Plan a blend without entering it into your records.")}</div>
   ${card("Fuel history",fuelHistory(data),`${fmt(s.fillup_count??0,0)} fill-ups · ${units(s.total_gallons,"gal",3)} added`)}
   ${arr(data.yearly).length?card("Annual fuel history",table(["Year","Fill-ups","Gallons added","Known fuel cost"],arr(data.yearly).map(y=>`<tr><td>${esc(y.year)}</td><td>${esc(fmt(y.fillup_count,0))}</td><td>${esc(units(y.gallons,"gal",3))}</td><td>${esc(usd(y.known_cost))}<span class="sub">${esc(fmt(y.priced_fillups,0))} priced</span></td></tr>`).join("")),"Volumes and actual entered costs by calendar year."):""}
   ${note("About the economy and blend estimates","MPG and fuel cost per mile require an odometer and documented full-to-full fills, assuming all intervening fills were logged. Missing prices, mileage, or ethanol inputs are not treated as zero. Latest recorded tank ethanol is not necessarily the current live tank composition.")}</div>`;
  hookBlend(host);hookSave(host,"#garage-fuel-form","/api/fuel",fuelPayload,"Fill-up saved.",context);
 }
 function ownershipTimeline(data){
  const records=arr(data.records),total=data.summary?.record_count;
  if(!records.length)return blank("No additional ownership records yet. Log installed parts, tune versions, upgrades, warranty details or expenses here. Service work is in Maintenance.");
  return `<div class="records-timeline">${records.map(r=>{
   const fields=[number(r.odometer)!==null?["Odometer",units(r.odometer,"mi",0)]:null,r.part_number?["Part number",r.part_number]:null,r.version?["Version",r.version]:null].filter(Boolean);
   return `<article class="records-timeline-item"><div class="records-timeline-header"><div><span class="records-category">${esc(categories[r.category]||"Record")}</span><h3>${esc(r.title||"Untitled record")}</h3></div><div class="records-timeline-end"><span>${esc(dateFmt(r.date))}</span>${number(r.cost)!==null?`<strong>${esc(usd(r.cost))}</strong>`:""}</div></div>${fields.length?`<dl class="records-facts">${fields.map(([k,v])=>`<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>`:""}${r.details?`<p class="records-entry-note">${esc(r.details)}</p>`:""}</article>`;
  }).join("")}</div>${number(total)!==null&&total>records.length?`<p class="records-caption records-truncated">Showing the latest ${esc(fmt(records.length,0))} of ${esc(fmt(total,0))} records.</p>`:""}`;
 }
 function renderOwnership(host,data,context={}){
  data=object(data)?data:{};const s=data.summary||{};
  const form=`<form id="garage-ownership-form" class="records-form"><div class="form-grid"><label>Category<select name="category" required>${Object.entries(categories).map(([k,v])=>option(k,v)).join("")}</select></label>
   ${input("date","Date (optional)","date",`max="${today()}"`,"Leave blank if unknown.")}
   <label class="span-2">Title<input name="title" required maxlength="200" placeholder="e.g. APR Stage 1 E85 ECU calibration"></label>
   ${input("odometer","Actual odometer (mi)","number",'min="0" max="10000000" step="1" placeholder="Optional"')}
   ${input("cost","Cost ($)","number",'min="0" max="10000000" step="0.01" placeholder="Optional"')}
   ${input("part_number","Part number","text",'maxlength="200" placeholder="OEM or aftermarket"')}
   ${input("version","Software / revision","text",'maxlength="200" placeholder="Optional"')}
   <label class="span-2">Details<textarea name="details" maxlength="2500" rows="3" placeholder="Installation notes, supplier, warranty dates, changes"></textarea></label></div>
   <p class="records-caption">Use Maintenance for work performed and fuel history for fill-ups. Avoid recording the same expense twice.</p>${formEnd("Save record")}</form>`;
  const reported=`<div class="records-build"><p class="records-caption">No modifications are assumed. Add your vehicle's actual hardware, software and ownership records in the timeline.</p><a href="#tuning" class="btn small">APR tuning reference</a><a href="#about" class="records-link">Vehicle information</a></div>`;
  host.innerHTML=`<div class="records-page">${hero("Ownership & build","Maintain the modification and parts history, software revisions, warranty notes and known ownership costs.")}
   <div class="records-metrics">${metric("Known recorded cost",usd(s.total_known_cost),"Sum of recorded priced entries, not total cost of ownership",true)}${metric("Build & ownership",usd(s.known_ownership_cost),`${fmt(s.priced_ownership_records??0,0)} priced records`)}${metric("Maintenance",usd(s.known_maintenance_cost),`${fmt(s.priced_maintenance_records??0,0)} priced services`)}${metric("Fuel",usd(s.known_fuel_cost),`${fmt(s.priced_fillups??0,0)} priced fill-ups`)}</div>
   <div class="records-grid">${card("Add an ownership record",form)}${card("Reported vehicle setup",reported,"See the APR page for stock-to-tuned comparisons and performance sessions.")}</div>${card("Build & ownership timeline",ownershipTimeline(data),`${fmt(s.record_count??0,0)} owner-entered records`)}
   ${arr(data.category_totals).length?card("Recorded costs by category",table(["Category","Records","Priced records","Known cost"],arr(data.category_totals).map(x=>`<tr><td>${esc(categories[x.category]||"Record")}</td><td>${esc(fmt(x.record_count,0))}</td><td>${esc(fmt(x.priced_records,0))}</td><td>${esc(usd(x.known_cost))}</td></tr>`).join(""))):""}
   <aside class="records-note"><strong>Cost history</strong><p>These are known recorded costs only, not a complete ownership valuation or budget. Unknown costs are excluded. Add service and receipt expenses through <a class="records-link" href="#maintenance">Maintenance</a> and purchases through <a class="records-link" href="#fuel">Fuel &amp; E85</a>.</p></aside></div>`;
  hookSave(host,"#garage-ownership-form","/api/ownership",ownershipPayload,"Ownership record saved.",context);
 }
 function numericField(f,key){const v=f.get(key);if(v===null||String(v).trim()==="")return null;const n=Number(v);if(!Number.isFinite(n))throw Error("Enter a valid number.");return n;}
 function textField(f,key){const x=f.get(key);return x===null?"":String(x).trim();}
 function fuelPayload(f){
  const payload={date:textField(f,"date"),odometer:numericField(f,"odometer"),gallons:numericField(f,"gallons"),cost:numericField(f,"cost"),full_tank:f.has("full_tank"),fuel_ethanol_pct:numericField(f,"fuel_ethanol_pct"),remaining_gallons:numericField(f,"remaining_gallons"),remaining_ethanol_pct:numericField(f,"remaining_ethanol_pct"),tank_ethanol_pct:numericField(f,"tank_ethanol_pct"),notes:textField(f,"notes")};
  for(const k of ["fuel","remaining"]){const v=payload[k+"_ethanol_pct"],source=textField(f,k+"_ethanol_source");if(v!==null&&!['tested','estimated'].includes(source))throw Error("Choose whether the "+(k==="fuel"?"added":"remaining")+" fuel's ethanol percentage was tested or estimated.");payload[k+"_ethanol_source"]=v!==null?source:null;}
  if(payload.remaining_ethanol_pct!==null&&payload.remaining_gallons===null)throw Error("Enter remaining gallons if you provide the remaining fuel ethanol percentage.");
  if(payload.remaining_gallons!==null&&payload.gallons+payload.remaining_gallons>200)throw Error("Combined fuel volume must be no more than 200 US gallons.");
  return payload;
 }
 function ownershipPayload(f){return {category:textField(f,"category"),date:textField(f,"date")||null,title:textField(f,"title"),odometer:numericField(f,"odometer"),cost:numericField(f,"cost"),part_number:textField(f,"part_number"),version:textField(f,"version"),details:textField(f,"details")};}
 function blend(remaining,rpct,added,apct){
  if(![remaining,added,apct].every(v=>number(v)!==null)||remaining<0||added<=0||apct<0||apct>100||remaining>0&&(number(rpct)===null||rpct<0||rpct>100))return null;
  return (remaining*(remaining===0?0:rpct)+added*apct)/(remaining+added);
 }
 function hookBlend(host){
  const form=host.querySelector("#garage-blend-form"),result=host.querySelector("#garage-blend-result");if(!form||!result)return;
  const update=()=>{const f=new FormData(form);let v=null;try{v=blend(...["remaining","remaining_pct","added","added_pct"].map(k=>numericField(f,k)));}catch{}result.querySelector("strong").textContent=percent(v);result.querySelector("p").textContent=v===null?"Enter valid volumes and ethanol percentages. The percentage for existing fuel can be blank only when volume is zero.":"Calculated from the entered volumes and percentages; actual fuel may differ.";};
  form.addEventListener("input",update);form.addEventListener("submit",e=>e.preventDefault());
 }
 function hookSave(host,selector,path,makePayload,success,context){
  const form=host.querySelector(selector);if(!form)return;
  const status=form.querySelector(".records-form-status"),submit=form.querySelector('button[type="submit"]');let busy=false;
  form.addEventListener("submit",async e=>{
   e.preventDefault();if(busy)return;status.textContent="";status.className="records-form-status";
   if(!form.checkValidity()){form.reportValidity();return;}
   let body;try{body=makePayload(new FormData(form));}catch(err){status.textContent=err.message;status.classList.add("error");return;}
   if(typeof context.api!=="function"){status.textContent="The recording API is unavailable. No entry was saved.";status.classList.add("error");return;}
   busy=true;submit.disabled=true;submit.setAttribute("aria-busy","true");status.textContent="Saving…";
   try{await context.api(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});}
   catch(err){status.textContent=err?.message||"Unable to save this record.";status.classList.add("error");busy=false;submit.disabled=false;submit.removeAttribute("aria-busy");return;}
   status.textContent=success;status.classList.add("success");form.reset();submit.removeAttribute("aria-busy");
   if(typeof context.toast==="function")context.toast(success,"success");
   // Reload only while this page is still active; never jump back after navigation.
   if(host.contains(form)&&typeof context.refresh==="function"){
    try{await context.refresh();}catch{status.textContent=success+" Refresh to see the entry.";}
   }busy=false;submit.disabled=false;
  });
 }
 window.SQ5Records={renderFuel,renderOwnership};
})();
