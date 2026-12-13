function prepareRainStations(d){
 if(d?.schema!==1||d.case!=="laigle-20260814-15"||d.mode!=="historical_observed"||d.status!=="filtered_not_final"||d.unit!=="mm per 6 minutes"||!d.stations||!Array.isArray(d.rows)||d.rows.length>15000)return null;
 const byStation=new Map(),start=Date.parse("2026-08-14T16:00:00Z"),end=Date.parse("2026-08-15T06:00:00Z");
 for(const [id,s] of Object.entries(d.stations)){
  if(!/^\d{8}$/.test(id)||!Number.isFinite(s.lat)||!Number.isFinite(s.lon)||s.lat<47.5||s.lat>50||s.lon< -1||s.lon>2.5)return null;
  byStation.set(id,{...s,id,rows:[]});
 }
 if(byStation.size>150)return null;
 const seen=new Set();
 for(const r of d.rows){const t=Date.parse(r.at),a=Date.parse(r.availability_utc),s=byStation.get(r.station),key=r.station+":"+t;
  if(!s||!Number.isFinite(t)||t<start||t>end||(t-start)%360000||a!==t+360000||!["0","1","9"].includes(r.quality_code)||!Number.isFinite(r.rr_mm)||r.rr_mm<0||r.rr_mm>200||seen.has(key))return null;
  seen.add(key);s.rows.push({t,a,mm:r.rr_mm,q:r.quality_code});
 }
 for(const s of byStation.values())s.rows.sort((a,b)=>a.t-b.t);
 return byStation;
}
function rainStationsAt(stations,at){
 if(!stations||!Number.isFinite(at))return [];
 const result=[];
 for(const s of stations.values()){
  const rows=s.rows.filter(r=>r.a<=at),latest=rows.at(-1);
  if(!latest||at-latest.a>=360000)continue;
  const hourly=rows.filter(r=>r.t>latest.t-3600000);
  result.push({id:s.id,name:s.name,lat:s.lat,lon:s.lon,mm:latest.mm,t:latest.t,q:latest.q,hour:hourly.length===10?Math.round(hourly.reduce((n,r)=>n+r.mm,0)*10)/10:null});
 }
 return result;
}
export {prepareRainStations,rainStationsAt};
