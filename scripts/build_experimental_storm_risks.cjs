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
function aggregate(doc,features,now){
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
    const c=candidate(s.fields,i);if(!c)continue;valid++;if(c.signal)signalled++;
    conditionalMax=Math.max(conditionalMax??0,c.conditional_class);
    if(!best||c.candidate_level>best.candidate_level||(c.candidate_level===best.candidate_level&&c.signal&&!best.signal)||(c.candidate_level===best.candidate_level&&c.signal===best.signal&&c.conditional_class>best.conditional_class))best={...c,valid_utc:s.valid_utc,lat:doc.lat[Math.floor(i/65)],lon:doc.lon[i%65]};
   }
   rows[code]={grid_points:indices.length,valid_samples:valid,expected_samples:indices.length*eligible.length,conditional_max:conditionalMax,convective_samples:signalled,candidate:best&&best.signal?best:null,status:!valid?'unavailable':signalled?'experimental_signal':'no_signal_in_sampled_windows'};
  }
  days[date]={start_hour:hour,intervals:eligible.map(s=>[s.convective_interval_start_utc,s.valid_utc]),coverage_mode:'sampled_intervals_only',departments:rows};
 }
 return {schema:1,experimental:true,operational_risk_enabled:false,probability:false,source:doc.source,run_utc:doc.run_utc,generated_utc:new Date(now).toISOString(),days};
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
 const out=aggregate(doc,features,Date.now());
 await fs.mkdir('proba/experimental-orages',{recursive:true});await fs.writeFile('proba/experimental-orages/departments.json',JSON.stringify(out)+'\n');
 console.log('Experimental departmental diagnostics generated',Object.keys(out.days));
}
if(require.main===module)main().catch(e=>{console.error(e);process.exitCode=1;});
module.exports={candidate,aggregate,validate,windowContains,selftest};
