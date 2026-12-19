"use strict";
/* Read-only APR literature and private-session view. Render provided data,
 * not assumptions about this ECU/TCU's installed software or measured power. */
(() => {
 const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
 const obj=x=>x!==null&&typeof x==="object"&&!Array.isArray(x);
 const list=x=>Array.isArray(x)?x:[];
 const has=x=>x!==null&&x!==undefined&&x!=="";
 const pretty=x=>Array.isArray(x)?x.filter(has).map(pretty).join(", "):obj(x)?Object.entries(x).filter(([,v])=>has(v)).map(([k,v])=>k.replace(/_/g," ")+": "+pretty(v)).join("; "):x===true?"Yes":x===false?"No":String(x??"");
 const format=n=>new Intl.NumberFormat("en-US",{maximumFractionDigits:2}).format(n);
 function dateLabel(v){
  if(!has(v))return "";
  const m=String(v).match(/^(\d{4})-(\d\d)-(\d\d)(?:$|T| )/);
  if(m){const d=new Date(+m[1],+m[2]-1,+m[3]);if(!isNaN(d))return d.toLocaleDateString("en-US",{year:"numeric",month:"short",day:"numeric"});}
  return String(v);
 }
 const externalIcon='<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13 5h6v6m0-6-9 9M19 13v6H5V5h6"/></svg>';
 function sourceLink(url,label){
  try{const u=new URL(String(url));if(u.protocol!=="https:"||u.username||u.password)return "";return `<a class="tuning-link" href="${esc(u.href)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">${esc(label||"Open source")}${externalIcon}</a>`;}catch{return "";}
 }
 const notes=x=>(Array.isArray(x)?x:has(x)?[x]:[]).filter(has).map(pretty).filter(Boolean);
 function numeric(x){
  if(obj(x))return numeric(x.value);
  if(typeof x==="number")return Number.isFinite(x)?x:null;
  if(typeof x!=="string")return null;
  const v=x.trim();if(!/^[+-]?(?:\d+(?:\.\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\.\d+)$/.test(v))return null;
  const n=Number(v.replace(/,/g,""));return Number.isFinite(n)?n:null;
 }
 function unitOf(value,fallback){return obj(value)&&has(value.unit)?String(value.unit):String(fallback||"");}
 function valueParts(value,unit){
  const raw=obj(value)&&Object.hasOwn(value,"value")?value.value:value;
  if(!has(raw))return {text:"Not provided",missing:true};
  const n=numeric(raw),u=unitOf(value,unit);
  if(n!==null)return {text:format(n),unit:u,missing:false,n};
  const text=pretty(raw);return {text,unit:"",missing:false,n:null};
 }
 const valueHTML=(v,unit)=>{const p=valueParts(v,unit);return `<span class="${p.missing?"tuning-missing":""}">${esc(p.text)}</span>${p.unit?`<span class="tuning-unit">${esc(p.unit)}</span>`:""}`;};
 function signed(n){return n>0?"+"+format(n):n<0?"−"+format(Math.abs(n)):format(n);}
 function compareValues(item){
  const stock=item.stock??item.baseline??item.factory??null,tuned=item.tuned??item.apr??item.modified??item.stage1??null;
  const u=String(item.unit||""),a=unitOf(stock,u),b=unitOf(tuned,u);
  const x=numeric(stock),y=numeric(tuned),unitMatch=a===b;
  const canCompare=x!==null&&y!==null&&unitMatch;
  const d=canCompare?y-x:null,pct=canCompare&&x>0?(d/x)*100:null;
  const percentUnit=/^%$|^percent$/i.test(a);
  const delta=d!==null?`${signed(d)}${a?(percentUnit?" pp":" "+a):""}${pct!==null&&!percentUnit?` (${signed(pct)}%)`:""}`:"";
  const canBar=canCompare&&x>=0&&y>=0&&Math.max(x,y)>0;
  return {stock,tuned,unit:u,x,y,d,pct,delta,canBar,max:canBar?Math.max(x,y):0};
 }
 function metricCard(item){
  const c=compareValues(item),details=notes(item.notes??item.note),label=pretty(item.label||item.name||item.metric||"Comparison"),source=pretty(item.provenance||item.source_label||"");
  const bars=c.canBar?`<div class="tuning-bars" aria-hidden="true"><div class="tuning-bar"><span class="tuning-bar-stock" style="width:${(c.x/c.max*100).toFixed(4)}%"></span></div><div class="tuning-bar"><span class="tuning-bar-apr" style="width:${(c.y/c.max*100).toFixed(4)}%"></span></div></div>`:"";
  return `<article class="tuning-metric-card"><div class="tuning-metric-header"><h3>${esc(label)}</h3>${c.delta?`<span class="tuning-delta" title="APR minus stock">${esc(c.delta)}</span>`:""}</div><div class="tuning-compare-pair"><div><span class="tuning-value-label"><i class="tuning-key stock"></i>Stock</span><strong>${valueHTML(c.stock,c.unit)}</strong></div><div><span class="tuning-value-label"><i class="tuning-key apr"></i>APR</span><strong>${valueHTML(c.tuned,c.unit)}</strong></div></div>${bars}${source?`<p class="tuning-caption">${esc(source)}</p>`:""}${details.map(t=>`<p class="tuning-caption">${esc(t)}</p>`).join("")}</article>`;
 }
 function changeRow(item){
  const stock=item.stock??item.baseline??item.factory??null,tuned=item.tuned??item.apr??item.modified??item.stage1??null;
  const label=pretty(item.label||item.name||item.metric||"Comparison"),details=notes(item.notes??item.note);
  const unit=has(item.unit)?String(item.unit):"";
  return `<article class="tuning-change-row"><h3>${esc(label)}</h3><div><span class="tuning-change-label">Stock</span><p>${valueHTML(stock,unit)}</p></div><div><span class="tuning-change-label">APR</span><p>${valueHTML(tuned,unit)}</p></div>${details.length?`<div class="tuning-change-note">${details.map(t=>`<p>${esc(t)}</p>`).join("")}</div>`:""}</article>`;
 }
 const asItems=x=>Array.isArray(x)?x.filter(obj):obj(x)?Object.entries(x).map(([label,v])=>obj(v)?({label,...v}):({label,tuned:v})): [];
 function fuelTable(items){
  if(!items.length)return "";
  return `<div class="card"><div class="card-head"><div><h3>Published fuel options</h3><p class="tuning-caption">APR literature; only the selected calibration/fuel combination is relevant to the installed setup.</p></div></div><div class="card-body tuning-table-wrap"><table class="tuning-table"><thead><tr><th scope="col">Fuel / calibration</th><th scope="col">Power (hp)</th><th scope="col">Torque (lb-ft)</th><th scope="col">Conditions</th></tr></thead><tbody>${items.map(r=>`<tr><th scope="row">${esc(pretty(r.fuel||r.label||r.name||"Not specified"))}</th><td>${valueHTML(r.hp??r.power??null,"")}</td><td>${valueHTML(r.torque??r.tq??null,"")}</td><td>${esc(notes(r.notes??r.note).join(" · "))}</td></tr>`).join("")}</tbody></table></div></div>`;
 }
 function comparisonSection(id,section,fallback){
  if(!obj(section))section={};
  const title=pretty(section.title||fallback),metrics=asItems(section.metrics),changes=asItems(section.changes),reference=asItems(section.reference),wheel=asItems(section.wheel_metrics),fuel=asItems(section.fuel_table),detail=notes(section.notes??section.note),provenance=pretty(section.provenance||section.source||""),part=pretty(section.part_number||section.product_number||"");
  return `<section id="tuning-${id}" class="tuning-section"><div class="section-head"><div><h2>${esc(title)}</h2><p>${id==="ecu"?"Engine calibration and output reference.":"Transmission calibration and behavior reference."}</p>${part?`<p class="tuning-caption">APR part: ${esc(part)}</p>`:""}</div><span class="tuning-scope">Reference data</span></div>${metrics.length?`<div class="card tuning-metrics-wrap"><div class="card-head tuning-comparison-head"><div><h3>Published comparison</h3><p class="tuning-caption">Bars use independent zero-based scales per metric. Delta is APR minus stock, where both values are numeric and comparable.</p></div><div class="tuning-legend"><span><i class="tuning-key stock"></i>Stock</span><span><i class="tuning-key apr"></i>APR</span></div></div><div class="card-body"><div class="tuning-metric-grid">${metrics.map(metricCard).join("")}</div></div></div>`:""}${wheel.length?`<div class="card"><div class="card-head"><div><h3>APR wheel-dyno reference</h3><p class="tuning-caption">Wheel power and wheel torque from APR's published test, not engine-output figures or this SQ5's measured results.</p></div></div><div class="card-body"><div class="tuning-metric-grid">${wheel.map(metricCard).join("")}</div></div></div>`:""}${reference.length?`<div class="card"><div class="card-head"><div><h3>Additional reference figures</h3><p class="tuning-caption">Different published baselines or measurement methods are kept separate from the primary comparison.</p></div></div><div class="card-body"><div class="tuning-metric-grid">${reference.map(metricCard).join("")}</div></div></div>`:""}${fuelTable(fuel)}${changes.length?`<div class="card"><div class="card-head"><h3>Calibration changes</h3></div><div class="card-body tuning-change-list">${changes.map(changeRow).join("")}</div></div>`:""}${!metrics.length&&!changes.length&&!reference.length&&!wheel.length&&!fuel.length?`<div class="card card-pad"><p class="tuning-empty">No stock-versus-APR figures or calibration changes have been provided for this section.</p></div>`:""}${provenance||detail.length?`<div class="tuning-reference-note">${provenance?`<strong>${esc(provenance)}</strong>`:""}${detail.map(t=>`<p>${esc(t)}</p>`).join("")}</div>`:""}</section>`;
 }
 function vehicleName(x){
  if(!obj(x))return pretty(x);
  return pretty(x.name||x.title||[x.year??x.model_year,x.make,x.model,x.trim].filter(has).map(pretty).join(" "));
 }
 function installationCard(inst){
  if(!obj(inst))inst={};
  const cols=[["ECU calibration",inst.ecu],["TCU calibration",inst.tcu],["Hardware",inst.hardware],["Fuel",inst.fuel]].filter(([,v])=>has(v));
  const info=notes(inst.verification_note??inst.notes);
  return `<section class="card tuning-installation"><div class="card-head"><h2>Reported vehicle setup</h2><span class="tuning-scope owner">Owner-reported</span></div><div class="card-body">${cols.length?`<dl class="tuning-install-grid">${cols.map(([label,value])=>`<div><dt>${esc(label)}</dt><dd>${esc(pretty(value))}</dd></div>`).join("")}</dl>`:'<p class="tuning-empty">No installed calibration or hardware details have been recorded here yet.</p>'}<div class="tuning-reference-note"><strong>Installation provenance</strong><p>These are reported vehicle details, not a direct read-out or checksum verification of the installed ECU/TCU calibration.</p>${info.map(t=>`<p>${esc(t)}</p>`).join("")}</div></div></section>`;
 }
 const provenanceLabels={
  ecu_reported:"ECU-modeled torque",logged_engine_power:"Logged engine power",
  car_scanner_torque_model:"Car Scanner torque model",car_scanner_fuel_model:"Car Scanner fuel model",
  calculated_from_ecu_torque_and_rpm:"Calculated from ECU torque and RPM",
  logged_gauge_pressure:"Logged gauge pressure",logged_engine_speed:"Logged engine RPM",
  logged_vehicle_speed:"Logged vehicle speed"
 };
 const provenanceLabel=v=>provenanceLabels[v]||pretty(v).replace(/_/g," ");
 function sessionMetric(m){
  const v=m.value??m.measured??m.peak??m.maximum??m.result??null,unit=pretty(m.unit||"");
  const raw=obj(v)&&Object.hasOwn(v,"value")?v.value:v;
  const label=pretty(m.label||m.name||m.metric||"Signal"),source=provenanceLabel(m.provenance||m.source_label||m.source||m.kind||"");
  const detail=notes(m.notes??m.note),stock=m.stock??m.factory_reference??m.reference,stockUnit=pretty(m.stock_unit||m.reference_unit||unit);
  let comparator="";
  if(has(stock)){const n=numeric(stock),p=numeric(v),same=unitOf(v,unit)===unitOf(stock,stockUnit);const delta=n!==null&&p!==null&&n>0&&same?` · difference ${signed(p-n)} ${esc(unit)} (${signed((p-n)/n*100)}%)`:"";comparator=`<p class="tuning-session-reference">${esc(m.reference_label||"Factory reference")}: ${valueHTML(stock,stockUnit)}${delta}</p>`;}
  return `<div class="tuning-session-metric"><span class="tuning-value-label">${esc(label)}</span><strong>${has(raw)?valueHTML(v,unit):'<span class="tuning-missing">Not logged</span>'}</strong>${source?`<span class="tuning-caption">${esc(source)}</span>`:""}${comparator}${detail.map(t=>`<p class="tuning-caption">${esc(t)}</p>`).join("")}</div>`;
 }
 function sessionCard(s){
  const title=pretty(s.name||s.title||s.filename||"Recorded session"),date=dateLabel(s.started_at||s.date||s.recorded_at),id=s.id??s.session_id,metrics=asItems(s.metrics||s.performance||s.signals||s.summary_metrics),detail=notes(s.notes??s.note),provenance=pretty(s.provenance||s.format_source||s.source||"");
  const hasSignal=pattern=>metrics.some(m=>pattern.test(String(m.label||m.name||m.key||m.metric||"")));
  if(!metrics.some(m=>String(m.key||"").startsWith("peak_power_"))&&!hasSignal(/horsepower|\bhp\b|engine[_ -]?power/i))metrics.unshift({label:"Engine horsepower (HP)",value:null,notes:"No qualified power estimate in this recording."});
  if(!metrics.some(m=>m.key==="peak_torque"||/^(?:peak )?(?:ecu-reported )?engine torque/i.test(String(m.label||""))))metrics.push({label:"Engine torque (TQ)",value:null,notes:"No qualified torque signal in this recording."});
  const keys=[...new Set(metrics.flatMap(m=>list(m.source_keys)).filter(k=>typeof k==="string"&&k.length>0&&!k.includes(",")))].slice(0,6);
  return `<article class="card tuning-session-card"><div class="card-head"><div><h3>${esc(title)}</h3>${date?`<p class="tuning-caption">${esc(date)}</p>`:""}</div><span class="tuning-scope owner">Logged session</span></div><div class="card-body">${metrics.length?`<div class="tuning-session-grid">${metrics.map(sessionMetric).join("")}</div>`:'<p class="tuning-empty">No performance summary metrics are available for this session.</p>'}${provenance?`<p class="tuning-caption">${esc(provenance)}</p>`:""}${detail.map(t=>`<p class="tuning-caption">${esc(t)}</p>`).join("")}${has(id)?`<div class="tuning-actions"><button type="button" class="btn small" data-action="tuning-session" data-id="${esc(id)}"${keys.length?` data-keys="${esc(keys.join(","))}"`:""}>View recorded trends</button></div>`:""}</div></article>`;
 }
 const peakOrder=['peak_power_derived','peak_power_reported','peak_power_torque_model','peak_power_fuel_model','peak_torque','peak_boost','peak_rpm','peak_speed'];
 const traceOrder=['power_derived','torque','boost','power_reported','power_torque_model','iat','charge_air_temp','ignition_timing','rail_actual','rail_target','lpfp_actual','atf_temp','transmission_temp'];
 const contextLabel=v=>({unavailable:"No qualified running evidence",engine_running:"Engine-running observations",high_demand_observed:"High-demand observations (not a verified pull)"}[v]||"Recorded observations");
 const sessionName=s=>pretty(s?.name||s?.filename||"Recorded session");
 const sessionOption=(s)=>esc(sessionName(s)+(dateLabel(s.started_at)?" · "+dateLabel(s.started_at):"")+(list(s.traces).length?"":" · no scatter data"));
 const traceOf=(s,k)=>list(s?.traces).find(t=>t.key===k);
 const metricOf=(s,k)=>list(s?.metrics).find(m=>m.key===k);
 function comparisonCard(sessions){
  if(!sessions.length)return "";
  const traced=sessions.filter(s=>list(s.traces).length);
  const first=traced[0]||sessions[0], second=traced.find(s=>String(s.id)!==String(first.id));
  const options=(chosen)=>sessions.map(s=>`<option value="${esc(s.id)}" ${String(s.id)===String(chosen?.id)?"selected":""}>${sessionOption(s)}</option>`).join("");
  return `<div class="card tuning-session-comparison" id="tuning-session-compare"><div class="card-head"><div><h3>Compare recorded sessions</h3><p class="tuning-caption">Independent observations from up to two recordings. Differences in load, conditions and RPM matter.</p></div></div><div class="card-body"><div class="tuning-compare-controls"><label>First recording<select data-tuning-select="first" aria-label="First recording">${options(first)}</select></label><label>Second recording<select data-tuning-select="second" aria-label="Second recording"><option value="" ${second?"":"selected"}>None</option>${options(second)}</select></label></div><div class="tuning-compare-output"></div><div class="tuning-compare-controls tuning-scatter-controls"><label>RPM plot signal<select data-tuning-select="signal" aria-label="RPM plot signal"></select></label><label>Observed gear<select data-tuning-select="gear" aria-label="Observed gear"></select></label></div><div class="tuning-scatter-output"></div><p class="tuning-caption">Scatter points use actual matched observations (within 0.25 s), not a fitted power curve or dyno pull. Gear filtering requires an observed selected-gear value close in time to both RPM and signal; unqualified or missing gears are not inferred. No shift duration is calculated.</p></div></div>`;
 }
 function peakMatrix(first,second){
  const rows=peakOrder.map(key=>[metricOf(first,key),metricOf(second,key)]).filter(([a,b])=>a||b);
  const renderValue=m=>m?`${valueHTML(m.value,m.unit)}<span class="tuning-caption tuning-peak-source">${esc(format(m.samples??0))} qualified samples</span>`:'<span class="tuning-missing">Not logged</span>';
  return `<div class="tuning-comparison-context"><div><strong>${esc(sessionName(first))}</strong><p class="tuning-caption">${esc(contextLabel(first.context))}</p></div>${second?`<div><strong>${esc(sessionName(second))}</strong><p class="tuning-caption">${esc(contextLabel(second.context))}</p></div>`:""}</div>${rows.length?`<div class="tuning-table-wrap"><table class="tuning-table tuning-peak-table"><thead><tr><th scope="col">Observed maximum</th><th scope="col">First</th>${second?'<th scope="col">Second</th>':""}</tr></thead><tbody>${rows.map(([a,b])=>`<tr><th scope="row">${esc((a||b).label)}</th><td>${renderValue(a)}</td>${second?`<td>${renderValue(b)}</td>`:""}</tr>`).join("")}</tbody></table></div>`:'<p class="tuning-empty">No qualified performance peaks in the selected recording(s).</p>'}`;
 }
 function scatterPlot(selected,signal,gear){
  const traces=selected.map((s,i)=>({s,t:traceOf(s,signal),i})).filter(x=>x.t);
  const eligible=traces.map(x=>({...x,points:list(x.t.points).filter(p=>Array.isArray(p)&&typeof p[0]==="number"&&Number.isFinite(p[0])&&typeof p[1]==="number"&&Number.isFinite(p[1])&&(gear===""||String(p[3])===gear))}));
  const points=eligible.flatMap(x=>x.points);
  if(!points.length)return '<div class="tuning-reference-note"><strong>No qualified RPM scatter data</strong><p>Choose a logged signal or remove the gear filter. No points are estimated when the signal or matching RPM is absent.</p></div>';
  const label=traces[0].t.label,unit=traces[0].t.unit;
  let xmin=Math.min(...points.map(p=>p[0])),xmax=Math.max(...points.map(p=>p[0]));
  let ymin=Math.min(...points.map(p=>p[1])),ymax=Math.max(...points.map(p=>p[1]));
  const xpad=Math.max((xmax-xmin)*.08,50),ypad=Math.max((ymax-ymin)*.08,Math.abs(ymax)*.05,.1);
  xmin=Math.max(0,xmin-xpad);xmax+=xpad;ymin-=ypad;ymax+=ypad;
  const width=640,height=265,left=78,right=619,top=19,bottom=216;
  const fx=x=>left+(x-xmin)/(xmax-xmin)*(right-left),fy=y=>bottom-(y-ymin)/(ymax-ymin)*(bottom-top);
  const step=(a,b,i)=>a+(b-a)*i/4;
  let grid="",marks="";
  for(let i=0;i<5;i++){
   const x=step(xmin,xmax,i),y=step(ymin,ymax,i);
   grid+=`<line x1="${fx(x)}" y1="${top}" x2="${fx(x)}" y2="${bottom}"/><text x="${fx(x)}" y="${bottom+19}" text-anchor="middle">${esc(format(x))}</text><line x1="${left}" y1="${fy(y)}" x2="${right}" y2="${fy(y)}"/><text x="${left-9}" y="${fy(y)+4}" text-anchor="end">${esc(format(y))}</text>`;
  }
  for(const x of eligible){
   const cls=x.i===0?"tuning-point-first":"tuning-point-second";
   for(const p of x.points){
    const px=fx(p[0]),py=fy(p[1]),tooltip=`${sessionName(x.s)} · ${format(p[0])} RPM, ${format(p[1])} ${unit} · ${format(p[2])} s${p[3]==null?"":" · gear "+p[3]}`;
    marks+=x.i===0?`<circle class="${cls}" cx="${px}" cy="${py}" r="3.7"><title>${esc(tooltip)}</title></circle>`:`<rect class="${cls}" x="${px-3}" y="${py-3}" width="6" height="6"><title>${esc(tooltip)}</title></rect>`;
   }
  }
  const legend=selected.map((s,i)=>{
   const x=eligible.find(e=>e.i===i),count=x?.points.length||0;
   const keys=list(x?.t?.source_keys).filter(k=>typeof k==="string"&&k.length&&!k.includes(",")).slice(0,6);
   return `<div><i class="tuning-plot-key ${i===0?"first":"second"}"></i><strong>${esc(sessionName(s))}</strong><span class="tuning-caption">${x?`${format(count)} displayed of ${format(x.t.samples)} qualified pairs${gear?" (gear filter applied)":""}`:"Not logged"}</span>${keys.length?`<button type="button" class="text-link tuning-open-trace" data-action="tuning-session" data-id="${esc(s.id)}" data-keys="${esc(keys.join(","))}">View source timeline</button>`:""}</div>`;
  }).join("");
  return `<div class="tuning-scatter"><div class="tuning-scatter-title"><h3>${esc(label)} versus RPM</h3><span class="tuning-caption">${esc(unit)}</span></div><svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(label)} versus recorded engine RPM, scatter plot"><g class="tuning-plot-grid">${grid}</g><g>${marks}</g><text class="tuning-axis-label" x="${(left+right)/2}" y="254" text-anchor="middle">Engine RPM</text><text class="tuning-axis-label" transform="translate(17 ${(top+bottom)/2}) rotate(-90)" text-anchor="middle">${esc(unit)}</text></svg><div class="tuning-plot-legend">${legend}</div>${traces[0].t.notes?`<p class="tuning-caption">${esc(traces[0].t.notes)}</p>`:""}</div>`;
 }
 function bindComparison(host,sessions){
  const root=host.querySelector?.("#tuning-session-compare");if(!root)return;
  const ctl=k=>root.querySelector('[data-tuning-select="'+k+'"]');
  const first=ctl("first"),second=ctl("second"),signal=ctl("signal"),gear=ctl("gear");
  const output=root.querySelector(".tuning-compare-output"),scatter=root.querySelector(".tuning-scatter-output");
  const get=v=>sessions.find(s=>String(s.id)===String(v));
  const getSelected=()=>[get(first.value),get(second.value)].filter(Boolean);
  function updateGear(){
   const previous=gear.value,gs=[...new Set(getSelected().flatMap(s=>list(traceOf(s,signal.value)?.points).map(p=>p[3]).filter(v=>Number.isInteger(v))))].sort((a,b)=>a-b);
   gear.innerHTML='<option value="">All observations</option>'+gs.map(v=>`<option value="${v}">Gear ${v}</option>`).join("");
   if(gs.some(v=>String(v)===previous))gear.value=previous;
   gear.disabled=!gs.length;
   scatter.innerHTML=scatterPlot(getSelected(),signal.value,gear.value);
  }
  function update(){
   if(first.value===second.value)second.value="";
   const chosen=getSelected(),previous=signal.value;
   for(const option of second.options)option.disabled=option.value!==""&&option.value===first.value;
   const available=traceOrder.map(k=>chosen.map(s=>traceOf(s,k)).find(Boolean)).filter(Boolean);
   output.innerHTML=peakMatrix(chosen[0],chosen[1]);
   signal.innerHTML=available.length?available.map(t=>`<option value="${esc(t.key)}">${esc(t.label)} (${esc(t.unit)})</option>`).join(""):'<option value="">No qualified signals</option>';
   signal.disabled=!available.length;if(available.some(t=>t.key===previous))signal.value=previous;
   updateGear();
  }
  first.addEventListener("change",update);second.addEventListener("change",update);
  signal.addEventListener("change",updateGear);gear.addEventListener("change",()=>{scatter.innerHTML=scatterPlot(getSelected(),signal.value,gear.value);});
  update();
 }
 function sessionSection(data){
  const x=data.sessions??data.performance_sessions;
  const sessions=(Array.isArray(x)?x:obj(x)?list(x.records||x.sessions||x.items):[]).filter(obj);
  const count=Number(data.session_total??(obj(x)?x.total:sessions.length));
  const label=Number.isInteger(count)&&count>=sessions.length&&count>0?(count>sessions.length?` Latest ${format(sessions.length)} of ${format(count)} logs in this view.`:` · ${format(count)} log${count===1?"":"s"}`):"";
  const detail=[...notes(data.session_notes),...(obj(x)?notes(x.notes??x.note):[])];
  return `<section id="tuning-sessions" class="tuning-section"><div class="section-head"><div><h2>Recorded performance sessions</h2><p>Car Scanner observations and estimates from this vehicle, separate from APR's published figures.${esc(label)}</p></div><a href="#sessions" class="btn small">All sessions</a></div>${comparisonCard(sessions)}${sessions.length?`<div class="tuning-session-list">${sessions.map(sessionCard).join("")}</div>`:`<div class="card card-pad"><p class="tuning-empty">No performance-session summaries are available yet. Imported sessions remain accessible in Sessions &amp; logs.</p><div class="tuning-actions"><a class="btn small" href="#sessions">Browse recordings</a></div></div>`}<div class="tuning-reference-note"><strong>Telemetry limitations</strong><p>OBD-app horsepower and torque calculations, when present, are logged ECU/app estimates—not independently measured dynamometer results. Missing metrics are shown as not logged. Factory references are not a measured stock run of this vehicle. Session peaks from different loads and RPM are not a valid stock-to-tuned output comparison.</p>${detail.map(t=>`<p>${esc(t)}</p>`).join("")}</div></section>`;
 }
 function sourceCards(sources){
  if(!sources.length)return '<p class="tuning-empty">No external research sources have been recorded for these comparisons yet.</p>';
  return `<div class="tuning-source-list">${sources.map(s=>{const name=pretty(s.name||s.title||s.id||"Reference source"),info=notes(s.notes??s.note),checked=dateLabel(s.checked_at||s.as_of);return `<article class="tuning-source"><div>${sourceLink(s.url,name)||`<strong>${esc(name)}</strong>`}${checked?`<span class="tuning-caption">Checked ${esc(checked)}</span>`:""}</div>${info.map(t=>`<p class="tuning-caption">${esc(t)}</p>`).join("")}</article>`;}).join("")}</div>`;
 }
 function render(host,data){
  data=obj(data)?data:{};
  const vehicle=vehicleName(data.vehicle),asof=dateLabel(data.as_of||data.checked_at||data.last_checked),sources=list(data.sources).filter(obj),disclaimer=notes(data.notes??data.note);
  const hasComparisons=obj(data.ecu)||obj(data.tcu);
  const hero=`<section class="tuning-hero"><div><h1>APR Tuning</h1><p>${vehicle?esc(vehicle)+" · ":""}Stock and APR engine &amp; transmission calibration references.</p></div>${asof?`<span class="tuning-scope">Research checked ${esc(asof)}</span>`:""}</section>`;
  host.innerHTML=`<div class="tuning-page">${hero}<nav class="tuning-jumps" aria-label="Tuning page sections"><button type="button" data-tuning-jump="ecu">ECU comparison</button><button type="button" data-tuning-jump="tcu">TCU comparison</button><button type="button" data-tuning-jump="sessions">Recorded sessions</button></nav>${installationCard(data.installation)}${!hasComparisons&&data.message?`<div class="notice"><p>${esc(data.message)}</p></div>`:""}${comparisonSection("ecu",data.ecu,"ECU calibration")}${comparisonSection("tcu",data.tcu,"TCU calibration")}${sessionSection(data)}<section class="tuning-section"><div class="section-head"><div><h2>Sources &amp; comparison notes</h2><p>Open the referenced material for original conditions and qualifications.</p></div></div><div class="card"><div class="card-body">${sourceCards(sources)}</div></div><div class="tuning-reference-note"><strong>Published figures are reference values</strong><p>Power and torque claims can depend on fuel, calibration, test vehicle, correction method and conditions. They do not guarantee output on this particular SQ5.</p>${disclaimer.map(t=>`<p>${esc(t)}</p>`).join("")}</div></section></div>`;
  const rawSessions=data.sessions??data.performance_sessions;
  bindComparison(host,(Array.isArray(rawSessions)?rawSessions:obj(rawSessions)?list(rawSessions.records||rawSessions.sessions||rawSessions.items):[]).filter(obj));
  if(typeof host.querySelectorAll==="function")host.querySelectorAll("[data-tuning-jump]").forEach(button=>button.addEventListener("click",()=>{
    const section=host.querySelector("#tuning-"+button.dataset.tuningJump);
    if(section){section.scrollIntoView({block:"start",behavior:"auto"});section.setAttribute("tabindex","-1");section.focus({preventScroll:true});}
  }));
 }
 window.SQ5Tuning={render};
})();
