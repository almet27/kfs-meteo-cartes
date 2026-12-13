function regionCatalog(m,local=false){
 const step=local ? .05 : .25,count=local?143:165;
 if(m?.schema!==1||m.case!=="laigle-20260814-15"||m.model!=="meteofrance_arome_france_hd"||m.sample_step_deg!==step||!Array.isArray(m.runs)||m.runs.length!==5)return null;
 const allowed=["2026081412","2026081415","2026081418","2026081421","2026081500"],seen=new Set();
 for(const r of m.runs){const t=Date.parse(r.run_utc),a=Date.parse(r.available_utc);if(!Number.isFinite(t)||a!==t+7200000||r.points!==count||seen.has(t)||!allowed.some(k=>r.file==="arome-"+k+".json"&&k===new Date(t).toISOString().slice(0,13).replace(/[-T]/g,"")))return null;seen.add(t)}
 return {...m,runs:[...m.runs].sort((a,b)=>Date.parse(b.run_utc)-Date.parse(a.run_utc))};
}
function regionRun(m,at,selected){
 const rows=m?.runs?.filter(r=>Date.parse(r.available_utc)<=at)||[];
 return rows.find(r=>Date.parse(r.run_utc)===Date.parse(selected))||rows[0]||null;
}
function regionData(d,r,local=false){
 const step=local?.05:.25,count=local?143:165,bounds=local?[.35,48.5,.95,49]:[-1,47.5,2.5,50],pad=local ? .015 : .03;
 const fields=["cape","precipitation","wind_gusts_10m","temperature_2m"];
 if(d?.schema!==1||d.case!=="laigle-20260814-15"||d.model!=="meteofrance_arome_france_hd"||d.run_utc!==r.run_utc||d.available_utc!==r.available_utc||d.sample_step_deg!==step||d.interpolated!==false||JSON.stringify(d.bounds_wsen)!==JSON.stringify(bounds)||!Array.isArray(d.points)||d.points.length!==count||!Array.isArray(d.valid_utc)||!d.valid_utc.length||d.valid_utc.length>15||d.units?.cape!=="J/kg"||d.units?.precipitation!=="mm"||d.units?.wind_gusts_10m!=="km/h"||d.units?.temperature_2m!=="°C")return null;
 const t=d.valid_utc.map(Date.parse),start=Date.parse("2026-08-14T16:00:00Z"),end=Date.parse("2026-08-15T06:00:00Z"),seen=new Set();
 if(t.some((v,i)=>!Number.isFinite(v)||v<Math.max(start,Date.parse(r.run_utc))||v>end||i>0&&v-t[i-1]!==3600000))return null;
 for(const p of d.points){if(!Number.isFinite(p.lat)||!Number.isFinite(p.lon)||p.lat<bounds[1]-pad||p.lat>bounds[3]+pad||p.lon<bounds[0]-pad||p.lon>bounds[2]+pad||seen.has(p.lat+":"+p.lon)||fields.some(k=>!Array.isArray(p.fields?.[k])||p.fields[k].length!==t.length||p.fields[k].some(v=>v!==null&&!Number.isFinite(v))))return null;seen.add(p.lat+":"+p.lon)}
 return d;
}
function regionHours(d,at){
 if(!d||Date.parse(d.available_utc)>at)return [];
 return d.valid_utc.map((v,i)=>({i,t:Date.parse(v)})).filter(r=>r.t>at&&r.t<=at+21600000);
}
function useLocalDetail(box,z){
 if(!box||!Number.isFinite(z)||z<4)return false;
 const west=(box.x+box.w/2)/46-5.8,north=51.6-(box.y+box.h/2)/65;
 return west>=.35&&west<=.95&&north>=48.5&&north<=49;
}
export {regionCatalog,regionRun,regionData,regionHours,useLocalDetail};
