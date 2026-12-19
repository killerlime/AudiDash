"use strict";
const $=s=>document.querySelector(s);
const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
const icons={
 home:'<path d="M3 10.5 12 3l9 7.5v10H15v-6H9v6H3z"/>',
 logs:'<rect x="4" y="3.5" width="16" height="17" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>',
 chart:'<path d="M4 19V5m0 14h17M7 15l4-4 3 2 6-7"/>',
 health:'<path d="M3 12h4l2-6 4 12 3-8h5"/><path d="M3 5v14h18"/>',
 service:'<path d="m14 6 4-4a6 6 0 0 1-7.2 8.5l-7.1 7.1a2.1 2.1 0 0 0 3 3l7.1-7.1A6 6 0 0 0 22 6.4L18 10Z"/>',
 vehicle:'<path d="M3 12l2-5h14l2 5v7H3zM5 19v2M19 19v2M3 12h18M6 15h2M16 15h2"/>',
 refresh:'<path d="M20 7v5h-5M4 17v-5h5"/><path d="M5.5 9a7 7 0 0 1 13-2l1.5 3M4 14l1.5 3a7 7 0 0 0 13-2"/>',
 upload:'<path d="M12 16V4m-5 5 5-5 5 5M4 16v4h16v-4"/>',
 arrow:'<path d="M5 12h14m-6-6 6 6-6 6"/>',
 chevron:'<path d="m9 6 6 6-6 6"/>',
 clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
 fuel:'<path d="M4 21V4h10v17M2 21h14M7 7h4v5H7zm7 0h3l3 4v7a2 2 0 0 1-4 0v-3"/><path d="M18 8v3h2"/>',
 boost:'<path d="M4 18a8 8 0 1 1 16 0M12 15l4-6"/><circle cx="12" cy="15" r="1.5"/>',
 thermal:'<path d="M9 14.5V5a3 3 0 0 1 6 0v9.5a5 5 0 1 1-6 0Z"/><path d="M12 8v10"/>',
 spark:'<path d="m13 2-8 12h6l-1 8 9-13h-6z"/>',
 file:'<path d="M6 3h8l4 4v14H6zM14 3v5h4M9 12h6M9 16h6"/>',
 info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 7h.01"/>',
 alert:'<path d="m12 3 9 17H3zM12 9v5M12 17h.01"/>',
 check:'<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
 add:'<path d="M12 5v14M5 12h14"/>',
 trash:'<path d="M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7"/>',
 search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4 4"/>',
 settings:'<path d="M5 3v18M12 3v18M19 3v18M2 8h6M9 15h6M16 7h6"/>',
 close:'<path d="m6 6 12 12M18 6 6 18"/>'
};
function icon(k){return `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[k]||icons.info}</svg>`;}
const pages=[["overview","Overview","Home","home"],["live","Live telemetry","Live","spark"],["health","Health & events","Health","health"],["trends","Performance & trends","Trends","chart"],["tuning","APR Tuning","APR","spark"],["sessions","Sessions & logs","Logs","logs"],["fuel","Fuel & E85","Fuel","fuel"],["insights","Trips & insights","Trips","clock"],["maintenance","Maintenance","Service","service"],["ownership","Ownership & build","Build","file"],["about","About","About","info"],["vehicle","Vehicle & settings","Settings","settings"]];
const state={page:"overview",overview:null,sessions:[],sync:null,selected:null,sessionSearch:"",sessionFilter:"",sensors:[],keys:[],series:[],sensorSearch:"",range:"all",token:0,chartToken:0,importing:false,trendSession:null};
const pageEl=$("#page");
function display(v, max=3){
 if(v===null||v===undefined||v==="")return "—";
 if(typeof v==="boolean")return v?"Yes":"No";
 const x=typeof v==="number"?v:Number(v);
 if(!Number.isFinite(x)||typeof v==="string"&&v.trim()==="")return String(v);
 return new Intl.NumberFormat("en-US",{maximumFractionDigits:max}).format(x);
}
function dateFmt(v,short=false){
 if(!v)return "—";
 const d=new Date(v);
 if(Number.isNaN(d.getTime()))return String(v);
 return d.toLocaleString("en-US",short?{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"}:{year:"numeric",month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
}
// Distinguish an actual cluster reading from an estimate or a manual profile entry.
function odometerPresentation(v={}){
 const source=v.odometer_source,estimated=v.odometer_estimated===true||source==="estimated";
 if(v.odometer==null||v.odometer==="")return {label:"Odometer",detail:"No reading recorded",sessionId:null};
 let label=estimated?"Estimated odometer":"Recorded odometer";
 let detail=estimated?"Owner estimate":source==="manual"?"Owner-entered reading":source==="car_scanner_cluster"?"Verified cluster · Car Scanner":source==="android_live_cluster"?"Verified cluster · live telemetry":"Source not recorded";
 const auto=!estimated&&(source==="car_scanner_cluster"||source==="android_live_cluster");
 if(auto)label="Cluster odometer";
 if(v.odometer_observed_at&&!Number.isNaN(new Date(v.odometer_observed_at).getTime()))detail+=" · "+dateFmt(v.odometer_observed_at);
 const sid=v.odometer_session_id;
 return {label,detail,sessionId:auto&&Number.isSafeInteger(sid)&&sid>0?sid:null};
}
function odometerProvenance(v,includeAutoStatus=false){
 const info=odometerPresentation(v),status=includeAutoStatus&&typeof v.odometer_auto_enabled==="boolean"?(v.odometer_auto_enabled?"Automatic updates enabled for verified cluster readings.":"Automatic cluster updates not enabled."):"";
 return `<div class="odometer-provenance"><span>${esc(info.detail)}</span>${info.sessionId!=null?`<button type="button" class="text-link" data-action="odometer-session" data-id="${esc(info.sessionId)}">Source session ${icon("chevron")}</button>`:""}${status?`<span class="odometer-status">${esc(status)}</span>`:""}</div>`;
}
function omitUnchangedOdometer(obj,v){
 // Saving unrelated profile settings must not replace a fresher reading
 // captured while the settings form was open.
 const original=v.odometer==null||v.odometer===""?null:Number(v.odometer);
 if(obj.odometer===original&&obj.odometer_estimated===(v.odometer_estimated===true)){
  delete obj.odometer;delete obj.odometer_estimated;
 }
 return obj;
}
function dayFmt(v){if(!v)return "—";const m=String(v).match(/^(\d{4})-(\d{2})-(\d{2})/);if(m){const d=new Date(+m[1],+m[2]-1,+m[3]);return d.toLocaleDateString("en-US",{month:"short",day:"numeric",year:"numeric"});}return String(v);}
function duration(v){if(v==null||!Number.isFinite(Number(v)))return "—";let s=Math.round(+v);let h=Math.floor(s/3600),m=Math.floor(s%3600/60);return (h?h+"h ":"")+(m?m+"m ":"")+(h||m?s%60+"s":s+"s");}
const titleCase=v=>String(v??"").replace(/[_-]/g," ").replace(/\b\w/g,x=>x.toUpperCase());
function statusType(status){
 const s=String(status||"").toLowerCase();
 if(/fail|error|attention|overdue|critical/.test(s))return "bad";
 if(/pending|decode|soon|review|waiting|queued|due|syncing|warn/.test(s))return "warn";
 if(/complete|^ok$|ready|pass|current|success|good/.test(s))return "ok";
 return "neutral";
}
function pill(status,label){return `<span class="pill ${statusType(status)}"><span class="status-dot"></span>${esc(label||titleCase(status||"unknown"))}</span>`;}
function empty(title,msg,button="",ico="info",tight=false){return `<div class="empty ${tight?"tight":""}"><div class="dot-icon">${icon(ico)}</div><h3>${esc(title)}</h3><p>${esc(msg)}</p>${button}</div>`;}
function notice(msg,type=""){return `<div class="notice ${esc(type)}">${icon(type==="warn"||type==="error"?"alert":"info")}<p>${esc(msg)}</p></div>`;}
function button(label,action,kind="",ico=""){return `<button type="button" class="btn ${kind}" data-action="${esc(action)}">${ico?icon(ico):""}${esc(label)}</button>`;}
function link(label,action){return `<button type="button" class="text-link" data-action="${esc(action)}">${esc(label)}${icon("arrow")}</button>`;}
function pageHead(title,sub,actions=""){return `<div class="page-head"><div><h1>${esc(title)}</h1><p>${esc(sub)}</p></div><div class="page-actions">${actions}</div></div>`;}
function sectionHead(title,action="",sub=""){return `<div class="section-head"><div><h2>${esc(title)}</h2>${sub?`<p>${esc(sub)}</p>`:""}</div>${action}</div>`;}
function toast(msg,kind=""){const el=document.createElement("div");el.className="toast "+kind;el.innerHTML=icon(kind==="error"?"alert":kind==="success"?"check":"info")+`<span>${esc(msg)}</span>`;$("#toast-region").append(el);setTimeout(()=>el.remove(),6000);}
async function api(path,options={}){
 const r=await fetch(path,{cache:"no-store",...options});
 const raw=await r.text();let data={};
 try{data=raw?JSON.parse(raw):{};}catch{if(!r.ok)throw Error(raw.slice(0,200)||`HTTP ${r.status}`);throw Error("Unexpected response from garage server");}
 if(!r.ok)throw Error(data.error||data.message||`HTTP ${r.status}`);
 return data;
}
const jsonOpts=(method,obj)=>({method,headers:{"Content-Type":"application/json"},body:JSON.stringify(obj)});
function nav(){
 let markup=(mobile)=>pages.map(([key,name,mini,ico])=>`<a href="#${key}" class="nav-button ${state.page===key?"active":""}" ${state.page===key?'aria-current="page"':""} aria-label="${esc(name)}">${icon(ico)}<span>${esc(mobile?mini:name)}</span></a>`).join("");
 $("#side-nav").innerHTML=`<div class="nav-list">${markup(false)}</div>`;
 const mob=$("#mobile-nav"),offset=mob.scrollLeft;mob.innerHTML=markup(true);mob.scrollLeft=offset;
 const active=mob.querySelector(".active");if(active&&mob.clientWidth){const m=mob.getBoundingClientRect(),a=active.getBoundingClientRect();if(a.left<m.left||a.right>m.right)mob.scrollLeft+=(a.left+a.right-m.left-m.right)/2;}
 const side=$("#side-nav"),selected=side.querySelector(".active");if(selected&&side.clientHeight){const m=side.getBoundingClientRect(),a=selected.getBoundingClientRect();if(a.top<m.top)side.scrollTop-=m.top-a.top;if(a.bottom>m.bottom)side.scrollTop+=a.bottom-m.bottom;}
 $("#crumb-page").textContent=pages.find(x=>x[0]===state.page)?.[1]||"Garage";
}
function syncUI(){
 const s=state.sync||state.overview?.sync||{};
 const typ=statusType(s.status);let lab=s.status==="ok"?"LAN collector ready":s.status==="syncing"?"LAN sync running":s.status==="disabled"?"LAN collector off":s.status==="waiting"?"LAN collector waiting":s.status==="error"?"LAN collector error":s.status?titleCase(s.status):"No LAN collector status";
 $("#connection-badge").className="pill "+typ;
 $("#connection-badge").innerHTML=`<span class="status-dot"></span>${esc(lab)}`;
 $("#side-sync-dot").className="status-dot "+(typ==="ok"?"ok":typ==="warn"||typ==="bad"?"warn":"");
 $("#side-sync").textContent=lab;
}
function profileUI(){
 const v=state.overview?.vehicle||{};$("#nav-vehicle").textContent=v.name||"2018 SQ5";$("#nav-tune").textContent=v.tune||v.engine||"Vehicle profile";
 syncUI();
}
async function refreshOverview(){state.overview=await api("/api/overview?include_findings=0");state.sync=state.overview.sync||state.sync;profileUI();}
async function refreshSessions(){const data=await api("/api/sessions");state.sessions=data.sessions||[];if(state.selected!==null&&!state.sessions.some(x=>String(x.id)===String(state.selected)))state.selected=null;}
function sessionById(id){return state.sessions.find(x=>String(x.id)===String(id));}
function go(page){if(!pages.some(x=>x[0]===page))return;location.hash=page;if(state.page===page)renderPage();}
function current(){let h=location.hash.replace(/^#/,"");return pages.some(x=>x[0]===h)?h:"overview";}
async function renderPage(){
 window.SQ5Live?.unmount();
 const tok=++state.token;state.page=current();nav();pageEl.innerHTML='<div class="loading-panel"><div class="spinner"></div><p>Loading garage…</p></div>';
 try{
  if(state.page==="overview"){await refreshOverview();if(tok===state.token)renderOverview();}
  else if(state.page==="live"){if(tok===state.token)window.SQ5Live.mount(pageEl,{api});}
  else if(state.page==="sessions"){await refreshSessions();if(tok===state.token){if(state.selected==null&&state.sessions.length)state.selected=state.sessions[0].id;renderSessions();loadSessionDetail();}}
  else if(state.page==="trends"){await refreshSessions();if(tok===state.token){if(state.selected==null&&state.sessions.length)state.selected=(state.sessions.find(s=>s.sample_count>0)||state.sessions[0]).id;renderTrendsShell();await loadTrendSensors();}}
  else if(state.page==="tuning"){const [reference,recorded]=await Promise.all([api("/api/tuning"),api("/api/tuning-sessions").catch(()=>({sessions:[],notes:["Performance-session summaries are temporarily unavailable. Existing recordings remain available in Sessions & logs."]}))]);if(tok===state.token)window.SQ5Tuning.render(pageEl,{...reference,sessions:recorded.sessions||[],session_notes:recorded.notes||[],session_total:recorded.total});}
  else if(state.page==="health"){let data=await api("/api/garage-health");if(tok===state.token)window.SQ5Health.render(pageEl,data);}
  else if(state.page==="insights"){let data=await api("/api/insights");if(tok===state.token)window.SQ5Health.renderInsights(pageEl,data);}
  else if(state.page==="fuel"){let data=await api("/api/fuel");if(tok===state.token)window.SQ5Records.renderFuel(pageEl,data,{api,toast,refresh:()=>state.page==="fuel"&&renderPage()});}
  else if(state.page==="ownership"){let data=await api("/api/ownership");if(tok===state.token)window.SQ5Records.renderOwnership(pageEl,data,{api,toast,refresh:()=>state.page==="ownership"&&renderPage()});}
  else if(state.page==="maintenance"){let [data,about]=await Promise.all([api("/api/maintenance"),api("/api/about").catch(()=>null)]);if(tok===state.token)renderMaintenance(data,about);}
  else if(state.page==="vehicle"){await refreshOverview();if(tok===state.token)renderVehicle();}
  else if(state.page==="about"){let data=await api("/api/about");if(tok===state.token)window.SQ5About.render(pageEl,data);}
 }catch(e){if(tok===state.token)pageEl.innerHTML=pageHead("Unable to load this page","The garage server could not complete the request.")+`<div class="card">${empty("Request failed",e.message,button("Try again","reload","primary","refresh"),"alert")}</div>`;}
 if(tok===state.token)window.scrollTo({top:0,behavior:"instant"});
}
function classifyMetric(observations,pattern,exclude=null){return observations.find(x=>pattern.test((x.label||"")+" "+(x.key||""))&&(!exclude||!exclude.test((x.label||"")+" "+(x.key||""))));}
function chooseMetrics(latest){
 const specs=[
  ["Boost pressure","boost","--heritage-accent",/gauge boost|boost \(gauge\)|boost pressure|boost actual/i,/target|command|desired|status|requested|sensor.*b\b/i],
  ["Engine RPM","boost","--heritage-accent",/engine rpm|\brpm\b|engine.speed/i,/input|output|target|desired|shaft/i],
  ["Fuel rail pressure","fuel","--metric-fuel",/rail.*(pressure|actual)|fuel rail|rail_actual/i,/target|command|desired|temperature|temp|error|requested/i],
  ["Mixture / lambda","fuel","--metric-fuel",/lambda|wideband.*equiv|o2.*equivalence|mixture/i,/target|command|desired|requested/i],
  ["Engine oil temperature","thermal","--metric-thermal",/engine oil|oil.temperature|oil temp/i,/sump|pressure|level/i],
  ["Coolant temperature","thermal","--metric-thermal",/coolant/i,/target|command|sensor\s*2/i]
 ];
 let used=new Set();
 let result=specs.map(([fallback,ico,col,pat,exc])=>{let x=fallback==="Engine RPM"?(latest.find(a=>a.key==="rpm"&&!/x1000|×1000/i.test(a.unit||""))||classifyMetric(latest,pat,exc)):fallback==="Boost pressure"?(latest.find(a=>a.key==="boost_gauge")||classifyMetric(latest,pat,exc)):classifyMetric(latest,pat,exc);if(x&&used.has(x.key))x=null;if(x)used.add(x.key);return {fallback,ico,col,x};});
 return result;
}
function metricTile({fallback,ico,col,x}){
 let unit=x?.unit||"";let n=x?.value;let lab=x?.label||fallback;
 if(x&&fallback==="Engine RPM"&&/x\s*1000|×\s*1000|1e3/i.test(unit+" "+lab)&&Number.isFinite(Number(n))){n=Number(n)*1000;unit="rpm";lab="Engine RPM";}
 let val=n===undefined||n===null?"—":display(n,Math.abs(+n)>=100?1:3);
 if(x&&fallback==="Boost pressure"&&/gauge|relative/i.test(x.key+" "+lab)&&/psi/i.test(unit)&&Number.isFinite(Number(n)))val=(Math.abs(Number(n))<.05?0:Number(n)).toFixed(1);
 return `<div class="tile metric ${x?"":"missing"}" style="--accent:var(${col})"><div class="metric-name"><span>${esc(lab)}</span>${icon(ico)}</div><div class="metric-value"><strong title="${esc(val)}">${esc(val)}</strong><span class="unit">${esc(unit)}</span></div><div class="metric-meta">${x?esc(dateFmt(x.recorded_at,true)):"No sample available"}</div></div>`;
}
// Render diagnostics independently of the initial Overview response.
function overviewFindingsMarkup(findings){
 return findings.length?findings.slice(0,3).map(f=>`<div class="line-item"><div class="dot-icon">${icon("health")}</div><div class="line-main"><strong>${esc(f.title)}</strong><p>${esc(f.detail)}</p></div>${pill(f.severity)}</div>`).join(""):empty("No findings to display","Upload a log or diagnostic report to review available evidence.","","health",true);
}
async function loadOverviewFindings(target){
 if(!target)return;
 try{
  const report=await api("/api/health");
  if(!Array.isArray(report.findings))throw Error("Unexpected diagnostic response");
  if(target.isConnected&&state.page==="overview")target.innerHTML=overviewFindingsMarkup(report.findings);
 }catch(e){
  if(target.isConnected&&state.page==="overview")target.innerHTML=empty("Diagnostic findings unavailable",e.message,button("Try again","reload","small","refresh"),"alert",true);
 }finally{if(target.isConnected)target.setAttribute("aria-busy","false");}
}
function renderOverview(){
 const o=state.overview||{},v=o.vehicle||{},s=o.stats||{},latest=o.latest||[],records=o.maintenance||[],due=o.due||[];
 const hasData=latest.length>0;const profile=[v.year,v.engine,v.tune].filter((x,i,a)=>x&&a.indexOf(x)===i);
 pageEl.innerHTML=`<div class="hero"><div class="hero-identity"><span class="fox-crest" role="img" aria-label="Fox heritage emblem"><span class="fox-art" aria-hidden="true"><i class="fox-ear left"></i><i class="fox-ear right"></i><i class="fox-mask left"></i><i class="fox-mask right"></i><i class="fox-eye left"></i><i class="fox-eye right"></i><i class="fox-nose"></i></span></span><div class="hero-copy"><h1>${esc(v.name||"Your vehicle")}</h1><div class="hero-meta">${profile.map(x=>`<span>${esc(x)}</span>`).join("")}</div></div></div><div class="hero-odo"><small>${esc(odometerPresentation(v).label)}</small><strong>${esc(display(v.odometer,0))} <span class="unit">${v.odometer==null?"":"mi"}</span></strong>${odometerProvenance(v)}<button class="text-link" data-action="nav-vehicle">Edit profile ${icon("chevron")}</button></div></div>
 <div class="status-strip"><span class="status-dot ${hasData?"ok":""}"></span><strong>${hasData?"Latest captured data":"No telemetry loaded"}</strong>${hasData?`<span>·</span><span>${esc(s.latest_at?dateFmt(s.latest_at):"Recording time unavailable")}</span><span>·</span><span>${esc(s.latest_source||"Imported source")}</span>`:"<span>·</span><span>Import recorded data to populate this overview.</span>"}</div>
 ${sectionHead("Recorded signals",link("View trends","nav-trends"),latest.length?"Latest values available from uploaded data.":"Readings will appear when a compatible log is imported.")}
 <div class="grid-3">${chooseMetrics(latest).map(metricTile).join("")}</div>
 ${sectionHead("Garage activity",link("All sessions","nav-sessions"))}<div class="grid-3">
 <div class="tile stat-tile"><small>Imported sessions</small><strong class="stat-number">${display(s.sessions??0,0)}</strong></div>
 <div class="tile stat-tile"><small>Recorded samples</small><strong class="stat-number">${display(s.samples??0,0)}</strong></div>
 <div class="tile stat-tile"><small>Source files</small><strong class="stat-number">${display(s.raw_files??0,0)}</strong></div></div>
 ${sectionHead("Health & service")}<div class="grid-2">
 <div class="card"><div class="card-head"><h2>Diagnostic findings</h2>${link("View health","nav-health")}</div><div class="card-body" id="overview-findings" aria-live="polite" aria-busy="true"><p>Checking diagnostic findings…</p></div></div>
 <div class="card"><div class="card-head"><h2>Service reminders</h2>${link("Maintenance","nav-maintenance")}</div><div class="card-body">${due.length?due.slice(0,3).map(d=>`<div class="line-item"><div class="line-main"><strong>${esc(d.service)}</strong><p>${esc(d.detail)}</p></div>${pill(d.status,dueStatusLabel(d))}</div>`).join(""):empty("No due items recorded","Add completed maintenance and set your vehicle mileage to track service.",button("Log service","add-maintenance","small","add"),"service",true)}
 ${records.length?`<div class="line-item"><div class="dot-icon">${icon("clock")}</div><div class="line-main"><strong>Latest service</strong><p>${esc(records[0].service||"Service record")} · ${esc(dayFmt(records[0].date))}</p></div></div>`:""}</div></div></div>
 ${sectionHead("Vehicle analysis")}<div class="grid-3 overview-tools">${[
 ["Live telemetry","Monitor the latest phone-supplied readings and stream status.","live","spark"],
 ["APR tuning & sessions","Compare published output with qualified recordings.","tuning","spark"],
 ["Fuel & E85","Track fuel purchases and ethanol blend calculations.","fuel","fuel"],
 ["Trips & insights","See actual recorded driving and operating time.","insights","clock"],
 ["Health & events","Explore signal coverage, changes and recorded events.","health","health"],
 ["Ownership & build","Record modifications, part numbers and ownership expenses.","ownership","file"]
 ].map(([title,detail,key,ico])=>`<a href="#${key}" class="tile overview-tool"><span class="dot-icon">${icon(ico)}</span><div><strong>${esc(title)}</strong><p>${esc(detail)}</p></div>${icon("chevron")}</a>`).join("")}</div>
 ${sectionHead("Import a recording")} ${dropZone()}<p class="footer-note">This page shows previously recorded data. No live ECU stream is connected through the browser.</p>`;
 bindDrop();
 // Let the browser paint the primary cards before starting diagnostic work.
 const findingsTarget=$("#overview-findings");
 requestAnimationFrame(()=>setTimeout(()=>{
  if(findingsTarget?.isConnected&&state.page==="overview")loadOverviewFindings(findingsTarget);
 },0));
}
function dropZone(){return `<div class="drop-zone" id="drop-zone"><div class="drop-copy"><div class="dot-icon">${icon("upload")}</div><div><h3>Import Car Scanner recordings</h3><p>Choose or drop CSV / BRC files. Original exports are retained by the garage.</p></div></div>${button("Choose files","import","primary","upload")}</div>`;}
function bindDrop(){const d=$("#drop-zone");if(!d)return;["dragenter","dragover"].forEach(e=>d.addEventListener(e,x=>{x.preventDefault();d.classList.add("dragging");}));["dragleave","drop"].forEach(e=>d.addEventListener(e,x=>{x.preventDefault();d.classList.remove("dragging");}));d.addEventListener("drop",e=>importFiles(e.dataTransfer.files));}
function filteredSessions(){const q=state.sessionSearch.toLowerCase().trim();return state.sessions.filter(s=>(!state.sessionFilter||s.status===state.sessionFilter)&&(!q||[s.name,s.source,s.filename,s.status,s.notes,s.started_at].some(x=>String(x||"").toLowerCase().includes(q))));}
function sessionRows(){
 const filtered=filteredSessions();if(!filtered.length)return empty(state.sessions.length?"No matching sessions":"No recordings yet",state.sessions.length?"Try a different search or status.":"Export from Car Scanner and upload a CSV or BRC file to start.",state.sessions.length?"":button("Import logs","import","primary","upload"),"logs");
 return `<div class="table-wrap"><table class="data-table"><thead><tr><th>Recording</th><th>Samples</th><th>Status</th></tr></thead><tbody>${filtered.map(s=>`<tr class="selectable ${String(s.id)===String(state.selected)?"selected":""}" tabindex="0" data-session="${esc(s.id)}" aria-label="Select ${esc(s.name||s.filename)}"><td><strong>${esc(s.name||s.filename||"Recording")}</strong><span class="sub">${esc(dateFmt(s.started_at,true))} · ${esc(s.source||"Imported")}</span></td><td class="num">${display(s.sample_count??0,0)}</td><td>${pill(s.status)}</td></tr>`).join("")}</tbody></table></div>`;
}
function renderSessions(){
 const statuses=[...new Set(state.sessions.map(s=>s.status).filter(Boolean))];
 pageEl.innerHTML=pageHead("Sessions & logs","Browse uploaded recordings and inspect their available sensors.",button("Import files","import","primary","upload"))+dropZone()+`<div class="session-layout"><div class="card"><div class="card-head"><h2>Recordings</h2><small>${state.sessions.length} total</small></div><div class="toolbar"><input id="session-search" class="search-input" placeholder="Search recordings" aria-label="Search recordings" value="${esc(state.sessionSearch)}"><select id="session-filter" aria-label="Filter status"><option value="">All statuses</option>${statuses.map(s=>`<option value="${esc(s)}" ${s===state.sessionFilter?"selected":""}>${esc(titleCase(s))}</option>`).join("")}</select></div><div id="session-table">${sessionRows()}</div></div><div class="card session-detail" id="session-detail">${empty("Select a recording","Details and available sensors will appear here.","","logs")}</div></div>`;
 bindDrop();
 $("#session-search").addEventListener("input",e=>{state.sessionSearch=e.target.value;$("#session-table").innerHTML=sessionRows();});
 $("#session-filter").addEventListener("change",e=>{state.sessionFilter=e.target.value;$("#session-table").innerHTML=sessionRows();});
}
async function loadSessionDetail(){
 const host=$("#session-detail"),s=sessionById(state.selected);if(!host||!s)return;
 host.innerHTML=`<div class="card-head"><h2>Session details</h2>${pill(s.status)}</div><div class="card-body"><h3>${esc(s.name||s.filename)}</h3><p class="muted text-sm">${esc(s.filename||s.source||"")}</p><div class="stats-row"><div class="mini-stat"><small>Duration</small><strong>${duration(s.duration_s)}</strong></div><div class="mini-stat"><small>Sensors</small><strong>${display(s.sensor_count??0,0)}</strong></div><div class="mini-stat"><small>Samples</small><strong>${display(s.sample_count??0,0)}</strong></div><div class="mini-stat"><small>Source</small><strong style="font-size:14px">${esc(s.source||"—")}</strong></div></div><div class="details-list"><div>Started<strong>${esc(dateFmt(s.started_at))}</strong></div><div>Ended<strong>${esc(dateFmt(s.ended_at))}</strong></div>${s.notes?`<div>Notes<strong>${esc(s.notes)}</strong></div>`:""}</div><div style="margin-top:15px">${button("Open trends","selected-trends","primary","chart")}</div><div id="session-sensors" class="section-head"><h3>Available sensors</h3><small>Loading…</small></div><div id="session-sensor-list"></div></div>`;
 try{let d=await api("/api/sensors?session_id="+encodeURIComponent(s.id));if(state.page!=="sessions"||String(state.selected)!==String(s.id))return;let a=d.sensors||[];$("#session-sensors").innerHTML=`<h3>Available sensors</h3><small>${a.length}</small>`;$("#session-sensor-list").innerHTML=a.length?a.slice(0,12).map(x=>`<div class="line-item"><div class="line-main"><strong>${esc(x.label||x.key)}</strong><p>${display(x.count,0)} values · ${esc(x.unit||"No unit")}</p></div><div class="line-end">${display(x.min)} – ${display(x.max)}</div></div>`).join(""):notice(s.status==="pending_decode"?"Original file is retained. A supported CSV export is needed for immediate charting.":"This session contains no decoded sensor values yet.");}catch(e){if($("#session-sensor-list"))$("#session-sensor-list").innerHTML=notice(e.message,"warn");}
}
const Presets={Boost:/boost|manifold.*pressure|barometric/i,Fuel:/rail|fuel pressure|fuel.*trim|supply pressure/i,Mixture:/lambda|equiv|afr|mixture|wideband/i,Temperatures:/temp|coolant|thermal|charge air/i,Ignition:/knock|timing|ignition|retard/i,Misfires:/misfire/i,Transmission:/gear|transmission|shaft|atf/i};
function trendOptions(){return state.sessions.map(s=>`<option value="${esc(s.id)}" ${String(s.id)===String(state.selected)?"selected":""}>${esc(s.name||s.filename||"Recording")} · ${esc(dateFmt(s.started_at,true))}</option>`).join("");}
function renderTrendsShell(){
 pageEl.innerHTML=pageHead("Performance & trends","Review recorded sensor readings over time. Select a recording, then compare measured and requested values.",button("Import files","import","","upload"));
 if(!state.sessions.length){pageEl.innerHTML+=`<div class="card">${empty("No recordings to chart","Import Car Scanner CSV logs to review sensor trends and comparisons.",button("Choose files","import","primary","upload"),"chart")}</div>`;return;}
 pageEl.innerHTML+=`<div class="card card-pad" style="margin-bottom:14px"><div class="toolbar" style="padding:0"><label for="trend-session" class="muted">Recording</label><select id="trend-session" style="flex:1;min-width:180px">${trendOptions()}</select><label for="time-range" class="muted">Window</label><select id="time-range"><option value="all" ${state.range==="all"?"selected":""}>Full session</option><option value="30" ${state.range==="30"?"selected":""}>Last 30 s</option><option value="60" ${state.range==="60"?"selected":""}>Last 60 s</option><option value="300" ${state.range==="300"?"selected":""}>Last 5 min</option></select></div></div>
 <div class="trends-layout"><div id="chart-area"><div class="card">${empty("Loading sensors","Checking the selected recording.","","chart")}</div></div><aside class="sensor-side"><div class="card"><div class="card-head"><h2>Signals</h2><small id="sensor-count">—</small></div><div class="card-body" style="padding:12px"><input id="sensor-search" class="search-input" aria-label="Search sensors" placeholder="Search sensors" style="width:100%" value="${esc(state.sensorSearch)}"><div class="preset-row">${Object.keys(Presets).map(p=>`<button class="chip" data-preset="${esc(p)}">${esc(p)}</button>`).join("")}</div><small>Select up to six signals</small></div><div class="sensor-list" id="sensor-list">${empty("Loading sensors","Reading recording metadata.","","info",true)}</div></div><p class="footer-note">Series with different units or pressure references are shown separately. Native boost-target reference is not yet validated for tracking comparisons.</p></aside></div>`;
 $("#trend-session").addEventListener("change",e=>{state.selected=e.target.value;state.keys=[];state.trendSession=null;state.sensorSearch="";$("#sensor-search").value="";loadTrendSensors();});
 $("#time-range").addEventListener("change",e=>{state.range=e.target.value;renderCharts();});
 $("#sensor-search").addEventListener("input",e=>{state.sensorSearch=e.target.value;renderSensorList();});
}
async function loadTrendSensors(){
 if(!$("#chart-area")||state.selected==null)return;
 let id=state.selected,token=++state.chartToken;state.series=[];
 $("#chart-area").innerHTML='<div class="card loading-panel"><div class="spinner"></div><p>Loading signals…</p></div>';
 try{let d=await api("/api/sensors?session_id="+encodeURIComponent(id));if(token!==state.chartToken||state.page!=="trends")return;state.sensors=d.sensors||[];if(String(state.trendSession)!==String(id)){state.trendSession=id;state.keys=[];}
  state.keys=state.keys.filter(k=>state.sensors.some(s=>s.key===k));
  if(!state.keys.length&&state.sensors.length){let picks=state.sensors.filter(s=>/boost.*(actual|target)|gauge boost|rail.*(actual|target)|lambda.*actual|engine rpm/i.test(s.label||s.key));state.keys=(picks.length?picks:state.sensors).slice(0,4).map(s=>s.key);}
  renderSensorList();await loadSeries();
 }catch(e){if(token===state.chartToken&&$("#chart-area"))$("#chart-area").innerHTML=`<div class="card">${empty("Unable to load signals",e.message,button("Retry","reload","primary"),"alert")}</div>`;}
}
function renderSensorList(){
 const list=$("#sensor-list");if(!list)return;const q=state.sensorSearch.toLowerCase(),sensors=state.sensors.filter(s=>!q||(s.label+" "+s.key+" "+s.unit).toLowerCase().includes(q));
 $("#sensor-count").textContent=state.keys.length+" / "+state.sensors.length;
 list.innerHTML=sensors.length?sensors.map(s=>`<label class="sensor-row"><input type="checkbox" data-sensor="${esc(s.key)}" ${state.keys.includes(s.key)?"checked":""}><div><div class="name">${esc(s.label||s.key)}</div><div class="sensor-measure"><span>${esc(s.unit||"No unit")}</span><span>${display(s.count,0)} values</span><span>${display(s.min)}–${display(s.max)}</span></div></div></label>`).join(""):empty("No sensors found","Try another recording or search term.","","info",true);
}
async function loadSeries(){
 const el=$("#chart-area");if(!el)return;
 if(!state.keys.length){state.series=[];renderCharts();return;}
 let token=++state.chartToken;el.innerHTML='<div class="card loading-panel"><div class="spinner"></div><p>Loading selected series…</p></div>';
 try{let data=await api("/api/series?session_id="+encodeURIComponent(state.selected)+"&keys="+encodeURIComponent(state.keys.join(",")));if(token!==state.chartToken||state.page!=="trends")return;state.series=data.series||[];renderCharts();}catch(e){if(token===state.chartToken)el.innerHTML=`<div class="card">${empty("Unable to chart this selection",e.message,"","alert")}</div>`;}
}
function groupKey(s){
 const label=((s.label||"")+" "+(s.key||"")).toLowerCase(),unit=s.unit||"";
 if(/boost|manifold pressure|barometric|map_abs/.test(label)){
  // A native boost target is retained for inspection, but the reference is
  // not yet verified; never imply gauge/absolute tracking is comparable.
  const sem=/target|command|requested/.test(label)?"unvalidated target":/gauge|relative|vacuum/.test(label)?"relative":/abs|barometric/.test(label)?"absolute":"pressure";
  return unit+"|"+sem;
 }
 const categories=[["rail pressure",/rail/],["low-side supply",/lpfp|feed pressure|supply pressure|low.*fuel/],["mixture",/lambda|equivalence|afr/],["fuel trim",/fuel.*trim|stft|ltft/],["temperature",/temperature|temp|coolant|thermal/],["cylinder retard",/knock|retard/],["misfire",/misfire/],["rpm",/rpm|shaft speed/],["torque",/torque/]];
 const match=categories.find(x=>x[1].test(label));return unit+"|"+(match?match[0]:unit?"common":s.key);
}
const lineColors=["#f77e70","#e4d8c0","#f1c46f","#a4d8a9","#d49bc4","#91b9de"];
function points(x){return(x.points||[]).map(p=>[Number(p[0]),Number(p[1])]).filter(p=>Number.isFinite(p[0])&&Number.isFinite(p[1])).sort((a,b)=>a[0]-b[0]);}
function elapsedLabel(t){t=Math.round(t);return t>=3600?Math.floor(t/3600)+"h "+Math.floor(t%3600/60)+"m":t>=60?Math.floor(t/60)+":"+String(t%60).padStart(2,"0"):t+"s";}
function chartModel(group){
 const all=group.map((s,i)=>({...s,p:points(s),color:/target|command|requested|desired/i.test(s.label||s.key)?lineColors[1]:lineColors[i===1&&group.some(x=>/target|command|requested|desired/i.test(x.label||x.key))?2:i%lineColors.length],dashed:/target|command|requested|desired/i.test(s.label||s.key)}));
 let maxT=0,minT=Infinity;all.forEach(s=>s.p.forEach(([t])=>{maxT=Math.max(maxT,t);minT=Math.min(minT,t);}));
 if(!Number.isFinite(minT))return null;
 if(state.range!=="all")minT=Math.max(minT,maxT-Number(state.range));if(maxT<=minT)maxT=minT+1;
 const series=all.map(s=>({...s,p:s.p.filter(p=>p[0]>=minT&&p[0]<=maxT)})).filter(s=>s.p.length);
 if(!series.length)return null;
 let low=Infinity,high=-Infinity;series.forEach(s=>s.p.forEach(p=>{low=Math.min(low,p[1]);high=Math.max(high,p[1]);}));
 if(low===high){let pad=Math.max(Math.abs(low)*.05,.1);low-=pad;high+=pad;}else{let pad=(high-low)*.07;low-=pad;high+=pad;}
 return {series,minT,maxT,low,high};
}
function buildChart(group,index){
 const m=chartModel(group);if(!m)return null;
 const W=800,H=250,L=62,R=24,T=18,B=39;
 const X=t=>L+(t-m.minT)/(m.maxT-m.minT)*(W-L-R), Y=v=>T+(m.high-v)/(m.high-m.low)*(H-T-B);
 let grid="";for(let n=0;n<=4;n++){let f=n/4,v=m.high-(m.high-m.low)*f,y=T+(H-T-B)*f;grid+=`<path d="M${L} ${y}H${W-R}" stroke="#51453b" stroke-width="1" opacity=".75"/><text x="${L-8}" y="${y+4}" text-anchor="end" fill="#c8bdaf" font-size="11">${esc(display(v,Math.abs(v)>100?0:2))}</text>`;}
 for(let n=0;n<=4;n++){let x=L+(W-L-R)*n/4;grid+=`<path d="M${x} ${T}V${H-B}" stroke="#51453b" stroke-width="1" opacity=".50"/><text x="${x}" y="${H-15}" text-anchor="middle" fill="#c8bdaf" font-size="11">${elapsedLabel(m.minT+(m.maxT-m.minT)*n/4)}</text>`;}
 let paths=m.series.map(s=>{let d=s.p.map((p,n)=>(n?"L":"M")+X(p[0]).toFixed(1)+" "+Y(p[1]).toFixed(1)).join(" ");return `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="2.1" vector-effect="non-scaling-stroke" stroke-linejoin="round" stroke-linecap="round" ${s.dashed?'stroke-dasharray="6 5"':""}/>${s.p.length===1?`<circle cx="${X(s.p[0][0])}" cy="${Y(s.p[0][1])}" r="3" fill="${s.color}"/>`:""}`;}).join("");
 let label=group.length===1?(group[0].label||group[0].key):"Signal comparison";
 const html=`<div class="card chart-card"><div class="card-head"><div class="chart-title"><h2>${esc(label)}</h2><span class="unit-tag">${esc(group[0].unit||"No unit")}</span></div><small>${m.series.length} signal${m.series.length===1?"":"s"}</small></div><div class="chart-legend">${m.series.map(s=>`<span><i class="legend-line ${s.dashed?"dashed":""}" style="--legend:${s.color}"></i>${esc(s.label||s.key)}</span>`).join("")}</div><div class="chart-shell" id="chart-${index}"><svg class="chart" role="img" aria-label="Time series chart for ${esc(label)}" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet"><rect x="${L}" y="${T}" width="${W-L-R}" height="${H-T-B}" fill="#201b18" rx="5"/>${grid}${paths}<line data-cursor x1="0" y1="${T}" x2="0" y2="${H-B}" stroke="#f4dfbf" stroke-width="1" stroke-dasharray="3 4" visibility="hidden"/></svg><div class="chart-tooltip"></div></div><div class="chart-meta">${m.series.map(s=>{let lo=Infinity,hi=-Infinity;s.p.forEach(p=>{lo=Math.min(lo,p[1]);hi=Math.max(hi,p[1]);});return `<span><strong>${esc(s.label||s.key)}:</strong> min ${display(lo)} · max ${display(hi)}</span>`;}).join("")}</div></div>`;
 return {html,m,W,H,L,R,T,B,X,Y,index};
}
function renderCharts(){
 const el=$("#chart-area");if(!el)return;
 if(!state.keys.length){el.innerHTML=`<div class="card">${empty("Select a signal","Choose a sensor or use a preset to open a chart.","","chart")}</div>`;return;}
 const groups=new Map();for(let s of state.series){if(!points(s).length)continue;let k=groupKey(s);if(!groups.has(k))groups.set(k,[]);groups.get(k).push(s);}
 let charts=[...groups.values()].map((g,i)=>buildChart(g,i)).filter(Boolean);
 if(!charts.length){el.innerHTML=`<div class="card">${empty("No decoded readings","The selected sensors have no numeric samples in this recording or time window. Try a different recording.","","chart")}</div>`;return;}
 el.innerHTML=charts.map(c=>c.html).join("");charts.forEach(initTooltip);
}
function nearest(p,t){let l=0,r=p.length-1;while(l<r){let m=Math.floor((l+r)/2);if(p[m][0]<t)l=m+1;else r=m;}if(l&&Math.abs(p[l-1][0]-t)<Math.abs(p[l][0]-t))l--;return p[l];}
function initTooltip(c){const root=$("#chart-"+c.index);if(!root)return;const svg=root.querySelector("svg"),line=root.querySelector("[data-cursor]"),tip=root.querySelector(".chart-tooltip");
 function move(e){const box=svg.getBoundingClientRect(),scale=box.width/c.W,x=(e.clientX-box.left)/scale;if(x<c.L||x>c.W-c.R){hide();return;}let t=c.m.minT+(x-c.L)/(c.W-c.L-c.R)*(c.m.maxT-c.m.minT);line.setAttribute("x1",x);line.setAttribute("x2",x);line.setAttribute("visibility","visible");tip.innerHTML=`<strong>${elapsedLabel(t)} from start</strong>`+c.m.series.map(s=>{let p=nearest(s.p,t);return `<div><span style="color:${s.color}">●</span> ${esc(s.label||s.key)}: ${display(p[1])} ${esc(s.unit||"")}</div>`;}).join("");tip.style.display="block";const desired=e.clientX-root.getBoundingClientRect().left+10;tip.style.left=Math.max(3,Math.min(desired,root.clientWidth-tip.offsetWidth-4))+"px";}
 function hide(){line.setAttribute("visibility","hidden");tip.style.display="none";}
 svg.addEventListener("pointermove",move);svg.addEventListener("pointerdown",move);svg.addEventListener("pointerleave",hide);
}
function renderHealth(d){
 const findings=d.findings||[],quality=d.quality||{};const count=(pattern)=>findings.filter(f=>pattern.test(f.severity||"")).length;
 const sigs=quality.signals&&typeof quality.signals==="object"?Object.entries(quality.signals):[],metrics=quality.metrics||{};
 const qualities=[["Analyzed sessions",d.analyzed_sessions??0],["Tracked signals",sigs.length]];
 if(metrics.rail_pairs!=null)qualities.push(["Rail paired samples",metrics.rail_pairs]);
 if(metrics.lambda_pairs!=null)qualities.push(["Lambda paired samples",metrics.lambda_pairs]);
 if(metrics.rail_error_median_psi!=null)qualities.push(["Rail error median (psi)",metrics.rail_error_median_psi]);
 if(metrics.lambda_error_median!=null)qualities.push(["Lambda error median",metrics.lambda_error_median]);
 const qualityTable=sigs.length?`<div class="table-wrap" style="margin-top:14px"><table class="data-table"><thead><tr><th>Signal</th><th>Samples</th><th>Median gap</th><th>Approx. Hz</th></tr></thead><tbody>${sigs.slice(0,50).map(([key,q])=>`<tr><td>${esc(titleCase(key))}</td><td class="num">${display(q.samples,0)}</td><td class="num">${q.median_gap_s==null?"—":display(q.median_gap_s)+" s"}</td><td class="num">${display(q.approx_hz)}</td></tr>`).join("")}</tbody></table></div>`:"";
 pageEl.innerHTML=pageHead("Health & diagnostics","Review findings supported by the available recordings and their data quality. These observations are not fault diagnoses.")+`<div class="grid-3"><div class="tile stat-tile"><small>Attention</small><strong class="stat-number" style="color:var(--red)">${count(/attention|error|critical|high/i)}</strong></div><div class="tile stat-tile"><small>Review</small><strong class="stat-number" style="color:var(--amber)">${count(/review|warn|medium/i)}</strong></div><div class="tile stat-tile"><small>Informational</small><strong class="stat-number">${findings.length-count(/attention|error|critical|high|review|warn|medium/i)}</strong></div></div>
 ${sectionHead("Recorded findings",link("Review logs","nav-sessions"))}
 <div class="stack">${findings.length?findings.map(f=>`<div class="card card-pad"><div class="finding-title"><h3>${esc(f.title||"Finding")}</h3>${pill(f.severity)}</div><p class="finding-detail">${esc(f.detail||"")}</p><div class="finding-footer"><span>${f.confidence!=null?"Confidence: "+esc(f.confidence):"Based on available recordings"}</span>${f.session_id!=null?`<button class="text-link" data-action="finding-session" data-id="${esc(f.session_id)}">Open recording ${icon("arrow")}</button>`:""}</div></div>`).join(""):`<div class="card">${empty("No findings available","Upload a supported recording to make the appropriate checks. No findings here is not a clean bill of health.",button("Import logs","import","primary","upload"),"health")}</div>`}</div>
 ${sectionHead("Data quality")}<div class="card card-body">${sigs.length?`<div class="quality-grid">${qualities.map(([k,v])=>`<div class="quality-box">${esc(k)}<strong>${esc(v==null?"—":typeof v==="number"?display(v):String(v))}</strong></div>`).join("")}</div>${qualityTable}<p class="footer-note">Summary of latest analyzed recording. Boost target comparison: ${esc(quality.boost_target_comparison||"Not established")}. Ethanol: ${esc(quality.ethanol||"No measurement")}.</p>`:empty("No quality summary","Data-quality details appear after readings are decoded.","","chart",true)}</div>
 <p class="footer-note">Signal limits and normal behavior vary with operating conditions, vehicle software and calibration. Inspect the original logs and confirm findings with appropriate diagnostic procedures.</p>`;
}
function dueStatusLabel(d){return d.status_label||(d.status_estimated===true?"Estimated "+titleCase(d.status||"unknown").toLowerCase():undefined);}
function dueCard(d){
 let typ=statusType(d.status);
 return `<div class="card status-card ${typ}"><div class="dot-icon">${icon("service")}</div><div><h3>${esc(d.service)}</h3><p>${esc(d.detail||"")}</p></div>${pill(d.status,dueStatusLabel(d))}</div>`;
}
function maintenanceTextList(values){
 return (Array.isArray(values)?values:typeof values==="string"?[values]:[]).filter(x=>typeof x==="string"&&x.trim()).map(x=>x.trim());
}
function dealerServiceHistory(about){
 const visits=Array.isArray(about?.dealer_history)?about.dealer_history.filter(v=>v&&typeof v==="object"&&!Array.isArray(v)):[];
 if(!visits.length)return "";
 const ordered=[...visits].sort((a,b)=>String(b.date??"").localeCompare(String(a.date??"")));
 const sourced=ordered.every(v=>v.source==="myaudi_owner");
 return sectionHead("Audi dealer service history",pill("neutral",ordered.length+" visits"),sourced?"Your myAudi owner records · Read-only":"Imported dealer visit records · Read-only")+
 `<div class="dealer-history-grid">${ordered.map(v=>{
  const services=maintenanceTextList(v.services),dealer=typeof v.dealer==="string"?v.dealer.trim():"",advisor=typeof v.consultant==="string"?v.consultant.trim():"";
  const date=typeof v.date==="string"&&v.date.trim()?dayFmt(v.date):"Date not listed";
  const mileage=Number.isSafeInteger(v.odometer)&&v.odometer>=0?display(v.odometer,0)+" mi":"Mileage not listed";
  return `<article class="card dealer-visit">
   <div class="dealer-visit-heading"><h3>${esc(date)}</h3><span class="dealer-mileage">${esc(mileage)}</span></div>
   <div class="dealer-visit-meta"><strong>${esc(dealer||"Dealer not listed")}</strong>${advisor?`<span>Consultant: ${esc(advisor)}</span>`:""}</div>
   ${services.length?`<ul class="dealer-service-list">${services.map(service=>`<li>${esc(service)}</li>`).join("")}</ul>`:`<p class="muted text-sm">No services listed for this visit.</p>`}
  </article>`;
 }).join("")}</div><p class="footer-note">These visits are displayed as supplied. They are separate from your garage service log; costs, diagnoses and completion of individual maintenance tasks have not been inferred.</p>`;
}
function audiMaintenanceReference(about){
 const ref=about?.audi_maintenance;
 if(!ref||typeof ref!=="object"||Array.isArray(ref))return "";
 const groups=[["70,000-mile minor service",maintenanceTextList(ref.minor_70k)],["80,000-mile standard service",maintenanceTextList(ref.standard_80k)],["Time-based intervals",maintenanceTextList(ref.time_based)]].filter(([,items])=>items.length);
 const notes=maintenanceTextList(ref.notes);
 if(!groups.length&&!notes.length)return "";
 return sectionHead("Audi maintenance checklist","","Reference intervals · Not a completion or due-status assessment")+
 `<div class="audi-maintenance-grid">${groups.map(([label,items])=>`<article class="card audi-maintenance-card"><div class="card-head"><h3>${esc(label)}</h3></div><div class="card-body"><ul class="maintenance-reference-list">${items.map(item=>`<li>${esc(item)}</li>`).join("")}</ul></div></article>`).join("")}</div>${notes.length?`<div class="maintenance-reference-notes">${notes.map(note=>`<p>${esc(note)}</p>`).join("")}</div>`:""}<p class="footer-note">Use this checklist as a service reference. Confirm model-specific requirements in your Audi maintenance documentation; no items are marked completed or due based on this reference.</p>`;
}
function renderMaintenance(d,about=null){
 const records=d.records||[],due=d.due||[],schedule=d.schedule||[];
 pageEl.innerHTML=pageHead("Maintenance","Maintain the service history and review reminders based on the vehicle profile.",button("Log service","add-maintenance","primary","add"))+
 `${sectionHead("Upcoming service","",state.overview?.vehicle?.odometer_estimated===true&&state.overview.vehicle.odometer!=null?"Mileage-based reminders use an estimated odometer.":"")}${due.length?`<div class="grid-2">${due.map(dueCard).join("")}</div>`:`<div class="card">${empty("No reminders to display","Add service records and mileage to build your maintenance schedule.",button("Log service","add-maintenance","small","add"),"service")}</div>`}
 ${dealerServiceHistory(about)}
 ${sectionHead("Garage service history","","Your manually logged work and uploaded receipts")}<div class="card">${records.length?`<div class="table-wrap"><table class="data-table"><thead><tr><th>Service</th><th>Date</th><th>Odometer</th><th>Cost</th><th></th></tr></thead><tbody>${records.map(r=>`<tr><td><strong>${esc(r.service)}</strong>${r.details?`<span class="sub">${esc(r.details)}</span>`:""}${r.notes?`<span class="sub">${esc(r.notes)}</span>`:""}${window.maintenanceReceiptLinks?.(r)||""}</td><td class="nowrap">${esc(dayFmt(r.date))}</td><td class="nowrap num">${r.odometer==null?"—":display(r.odometer,0)+" mi"}</td><td class="nowrap num">${r.cost==null?"—":"$"+display(r.cost,2)}</td><td><button class="icon-btn" data-action="delete-maintenance" data-id="${esc(r.id)}" aria-label="Delete ${esc(r.service)}" title="Delete record">${icon("trash")}</button></td></tr>`).join("")}</tbody></table></div>`:empty("No service history","Log completed work to keep a record of your vehicle’s maintenance.",button("Log service","add-maintenance","primary","add"),"service")}</div>
 ${audiMaintenanceReference(about)}
 ${sectionHead("Usage-based maintenance insights",link("Recorded use","nav-insights"))}<div class="card card-pad"><p>Review captured cold starts, engine operating time, high-temperature observations and diagnostic findings in Trips &amp; insights. These supplement your service records; they do not replace scheduled maintenance or predict a component failure date.</p></div>
 ${sectionHead("Reminder schedule",link("Edit intervals","nav-vehicle"))}<div class="card">${schedule.length?`<div class="table-wrap"><table class="data-table"><thead><tr><th>Service</th><th>Mileage interval</th><th>Time interval</th><th>Source</th></tr></thead><tbody>${schedule.map(s=>`<tr><td><strong>${esc(s.service)}</strong></td><td>${s.miles==null?"—":display(s.miles,0)+" mi"}</td><td>${s.months==null?"—":display(s.months)+" mo"}</td><td class="muted">${esc(s.source||"Not specified")}</td></tr>`).join("")}</tbody></table></div>`:empty("No schedule configured","Verify service intervals against your vehicle's service documentation.","","service",true)}</div><p class="footer-note">Reminders are based on recorded maintenance, profile mileage and configured intervals. They do not establish manufacturer requirements or the vehicle’s current mechanical condition.</p>`;
}
function renderVehicle(){
 const v=state.overview?.vehicle||{},s=state.sync||state.overview?.sync||{};
 pageEl.innerHTML=pageHead("Vehicle & settings","Manage the garage profile, maintenance reminders and recording intake.")+`<div class="stack settings-card">
 <section class="card"><div class="card-head"><h2>Vehicle profile</h2></div><div class="card-body"><form id="vehicle-form"><div class="form-grid">
 <label>Vehicle name<input name="name" required value="${esc(v.name||"")}"></label><label>Model year<input name="year" type="number" min="1900" max="2100" value="${esc(v.year??"")}"></label><label>Engine<input name="engine" value="${esc(v.engine||"")}"></label><label>Calibration / tune<input name="tune" value="${esc(v.tune||"")}"></label><label><span id="vehicle-odometer-label">${v.odometer_estimated===true?"Estimated odometer (miles)":"Recorded odometer (miles)"}</span><input name="odometer" type="number" min="0" step="1" aria-describedby="odometer-estimate-help" value="${esc(v.odometer??"")}"></label><div class="mileage-estimate-field"><label class="checkbox-label"><input type="checkbox" name="odometer_estimated" aria-describedby="odometer-estimate-help" ${v.odometer_estimated===true?"checked":""}>Estimated mileage</label><small id="odometer-estimate-help">Uncheck when entering actual odometer reading.</small></div><div class="span-2 vehicle-odometer-provenance">${odometerProvenance(v,true)}</div><label class="span-2">Vehicle notes<textarea name="notes" rows="4" placeholder="Modifications, parts, fuel, preferences">${esc(v.notes||"")}</textarea></label></div><div class="section-head"><h2>Maintenance reminders</h2></div><div class="form-grid"><label class="checkbox-label span-2"><input type="checkbox" name="reminders_enabled" ${v.reminders_enabled!==false?"checked":""}>Display service reminders in the garage</label><label>Advance notice (miles)<input name="reminder_miles" type="number" min="0" step="1" value="${esc(v.reminder_miles??500)}"></label><label>Advance notice (days)<input name="reminder_days" type="number" min="0" step="1" value="${esc(v.reminder_days??30)}"></label></div><div class="section-head"><div><h2>Owner service intervals</h2><p>Optional overrides for reminders only. Leave blank to retain the factory baseline; no tune-specific intervals are assumed.</p></div></div><div class="card-pad" style="padding:0"><div class="form-grid">${[["Engine oil & filter",10000,12],["Spark plugs",40000,72],["Brake fluid",null,24],["Cabin air filter",20000,24]].map(([key,mi,mo],i)=>`<label>${esc(key)} · miles<input name="interval-${i}-miles" type="number" min="1" max="1200000" step="1" placeholder="${mi===null?"No factory mileage interval":display(mi,0)}" value="${esc(v.schedule_overrides?.[key]?.miles??"")}"></label><label>${esc(key)} · months<input name="interval-${i}-months" type="number" min="1" max="600" step="1" placeholder="${mo??"No factory time interval"}" value="${esc(v.schedule_overrides?.[key]?.months??"")}"></label>`).join("")}</div></div><div style="margin-top:20px"><button class="btn primary" type="submit">Save preferences</button></div></form></div></section>
 <section class="card"><div class="card-head"><h2>Recording intake & sync</h2>${pill(s.status)}</div><div class="card-body"><div class="sync-config"><div><strong>Optional LAN collector</strong><p>${esc(s.message||"No collector status reported.")}</p><p>Last sync: ${esc(dateFmt(s.last_sync))}</p></div>${button("Request LAN sync","sync","","refresh")}</div><div style="height:14px"></div>${notice("On the S25, share a Car Scanner BRC or CSV recording to AudiDash, or select it in the companion app. It queues files and automatically uploads them over Tailscale when its phone-side network policy allows. Wi-Fi is the default; cellular is optional in the companion. Manual browser uploads are also available here. The optional local ADB collector is separate.")}<div style="margin-top:12px">${button("Upload recording","import","primary","upload")}</div></div></section></div>`;
 $("#vehicle-form [name=odometer_estimated]").addEventListener("change",e=>{$("#vehicle-odometer-label").textContent=e.target.checked?"Estimated odometer (miles)":"Recorded odometer (miles)";});
 $("#vehicle-form").addEventListener("submit",async e=>{e.preventDefault();let f=new FormData(e.target),obj=Object.fromEntries(f);["year","odometer","reminder_days","reminder_miles"].forEach(k=>obj[k]=obj[k]===""?null:Number(obj[k]));obj.reminders_enabled=f.has("reminders_enabled");obj.odometer_estimated=f.has("odometer_estimated");omitUnchangedOdometer(obj,v);obj.schedule_overrides={};["Engine oil & filter","Spark plugs","Brake fluid","Cabin air filter"].forEach((key,i)=>{const values={};for(const unit of ["miles","months"]){const field="interval-"+i+"-"+unit,value=f.get(field);if(value!=null&&value!=="")values[unit]=Number(value);delete obj[field];}if(Object.keys(values).length)obj.schedule_overrides[key]=values;});let submit=e.target.querySelector("button[type=submit]");submit.disabled=true;try{await api("/api/vehicle",jsonOpts("PUT",obj));toast("Vehicle preferences saved.","success");await refreshOverview();renderVehicle();}catch(err){toast(err.message,"error");}finally{if(submit.isConnected)submit.disabled=false;}});
}
async function importFiles(files){
 if(state.importing)return;const fs=Array.from(files||[]);if(!fs.length)return;
 state.importing=true;try{for(let f of fs){if(!/\.(csv|brc)$/i.test(f.name)){toast("Unsupported file: "+f.name,"error");continue;}
 toast("Importing "+f.name+"…");try{let d=await api("/api/import?name="+encodeURIComponent(f.name),{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:f});toast(d.message||("Received "+f.name+(d.status?": "+titleCase(d.status):"")),d.status==="error"?"error":"success");}catch(e){toast(f.name+": "+e.message,"error");}}
 await Promise.allSettled([refreshOverview(),refreshSessions()]);if(state.page==="overview")renderOverview();else if(state.page==="sessions"){if(state.selected==null&&state.sessions.length)state.selected=state.sessions[0].id;renderSessions();loadSessionDetail();}else if(state.page==="trends")renderPage();else if(["health","tuning","insights"].includes(state.page))renderPage();}
 finally{state.importing=false;$("#import-files").value="";}
}
function openMaintenance(){
 const dialog=$("#maintenance-dialog"),form=$("#maintenance-form");form.reset();const today=new Date();const day=[today.getFullYear(),String(today.getMonth()+1).padStart(2,"0"),String(today.getDate()).padStart(2,"0")].join("-");form.elements.date.value=day;const vehicle=state.overview?.vehicle||{};if(vehicle.odometer!=null&&vehicle.odometer_estimated!==true)form.elements.odometer.value=vehicle.odometer;window.maintenanceOCR?.open();dialog.showModal();
}
async function syncNow(){
 try{toast("Requesting collector sync…");const s=await api("/api/sync/now",{method:"POST"});state.sync=s.sync||s;syncUI();toast(s.message||s.sync?.message||"Sync requested.","success");await Promise.allSettled([refreshOverview(),refreshSessions()]);if(state.page==="vehicle")renderVehicle();if(state.page==="overview")renderOverview();if(state.page==="sessions"){renderSessions();loadSessionDetail();}}catch(e){toast(e.message,"error");}
}
async function deleteMaintenance(id){
 if(!confirm("Delete this maintenance record? This cannot be undone."))return;
 try{await api("/api/maintenance/"+encodeURIComponent(id),{method:"DELETE"});toast("Maintenance record deleted.","success");await renderPage();}catch(e){toast(e.message,"error");}
}
document.addEventListener("click",e=>{
 let action=e.target.closest("[data-action]");if(action){let a=action.dataset.action;
 if(a.startsWith("nav-")){go(a.slice(4));return;}
 switch(a){case"import":$("#import-files").click();break;case"reload":renderPage();break;case"add-maintenance":openMaintenance();break;case"delete-maintenance":deleteMaintenance(action.dataset.id);break;case"sync":syncNow();break;case"selected-trends":go("trends");break;case"odometer-session":state.selected=action.dataset.id;state.sessionSearch="";state.sessionFilter="";go("sessions");break;case"finding-session":state.selected=action.dataset.id;state.keys=[];state.trendSession=null;go("trends");break;case"tuning-session":state.selected=action.dataset.id;state.keys=(action.dataset.keys||"").split(",").filter(Boolean).slice(0,6);state.trendSession=state.selected;state.sensorSearch="";go("trends");break;}return;}
 let row=e.target.closest("[data-session]");if(row){state.selected=row.dataset.session;$("#session-table").innerHTML=sessionRows();loadSessionDetail();return;}
 let preset=e.target.closest("[data-preset]");if(preset){let pat=Presets[preset.dataset.preset];if(!pat)return;let found=state.sensors.filter(s=>pat.test((s.label||"")+" "+(s.key||""))).slice(0,6).map(s=>s.key);if(!found.length){toast("No matching signals in this recording.");return;}state.keys=found;document.querySelectorAll(".chip").forEach(x=>x.classList.toggle("active",x===preset));renderSensorList();loadSeries();}
});
document.addEventListener("keydown",e=>{if((e.key==="Enter"||e.key===" ")&&e.target.matches("[data-session]")){e.preventDefault();e.target.click();}});
document.addEventListener("change",e=>{if(e.target.matches("[data-sensor]")){let k=e.target.dataset.sensor;if(e.target.checked){if(state.keys.length>=6){e.target.checked=false;toast("Select up to six signals.","error");return;}state.keys.push(k);}else state.keys=state.keys.filter(x=>x!==k);renderSensorList();loadSeries();}});
$("#import-files").addEventListener("change",e=>importFiles(e.target.files));
$("#import-top").addEventListener("click",()=>$("#import-files").click());
$("#sidebar-sync").addEventListener("click",syncNow);
$("#close-maintenance").addEventListener("click",()=>$("#maintenance-dialog").close());
$("#cancel-maintenance").addEventListener("click",()=>$("#maintenance-dialog").close());
$("#maintenance-form").addEventListener("submit",async e=>{e.preventDefault();const ocr=window.maintenanceOCR;if(ocr&&!ocr.beginSave())return;let obj=Object.fromEntries(new FormData(e.target));["odometer","cost"].forEach(k=>obj[k]=obj[k]===""?null:Number(obj[k]));if(ocr)obj.attachment_ids=ocr.ids();let submit=e.target.querySelector("button[type=submit]");submit.disabled=true;try{await api("/api/maintenance",jsonOpts("POST",obj));ocr?.finishSave(true);$("#maintenance-dialog").close();toast("Service recorded.","success");await Promise.allSettled([refreshOverview(),renderPage()]);}catch(err){ocr?.finishSave(false);toast(err.message,"error");}finally{submit.disabled=false;}});
document.querySelectorAll("[data-icon]").forEach(el=>{el.innerHTML=icon(el.dataset.icon);});
window.addEventListener("hashchange",renderPage);
nav();renderPage();if(!["overview","vehicle"].includes(current()))refreshOverview().catch(()=>{});api("/api/sync").then(x=>{state.sync=x.sync||x;syncUI();}).catch(()=>{});
setInterval(()=>{api("/api/sync").then(x=>{state.sync=x.sync||x;syncUI();}).catch(()=>{});},25000);
