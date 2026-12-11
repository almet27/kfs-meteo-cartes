#!/usr/bin/env node
// Experimental departmental diagnostics. Never modifies the operational risk map.
// The IFS environment is conditional, not a probability; missing is not zero.
const fs=require('node:fs/promises');
const path=require('node:path');
const assert=require('node:assert/strict');
const keys=['severe_environment','hail_environment','large_hail_environment','tornado_environment','lightning_environment'];
const datefmt=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Paris',year:'numeric',month:'2-digit',day:'2-digit'});
const hourfmt=new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/Paris',hour:'2-digit',hourCycle:'h23'});
const localDate=t=>datefmt.format(new Date(t));
const localHour=t=>Number(hourfmt.format(new Date(t)));
const H=3600000;
function insideRing(x,y,r){let yes=false;for(let i=0,j=r.length-1;i<r.length;j=i++){const a=r[i],b=r[j];if((a[1]>y)!==(b[1]>y)&&x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0])yes=!yes;}return yes;}
function inside(x,y,f){const p=f.geometry.type==='Polygon'?[f.geometry.coordinates]:f.geometry.type==='MultiPolygon'?f.geometry.coordinates:[];return p.some(r=>insideRing(x,y,r[0])&&!r.slice(1).some(h=>insideRing(x,y,h)));}
function candidate(f,i){
 const cp=f.convective_3h_mm[i],signal=Number.isFinite(cp)?cp>=0.2:null;
 const classes=Object.fromEntries(keys.map(k=>[k,f[k][i]]));
 const valid=Object.values(classes).filter(v=>Number.isInteger(v)&&v>=0&&v<=3);
 if(signal===null||!valid.length)return null;
 const strongest=Math.max(...valid);
 // Only a coincident convective signal allows a positive candidate.
 // Class 3 is capped at orange: no public red/violet from uncalibrated IFS proxies.
 return {signal,conditional_class:strongest,candidate_level:signal&&strongest>0?Math.min(strongest,2):0,classes,convective_mm_3h:cp};
}

const IMPACT={gust:[80,120,150],rain:[50,90,110]};
const stormCodes=new Set([95,96,99]);
function impactLevel(value,thresholds){return Number.isFinite(value)?(value>=thresholds[2]?4:value>=thresholds[1]?3:value>=thresholds[0]?2:0):0;}
function distanceKm(a,b,c,d){return 111.195*Math.hypot(a-c,(b-d)*Math.cos((a+c)*Math.PI/360));}
function prepareHourly(doc,id,now){
 const age=now-Date.parse(doc?.fetched_utc);
 if(doc?.schema!==1||doc.model!==id||!Number.isFinite(age)||age<0||age>18*H||!Array.isArray(doc.times)||!Array.isArray(doc.points)||!Array.isArray(doc.rows)||doc.points.length!==doc.rows.length||!Array.isArray(doc.fields))return null;
 const fields=['wind_gusts_10m','precipitation','weather_code'].map(k=>doc.fields.indexOf(k));if(fields.some(k=>k<0))return null;
 const times=new Map();for(let i=0;i<doc.times.length;i++){const t=Date.parse(doc.times[i]);if(Number.isFinite(t)){if(times.has(t))return null;times.set(t,i)}}
 return {id,doc,fields,times};
}
function hourlyImpact(m,lat,lon,start,end){
 if(end-start!==3*H)return null;
 const ids=[start+H,start+2*H,end].map(t=>m.times.get(t));if(ids.some(i=>i===undefined))return null;
 let best=-1,km=35;
 for(let j=0;j<m.doc.points.length;j++){const p=m.doc.points[j];if(!Array.isArray(p)||p.length!==2||!p.every(Number.isFinite))continue;const d=distanceKm(lat,lon,p[1],p[0]);if(d<=km){km=d;best=j}}
 if(best<0)return null;
 const [gi,pi,ci]=m.fields,r=m.doc.rows[best],g=ids.map(i=>r?.[i]?.[gi]),p=ids.map(i=>r?.[i]?.[pi]),w=ids.map(i=>r?.[i]?.[ci]);
 if(!w.every(Number.isFinite)||!w.some(v=>stormCodes.has(v)))return null;
 // Only gusts at thunder-coded hours and precipitation in the matched 3h window.
 const stormGusts=g.filter((v,i)=>stormCodes.has(w[i]));
 const gust=stormGusts.every(v=>Number.isFinite(v)&&v>=0&&v<=300)?Math.max(...stormGusts):null;
 const rain=p.every(v=>Number.isFinite(v)&&v>=0&&v<=500)?p.reduce((a,b)=>a+b,0):null;
 return {model:m.id,km:Math.round(km*10)/10,gust_kmh:gust,rain_mm_3h:rain};
}
function combineImpact(c,evidence){
 if(!c||!c.signal)return c;
 const scores=evidence.map(e=>({model:e.model,gust:impactLevel(e.gust_kmh,IMPACT.gust),rain:impactLevel(e.rain_mm_3h,IMPACT.rain)}));
 let level=c.candidate_level;
 // Orange from one thunder-coded model; red/violet require both a high-resolution
 // model and a different model agreeing on the SAME impact in the SAME 3h window.
 for(const hazard of ['gust','rain']){
  const values=scores.map(e=>e[hazard]);if(values.some(v=>v>=2))level=Math.max(level,2);
  for(const l of [3,4]){
   const supporters=scores.filter(e=>e[hazard]>=l);
   if(new Set(supporters.map(e=>e.model)).size>=2&&supporters.some(e=>e.model==='arome'||e.model==='icon_d2'))level=Math.max(level,l);
  }
 }
 return {...c,experimental_impact_level:level,impact_evidence:evidence};
}

function windowContains(t,start,end,date,hour){
 // Full native three-hour interval must lie within the requested civil window.
 // A window crossing midnight or the current hour is not reassigned.
 return Number.isFinite(t)&&Number.isFinite(start)&&t-start===3*H&&
 localDate(start)===date&&localDate(t-1)===date&&localHour(start)>=hour&&t<=end;
}
function validate(doc,now){
 assert.equal(doc.schema,1);assert.equal(doc.experimental,true);assert.equal(doc.probability,false);assert.equal(doc.conditional_only,true);
 assert.equal(doc.coverage_mode,'3h_samples_h03_h48');
 const run=Date.parse(doc.run_utc),generated=Date.parse(doc.generated_utc);
 assert.ok(Number.isFinite(run)&&now-run>=0&&now-run<=36*H&&generated>=run&&generated<=now+300000&&now-generated<=24*H,'stale or invalid source');
 assert.deepEqual(doc.lat,Array.from({length:45},(_,i)=>41+i/4));assert.deepEqual(doc.lon,Array.from({length:65},(_,i)=>-6+i/4));
 assert.deepEqual(Object.keys(doc.steps).map(Number).sort((a,b)=>a-b),Array.from({length:16},(_,i)=>3*(i+1)));
 for(const [h,s] of Object.entries(doc.steps)){
  assert.equal(Date.parse(s.valid_utc),run+Number(h)*H);assert.equal(Date.parse(s.convective_interval_start_utc),run+(Number(h)-3)*H);
  for(const k of [...keys,'convective_3h_mm']){
   assert.equal(s.fields[k].length,2925);
   assert.ok(s.fields[k].every(v=>v===null||(Number.isFinite(v)&&(k==='convective_3h_mm'?v>=0:Number.isInteger(v)&&v>=0&&v<=3))),k);
  }
 }
}
function aggregate(doc,features,now,hourly=[]){
 validate(doc,now);
 const cells=new Map(features.map(f=>[String(f.properties.code),[]]));
 for(let i=0;i<doc.lat.length;i++)for(let j=0;j<doc.lon.length;j++){
  const f=features.find(f=>inside(doc.lon[j],doc.lat[i],f));if(f)cells.get(String(f.properties.code)).push(i*doc.lon.length+j);
 }
 const today=localDate(now),dates=[today,localDate(now+24*H),localDate(now+48*H)];
 const days={};
 for(const date of dates){
  const hour=date===today?localHour(now):0,eligible=Object.values(doc.steps).filter(s=>windowContains(Date.parse(s.valid_utc),Date.parse(s.convective_interval_start_utc),Infinity,date,hour));
  const rows={};
  for(const [code,indices] of cells){
   let best=null,valid=0,conditionalMax=null,signalled=0;
   for(const s of eligible)for(const i of indices){
    let c=candidate(s.fields,i);if(!c)continue;valid++;if(c.signal){signalled++;const lat=doc.lat[Math.floor(i/65)],lon=doc.lon[i%65],start=Date.parse(s.convective_interval_start_utc),end=Date.parse(s.valid_utc);c=combineImpact(c,hourly.map(m=>hourlyImpact(m,lat,lon,start,end)).filter(Boolean));}
    conditionalMax=Math.max(conditionalMax??0,c.conditional_class);
    if(!best||(c.experimental_impact_level??c.candidate_level)>(best.experimental_impact_level??best.candidate_level)||((c.experimental_impact_level??c.candidate_level)===(best.experimental_impact_level??best.candidate_level)&&(c.signal&&!best.signal||c.signal===best.signal&&c.conditional_class>best.conditional_class)))best={...c,valid_utc:s.valid_utc,lat:doc.lat[Math.floor(i/65)],lon:doc.lon[i%65]};
   }
   rows[code]={grid_points:indices.length,valid_samples:valid,expected_samples:indices.length*eligible.length,conditional_max:conditionalMax,convective_samples:signalled,candidate:best&&best.signal?best:null,status:!valid?'unavailable':signalled?'experimental_signal':'no_signal_in_sampled_windows'};
  }
  days[date]={start_hour:hour,intervals:eligible.map(s=>[s.convective_interval_start_utc,s.valid_utc]),coverage_mode:'sampled_intervals_only',departments:rows};
 }
 return {schema:1,experimental:true,operational_risk_enabled:false,probability:false,impact_thresholds:{gust_kmh:IMPACT.gust,rain_mm_3h:IMPACT.rain},impact_models:hourly.map(m=>m.id),source:doc.source,run_utc:doc.run_utc,generated_utc:new Date(now).toISOString(),days};
}
function selftest(){
 const f=Object.fromEntries(keys.map(k=>[k,[3,3,null,1]]));f.convective_3h_mm=[0,0.2,0.5,null];
 assert.equal(candidate(f,0).candidate_level,0);assert.equal(candidate(f,1).candidate_level,2);assert.equal(candidate(f,2),null);assert.equal(candidate(f,3),null);
 const t=Date.parse('2026-12-11T09:00:00Z');
 assert.equal(windowContains(t,t-3*H,Infinity,'2026-12-11',7),true);
 assert.equal(windowContains(t,t-3*H,Infinity,'2026-12-11',8),false);
 const midnight=Date.parse('2026-12-11T00:00:00Z');
 assert.equal(windowContains(midnight,midnight-3*H,Infinity,'2026-12-11',0),false);
 const g={geometry:{type:'Polygon',coordinates:[[[0,0],[4,0],[4,4],[0,4],[0,0]],[[1,1],[2,1],[2,2],[1,2],[1,1]]]}};
 assert.equal(inside(.5,.5,g),true);assert.equal(inside(1.5,1.5,g),false);
 assert.equal(impactLevel(79.9,IMPACT.gust),0);assert.equal(impactLevel(80,IMPACT.gust),2);assert.equal(impactLevel(120,IMPACT.gust),3);assert.equal(impactLevel(150,IMPACT.gust),4);
 assert.equal(impactLevel(50,IMPACT.rain),2);assert.equal(impactLevel(90,IMPACT.rain),3);assert.equal(impactLevel(110,IMPACT.rain),4);
 const ev=(model,gust_kmh,rain_mm_3h)=>({model,gust_kmh,rain_mm_3h});
 const base=candidate(f,1);
 assert.equal(combineImpact(base,[ev('arome',150,0)]).experimental_impact_level,2);
 assert.equal(combineImpact(base,[ev('arome',150,0),ev('ifs',120,0)]).experimental_impact_level,3);
 assert.equal(combineImpact(base,[ev('arome',150,0),ev('ifs',150,0)]).experimental_impact_level,4);
 assert.equal(combineImpact(base,[ev('arome',150,0),ev('ifs',0,110)]).experimental_impact_level,2);
 assert.equal(combineImpact(candidate(f,0),[ev('arome',150,110)]).candidate_level,0);
 console.log('Experimental risk tests passed');
}
async function main(){
 selftest();if(process.argv.includes('--self-test'))return;
 const root='forecast-maps/france/orages-expert',m=JSON.parse(await fs.readFile(path.join(root,'latest.json'),'utf8'));
 if(!/^\d{8}T\d{2}Z-\d{8}T\d{6}Z$/.test(m.publication_id)||m.risk_ingredients?.file!=='risk-ingredients.json')throw Error('No validated numerical export');
 const doc=JSON.parse(await fs.readFile(path.join(root,m.publication_id,'risk-ingredients.json'),'utf8'));
 assert.equal(doc.run_utc,m.run_utc);assert.equal(doc.generated_utc,m.generated_utc);
 const res=await fetch('https://raw.githubusercontent.com/gregoiredavid/france-geojson/master/departements-version-simplifiee.geojson',{signal:AbortSignal.timeout(20000)});
 if(!res.ok)throw Error('Department geometry HTTP '+res.status);
 const geo=await res.json(),features=geo.features.filter(f=>/^(?:0[1-9]|[1-8][0-9]|9[0-5]|2[AB])$/.test(String(f.properties.code))&&f.properties.code!=='20');
 assert.equal(new Set(features.map(f=>String(f.properties.code))).size,96);
 const now=Date.now(),hourly=[];
 for(const id of ['arome','icon_d2','ifs','gfs']){
  try{const d=JSON.parse(await fs.readFile('forecast-maps/france/hourly-web/'+id+'.json','utf8')),m=prepareHourly(d,id,now);if(m)hourly.push(m)}catch{}
 }
 const out=aggregate(doc,features,now,hourly);
 await fs.mkdir('proba/experimental-orages',{recursive:true});await fs.writeFile('proba/experimental-orages/departments.json',JSON.stringify(out)+'\n');
 console.log('Experimental departmental diagnostics generated',Object.keys(out.days));
}
if(require.main===module)main().catch(e=>{console.error(e);process.exitCode=1;});
module.exports={candidate,aggregate,validate,windowContains,selftest};
