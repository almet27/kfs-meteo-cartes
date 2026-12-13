function piafFrames(m,now=Date.now()){
 const run=Date.parse(m?.run_utc);
 if(m?.schema!==1||m.width!==730||m.height!==735||m.projection!=="KFS-stations-730x735-v2"||!Number.isFinite(run)||run>now+60000||now-run>1500000||!Array.isArray(m.frames)||!m.frames.length||m.frames.length>36)return null;
 const stamp=t=>new Date(t).toISOString().slice(0,16).replace(/[-T:]/g,"");
 const seen=new Set(),frames=[];
 for(const f of m.frames){
  const valid=Date.parse(f?.valid_utc),lead=f?.lead_minutes;
  if(!Number.isInteger(lead)||lead<5||lead>180||lead%5||valid!==run+lead*60000||seen.has(lead)||![`map-${stamp(run)}-${stamp(valid)}.png`,`wcs-map-${stamp(run)}-${stamp(valid)}.png`].includes(f.file))return null;
  seen.add(lead);if(valid>now)frames.push({file:f.file,valid,lead});
 }
 return {run,frames:frames.sort((a,b)=>a.valid-b.valid),render:m.render==="wcs"&&m.frames.every(f=>f.file.startsWith("wcs-"))?"WCS":"WMS / secours"};
}
export {piafFrames};
