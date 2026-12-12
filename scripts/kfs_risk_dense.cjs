// Dense risk evidence from already-published model samples; no additional weather API calls.
'use strict';
const fs=require('node:fs/promises');
const cache=new Map();
async function read(p){if(!cache.has(p))cache.set(p,fs.readFile(p,'utf8').then(JSON.parse).catch(()=>null));return cache.get(p);}
const ageOK=(t,now,h=24)=>Number.isFinite(Date.parse(t))&&now-Date.parse(t)>=-300000&&now-Date.parse(t)<=h*3600000;
const ageCompatible=(t,now,baseline)=>ageOK(t,now)&&(!Number.isFinite(baseline)||Date.parse(t)>=baseline-6*3600000);
const key=(lon,lat)=>Math.round(lon*1000)+','+Math.round(lat*100);
function decode(detail,metric){
 if(!detail||detail.schema!==1||detail.format!=='i16le-lon1000-lat100-temp10'||detail.metric!==metric||!Number.isInteger(detail.count)||detail.count<1||detail.count>25000||typeof detail.data!=='string')return [];
 const b=Buffer.from(detail.data,'base64');if(b.length!==detail.count*6)return [];
 const out=[],seen=new Set();
 for(let i=0;i<b.length;i+=6){const lon=b.readInt16LE(i)/1000,lat=b.readInt16LE(i+2)/100,v=b.readInt16LE(i+4)/10,k=key(lon,lat);
 if(lon< -6||lon>10||lat<41||lat>52||seen.has(k)||!Number.isFinite(v))continue;
 seen.add(k);out.push([lon,lat,v]);}
 return out;
}
function dailyEvidence(global,short,date,now,baseline){
 const out=[],g=global?.models?.ifs,gd=Object.values(g?.days||{}).find(d=>d.date===date);
 if(global?.schema===1&&g?.source==='ecmwf_ifs025'&&gd&&ageCompatible(g.generated_utc,now,baseline)){
  const elev=new Map((Array.isArray(g.risk_elevations)?g.risk_elevations:[]).filter(p=>Array.isArray(p)&&p.length===3&&p.every(Number.isFinite)&&p[2]>=-100&&p[2]<=5000).map(([lon,lat,z])=>[key(lon,lat),z]));
  for(const [metric,type,min,max] of [['precip','pluie',0,500],['gust','vent',0,350],['tmin','gel',-80,60],['tmax','chaleur',-80,65]]){
   const detail=gd.maps?.[metric]?.detail;
   const pts=decode(detail,metric).filter(p=>p[2]>=min&&p[2]<=max&&(type==='pluie'||Number.isFinite(elev.get(key(p[0],p[1])))&&elev.get(key(p[0],p[1]))<=400));
   if(pts.length<250)continue;
   out.push({name:'ECMWF IFS',type,time:g.generated_utc,spacing:detail.spacing_deg,points:pts.map(([lon,lat,v])=>({lon,lat,amount:v,elevation:elev.get(key(lon,lat))}))});
  }
 }
 // The native daily products contain exact model cell values. Their existing
 // detail payload has no terrain elevation: only precip is eligible for now.
 // Never take a partial day, stale run or full-day data for remaining J0.
 const candidates=[];
 for(const [id,name] of [['arome','ARÔME'],['icon_eu','ICON EU']]){
  const m=short?.models?.[id],d=Object.values(m?.days||{}).find(x=>x.date===date);
  if(!m?.native_grid||!ageCompatible(m.generated_utc,now,baseline)||!ageOK(m.run_utc,now,30)||d?.coverage!=='complete'||d.hours!==24)continue;
  const detail=d.maps?.precip?.detail,pts=decode(detail,'precip').filter(p=>p[2]>=0&&p[2]<=500);
  if(pts.length<1000||!Number.isFinite(detail.spacing_deg)||detail.spacing_deg>.16)continue;
  candidates.push({name,type:'pluie',time:m.generated_utc,spacing:detail.spacing_deg,points:pts.map(([lon,lat,v])=>({lon,lat,amount:v}))});
 }
 // Prefer the freshest complete native grid for precipitation, not a sum
 // of models. The coarse deterministic evidence remains available separately.
 if(candidates.length){candidates.sort((a,b)=>Date.parse(b.time)-Date.parse(a.time)||a.spacing-b.spacing);return out.filter(x=>x.type!=='pluie').concat(candidates[0]);}
 return out;
}
async function denseDaily(date,baseline,now=Date.now()){
 const [g,s]=await Promise.all([read('forecast-maps/france/daily-extended/latest.json'),read('forecast-maps/france/shortterm-daily/latest.json')]);
 return dailyEvidence(g,s,date,now,baseline);
}
module.exports={denseDaily,dailyEvidence,decode};
