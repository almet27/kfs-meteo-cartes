function regionCatalog(m){
 if(m?.schema!==1||m.case!=="laigle-20260814-15"||m.model!=="meteofrance_arome_france_hd"||m.sample_step_deg!==.25||!Array.isArray(m.runs)||m.runs.length!==5)return null;
 const allowed=["2026081412","2026081415","2026081418","2026081421","2026081500"],seen=new Set();
 for(const r of m.runs){const t=Date.parse(r.run_utc),a=Date.parse(r.available_utc);if(!Number.isFinite(t)||a!==t+7200000||r.points!==165||seen.has(t)||!allowed.some(k=>r.file==="arome-"+k+".json"&&k===new Date(t).toISOString().slice(0,13).replace(/[-T]/g,"")))return null;seen.add(t)}
 return {...m,runs:[...m.runs].sort((a,b)=>Date.parse(b.run_utc)-Date.parse(a.run_utc))};
}
function regionRun(m,at,selected){
 const rows=m?.runs?.filter(r=>Date.parse(r.available_utc)<=at)||[];
 return rows.find(r=>Date.parse(r.run_utc)===Date.parse(selected))||rows[0]||null;
}
function regionData(d,r){
 const fields=["cape","precipitation","wind_gusts_10m","temperature_2m"];
 if(d?.schema!==1||d.case!=="laigle-20260814-15"||d.model!=="meteofrance_arome_france_hd"||d.run_utc!==r.run_utc||d.available_utc!==r.available_utc||d.sample_step_deg!==.25||d.interpolated!==false||JSON.stringify(d.bounds_wsen)!=="[-1,47.5,2.5,50]"||!Array.isArray(d.points)||d.points.length!==165||!Array.isArray(d.valid_utc)||!d.valid_utc.length||d.valid_utc.length>15||d.units?.cape!=="J/kg"||d.units?.precipitation!=="mm"||d.units?.wind_gusts_10m!=="km/h"||d.units?.temperature_2m!=="°C")return null;
 const t=d.valid_utc.map(Date.parse),start=Date.parse("2026-08-14T16:00:00Z"),end=Date.parse("2026-08-15T06:00:00Z"),seen=new Set();
 if(t.some((v,i)=>!Number.isFinite(v)||v<Math.max(start,Date.parse(r.run_utc))||v>end||i>0&&v-t[i-1]!==3600000))return null;
 for(const p of d.points){if(!Number.isFinite(p.lat)||!Number.isFinite(p.lon)||p.lat<47.47||p.lat>50.03||p.lon< -1.03||p.lon>2.53||seen.has(p.lat+":"+p.lon)||fields.some(k=>!Array.isArray(p.fields?.[k])||p.fields[k].length!==t.length||p.fields[k].some(v=>v!==null&&!Number.isFinite(v))))return null;seen.add(p.lat+":"+p.lon)}
 return d;
}
function regionHours(d,at){
 if(!d||Date.parse(d.available_utc)>at)return [];
 return d.valid_utc.map((v,i)=>({i,t:Date.parse(v)})).filter(r=>r.t>at&&r.t<=at+21600000);
}
export {regionCatalog,regionRun,regionData,regionHours};
