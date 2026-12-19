"use strict";
/* Read-only Live Telemetry display. Each plotted point is an actual received
   reading. The browser never sends adapter commands or initiates a recording. */
(() => {
  const POLL_MS = 3000, STALE_S = 15, WINDOW_S = 120;
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const obj = x => x && typeof x === "object" && !Array.isArray(x) ? x : {};
  const list = x => Array.isArray(x) ? x : [];
  const finite = x => typeof x === "number" && Number.isFinite(x);
  const number = (x, digits=1) => finite(x)
    ? new Intl.NumberFormat("en-US",{maximumFractionDigits:digits}).format(x) : "—";
  const formatTime = value => {
    if (typeof value !== "string" || !value) return "Not recorded";
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? "Not recorded" : d.toLocaleString("en-US", {
      month:"short",day:"numeric",hour:"numeric",minute:"2-digit",second:"2-digit",timeZoneName:"short"
    });
  };
  const length = x => {
    if (!finite(x) || x < 0) return "—";
    const s=Math.floor(x), h=Math.floor(s/3600), m=Math.floor((s%3600)/60);
    return (h?h+"h ":"")+(m?m+"m ":"")+(s%60)+"s";
  };
  const age = (x, drift=0) => finite(x) ? x+Math.max(0,drift) : null;
  const ago = x => finite(x) ? (x<0?"Timestamp ahead "+number(Math.abs(x),1)+"s":x>=86400?number(x/86400,1)+"d ago":x>=3600?number(x/3600,1)+"h ago":x>=60?number(x/60,1)+"m ago":number(Math.floor(x),0)+"s ago") : "Capture age unknown";
  const validKey = x => typeof x === "string" && /^[a-z0-9_]{1,64}$/.test(x);
  const priority = ["rpm","speed","map_gauge","map_abs","engine_torque","load","throttle","pedal",
    "coolant_temp","oil_temp","iat","rail_abs","rail_gauge","lambda_actual","lambda_target","equiv_actual","equiv_target","stft","ltft","maf",
    "fuel_rate","fuel_level","ethanol","barometric","ambient_temp","ecu_voltage","ignition_timing"];
  const rank = s => {let i=priority.indexOf(s.key);return i<0?999:i;};
  function signalLabel(s){
    // Pressure definitions remain visibly distinct. MAP does not represent the
    // vehicle-specific Audi charge-air channel or an APR boost target.
    if(s.key==="map_gauge")return "Intake manifold gauge pressure (derived)";
    if(s.key==="map_abs")return "Intake manifold absolute pressure";
    if(s.key==="rail_abs")return "Fuel rail absolute pressure";
    if(s.key==="rail_gauge")return "Fuel rail gauge pressure";
    return typeof s.label==="string"&&s.label?s.label:s.key.replace(/_/g," ");
  }
  function metricPrecision(s){
    const u=String(s.unit||"").toLowerCase();
    if(s.key==="rpm")return 0;
    if(u==="lambda"||s.key.startsWith("lambda_")||s.key.startsWith("equiv_"))return 3;
    if(u==="v")return 2;
    return 1;
  }
  const archiveId = r => Number.isSafeInteger(r.archived_session_id) && r.archived_session_id>0 ? r.archived_session_id : null;
  function archiveButton(run){
    const id=archiveId(run);
    return id===null?"":`<button type="button" class="btn small" data-action="tuning-session" data-id="${id}">View recording</button>`;
  }

  function stateOf(data,error,drift){
    if(error)return {type:"warn",label:"Connection interrupted",detail:"The dashboard could not refresh. Any displayed readings are from the last successful response."};
    const run=obj(data.run);
    if(data.status==="empty" || !run.run_id)return {type:"neutral",label:"Awaiting first recording",detail:"Start Live recording on the AudiDash companion while parked."};
    if(data.status==="finished"||run.finalized===true) {
      if(run.sample_count===0)return {type:"neutral",label:"Recording ended",detail:"No usable readings were captured; there is no historical recording to archive."};
      return archiveId(run)!==null
        ? {type:"neutral",label:"Recording ended",detail:"Finalized and archived. The values below are from that recording."}
        : {type:"warn",label:"Recording ended",detail:"The final data has arrived. The historical archive is pending."};
    }
    const capture=age(run.sample_age_s,drift),arrival=age(run.arrival_age_s,drift);
    if(data.status==="live"&&capture!==null&&arrival!==null&&capture>=-2&&capture<=STALE_S&&arrival>=0&&arrival<=STALE_S)
      return {type:"ok",label:"Live data",detail:"Receiving recent captured readings. This view refreshes about every 3 seconds."};
    if(data.status==="waiting")return {type:"neutral",label:"Waiting for readings",detail:"A run has started, but no recent usable readings have arrived."};
    return {type:"warn",label:"Delayed or paused",detail:"No fresh readings. The phone may be offline, stopped, or uploading buffered data."};
  }
  function statusBadge(status){
    return `<span class="sq-live-pill ${status.type}"><i aria-hidden="true"></i>${esc(status.label)}</span>`;
  }
  function readField(label, value, hint=""){
    return `<div class="sq-live-info"><span>${esc(label)}</span><strong>${esc(value)}</strong>${hint?`<small>${esc(hint)}</small>`:""}</div>`;
  }
  function hero(data,error,drift){
    const run=obj(data.run),status=stateOf(data,error,drift),hasRun=typeof run.run_id==="string"&&run.run_id.length>0;
    const lastCaptured=hasRun?formatTime(run.last_capture_at):"Not recorded",lastArrival=hasRun?formatTime(run.last_arrival_at):"Not received";
    const capturedAge=hasRun&&run.last_capture_at?ago(age(run.sample_age_s,drift)):"";
    const arrivalAge=hasRun&&run.last_arrival_at?ago(age(run.arrival_age_s,drift)):"";
    return `<div class="sq-live-status"><div class="sq-live-status-head"><div>${statusBadge(status)}<p>${esc(status.detail)}</p></div>${hasRun?archiveButton(run):""}</div>
      <div class="sq-live-info-grid">
        ${readField("Last captured",lastCaptured,capturedAge)}
        ${readField("Last received",lastArrival,arrivalAge)}
        ${readField("Run started",hasRun?formatTime(run.started_at):"Not started",hasRun?length(run.latest_elapsed_s)+" recorded elapsed":"")}
        ${readField("Received samples",hasRun?number(run.sample_count,0):"—",hasRun?"Individual sensor readings":"")}
      </div>
      ${error&&data.server_time?`<p class="sq-live-caption">Last successful server check ${esc(formatTime(data.server_time))}</p>`:""}
    </div>`;
  }
  function measurement(m,run,overall,drift){
    const a=age(m.age_s,drift),old=a===null||a>STALE_S||a< -2||overall.type!=="ok";
    const qualifier=run.finalized===true||overall.label==="Recording ended"?"Recorded":
      a===null?"Age unknown":old?"Last observed":"Captured";
    return `<article class="sq-live-metric${old?" is-old":""}">
      <span class="sq-live-metric-label">${esc(signalLabel(m))}</span><strong>${esc(number(m.value,metricPrecision(m)))}${m.unit?` <span>${esc(m.unit)}</span>`:""}</strong>
      <small>${esc(qualifier)}${m.captured_at?" · "+esc(formatTime(m.captured_at)):""}${a===null?"":" · "+esc(ago(a))}</small>
    </article>`;
  }
  function measurements(data,error,drift){
    const metrics=list(data.metrics).filter(m=>validKey(obj(m).key)&&finite(m.value)).sort((a,b)=>rank(a)-rank(b)||a.key.localeCompare(b.key));
    if(!metrics.length)return `<div class="sq-live-empty"><strong>No readings received</strong><p>When the phone records and has a permitted network connection, received sensor values appear here. A missing PID has no inferred value.</p></div>`;
    const run=obj(data.run),overall=stateOf(data,error,drift);
    const possible=list(data.catalog).filter(c=>validKey(obj(c).key)&&!metrics.some(m=>m.key===c.key));
    return `<div class="sq-live-metric-grid">${metrics.map(m=>measurement(m,run,overall,drift)).join("")}</div>
      <p class="sq-live-caption">${metrics.length} received signal${metrics.length===1?"":"s"} in this run. Individual PIDs have separate capture times. Missing or unreported signals are not treated as zero.</p>
      ${possible.length?`<details class="sq-live-missing"><summary>Other catalog signals without a reading (${possible.length})</summary><p>${possible.map(signalLabel).map(esc).join(" · ")}</p></details>`:""}`;
  }
  function availableSeries(data){
    return list(data.series).filter(s=>validKey(obj(s).key)&&list(s.points).some(p=>Array.isArray(p)&&p.length>=2&&finite(p[0])&&finite(p[1])&&p[0]>=0))
      .sort((a,b)=>rank(a)-rank(b)||a.key.localeCompare(b.key));
  }
  function trace(series,run){
    if(!series)return `<div class="sq-live-empty"><strong>No trace available</strong><p>Plots appear as soon as this run receives valid, timestamped sensor readings.</p></div>`;
    // Bound even unexpected responses; the backend already limits points.
    let points=list(series.points).filter(p=>Array.isArray(p)&&p.length>=2&&finite(p[0])&&finite(p[1])&&p[0]>=0).slice(-250);
    if(!points.length)return `<div class="sq-live-empty"><strong>No valid points in this window</strong></div>`;
    const latest=finite(run.latest_elapsed_s)?run.latest_elapsed_s:Math.max(...points.map(p=>p[0]));
    const start=Math.max(0,latest-WINDOW_S),end=latest;
    points=points.filter(p=>p[0]>=start&&p[0]<=latest);
    if(!points.length)return `<div class="sq-live-empty"><strong>No samples in the recent window</strong></div>`;
    const values=points.map(p=>p[1]),min=Math.min(...values),max=Math.max(...values);
    const margin=Math.max((max-min)*.09, Math.abs(min)*.015, .1);
    const lo=min-margin,hi=max+margin;
    // Fractions are calculated only for received points. Gaps are never joined.
    const xy=(p)=>[end>start?(p[0]-start)/(end-start)*100:50,(hi-p[1])/(hi-lo)*100];
    const unit=typeof series.unit==="string"?series.unit:"";
    const name=signalLabel(series),digits=metricPrecision(series);
    return `<article class="card sq-live-chart">
      <div class="sq-live-chart-head"><div><h3>${esc(name)}${unit?` <small>(${esc(unit)})</small>`:""}</h3><small>${points.length} plotted reading${points.length===1?"":"s"} · captured window</small></div><div class="sq-live-chart-range"><span>Min ${esc(number(min,digits))}</span><span>Max ${esc(number(max,digits))}</span></div></div>
      <div class="sq-live-plot-shell" role="img" aria-label="${esc(name)}. ${points.length} actual plotted readings from ${length(start)} to ${length(latest)}. Minimum ${number(min,digits)}, maximum ${number(max,digits)} ${esc(unit)}.">
        <div class="sq-live-y" aria-hidden="true"><span>${esc(number(hi,digits))}</span><span>${esc(number((lo+hi)/2,digits))}</span><span>${esc(number(lo,digits))}</span></div>
        <div class="sq-live-plot" aria-hidden="true">${points.map(p=>{const [x,y]=xy(p);return `<i class="sq-live-point" style="left:${x.toFixed(3)}%;top:${y.toFixed(3)}%" title="${esc(length(p[0])+" · "+number(p[1],digits)+(unit?" "+unit:""))}"></i>`;}).join("")}</div>
        <div class="sq-live-x" aria-hidden="true"><span>${esc(length(start))}</span><span>${esc(length(latest))}</span></div>
      </div>
    </article>`;
  }
  function history(data){
    const runs=list(data.recent_runs).filter(r=>typeof obj(r).run_id==="string");
    if(!runs.length)return `<div class="sq-live-empty"><strong>No live runs yet</strong><p>Completed live runs are archived with the garage’s recorded sessions.</p></div>`;
    return `<div class="card sq-live-history"><div class="sq-live-table"><table class="data-table"><thead><tr><th>Started</th><th>Samples</th><th>Recorded elapsed</th><th>State</th><th>Recording</th></tr></thead><tbody>
    ${runs.map(r=>{
      let status=r.finalized===true?(archiveId(r)!==null?"Archived":r.sample_count===0?"No readings":"Archive pending"):"Unfinished";
      return `<tr><td>${esc(formatTime(r.started_at))}</td><td>${esc(number(r.sample_count,0))}</td><td>${esc(length(r.latest_elapsed_s))}</td><td>${esc(status)}</td><td>${archiveButton(r)||"—"}</td></tr>`;
    }).join("")}</tbody></table></div></div>`;
  }
  const shell = `<div class="sq-live-page" aria-live="off">
    <div class="sq-live-hero"><div><h1>Live Telemetry</h1><p>Readings from the AudiDash Android live logger, delivered over your private Tailscale connection.</p></div></div>
    <section class="sq-live-status-region" aria-label="Telemetry connection status" aria-live="off"><div class="sq-live-empty"><strong>Checking telemetry…</strong></div></section>
    <section class="sq-live-section" aria-labelledby="sq-live-measurements-h"><h2 id="sq-live-measurements-h">Latest readings</h2><div class="sq-live-measurements-region"></div></section>
    <section class="sq-live-section" aria-labelledby="sq-live-trends-h"><div class="sq-live-section-heading"><div><h2 id="sq-live-trends-h">Recent traces</h2><p>Received sample points in the latest two minutes of captured time. Gaps are left blank.</p></div><label class="sq-live-select-label" hidden>Additional signal <select class="sq-live-select" aria-label="Additional live chart signal"></select></label></div><div class="sq-live-traces-region"></div></section>
    <section class="sq-live-section" aria-labelledby="sq-live-history-h"><h2 id="sq-live-history-h">Live recording history</h2><div class="sq-live-history-region"></div></section>
    <aside class="sq-live-notes"><strong>Live logging</strong><p>Start and stop on the phone while parked. Disconnect Car Scanner before connecting the live logger to the OBDLink LX. The web dashboard cannot control the adapter. Only supported, validated read-only PIDs appear, and the companion stores readings when the network is unavailable. Manifold pressure is separate from the Audi-specific charge-air pressure and tune references.</p></aside>
  </div>`;

  let active=null;
  async function defaultApi(path,options={}){
    const response=await fetch(path,{...options,cache:"no-store",credentials:"same-origin"});
    if(!response.ok)throw Error("Telemetry unavailable");
    return response.json();
  }
  function repaint(run,error=false){
    if(active!==run)return;
    const data=run.data,drift=Math.max(0,(Date.now()-run.receivedAt)/1000);
    run.statusRegion.innerHTML=hero(data,error,drift);
    run.metricsRegion.innerHTML=measurements(data,error,drift);
    run.historyRegion.innerHTML=history(data);
    repaintTraces(run);
  }
  function repaintTraces(run){
    if(active!==run)return;
    const data=run.data,series=availableSeries(data);
    // Keep the two principal running measurements fixed when available.
    const fixed=["rpm","map_gauge","speed"].map(k=>series.find(s=>s.key===k)).filter(Boolean).slice(0,2);
    if(!fixed.length&&series.length)fixed.push(series[0]);
    const choices=series.filter(s=>!fixed.some(x=>x.key===s.key));
    let choice=choices.find(s=>s.key===run.selected)??choices[0]??null;
    run.selected=choice?.key??"";
    const options=choices.map(s=>`<option value="${esc(s.key)}">${esc(signalLabel(s))}</option>`).join("");
    if(run.select.innerHTML!==options)run.select.innerHTML=options;
    if(run.select.value!==run.selected)run.select.value=run.selected;
    run.selectLabel.hidden=!choices.length;
    const selected=[...fixed,...(choice?[choice]:[])];
    run.tracesRegion.innerHTML=selected.length
      ?`<div class="sq-live-trace-grid">${selected.map(s=>trace(s,obj(data.run))).join("")}</div>`
      :trace(null,obj(data.run));
  }
  function cancel(run){
    if(run.timer!==null){clearTimeout(run.timer);run.timer=null;}
    if(run.controller){run.controller.abort();run.controller=null;}
    if(run.deadline!==null){clearTimeout(run.deadline);run.deadline=null;}
  }
  async function tick(run){
    if(active!==run||document.hidden||run.controller)return;
    const controller=new AbortController();
    run.controller=controller;
    let timedOut=false;
    const deadline=setTimeout(()=>{timedOut=true;controller.abort();},12000);
    run.deadline=deadline;
    try{
      const data=await run.api("/api/live",{method:"GET",signal:controller.signal});
      if(active!==run||controller.signal.aborted)return;
      run.data=obj(data);
      run.receivedAt=Date.now();
      run.hadError=false;
      repaint(run);
    }catch(e){
      if(active===run&&(!controller.signal.aborted||timedOut)){run.hadError=true;repaint(run,true);}
    }finally{
      clearTimeout(deadline);
      if(run.deadline===deadline)run.deadline=null;
      if(run.controller===controller)run.controller=null;
      if(active===run&&(!controller.signal.aborted||timedOut)&&!document.hidden)
        run.timer=setTimeout(()=>{run.timer=null;tick(run);},POLL_MS);
    }
  }
  function unmount(){
    const run=active;
    active=null;
    if(!run)return;
    cancel(run);
    document.removeEventListener("visibilitychange",run.visibility);
    run.select.removeEventListener("change",run.change);
  }
  function mount(host,{api=defaultApi}={}){
    unmount();
    host.innerHTML=shell;
    const run={
      host,api,data:{},receivedAt:Date.now(),selected:"",timer:null,controller:null,deadline:null,hadError:false,
      statusRegion:host.querySelector(".sq-live-status-region"),
      metricsRegion:host.querySelector(".sq-live-measurements-region"),
      tracesRegion:host.querySelector(".sq-live-traces-region"),
      historyRegion:host.querySelector(".sq-live-history-region"),
      select:host.querySelector(".sq-live-select"),selectLabel:host.querySelector(".sq-live-select-label")
    };
    active=run;
    run.change=()=>{run.selected=run.select.value;repaintTraces(run);};
    run.visibility=()=>{if(document.hidden)cancel(run);else{repaint(run,run.hadError);tick(run);}};
    run.select.addEventListener("change",run.change);
    document.addEventListener("visibilitychange",run.visibility);
    tick(run);
  }

  window.SQ5Live={mount,unmount};
})();
