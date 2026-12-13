function convectiveClass(cape,cin,rain){
 if(!Number.isFinite(cape)||!Number.isFinite(cin)||cape<0||cin<0)return null;
 if(cape<100)return {level:0,label:"Faible réserve convective"};
 if(cin>=100)return {level:1,label:"Inhibition marquée"};
 if(cin>=25||cape<500)return {level:2,label:"Potentiel conditionnel"};
 if(!Number.isFinite(rain))return {level:3,label:"Potentiel, déclenchement inconnu"};
 if(rain>=1)return {level:4,label:"Potentiel + signal de pluie prévue"};
 return {level:3,label:"Potentiel, sans signal de pluie marqué"};
}
function cinCatalog(m){
 if(m?.schema!==1||m.case!=="laigle-20260814-15"||m.model!=="icon_d2"||m.sample_step_deg!==.25||!Array.isArray(m.runs)||m.runs.length!==5)return null;
 const allowed=["2026081412","2026081415","2026081418","2026081421","2026081500"],seen=new Set();
 for(const r of m.runs){const t=Date.parse(r.run_utc);if(!Number.isFinite(t)||Date.parse(r.available_utc)!==t+7200000||r.points!==165||seen.has(t)||!allowed.some(k=>r.file==="icon-"+k+".json"&&k===new Date(t).toISOString().slice(0,13).replace(/[-T]/g,"")))return null;seen.add(t)}
 return {...m,runs:[...m.runs].sort((a,b)=>Date.parse(b.run_utc)-Date.parse(a.run_utc))};
}
function cinData(d,r){
 const keys=["cape","convective_inhibition","precipitation"];
 if(d?.schema!==1||d.case!=="laigle-20260814-15"||d.model!=="icon_d2"||Date.parse(d.run_utc)!==Date.parse(r.run_utc)||Date.parse(d.available_utc)!==Date.parse(r.available_utc)||d.sample_step_deg!==.25||d.interpolated!==false||JSON.stringify(d.bounds_wsen)!=="[-1,47.5,2.5,50]"||!Array.isArray(d.points)||d.points.length!==165||!Array.isArray(d.valid_utc)||!d.valid_utc.length||d.valid_utc.length>15||d.units?.cape!=="J/kg"||d.units?.convective_inhibition!=="J/kg"||d.units?.precipitation!=="mm")return null;
 const ts=d.valid_utc.map(Date.parse),seen=new Set(),lo=Math.max(Date.parse("2026-08-14T16:00:00Z"),Date.parse(r.run_utc)),hi=Date.parse("2026-08-15T06:00:00Z");
 if(ts.some((v,i)=>!Number.isFinite(v)||v<lo||v>hi||i>0&&v-ts[i-1]!==3600000))return null;
 for(const p of d.points){
  if(!Number.isFinite(p.lat)||!Number.isFinite(p.lon)||p.lat<47.46||p.lat>50.04||p.lon< -1.04||p.lon>2.54||seen.has(p.lat+":"+p.lon)||keys.some(k=>!Array.isArray(p.fields?.[k])||p.fields[k].length!==ts.length||p.fields[k].some(v=>v!==null&&(!Number.isFinite(v)||v<0))))return null;
  seen.add(p.lat+":"+p.lon);
 }
 return d;
}
function contextAt(d,point,target,at){
 if(!d||!Number.isFinite(target)||!Number.isFinite(at)||Date.parse(d.available_utc)>at||target<at||target-at>1800000||!Number.isFinite(point?.lat)||!Number.isFinite(point?.lon)||point.lat<47.5||point.lat>50||point.lon< -1||point.lon>2.5)return null;
 const i=d.valid_utc.findIndex(t=>Date.parse(t)>=target&&Date.parse(t)-target<=3600000);
 if(i<0)return null;
 let best=null,dist=18;
 for(const p of d.points){const km=111.195*Math.hypot((p.lon-point.lon)*Math.cos((p.lat+point.lat)*Math.PI/360),p.lat-point.lat);if(km<=dist){best=p;dist=km}}
 if(!best)return null;
 const cape=best.fields.cape[i],cin=best.fields.convective_inhibition[i],rain=best.fields.precipitation[i];
 if(!Number.isFinite(cape)||!Number.isFinite(cin)||cape<0||cin<0)return null;
 return {cape,cin,rain,valid:d.valid_utc[i],run:d.run_utc,km:dist};
}
export {convectiveClass,cinCatalog,cinData,contextAt};
