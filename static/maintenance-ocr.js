(() => {
 "use strict";
 const MAX_IMAGES = 10;
 const MAX_BYTES = 15 * 1024 * 1024;
 const fields = ["service", "date", "odometer", "cost", "details", "notes"];
 const labels = {service:"Service",date:"Date",odometer:"Odometer",cost:"Total",details:"Work performed",notes:"Notes"};
 const form = document.querySelector("#maintenance-form");
 const dialog = document.querySelector("#maintenance-dialog");
 if (!form || !dialog) return;
 const submit = form.querySelector('button[type="submit"]');
 let attachments = [];
 let generation = 0, busy = false, saving = false, committed = false;
 let defaults = {}, edited = new Set(), prepared = false;
 const fingerprint = f => [f.name,f.size,f.lastModified].join("|");
 const validId = n => Number.isSafeInteger(n) && n > 0;
 const originalURL = id => "/api/maintenance/attachments/" + encodeURIComponent(id);
 const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
 };
 const button = (text, cls, handler) => {
    const node = el("button", cls, text);
    node.type = "button";
    if (handler) node.addEventListener("click", handler);
    return node;
 };
 // The actual form fields stay as the single editable source of truth. OCR
 // is just an optional upload and suggestion layer; it never creates a log.
 const pane = el("section","receipt-pane");
 pane.setAttribute("aria-label","Receipt photos");
 const uploadRow = el("div","receipt-upload-row");
 const uploadCopy = el("div");
 uploadCopy.append(el("strong",null,"Receipt / invoice photos"),el("p","receipt-help","Read work performed, date, mileage and total with local OCR."));
 const picker = el("input");
 picker.type = "file"; picker.accept = "image/jpeg,image/png,.jpeg,.jpg,.png"; picker.multiple = true;
 picker.id = "maintenance-receipt-picker"; picker.hidden = true;
 const pickButton = button("Upload + scan", "btn receipt-pick", () => picker.click());
 uploadRow.append(uploadCopy,pickButton);
 const hint = el("p","receipt-help","JPG or PNG · Up to 10 images, 15 MB each. Review all detected information before saving.");
 const status = el("p","receipt-status"); status.setAttribute("role","status"); status.setAttribute("aria-live","polite"); status.hidden = true;
 const list = el("div","receipt-list");
 pane.append(uploadRow,hint,picker,status,list);
 form.querySelector(".form-grid").before(pane);
 function report(msg,kind="") {
    status.textContent=msg;
    status.className="receipt-status"+(kind?" "+kind:"");
    status.hidden=!msg;
 }
 function controls() {
    pickButton.disabled=busy||saving||attachments.length>=MAX_IMAGES;
    submit.disabled=busy||saving;
    form.querySelectorAll(".receipt-list button").forEach(b=>{b.disabled=busy||saving;});
    // Close remains available during OCR; pending uploads are safely deleted
    // when their response arrives. During saving, protect the transaction.
    ["#close-maintenance","#cancel-maintenance"].forEach(sel=>{
       const b=form.querySelector(sel); if(b)b.disabled=saving;
    });
 }
 async function request(path,options={}) {
    const res=await fetch(path,{cache:"no-store",...options});
    let data={};
    try{data=await res.json();}catch(_){}
    if(!res.ok)throw new Error(data.error||data.message||`HTTP ${res.status}`);
    return data;
 }
 async function discard(id) {
    if(!validId(id))return;
    try{await request(originalURL(id),{method:"DELETE"});}catch(_){/* preserved server-side if cleanup unavailable */}
 }
 const valueOf = key => String(form.elements.namedItem(key)?.value || "");
 function candidate(key,value) {
    if(value===null||value===undefined||value==="")return "";
    if(key==="odometer"||key==="cost"){
       const n=Number(value);
       if(!Number.isFinite(n)||n<0||(key==="odometer"&&(!Number.isInteger(n)||n>999999))||(key==="cost"&&n>1e7))return "";
       return String(n);
    }
    if(typeof value!=="string")return "";
    let out=value.trim();
    if(key==="date"){
       if(!/^\d{4}-\d{2}-\d{2}$/.test(out))return "";
       const d=new Date(out+"T00:00:00Z");
       if(!Number.isFinite(d.valueOf())||d.toISOString().slice(0,10)!==out)return "";
    }
    if(key==="service")out=out.slice(0,130);
    return out;
 }
 function assign(key,value) {
    const field=form.elements.namedItem(key);
    if(!field)return;
    field.value=value;
    // Keep the categorized service picker in sync with free-text OCR suggestions.
    if(key==="service")window.SQ5MaintenanceService?.syncFromService();
 }
 function appendText(current, text) {
    const seen=new Set(current.split("\n").map(line=>line.trim().toLowerCase()).filter(Boolean));
    const added=text.split("\n").map(line=>line.trim()).filter(line=>{
       let norm=line.toLowerCase(); if(!norm||seen.has(norm))return false;
       seen.add(norm);return true;
    });
    return [current.trim(),added.join("\n")].filter(Boolean).join("\n");
 }
 function useDraft(entry,explicit) {
    if(!entry?.draft||typeof entry.draft!=="object")return;
    // Never overwrite manually entered values or differing values from a
    // previous receipt on auto-fill. The explicit button can replace scalar
    // fields after confirmation; detailed work always merges, never replaces.
    const replace = fields.filter(k=>!["details","notes"].includes(k)&&
      candidate(k,entry.draft[k])&&valueOf(k)&&
      valueOf(k)!==candidate(k,entry.draft[k]));
    if(explicit&&replace.length&&!window.confirm("Replace the existing "+replace.map(k=>labels[k].toLowerCase()).join(", ")+" with this receipt's suggestions?"))return;
    let changed=0, conflicts=0, limited=false;
    for(const key of fields){
       const next=candidate(key,entry.draft[key]); if(!next)continue;
       const current=valueOf(key);
       if(current===next)continue;
       if(["details","notes"].includes(key)){
          if(!explicit&&edited.has(key)){conflicts++;continue;}
          const merged=appendText(current,next);
          if(merged&&merged!==current){
             if(merged.length>2500){limited=true;conflicts++;continue;}
             assign(key,merged);changed++;
          }
       }else if(explicit||(!current&&!edited.has(key))){
          assign(key,next);changed++;
       }else conflicts++;
    }
    if(explicit)
       report([changed?"Suggestions added. Review the service fields before saving.":"No additional suggestions. Edit any service fields as needed.",limited?"Work or notes would exceed 2,500 characters; shorten the existing text or use the OCR transcript.":""].filter(Boolean).join(" "),limited?"bad":"ok");
    return {changed,conflicts};
 }
 async function remove(entry) {
    if(busy||saving)return;
    const before=generation;
    entry.removeButton.disabled=true;
    try{
       await request(originalURL(entry.id),{method:"DELETE"});
       if(before!==generation)return;
       attachments=attachments.filter(a=>a.id!==entry.id);
       render();
       report("Photo removed. Any suggested service fields already applied remain editable.");
    }catch(err){
       if(before!==generation)return;
       entry.removeButton.disabled=false;
       report("Couldn't remove photo: "+err.message,"bad");
    }
 }
 function render(){
    list.replaceChildren();
    for(const entry of attachments){
       const card=el("article","receipt-card");
       const top=el("div","receipt-card-top");
       const preview=el("a","receipt-thumbnail");
       preview.href=originalURL(entry.id);preview.target="_blank";preview.rel="noopener noreferrer";
       preview.setAttribute("aria-label","View original receipt: "+entry.filename);
       const img=el("img");img.src=preview.href;img.alt="Receipt photo";img.loading="lazy";preview.append(img);
       const copy=el("div","receipt-card-copy");
       copy.append(el("strong","receipt-filename",entry.filename),el("span","receipt-meta","Read locally · Original attached on save"));
       const actions=el("div","receipt-actions");
       actions.append(button("Use suggestions","text-link",()=>useDraft(entry,true)));
       entry.removeButton=button("Remove","receipt-remove",()=>remove(entry));actions.append(entry.removeButton);
       copy.append(actions);top.append(preview,copy);card.append(top);
       const summary=el("dl","receipt-draft");
       let count=0;
       for(const key of fields){
          const value=candidate(key,entry.draft?.[key]);if(!value)continue;
          const pair=el("div",["details","notes"].includes(key)?"receipt-draft-wide":null);
          pair.append(el("dt",null,labels[key]),el("dd",null,key==="cost"?"$"+Number(value).toFixed(2):key==="odometer"?Number(value).toLocaleString()+" mi":value));
          summary.append(pair);count++;
       }
       const review=el("details","receipt-review");
       review.append(el("summary",null,"Detected fields"));
       review.append(count?summary:el("p","receipt-help","No reliable fields detected. Enter the service information manually."));
       card.append(review);
       const warnings=Array.isArray(entry.warnings)?entry.warnings.filter(w=>typeof w==="string"&&w.trim()):[];
       if(warnings.length){
          const warning=el("ul","receipt-warnings");
          warnings.forEach(w=>warning.append(el("li",null,w)));
          card.append(warning);
       }
       const transcript=el("details","receipt-review");
       transcript.append(el("summary",null,"OCR transcript"),el("pre","receipt-transcript",entry.text||"No text detected."));
       card.append(transcript);list.append(card);
    }
    controls();
 }
 function clearAutoDefaults() {
    // The manual form normally starts with today's date and current vehicle
    // mileage. Receipt dates and historical mileage must come from the
    // actual receipt or the user, not those current defaults.
    if(prepared)return;
    prepared=true;
    for(const key of ["date","odometer"]){
       if(!edited.has(key)&&valueOf(key)===defaults[key])assign(key,"");
    }
 }
 async function upload(files) {
    if(busy||saving||!dialog.open)return;
    const chosen=Array.from(files||[]);picker.value="";
    if(!chosen.length)return;
    const errors=[], pending=[];
    const known=new Set(attachments.map(a=>a.fingerprint));
    for(const file of chosen){
       const key=fingerprint(file);
       if(known.has(key))continue;
       known.add(key);
       if(!/\.(jpe?g|png)$/i.test(file.name)&&!["image/jpeg","image/png"].includes(file.type)){
          errors.push(file.name+": choose a JPEG or PNG image.");continue;
       }
       if(file.size<1||file.size>MAX_BYTES){errors.push(file.name+": maximum image size is 15 MB.");continue;}
       if(pending.length+attachments.length>=MAX_IMAGES){errors.push("Maximum 10 photos per service record.");break;}
       pending.push(file);
    }
    if(!pending.length){report(errors.join(" ")||"These photos are already attached.",errors.length?"bad":"");return;}
    clearAutoDefaults();
    const token=generation;
    busy=true;controls();
    let uploaded=0,conflicts=0;
    try{
       for(let i=0;i<pending.length;i++){
          if(token!==generation||!dialog.open)break;
          const file=pending[i];
          report(`Reading photo ${i+1} of ${pending.length}: ${file.name}…`);
          try{
             const type=["image/jpeg","image/png"].includes(file.type)?file.type:"application/octet-stream";
             const result=await request("/api/maintenance/ocr?name="+encodeURIComponent(file.name),
               {method:"POST",headers:{"Content-Type":type},body:file});
             const id=result.attachment_id;
             if(!validId(id))throw new Error("Missing receipt attachment ID");
             if(token!==generation||!dialog.open){await discard(id);break;}
             if(attachments.some(a=>a.id===id))continue;
             const entry={id,filename:typeof result.filename==="string"?result.filename:file.name,
                fingerprint:fingerprint(file),draft:result.draft||{},text:typeof result.text==="string"?result.text:"",
                warnings:result.warnings||[]};
             attachments.push(entry);
             const changes=useDraft(entry,false);conflicts+=changes?.conflicts||0;
             uploaded++;render();
          }catch(err){
             if(token!==generation)break;
             errors.push(file.name+": "+err.message);
          }
       }
    }finally{
       if(token===generation){
          busy=false;controls();
          const done=uploaded?`${uploaded} photo${uploaded===1?"":"s"} ready. Confirm or edit the service fields before saving.`:"No photos added.";
          report([done,conflicts?"Some suggestions differ from values already entered; inspect Detected fields or use a receipt's suggestions.":"",...errors].filter(Boolean).join(" "),errors.length?"bad":"ok");
       }
    }
 }
 picker.addEventListener("change",e=>upload(e.target.files));
 form.addEventListener("input",e=>{if(fields.includes(e.target.name))edited.add(e.target.name);});
 function reset() {
    const old=attachments;attachments=[];generation++;busy=false;saving=false;
    if(!committed)old.forEach(a=>discard(a.id));
    committed=false;prepared=false;edited=new Set();picker.value="";report("");render();
 }
 dialog.addEventListener("close",()=>{if(!dialog.open)reset();});
 dialog.addEventListener("cancel",e=>{if(saving)e.preventDefault();});
 window.maintenanceOCR={
    open(){reset();defaults=Object.fromEntries(fields.map(k=>[k,valueOf(k)]));},
    beginSave(){if(busy||saving)return false;saving=true;controls();return true;},
    ids(){return attachments.map(a=>a.id);},
    finishSave(success){saving=false;if(success)committed=true;controls();}
 };
 // Service history shows document links without injecting filenames as markup.
 // Escape via DOM serialization to preserve untrusted receipt filenames.
 window.maintenanceReceiptLinks=function(record){
    const valid=(Array.isArray(record?.attachments)?record.attachments:[]).filter(a=>validId(a?.id));
    if(!valid.length)return "";
    const group=el("div","receipt-history");
    for(const attachment of valid){
       const original=el("a","receipt-history-link");
       original.href=originalURL(attachment.id);original.target="_blank";original.rel="noopener noreferrer";
       original.textContent=typeof attachment.filename==="string"?attachment.filename:"Receipt "+attachment.id;
       original.title="View original receipt";
       group.append(original);
    }
    return group.outerHTML;
 };
 controls();
})();
