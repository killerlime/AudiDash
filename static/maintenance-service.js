(() => {
 "use strict";
 const form=document.querySelector("#maintenance-form");
 const picker=document.querySelector("#maintenance-service-preset");
 const custom=document.querySelector("#maintenance-service-custom");
 const service=form?.elements.namedItem("service");
 if(!form||!picker||!custom||!service)return;
 const OTHER="__custom__";
 const known=new Set(Array.from(picker.options,o=>o.value).filter(v=>v&&v!==OTHER));

 // Service remains the single submitted field, with exact reminder-compatible
 // labels for scheduled services. OCR may supply any other text unchanged.
 function showCustom(show){
    custom.hidden=!show;
    service.required=show;
 }
 function syncFromService(){
    const value=service.value;
    picker.value=known.has(value)?value:value?OTHER:"";
    showCustom(picker.value===OTHER);
 }
 picker.addEventListener("change",()=>{
    if(picker.value===OTHER){
       if(known.has(service.value))service.value="";
       showCustom(true);
       service.focus();
    }else{
       service.value=picker.value;
       showCustom(false);
    }
    // OCR already tracks input events: never overwrite a user's preset.
    if(service.value)service.dispatchEvent(new Event("input",{bubbles:true}));
 });
 // Explicit hook for receipt OCR assignments; manual changes also sync.
 window.SQ5MaintenanceService={syncFromService};
 service.addEventListener("change",syncFromService);
 // Reset fires before native form fields reset. Sync after that default action.
 form.addEventListener("reset",()=>queueMicrotask(syncFromService));
 syncFromService();
})();
