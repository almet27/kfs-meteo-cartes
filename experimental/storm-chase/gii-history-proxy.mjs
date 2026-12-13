/** Bounded read-only server archive for the experimental Storm Chase route. */
async function readGiiArchive(now=Date.now(),fetcher=fetch){
 const root="https://raw.githubusercontent.com/almet27/kfs-meteo-cartes/storm-chase-gii-data/storm-chase-data/gii-history/";
 const rows=await Promise.all(Array.from({length:6},async(_,slot)=>{
  try{
   const r=await fetcher(root+"slot-"+slot+".json",{cf:{cacheEverything:true,cacheTtl:90},...(typeof AbortSignal!=="undefined"?{signal:AbortSignal.timeout(6000)}:{})});
   if(!r.ok)return null;
   const s=await r.text();if(s.length>1000000)return null;
   const d=JSON.parse(s),start=Date.parse(d.observed_start_utc),end=Date.parse(d.observed_end_utc),gen=Date.parse(d.generated_utc);
   if(d.schema!==1||d.experimental!==true||d.source!=="EUMETSAT MTG FCI GII"||d.collection!=="EO:EUM:DAT:0683"||d.native_centres!==true||d.interpolated!==false||!Number.isFinite(start)||!Number.isFinite(end)||!Number.isFinite(gen)||end-start!==600000||end>gen||gen>now+120000||now-end>3600000||Math.floor(end/600000)%6!==slot||!Array.isArray(d.lat)||!d.lat.length||d.lat.length>20000||d.lon?.length!==d.lat.length||d.quality?.product_completeness?.value!==100||d.quality?.product_timeliness?.value!==100)return null;
   return d;
  }catch{return null}
 }));
 const frames=rows.filter(Boolean).sort((a,b)=>Date.parse(a.observed_end_utc)-Date.parse(b.observed_end_utc));
 return {schema:1,source:"EUMETSAT MTG FCI GII",frames};
}
export {readGiiArchive};
