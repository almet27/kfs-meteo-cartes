import {prepareContext} from './echo-context.mjs';
/** In-memory history of already validated MTG-GII frames. Fixed native centres only; no interpolation, no forecast. */
function createGiiHistory(){
 const frames=new Map();
 return {
  remember(g,now=Date.now()){
   const end=Date.parse(g?.end);
   if(!Number.isFinite(end)||!Number.isFinite(now)||end>now+120000||now-end>3600000||!Array.isArray(g.lat)||!Array.isArray(g.lon)||!Array.isArray(g.cloud)||g.lat.length>20000||g.lat.length!==g.lon.length||g.lat.length!==g.cloud.length||!["lifted_index","k_index","prec_water_total"].every(k=>Array.isArray(g.fields?.[k])&&g.fields[k].length===g.lat.length))return false;
   const byCentre=new Map();
   for(let i=0;i<g.lat.length;i++){
    const lat=g.lat[i],lon=g.lon[i],c=g.cloud[i];
    if(!Number.isFinite(lat)||!Number.isFinite(lon)||!Number.isFinite(c)||c<50||c>100)continue;
    const id=lat.toFixed(5)+","+lon.toFixed(5);
    if(byCentre.has(id)){byCentre.set(id,null);continue}
    byCentre.set(id,{lat,lon,cloud:c,values:Object.fromEntries(["lifted_index","k_index","prec_water_total"].map(k=>[k,g.fields[k][i]]))});
   }
   frames.set(end,{end,byCentre});
   for(const t of frames.keys())if(now-t>3600000)frames.delete(t);
   while(frames.size>6)frames.delete(Math.min(...frames.keys()));
   return true;
  },
  compare(p,at,now=Date.now()){
   if(!Number.isFinite(p?.lat)||!Number.isFinite(p?.lon)||!Number.isFinite(at)||!Number.isFinite(now)||at>now+120000||now-at>720000)return null;
   const times=[...frames.keys()].filter(t=>t<=at&&at-t<=1800000&&now-t<=3600000).sort((a,b)=>b-a);
   if(!times.length)return null;
   const newest=frames.get(times[0]);let best=null,dist=Infinity;
   for(const [id,v] of newest.byCentre){if(!v)continue;const r=Math.hypot((v.lat-p.lat)*111.195,(v.lon-p.lon)*111.195*Math.cos((v.lat+p.lat)*Math.PI/360));if(r<dist){dist=r;best={id,v}}}
   if(!best||dist>12)return null;
   const earlier=[...frames.keys()].filter(t=>newest.end-t>=600000&&newest.end-t<=1800000).sort((a,b)=>a-b);
   for(const t of earlier){
    const old=frames.get(t).byCentre.get(best.id);if(!old)continue;
    const delta={};for(const k of Object.keys(best.v.values)){const a=old.values[k],b=best.v.values[k];delta[k]=Number.isFinite(a)&&Number.isFinite(b)?Math.round((b-a)*100)/100:null;}
    if(Object.values(delta).every(x=>x===null))continue;
    return {start:new Date(t).toISOString(),end:new Date(newest.end).toISOString(),minutes:(newest.end-t)/60000,distanceKm:Math.round(dist*10)/10,delta,cloudBefore:old.cloud,cloudAfter:best.v.cloud};
   }
   return null;
  }
 };
}
/** Validate historical frames individually, preserving original times. */
function ingestGiiArchive(history,doc,now=Date.now()){
 if(doc?.schema!==1||doc.source!=="EUMETSAT MTG FCI GII"||!Array.isArray(doc.frames)||doc.frames.length>6||!Number.isFinite(now))return 0;
 let count=0;const seen=new Set();
 for(const f of doc.frames){
  const end=Date.parse(f?.observed_end_utc),generated=Date.parse(f?.generated_utc);
  if(!Number.isFinite(end)||!Number.isFinite(generated)||end>generated||generated>now+120000||now-end>3600000||seen.has(end))continue;
  const g=prepareContext(null,f,Math.min(now,end+2400000)).gii;
  if(g&&history.remember(g,now)){seen.add(end);count++}
 }
 return count;
}
export {createGiiHistory,ingestGiiArchive};
