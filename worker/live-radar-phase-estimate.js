/* KFS live radar: observed ACRR footprint, estimated hourly ARÔME phase.
 * No radar echoes are fabricated; missing/ambiguous phase remains unknown.
 * Browser source appended to the existing KFS core. */
(function(){
"use strict";
const rainColors=[[72,61,138],[33,28,201],[0,163,224],[0,130,185],[255,221,0],[255,129,0],[193,0,0]];
const rainLevels=[.1,.3,1,3,8,15,30];
const phaseRGB=Object.fromEntries(["snow","mixed","graupel"].map(k=>[k,rainLevels.map(v=>{const rgb=kfsLivePhaseColor(k,v);return [rgb>>16,(rgb>>8)&255,rgb&255]})]));
const radarAlpha=[190,210,230,235,245,250,255];
const cache=new Map(), pending=new Map(), phases=new Map();
const origHref=kfsRadarHDHref,origSync=kfsSyncSnowRadar,origLoad=kfsRadarHDLoad;
function classify(radar,model,w,h,mw,mh,manifest,mode){
 const colors=new Map(), ambiguous=new Set();
 for(const kind of ["rain","snow","mixed","graupel"])for(const color of manifest.colors[kind]){
  const key=parseInt(color.slice(1),16);if(colors.has(key)&&colors.get(key)!==kind)ambiguous.add(key);colors.set(key,kind);
 }
 const [west,east,south,north]=manifest.bounds,step=manifest.resolution_degrees;
 let echoes=0,snow=0,known=0;
 for(let y=0;y<h;y++){
  const lat=51.6-(y+.5)*735/h/65,py=Math.round((north-lat)/step);
  for(let x=0;x<w;x++){
   const i=(y*w+x)*4,a=radar[i+3];
   if(a<150){if(mode==="snow")radar[i+3]=0;continue;}
   echoes++;
   const lon=(x+.5)*730/w/46-5.8,px=Math.round((lon-west)/step);
   let kind="unknown";
   if(px>=0&&px<mw&&py>=0&&py<mh){const j=(py*mw+px)*4,key=(model[j]<<16)|(model[j+1]<<8)|model[j+2];if(model[j+3]===255&&!ambiguous.has(key))kind=colors.get(key)||"unknown";}
   if(kind!=="unknown")known++;
   if(kind==="snow")snow++;
   if(mode==="snow"&&kind!=="snow"){radar[i+3]=0;continue;}
   let level=0;for(let n=1;n<radarAlpha.length;n++)if(Math.abs(a-radarAlpha[n])<Math.abs(a-radarAlpha[level]))level=n;
   const rgb=mode==="snow"?[255,255,255]:(phaseRGB[kind]?.[level]||rainColors[level]);
   radar[i]=rgb[0];radar[i+1]=rgb[1];radar[i+2]=rgb[2];
  }
 }
 return {echoes,snow,known};
}
function phaseFor(t){
 const end=Math.ceil(t/3600000)*3600000,key=String(end),old=phases.get(key);
 if(old&&Date.now()-old.at<120000)return old.promise;
 const promise=(async()=>{
  const ref=await obsReflectFrame(new Date(end).toISOString(),"arome");
  if(!ref||Date.parse(ref.m.run_utc)>t||Date.parse(ref.f.valid_utc)!==end)return null;
  const c=document.createElement("canvas");c.width=ref.img.naturalWidth;c.height=ref.img.naturalHeight;
  const ctx=c.getContext("2d",{willReadFrequently:true});if(!ctx)return null;
  ctx.drawImage(ref.img,0,0);
  return {data:ctx.getImageData(0,0,c.width,c.height).data,w:c.width,h:c.height,m:ref.m,end};
 })().catch(()=>null);
 phases.set(key,{at:Date.now(),promise});while(phases.size>3)phases.delete(phases.keys().next().value);
 return promise;
}
function cacheKey(f,url,mode){return f.observation_utc+"|"+url+"|"+mode;}
function read(f,url,mode){return cache.get(cacheKey(f,url,mode));}
function remember(key,value){
 cache.set(key,value);
 while(cache.size>8){const k=cache.keys().next().value,v=cache.get(k);cache.delete(k);if(v?.url)URL.revokeObjectURL(v.url);}
}
function request(f,url,mode){
 const key=cacheKey(f,url,mode),hit=cache.get(key);
 if(hit&&(hit.url||Date.now()-hit.at<120000))return;
 if(pending.has(key)||pending.size>=2)return;
 const job=(async()=>{
  const t=Date.parse(f.observation_utc),p=await phaseFor(t);
  if(!p){remember(key,{at:Date.now(),unavailable:true});return;}
  const im=new Image();im.src=url;await im.decode();
  if(![730,1460,2920].includes(im.naturalWidth)||im.naturalHeight!==im.naturalWidth*735/730)throw Error("Radar dimensions");
  const c=document.createElement("canvas");c.width=im.naturalWidth;c.height=im.naturalHeight;
  const ctx=c.getContext("2d",{willReadFrequently:true});if(!ctx)throw Error("Canvas");
  ctx.drawImage(im,0,0);const img=ctx.getImageData(0,0,c.width,c.height);
  const counts=classify(img.data,p.data,c.width,c.height,p.w,p.h,p.m,mode);
  ctx.putImageData(img,0,0);
  const blob=await new Promise(resolve=>c.toBlob(resolve,"image/png"));if(!blob)throw Error("PNG");
  remember(key,{at:Date.now(),url:URL.createObjectURL(blob),counts,end:p.end});
 })().catch(()=>remember(key,{at:Date.now(),unavailable:true})).finally(()=>{
  pending.delete(key);
  const current=obsRainFrames[obsRainIndex];
  if(current?.observation_utc===f.observation_utc&&kfsRadarRequested()&&!obsHourlyWeather())kfsSyncSnowRadar();
 });
 pending.set(key,job);
}
function available(f,raw,mode){const v=read(f,raw,mode);if(!v?.url)request(f,raw,mode);return v;}
function useHybrid(f){return f?.source==="mf"&&!obsHourlyWeather()&&$("obs-layer")?.value==="temp"&&fresh(obsRainAt,.25);}
kfsRadarHDHref=function(f,layer){
 const raw=origHref(f,layer);
 if(!useHybrid(f)||kfsRadarMode()!=="all")return raw;
 const v=available(f,raw,"all");if(v?.url)return v.url;
 // Keep the radar visible until the phase image is ready.
 if(raw!==f.url){const low=available(f,f.url,"all");if(low?.url)return low.url;}
 return raw;
};
kfsRadarHDLoad=function(f,done){return origLoad(f,url=>{done?.(url);if(useHybrid(f)&&obsRainFrames[obsRainIndex]?.observation_utc===f.observation_utc)kfsSyncSnowRadar();});};
kfsSyncSnowRadar=function(){
 origSync();
 const f=obsRainFrames[obsRainIndex],layer=$("obs-rain-overlay"),legend=$("obs-snow-phase-note"),mode=kfsRadarMode();
 if(!layer||!legend||!useHybrid(f)||mode==="off"){if(layer)delete layer.dataset.kfsHybridPhase;return;}
 const raw=mode==="snow"?f.url:(kfsRadarHDReady(f)&&kfsRadarZoomed(layer.ownerSVGElement)?kfsRadarHDReady(f):f.url);
 let v=available(f,raw,mode);
 if(mode==="all"&&!v?.url&&raw!==f.url)v=available(f,f.url,mode)||v;
 if(v?.url){
  layer.setAttribute("href",v.url);layer.style.display="";layer.dataset.kfsHybridPhase="1";
  legend.textContent=(mode==="snow"?"Neige estimée (blanc), uniquement sur les échos mesurés. ":"Radar Météo-France : intensités et phases estimées selon la palette PIAF. Une phase inconnue conserve la couleur de son intensité toutes phases. ")+(v.counts.echoes&&!v.counts.known?"Aucune phase identifiable. ":"")+"Cumul ARÔME horaire jusqu’à "+fmt(new Date(v.end).toISOString())+" · intensité radar sur 5 min, classification non observée au sol.";
 }else{
  delete layer.dataset.kfsHybridPhase;
  if(mode==="snow")layer.style.display="none";
  legend.textContent=v?.unavailable?"Phase ARÔME indisponible pour cette image : "+(mode==="snow"?"neige non affichée.":"radar brut toutes phases."):"Phase ARÔME en chargement · "+(mode==="snow"?"neige seule en attente.":"radar brut conservé.");
 }
};
})();