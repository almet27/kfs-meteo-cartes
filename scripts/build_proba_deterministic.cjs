#!/usr/bin/env node
// Experimental deterministic guidance; never counted as ensemble members.
const fs=require('node:fs'),path=require('node:path');
const root=path.resolve(__dirname,'..'),file=path.join(root,'proba/deterministic-guidance.json');
const {kfsProbaStormTier,kfsProbaDay,kfsProbaPeriodComplete}=new Function(fs.readFileSync(path.join(root,'cloudflare/kfs-proba-module.js'),'utf8')+';return {kfsProbaStormTier,kfsProbaDay,kfsProbaPeriodComplete};')();
const models=[
 ['AROME','meteofrance_arome_france',2,6],['ICON-D2','icon_d2',2,6],
 ['ICON-EU','icon_eu',6,12],['IFS','ecmwf_ifs025',6,12],
 ['AIFS','ecmwf_aifs025_single',6,12],['GFS','ncep_gfs_global',6,12]
];
const groups=[['rain','snowfall','temperature_2m','wind_gusts_10m','weather_code'],['snow_depth'],['cape','precipitation','wind_gusts_10m','weather_code']];
const finite=Number.isFinite,round=n=>Math.round(n*1000)/1000;
function reduce(h,day,kind){
 if(!Array.isArray(h?.time))return null;
 const ids=h.time.map((t,i)=>String(t).slice(0,10)===day?i:-1).filter(i=>i>=0);
 if(!ids.length||!kfsProbaPeriodComplete(h.time,ids,day,day,1))return null;
 const get=k=>ids.map(i=>h[k]?.[i]),complete=a=>a.every(finite);
 const sum=a=>a.reduce((a,b)=>a+b,0), max=a=>Math.max(...a), min=a=>Math.min(...a);
 if(kind==='orage'){
  const c=get('cape'),p=get('precipitation'),g=get('wind_gusts_10m'),w=get('weather_code');
  if(![c,p,g,w].every(complete))return null;
  return max(c.map((v,i)=>kfsProbaStormTier(v,p[i],g[i],w[i],null,null)));
 }
 const key={pluie:'rain',neige_chutes:'snowfall',neige:'snow_depth',gel:'temperature_2m',vent:'wind_gusts_10m',verglas:'weather_code'}[kind],v=get(key);
 if(!complete(v))return null;
 if(kind==='verglas'){if(!v.every(x=>[0,1,2,3,45,48,51,53,55,56,57,61,63,65,66,67,71,73,75,77,80,81,82,85,86,95,96,99].includes(x)))return null;return v.filter(x=>[48,56,57,66,67].includes(x)).length;}
 if(kind==='gel')return round(min(v));
 if(v.some(x=>x<0))return null;
 return round(kind==='pluie'?sum(v):kind==='neige_chutes'?sum(v)*10/7:kind==='neige'?max(v)*100:max(v));
}
async function request(model,coords,days,fields){
 const q=new URLSearchParams({latitude:coords.map(x=>x[0]).join(','),longitude:coords.map(x=>x[1]).join(','),models:model,hourly:fields.join(','),forecast_days:String(days),timezone:'Europe/Paris',wind_speed_unit:'kmh'});
 const r=await fetch('https://api.open-meteo.com/v1/forecast?'+q,{signal:AbortSignal.timeout(25000)});
 if(r.status===429)throw Object.assign(Error('quota Open-Meteo'),{quota:true});
 if(!r.ok)throw Error('HTTP '+r.status);
 const a=await r.json(),rows=Array.isArray(a)?a:[a];
 if(rows.length!==coords.length)throw Error('point count mismatch');
 // Reject distant snapped grid points (particularly outside ICON-D2 coverage).
 const maxDistance=['meteofrance_arome_france','icon_d2'].includes(model)?0.25:0.6;
 return rows.map((v,i)=>Number.isFinite(v?.latitude)&&Number.isFinite(v?.longitude)&&Math.hypot(v.latitude-coords[i][0],(v.longitude-coords[i][1])*Math.cos(coords[i][0]*Math.PI/180))<=maxDistance?v:{});
}
async function main(){
 const zones=JSON.parse(fs.readFileSync(path.join(root,'proba/points-ecmwf.json'),'utf8')).zones;
 let old={};try{old=JSON.parse(fs.readFileSync(file,'utf8'))}catch{}
 const today=kfsProbaDay(0),same=JSON.stringify(old.zone_points)===JSON.stringify(zones);
 const out={schema:1,method:'Experimental deterministic guidance, not ensemble members',zone_points:zones,models:same?{...old.models}:{},generated_at_utc:new Date().toISOString()};
 const coords=[...new Map(Object.values(zones).flat().map(x=>[x.join(','),x])).values()],index=new Map(coords.map((x,i)=>[x.join(','),i]));
 let quota=false,changed=false;
 for(const [name,id,days,interval] of models){
  const prior=out.models[id],age=Date.now()-Date.parse(prior?.generated_at_utc);
  if(prior?.start_day===today&&age>=0&&age<interval*3600000)continue;
  const rows=coords.map(()=>({}));
  for(let offset=0;offset<coords.length&&!quota;offset+=50){
   const batch=coords.slice(offset,offset+50);
   const all=[...new Set(groups.flat())];
   try{const a=await request(id,batch,days,all);a.forEach((v,i)=>Object.assign(rows[offset+i],v.hourly||{}));continue;}
   catch(e){if(e.quota){quota=true;break;}console.warn(name,'combined request',String(e));}
   for(const fields of groups){
    try{const a=await request(id,batch,days,fields);a.forEach((v,i)=>Object.assign(rows[offset+i],v.hourly||{}));}
    catch(e){console.warn(name,fields.join(','),String(e));if(e.quota){quota=true;break;}}
   }
  }
  if(quota)break;
  const periods={};let count=0;
  for(let d=0;d<days;d++){
   const date=kfsProbaDay(d),z={};
   for(const [zone,pts] of Object.entries(zones)){
    z[zone]={};
    for(const kind of ['pluie','neige_chutes','neige','gel','vent','verglas','orage']){
     const values=pts.map(p=>reduce(rows[index.get(p.join(','))],date,kind));
     count+=values.filter(finite).length;z[zone][kind]=values;
    }
   }
   periods[d]={date,zones:z};
  }
  if(count){out.models[id]={name,generated_at_utc:new Date().toISOString(),start_day:today,periods};changed=true;console.log(name,count,'complete point/phenomenon days');}
 }
 if(changed){fs.writeFileSync(file+'.tmp',JSON.stringify(out)+'\n');fs.renameSync(file+'.tmp',file);}
 if(quota)console.warn('Quota reached; previous guidance preserved; ensembles remain available.');
}
if(process.argv.includes('--self-test')){
 const date='2026-12-08',h={time:Array.from({length:24},(_,i)=>date+'T'+String(i).padStart(2,'0')+':00'),rain:Array(24).fill(1),snowfall:Array(24).fill(.7),temperature_2m:Array(24).fill(-2),weather_code:Array(24).fill(48)};
 const assert=require('node:assert/strict');assert.equal(reduce(h,date,'pluie'),24);assert.equal(reduce(h,date,'neige_chutes'),24);assert.equal(reduce(h,date,'gel'),-2);assert.equal(reduce(h,date,'verglas'),24);assert.equal(reduce(h,date,'neige'),null);h.rain[0]=null;assert.equal(reduce(h,date,'pluie'),null);console.log('Deterministic guidance tests passed');
}else main().catch(e=>{console.error(e);process.exitCode=1;});
