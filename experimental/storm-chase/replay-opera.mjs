function operaManifest(m,caseId="laigle-20260814-15"){
 if(m?.schema!==1||m.case!==caseId||!["laigle-20260814-15","normandie-20260626-27"].includes(caseId)||m.mode!=="historical_observed"||m.source!=="EUMETNET OPERA CIRRUS"||m.quantity!=="DBZH"||m.unit!=="dBZ"||m.native_resolution_m!==1000||m.width!==644||m.height!==650||JSON.stringify(m.bounds_wsen)!=="[-1,47.5,2.5,50]"||!Array.isArray(m.frames)||m.frames.length>169)return null;
 const seen=new Set(),start=Date.parse(caseId==="normandie-20260626-27"?"2026-06-26T16:00:00Z":"2026-08-14T16:00:00Z"),end=start+840*60000;
 for(const r of m.frames){const t=Date.parse(r.at),a=Date.parse(r.availability_utc);if(!Number.isFinite(t)||t<start||t>end||(t-start)%300000||a!==t+300000||seen.has(t)||r.file!=="opera-"+new Date(t).toISOString().slice(0,16).replace(/[-T:]/g,"")+".png"||!Number.isFinite(r.coverage)||r.coverage<0||r.coverage>1||!(r.max_dbz===null||Number.isFinite(r.max_dbz)&&r.max_dbz>=-40&&r.max_dbz<=100))return null;seen.add(t)}
 return {...m,frames:[...m.frames].sort((a,b)=>Date.parse(a.at)-Date.parse(b.at))};
}
function operaFrame(m,at){
 if(!m||!Number.isFinite(at))return null;
 return m.frames.findLast(r=>{const a=Date.parse(r.availability_utc);return a<=at&&at-a<300000})??null;
}
export {operaManifest,operaFrame};
