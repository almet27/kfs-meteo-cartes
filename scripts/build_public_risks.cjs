// Standalone public risks builder. Exact thresholds and renderer copied from KFS worker 2865f71a.
// Node.js 22; no Discord token or Worker bindings required.
const fs=require('node:fs/promises');
const path=require('node:path');
const {denseDaily}=require('./kfs_risk_dense.cjs');
const nativeFetch=globalThis.fetch;
const hourlyCache=new Map();
const deptCache=new Map();
function localHour(t){return Number(new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/Paris',hour:'2-digit',hourCycle:'h23'}).format(new Date(t)));}
async function hourlyDoc(id){if(!hourlyCache.has(id))hourlyCache.set(id,fs.readFile('forecast-maps/france/hourly-web/'+id+'.json','utf8').then(JSON.parse).catch(()=>null));return hourlyCache.get(id);}
function deptAt(bounds,lat,lon){const key=lat+','+lon;let code=deptCache.get(key);if(code===undefined){code=bounds.find(({row,b})=>lon>=b[0]&&lon<=b[2]&&lat>=b[1]&&lat<=b[3]&&kfsProbaInFeature(lon,lat,row.f))?.row.code||null;deptCache.set(key,code);}return code?bounds.find(x=>x.row.code===code):null;}
async function fetch(url,options){
 if(String(url).includes('/hourly-web/')){try{return new Response(await fs.readFile('forecast-maps/france/hourly-web/'+String(url).split('/').pop()),{headers:{'Content-Type':'application/json'}})}catch{return new Response(null,{status:404})}}
 if(String(url).includes('/shortterm-daily/latest.json')){
  try{return new Response(await fs.readFile('forecast-maps/france/shortterm-daily/latest.json'),{headers:{'Content-Type':'application/json'}})}catch{return new Response(null,{status:404})}
 }
 return nativeFetch(url,options);
}
const KFS_PROBA_MODELS = [
  ["ECMWF IFS ENS","ecmwf_ifs025_ensemble"],
  ["ECMWF AIFS ENS","ecmwf_aifs025_ensemble"],
  ["GEFS NOAA","ncep_gefs025"],
  ["AIGEFS NOAA","ncep_aigefs025"],
  ["ICON EU EPS","dwd_icon_eu_eps"],
  ["UKMO MOGREPS-G","ukmo_global_ensemble_20km"],
  ["GEM EPS","cmc_gem_geps"]
];
const KFS_PROBA_DEPTS={"11":["75","77","78","91","92","93","94","95"],"24":["18","28","36","37","41","45"],"27":["21","25","39","58","70","71","89","90"],"28":["14","27","50","61","76"],"32":["02","59","60","62","80"],"44":["08","10","51","52","54","55","57","67","68","88"],"52":["44","49","53","72","85"],"53":["22","29","35","56"],"75":["16","17","19","23","24","33","40","47","64","79","86","87"],"76":["09","11","12","30","31","32","34","46","48","65","66","81","82"],"84":["01","03","07","15","26","38","42","43","63","69","73","74"],"93":["04","05","06","13","83","84"],"94":["2A","2B"]};
const KFS_PROBA_BLEND_MODELS=[KFS_PROBA_MODELS[0],KFS_PROBA_MODELS[2]];
const KFS_ALERT_RULES={vent:[100,'Rafales (40/80/120/150 km/h)','💨','V'],pluie:[40,'Pluie 24h (10/50/90/150 mm)','🌧️','P'],neige_chutes:[5,'Neige en plaine ≤400 m (0,1/2/15/25 cm en 24h)','❄️','N'],gel:[-10,'Tmin (0/−4/−10/−15 °C)','🥶','F'],orage:[4,'Potentiel convectif fort (indice)','⚡','O']};
const KFS_ALERT_LEVEL_NAMES=["Très faible","Faible","Modéré","Fort","Très fort"];
const KFS_ALERT_COLORS=[[66,163,103],[233,220,89],[242,151,45],[213,58,58],[142,53,168],[63,77,89]];
const KFS_ALERT_THRESHOLDS={pluie:[10,50,90,150],vent:[40,80,120,150],neige_chutes:[0.1,2,15,25],gel:[0,-4,-10,-15],chaleur:[28,32,35,40],orage:[1,3,4,5],verglas:[1,1,1,1]};
const KFS_ALERT_PLAIN_MAX_ELEVATION=400;
function kfsProbaDay(day){
 const today=new Intl.DateTimeFormat("sv-SE",{timeZone:"Europe/Paris",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
 const [y,m,d]=today.split("-").map(Number);
 const target=new Date(Date.UTC(y,m-1,d+day,12));
 return target.toISOString().slice(0,10);
}
function kfsProbaRings(feature){
 const g=feature.geometry;
 if(g.type==="Polygon")return g.coordinates;
 if(g.type==="MultiPolygon")return g.coordinates.flatMap(p=>p);
 return [];
}
function kfsProbaBBox(features){
 let b=[Infinity,Infinity,-Infinity,-Infinity];
 for(const f of features)for(const ring of kfsProbaRings(f))for(const pt of ring){
  if(pt[0]<b[0])b[0]=pt[0];if(pt[1]<b[1])b[1]=pt[1];
  if(pt[0]>b[2])b[2]=pt[0];if(pt[1]>b[3])b[3]=pt[1];
 }
 return b;
}
function kfsProbaInRing(x,y,ring){
 let found=false;
 for(let i=0,j=ring.length-1;i<ring.length;j=i++){
  const a=ring[i],b=ring[j];
  if((a[1]>y)!==(b[1]>y) && x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0])found=!found;
 }
 return found;
}
function kfsProbaInFeature(x,y,f){
 let found=false;
 for(const ring of kfsProbaRings(f))if(kfsProbaInRing(x,y,ring))found=!found;
 return found;
}
function kfsProbaValidMemberResult(v){
 return !!v&&Number.isFinite(v.pct)&&v.pct>=0&&v.pct<=100&&
  Number.isFinite(v.amount)&&Number.isInteger(v.members)&&v.members>=2;
}
function kfsAlertColor(v){return KFS_ALERT_COLORS[Number.isInteger(v)&&v>=0&&v<=4?v:5];}
function kfsAlertPlainOnly(type){return ['vent','gel','chaleur'].includes(type);}
function kfsAlertPlainElevation(elevation){return Number.isFinite(elevation)&&elevation<=KFS_ALERT_PLAIN_MAX_ELEVATION;}
function kfsIceLevel(mm,h){return Math.max(mm>=10?4:mm>=5?3:mm>=1?2:mm>=0.1?1:0,h>=4&&mm>=1?3:h>=2?2:h>=1?1:0);}
function kfsAlertIntensity(type,value,elevation){
 if(!Number.isFinite(value))return null;
 if(kfsAlertPlainOnly(type)&&!kfsAlertPlainElevation(elevation))return null;
 if(type==='neige_chutes'&&!kfsAlertPlainElevation(elevation))return null;
 if(type==='neige_montagne'&&(!Number.isFinite(elevation)||elevation<=KFS_ALERT_PLAIN_MAX_ELEVATION))return null;
 if(type==='verglas')return value>=1?1:0;
 const thresholds=type==='neige_montagne'?[5,10,20,30]:KFS_ALERT_THRESHOLDS[type];
 if(!thresholds)return null;
 const amount=type==='neige_chutes'||type==='neige_montagne'?value*7/10:value;
 let level=0;for(let i=0;i<thresholds.length;i++){
 if(type==='gel'?amount<=thresholds[i]:amount>=thresholds[i])level=i+1;
 }return level;
}
// Preserve local sampled evidence separately from the departmental aggregate.
function kfsAlertRecordPoint(row,v){
 if(!Number.isFinite(v.lat)||!Number.isFinite(v.lon)||!Number.isInteger(v.level)||v.level<0||v.level>4)return;
 const k=v.lat.toFixed(4)+','+v.lon.toFixed(4)+','+v.type;
 const points=row.points??(row.points=new Map()),old=points.get(k);
 if(!old||v.level>old.level||(v.level===old.level&&v.deterministic&&!old.deterministic))points.set(k,v);
}
function kfsAlertRecordWind(row,amount,lat,lon,elevation){
 if(![amount,lat,lon].every(Number.isFinite)||!kfsAlertPlainElevation(elevation))return;
 kfsAlertRecordPoint(row,{type:'vent',amount,lat,lon,elevation,level:kfsAlertIntensity('vent',amount,elevation)});
 const points=row.windEvidence??(row.windEvidence=[]);
 const p=points.find(p=>Math.abs(p.lat-lat)<0.001&&Math.abs(p.lon-lon)<0.001);
 if(p){if(amount>p.amount)p.amount=amount;}else points.push({lat,lon,amount});
}
function kfsAlertWindDistance(a,b){
 const rad=Math.PI/180,dy=(a.lat-b.lat)*111.195,dx=(a.lon-b.lon)*111.195*Math.cos((a.lat+b.lat)/2*rad);
 return Math.hypot(dx,dy);
}
function kfsAlertWindExtent(row){
 const v=row.values.vent;if(!v||v.level!==4)return;
 const points=(row.windEvidence||[]).filter(p=>p.amount>=150);
 const supported=points.some((p,i)=>points.slice(i+1).some(q=>kfsAlertWindDistance(p,q)>=10&&kfsAlertWindDistance(p,q)<=25));
 if(!supported)row.values.vent={...v,level:3,extremeUnconfirmed:true};
}
function kfsAlertSpatialExtent(row){
 // Department colour reflects spatial support; raw local levels remain intact.
 // Keep local-by-nature hazards (snow, ice, thunderstorms) conservative.
 const pair=(pts,min=5,max=25)=>pts.some((p,i)=>pts.slice(i+1).some(q=>{const km=kfsAlertWindDistance(p,q);return km>=min&&km<=max;}));
 for(const type of ['vent','pluie','gel','chaleur']){
  const v=row.values[type];if(!v||v.level<1)continue;
  const pts=[...(row.points?.values()||[])].filter(p=>p.type===type);
  let level=v.level;
  while(level>=1){
   const high=pts.filter(p=>p.level>=level),lower=pts.filter(p=>p.level<level);
   if(['vent','pluie'].includes(type)&&level>=2){if(pair(high,10,25))break;level--;continue;}
   if(!high.length||!lower.length)break;
   if(pair(high,5,25))break;
   // For severe signals, absence of corroboration is not evidence of absence:
   // require at least two spatially distinct lower samples near EACH high point.
   if(level>=2&&!high.every(p=>pair(lower.filter(q=>kfsAlertWindDistance(p,q)<=25))))break;
   level--;
  }
  if(level!==v.level)row.values[type]={...v,level,isolatedRisk:true,rawLevel:v.level};
 }
}
async function kfsAlertShortGusts(rows,date,day,used){
 if(day>2)return false;
 let doc;
 try{
 const r=await fetch('https://raw.githubusercontent.com/almet27/kfs-meteo-cartes/main/forecast-maps/france/shortterm-daily/latest.json',{cf:{cacheEverything:true,cacheTtl:300},signal:AbortSignal.timeout(9000)});
 if(!r.ok)return false;doc=await r.json();
 }catch{return false;}
 const age=Date.now()-Date.parse(doc?.generated_utc);
 if(doc?.schema!==1||!Number.isFinite(age)||age<0||age>18*3600000)return false;
 let count=0;
 const bounds=rows.map(row=>({row,b:kfsProbaBBox([row.f])}));
 for(const [id,name] of [['arome','ARÔME'],['icon_eu','ICON EU']]){
 const d=Object.values(doc.models?.[id]?.days||{}).find(x=>x.date===date);
 if(!d||!['complete','partial'].includes(d.coverage)||!Array.isArray(d.gust_points)||d.hours<4)continue;
 for(const pt of d.gust_points){
 if(!Array.isArray(pt)||pt.length!==4||!pt.every(Number.isFinite)||pt[2]<0||pt[2]>300||!kfsAlertPlainElevation(pt[3]))continue;
 const [lat,lon,amount,elevation]=pt;
 const target=deptAt(bounds,lat,lon);
 if(!target)continue;
 const row=target.row,level=kfsAlertIntensity('vent',amount,elevation),old=row.values.vent;if(level===null)continue;kfsAlertRecordWind(row,amount,lat,lon,elevation);
 // A partial day can raise a level but must not create a low-risk value for the whole day.
 if(d.coverage==='partial'&&!old&&level<2)continue;
 if(!old||level>old.level||(level===old.level&&amount>old.amount)){
 row.values.vent={level,amount,models:[name],lat,lon,type:'vent',elevation,deterministic:true,partial:d.coverage!=='complete'};
 used.add(name);count++;
 }
 }}
 return count>0;
}
async function kfsAlertFreezingHourly(rows,date,day,used,includeWind=false,windowHour=localHour(Date.now())){
 const models=day<=1?[['ARÔME','arome'],['ECMWF IFS','ifs'],['GFS','gfs']]:[['ECMWF IFS','ifs'],['GFS','gfs']];
 const settled=await Promise.allSettled(models.map(async ([name,id])=>{
  const d=await hourlyDoc(id);if(!d)return null;const age=Date.now()-Date.parse(d.fetched_utc);
  if(d.schema!==1||d.model!==id||!Number.isFinite(age)||age<0||age>18*3600000||!Array.isArray(d.times)||!Array.isArray(d.points)||!Array.isArray(d.rows)||d.points.length!==d.rows.length)return null;
  const ci=Array.isArray(d.fields)?d.fields.indexOf('weather_code'):5;const pi=Array.isArray(d.fields)?d.fields.indexOf('precipitation'):-1;if(ci<0)return null;
  const fmt=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Paris',year:'numeric',month:'2-digit',day:'2-digit'});
  const hourFmt=new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/Paris',hour:'2-digit',hourCycle:'h23'});
  const ids=d.times.flatMap((t,i)=>Number.isFinite(Date.parse(t))&&fmt.format(new Date(t))===date&&(day!==0||Number(hourFmt.format(new Date(t)))>=windowHour)?[i]:[]);
  if(!ids.length)return null;return {d,ids,ci,pi,name};
 }));
 const bounds=rows.map(row=>({row,b:kfsProbaBBox([row.f])}));
 for(const result of settled){if(result.status!=='fulfilled'||!result.value)continue;const {d,ids,ci,pi,name}=result.value;
  for(let j=0;j<d.points.length;j++){const p=d.points[j],r=d.rows[j];if(!Array.isArray(p)||p.length!==2||!p.every(Number.isFinite)||!Array.isArray(r))continue;
   const [lon,lat]=p;const elevation=Array.isArray(d.elevations)?d.elevations[j]:null;if(!kfsAlertPlainElevation(elevation))continue;
   const target=deptAt(bounds,lat,lon);if(!target)continue;
   if(includeWind&&name==='ARÔME'){const gi=d.fields?.indexOf('wind_gusts_10m')??-1;const gusts=gi<0?[]:ids.map(i=>r[i]?.[gi]).filter(v=>Number.isFinite(v)&&v>=0&&v<=300);if(gusts.length){const amount=Math.max(...gusts),row=target.row,level=kfsAlertIntensity('vent',amount,elevation),old=row.values.vent;kfsAlertRecordWind(row,amount,lat,lon,elevation);if(level!==null&&(!old?level>=2:level>old.level||(level===old.level&&amount>old.amount))){row.values.vent={type:'vent',level,amount,models:[name],lat,lon,elevation,deterministic:true,partial:true};used.add(name);}}}
   const hits=ids.filter(i=>[56,57,66,67].includes(r[i]?.[ci]));if(!hits.length)continue;let duration=0,streak=0,prev=-1,mm=0;for(const i of hits){streak=prev>=0&&Date.parse(d.times[i])-Date.parse(d.times[prev])===3600000?streak+1:1;duration=Math.max(duration,streak);prev=i;const p=pi>=0?r[i]?.[pi]:null;if(Number.isFinite(p)&&p>=0)mm+=p;}const level=kfsIceLevel(mm,duration);
   const row=target.row,old=row.values.verglas;
   kfsAlertRecordPoint(row,{type:'verglas',level,amount:mm,duration,elevation,models:[name],lat,lon,deterministic:true,partial:ids.length<24});
   if(!old||old.level<level||(old.level===level&&old.deterministic&&mm>old.amount)){row.values.verglas={type:'verglas',level,amount:mm,duration,elevation,models:[name],lat,lon,deterministic:true,partial:ids.length<24};used.add(name);}
  }
 }
}


 // Midnight recovery: only observed-valid forecast hours of the current Paris day.
 // No previous-day risk window or full-day aggregate is substituted for remaining hours.
 async function kfsHourlyRiskFallback(features,date,hour){
  const rows=features.map(f=>({f,code:String(f.properties.code),name:f.properties.nom||f.properties.name||String(f.properties.code),values:{},best:null}));
  const bounds=rows.map(row=>({row,b:kfsProbaBBox([row.f])})),used=new Set(),times=new Set();
  const fmt=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Paris',year:'numeric',month:'2-digit',day:'2-digit'});
  const expected=Array.from({length:24-hour},(_,i)=>hour+i);
  for(const [id,name] of [['arome','ARÔME'],['ifs','ECMWF IFS'],['gfs','GFS']]){
   const d=await hourlyDoc(id),age=Date.now()-Date.parse(d?.fetched_utc);
   if(d?.schema!==1||d.model!==id||!Number.isFinite(age)||age<0||age>18*3600000||!Array.isArray(d.times)||!Array.isArray(d.rows)||!Array.isArray(d.points)||!Array.isArray(d.fields)||d.rows.length!==d.points.length)continue;
   const byHour=new Map();d.times.forEach((t,i)=>{const ms=Date.parse(t);if(Number.isFinite(ms)&&fmt.format(new Date(ms))===date)byHour.set(localHour(ms),i)});
   if(!expected.every(h=>byHour.has(h)))continue;
   const ids=expected.map(h=>byHour.get(h));
   for(let j=0;j<d.points.length;j++){
    const p=d.points[j],r=d.rows[j],elevation=d.elevations?.[j];if(!Array.isArray(p)||p.length!==2||!p.every(Number.isFinite)||!Array.isArray(r))continue;
    const [lon,lat]=p,target=deptAt(bounds,lat,lon);if(!target)continue;const row=target.row;
    const series=field=>{const k=d.fields.indexOf(field);if(k<0)return null;const a=ids.map(i=>r[i]?.[k]);return a.length&&a.every(Number.isFinite)?a:null};
    const gust=series('wind_gusts_10m'),temp=series('temperature_2m'),rain=series('precipitation'),snow=series('snowfall'),code=series('weather_code');
    const record=(type,amount,level,extra={})=>{
     if(!Number.isFinite(amount)||!Number.isInteger(level)||level<0||level>4)return;
     const v={type,amount,level,lat,lon,elevation,models:[name],deterministic:true,partial:date===kfsProbaDay(0),...extra},old=row.values[type];
     kfsAlertRecordPoint(row,v);
     if(!old||level>old.level||(level===old.level&&(type==='gel'?amount<old.amount:amount>old.amount)))row.values[type]=v;
     used.add(name);times.add(d.fetched_utc);
    };
    if(gust&&gust.every(v=>v>=0&&v<=300)&&kfsAlertPlainElevation(elevation)){const amount=Math.max(...gust);record('vent',amount,kfsAlertIntensity('vent',amount,elevation));kfsAlertRecordWind(row,amount,lat,lon,elevation)}
    if(temp&&kfsAlertPlainElevation(elevation)){const min=Math.min(...temp),max=Math.max(...temp);record('gel',min,kfsAlertIntensity('gel',min,elevation));record('chaleur',max,kfsAlertIntensity('chaleur',max,elevation))}
    if(rain&&rain.every(v=>v>=0)){const amount=rain.reduce((a,b)=>a+b,0);record('pluie',amount,kfsAlertIntensity('pluie',amount,elevation))}
    if(snow&&snow.every(v=>v>=0)&&kfsAlertPlainElevation(elevation)){const amount=snow.reduce((a,b)=>a+b,0);record('neige_chutes',amount,kfsAlertIntensity('neige_chutes',amount*10/7,elevation))}
    if(code&&rain&&rain.every(v=>v>=0)&&kfsAlertPlainElevation(elevation)){let mm=0,streak=0,duration=0;for(let i=0;i<code.length;i++){if([56,57,66,67].includes(code[i])){mm+=rain[i];duration=Math.max(duration,++streak)}else streak=0}record('verglas',mm,kfsIceLevel(mm,duration),{duration})}
   }
  }
  const denseSources=date===kfsProbaDay(0)?await kfsAddRemainingNativeEvidence(rows,date,hour,used,times,Object.keys(KFS_ALERT_THRESHOLDS)):await kfsAddDenseDaily(rows,date,used,times,Object.keys(KFS_ALERT_THRESHOLDS));
  for(const row of rows){kfsAlertWindExtent(row);kfsAlertSpatialExtent(row);row.best=Object.values(row.values).sort((a,b)=>b.level-a.level)[0]||null;}
  return {rows,features,date,used:[...used],times:[...times],local:[],windowStartHour:date===kfsProbaDay(0)?hour:null,sourceMode:'hourly-deterministic',denseSources};
 }

// Supplement the ensemble/deterministic risk calculation with independent, recent
// deterministic samples. Keep existing higher levels; do not lower an ensemble
// warning or extrapolate daily fields into the remaining-day J0 window.
// Native ARÔME hourly precipitation, with explicit interval-end timestamps.
// Only complete remaining-day windows are eligible; no daily totals or invented samples.
let nativeHourlyEvidenceCache;
async function kfsAddRemainingNativeEvidence(rows,date,hour,used,times,types){
 if(!types.some(t=>t==='pluie'||t==='vent')||!Number.isInteger(hour)||hour<0||hour>23)return [];
 const d=await (nativeHourlyEvidenceCache??=fs.readFile('forecast-maps/france/shortterm-daily/hourly-arome-sky.json','utf8').then(JSON.parse).catch(()=>null));
 const now=Date.now(),stamp=Date.parse(d?.fetched_utc),run=Date.parse(d?.run_utc);
 if(d?.schema!==1||d.model!=='arome'||d.provider!=='Météo-France Open Data'||!Number.isFinite(stamp)||now-stamp< -300000||now-stamp>18*3600000||!Number.isFinite(run)||now-run< -300000||now-run>24*3600000||!Number.isFinite(d.grid_degrees)||d.grid_degrees<=0||d.grid_degrees>.25||!Array.isArray(d.points)||!Array.isArray(d.rows)||d.rows.length!==d.points.length||d.points.length<400||!Array.isArray(d.times)||!Array.isArray(d.fields))return [];
 const pi=types.includes('pluie')?d.fields.indexOf('precipitation'):-1,gi=types.includes('vent')&&d.wind_gust_interval==='preceding-hour'&&d.elevation_source==='Copernicus DEM GLO-90 / Open-Meteo'&&Array.isArray(d.elevations)&&d.elevations.length===d.points.length?d.fields.indexOf('wind_gusts_10m'):-1;if(pi<0&&gi<0)return [];
 const fmt=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Paris',year:'numeric',month:'2-digit',day:'2-digit'});
 const byStart=new Map();
 for(let i=0;i<d.times.length;i++){const end=Date.parse(d.times[i]),start=end-3600000;if(!Number.isFinite(end)||end<=run||fmt.format(new Date(start))!==date)continue;const h=localHour(start);if(byStart.has(h))return [];byStart.set(h,i);}
 const expected=Array.from({length:24-hour},(_,i)=>hour+i);if(!expected.every(h=>byStart.has(h)))return [];
 const ids=expected.map(h=>byStart.get(h));if(ids.some((i,k)=>k>0&&Date.parse(d.times[i])-Date.parse(d.times[ids[k-1]])!==3600000))return [];
 const bounds=rows.map(row=>({row,b:kfsProbaBBox([row.f])}));const counts={pluie:0,vent:0};
 for(let j=0;j<d.points.length;j++){const p=d.points[j],r=d.rows[j];if(!Array.isArray(p)||p.length!==2||!p.every(Number.isFinite)||!Array.isArray(r))continue;
  const [lon,lat]=p,target=deptAt(bounds,lat,lon);if(!target)continue;
  const row=target.row,elevation=gi>=0?d.elevations[j]:null;
  for(const [type,idx] of [['pluie',pi],['vent',gi]]){
   if(idx<0||(type==='vent'&&(!Number.isFinite(elevation)||elevation< -100||!kfsAlertPlainElevation(elevation))))continue;
   const values=ids.map(i=>r[i]?.[idx]);if(!values.every(v=>Number.isFinite(v)&&v>=0&&v<=300))continue;
   const amount=type==='vent'?Math.max(...values):values.reduce((a,b)=>a+b,0);if(amount>500)continue;
   const level=kfsAlertIntensity(type,amount,elevation);if(!Number.isInteger(level))continue;
   const v={type,amount,level,lat,lon,elevation,models:['ARÔME natif horaire'],deterministic:true,partial:hour>0};
   kfsAlertRecordPoint(row,v);if(type==='vent')kfsAlertRecordWind(row,amount,lat,lon,elevation);
   const old=row.values[type];if(!old||level>old.level||(level===old.level&&amount>old.amount))row.values[type]=v;counts[type]++;
  }
 }
 if(!counts.pluie&&!counts.vent)return [];
 used.add('ARÔME natif horaire');times.add(d.fetched_utc);
 return Object.entries(counts).filter(([,n])=>n>0).map(([type,n])=>({model:'ARÔME natif horaire',type,points:n,spacing_deg:d.grid_degrees,generated_utc:d.fetched_utc,window_start_hour:hour,window_end_hour:24,...(type==='vent'?{elevation_source:d.elevation_source,max_elevation_m:400}:{})}));
}

// Same daily snowfall catalogue and coordinate-mean as the 6-day snow map.
// Snowfall catalogue values are already centimetres; no second water conversion.
let kfsSnowDailyFiles;
async function kfsAddDailySnowEvidence(rows,date,used,times,types){
 if(!types.includes('neige_chutes')||date===kfsProbaDay(0))return [];
 const [snow,daily]=await (kfsSnowDailyFiles??=Promise.all(['forecast-maps/france/daily-extended/snow-daily.json','forecast-maps/france/daily-extended/latest.json'].map(p=>fs.readFile(p,'utf8').then(JSON.parse).catch(()=>null))));
 if(snow?.schema!==1||snow.unit!=='cm'||snow.timezone!=='Europe/Paris'||daily?.schema!==1)return [];
 const fresh=t=>Number.isFinite(Date.parse(t))&&Date.now()-Date.parse(t)>=-300000&&Date.now()-Date.parse(t)<=36*3600000;
 const sources=['ifs','gfs'].flatMap(key=>{const m=snow.models?.[key],a=m?.days?.[date];if(!fresh(m?.generated_utc)||!Array.isArray(a)||m.coverage_points<150)return [];const pts=a.filter(p=>Array.isArray(p)&&p.length===3&&p.every(Number.isFinite)&&p[2]>=0&&p[0]>=-6&&p[0]<=10&&p[1]>=41&&p[1]<=52);return pts.length>=m.coverage_points*.8?[{key,m,pts}]:[];});
 if(!sources.length)return [];
 const all=new Map(),elev=new Map(),bounds=rows.map(row=>({row,b:kfsProbaBBox([row.f])}));
 for(const src of sources){const m=daily.models?.[src.key];if(fresh(m?.generated_utc))for(const p of m.risk_elevations||[])if(Array.isArray(p)&&p.length===3&&p.every(Number.isFinite))elev.set(p.slice(0,2).join(':'),p[2]);for(const p of src.pts){const key=p.slice(0,2).join(':');if(!all.has(key))all.set(key,{p,values:[]});all.get(key).values.push(p[2]);}}
 if(all.size<120)return [];
 const names=sources.map(s=>s.key==='ifs'?'ECMWF IFS':'GFS');let n=0;
 for(const [key,{p,values}] of all){const [lon,lat]=p,elevation=elev.get(key);if(!kfsAlertPlainElevation(elevation))continue;const target=deptAt(bounds,lat,lon);if(!target)continue;const amount=values.reduce((a,b)=>a+b,0)/values.length,level=KFS_ALERT_THRESHOLDS.neige_chutes.reduce((n,t)=>n+(amount>=t),0),row=target.row,v={type:'neige_chutes',amount,level,lat,lon,elevation,models:names,deterministic:true,partial:false};
  kfsAlertRecordPoint(row,v);const old=row.values.neige_chutes,oldCm=old?.deterministic?old.amount:old?.amount*.7;
  if(!old||level>old.level||level===old.level&&(!old.deterministic||amount>oldCm))row.values.neige_chutes=v;n++;
 }
 if(!n)return [];
 for(const src of sources){used.add(src.key==='ifs'?'ECMWF IFS':'GFS');times.add(src.m.generated_utc);}
 return [{model:names.join(' + '),type:'neige_chutes',unit:'cm',points:n,spacing_deg:.38,generated_utc:sources.map(s=>s.m.generated_utc).sort().at(-1)}];
}

async function kfsAddDenseDaily(rows,date,used,times,types){
 const denseSources=[];
 if(date===kfsProbaDay(0)||!used.size)return denseSources;
 denseSources.push(...await kfsAddDailySnowEvidence(rows,date,used,times,types));
 // A complete future civil day can use the same altitude-validated native hourly
 // ARÔME gusts as J0. This supports a departmental level only where the existing
 // spatial extent test confirms the threshold at distinct grid positions.
 if(types.includes('vent'))denseSources.push(...await kfsAddRemainingNativeEvidence(rows,date,0,used,times,['vent']));
 const baseline=Math.max(...[...times].map(Date.parse).filter(Number.isFinite));
 const bounds=rows.map(row=>({row,b:kfsProbaBBox([row.f])}));
 for(const source of await denseDaily(date,baseline).catch(e=>{console.warn('Dense evidence unavailable',String(e));return []})){
  if(!types.includes(source.type))continue;
  let n=0;
  for(const p of source.points){
   const target=deptAt(bounds,p.lat,p.lon);if(!target)continue;
   const row=target.row,level=kfsAlertIntensity(source.type,p.amount,p.elevation);if(level===null)continue;
   const v={...p,type:source.type,level,models:[source.name],deterministic:true,partial:false};
   kfsAlertRecordPoint(row,v);if(source.type==='vent')kfsAlertRecordWind(row,p.amount,p.lat,p.lon,p.elevation);
   const previous=row.values[source.type];
   if(!previous||level>previous.level||(level===previous.level&&(source.type==='gel'?p.amount<previous.amount:p.amount>previous.amount)))row.values[source.type]=v;
   n++;
  }
  if(n){used.add(source.name);times.add(source.time);denseSources.push({model:source.name,type:source.type,points:n,spacing_deg:source.spacing,generated_utc:source.time});}
 }
 return denseSources;
}

async function kfsAlertData(day,zone,types,prepared=null){
 const date=kfsProbaDay(day),wanted=new Set(zone==='FR'?Object.values(KFS_PROBA_DEPTS).flat():KFS_PROBA_DEPTS[zone]||[]);
 if(!wanted.size)throw Error('Zone invalide');
 
let geo=prepared?.geo,data=prepared?.ensemble||{};
 if(!geo){
 const [g,r]=await Promise.allSettled([fetch('https://raw.githubusercontent.com/gregoiredavid/france-geojson/master/departements-version-simplifiee.geojson',{cf:{cacheTtl:86400,cacheEverything:true},signal:AbortSignal.timeout(12000)}),fetch('https://raw.githubusercontent.com/almet27/kfs-meteo-cartes/main/proba/ensemble-probabilities.json?day='+date,{cf:{cacheTtl:300,cacheEverything:true},signal:AbortSignal.timeout(15000)})]);
 if(g.status!=='fulfilled'||!g.value.ok)throw Error('Contours départementaux indisponibles');
 geo=await g.value.json();if(r.status==='fulfilled'&&r.value.ok){try{const x=await r.value.json();if(x.schema===2&&x.provider==='Open-Meteo ECMWF ENS + GEFS members'&&x.timezone==='Europe/Paris')data=x;}catch{}}
 }
 const features=geo.features.filter(f=>wanted.has(String(f.properties.code)));
 if(features.length!==wanted.size)throw Error('Contours départementaux incomplets');
 const hour=prepared?.windowHour??localHour(Date.now());
 const validModels=KFS_PROBA_BLEND_MODELS.flatMap(([name,id])=>{const m=data.models?.[id],age=Date.now()-Date.parse(m?.generated_at_utc);return Number.isFinite(age)&&age>=0&&age<=28*3600000?[{name,id,m}]:[];});
 const rolling=day===0?validModels.flatMap(x=>{const p=x.m.risk_j0?.[hour];return p?.start_day===date&&p.end_day===date&&p.start_hour===hour&&p.zones?[{...x,p}]:[];}):[];
 const rollingToday=rolling.length>0;
 if(day===0&&!rollingToday)return kfsHourlyRiskFallback(features,date,hour);
 const models=rollingToday?rolling:validModels.flatMap(x=>{const p=Object.values(x.m.periods||{}).find(period=>period?.start_day===date&&period?.end_day===date);return p?[{...x,p}]:[];});
 if(day>0&&!models.length)return kfsHourlyRiskFallback(features,date,0);
 
 const rows=features.map(f=>({f,code:String(f.properties.code),name:f.properties.nom||f.properties.name||String(f.properties.code),values:{},best:null}));
 const used=new Set(),times=new Set();
 for(const z of zone==='FR'?Object.keys(KFS_PROBA_DEPTS):[zone]){
 const pts=data.zone_points?.[z];if(!Array.isArray(pts))continue;const local=rows.filter(o=>KFS_PROBA_DEPTS[z].includes(o.code));
 for(let i=0;i<pts.length;i++){const pt=pts[i];if(!Array.isArray(pt)||pt.length!==2||!pt.every(Number.isFinite))continue;
 const [lat,lon]=pt,row=local.find(x=>kfsProbaInFeature(lon,lat,x.f));if(!row)continue;
 if(types.includes('verglas')){
 const values=models.flatMap(m=>{const a=m.p.zones?.[z]?.verglas?.['1'],v=a?.[i];return Array.isArray(a)&&a.length===pts.length&&kfsProbaValidMemberResult(v)&&v.includes_rime===true&&v.members>=5&&kfsAlertPlainElevation(Number.isFinite(v.elevation)?v.elevation:m.p.zones?.[z]?.neige_chutes?.['5']?.[i]?.elevation)?[{m,v}]:[]});
 if(values.length){const probability=values.reduce((a,x)=>a+x.v.pct,0)/values.length,amount=values.reduce((a,x)=>a+x.v.amount,0)/values.length,level=probability<10?0:1,old=row.values.verglas;
 kfsAlertRecordPoint(row,{type:'verglas',level,amount,probability,models:values.map(x=>x.m.name),lat,lon});
 if(!old||probability>old.probability)row.values.verglas={type:'verglas',level,amount,probability,models:values.map(x=>x.m.name),lat,lon};
 for(const x of values){used.add(x.m.name);times.add(x.m.m.generated_at_utc);}
 }
 }
 for(const type of types.filter(t=>KFS_ALERT_RULES[t]||t==='chaleur'||t==='neige_montagne')){const key=type==='chaleur'?'gel':type==='neige_montagne'?'neige_chutes':type,base=type==='chaleur'?0:KFS_ALERT_RULES[key][0],snow=type==='neige_chutes'||type==='neige_montagne';const v=models.flatMap(m=>{const all=m.p.zones?.[z]?.[key]?.[String(base)],x=all?.[i],amount=type==='chaleur'?x?.tmax:x?.amount;const elevation=Number.isFinite(x?.elevation)?x.elevation:m.p.zones?.[z]?.neige_chutes?.['5']?.[i]?.elevation;return Array.isArray(all)&&all.length===pts.length&&kfsProbaValidMemberResult(x)&&Number.isFinite(amount)&&(!snow||Number.isFinite(elevation)&&(type==='neige_chutes'?elevation<=KFS_ALERT_PLAIN_MAX_ELEVATION:elevation>KFS_ALERT_PLAIN_MAX_ELEVATION))&&(!kfsAlertPlainOnly(type)||kfsAlertPlainElevation(elevation))?[{m,amount,elevation}]:[];});
 if(!v.length)continue;const amount=v.reduce((a,x)=>a+x.amount,0)/v.length,elevation=snow||kfsAlertPlainOnly(type)?Math.max(...v.map(x=>x.elevation)):null,level=kfsAlertIntensity(type,amount,elevation);if(level===null)continue;for(const x of v){used.add(x.m.name);times.add(x.m.m.generated_at_utc);}
 kfsAlertRecordPoint(row,{level,amount,models:v.map(x=>x.m.name),lat,lon,type,elevation});
 if(type==='vent'||type==='pluie'){
  const scenarioKey=lat.toFixed(4)+','+lon.toFixed(4)+','+type,scenarios=[];
  for(const x of v){
   const source=x.m.id==='ecmwf_ifs025_ensemble'?'IFS ENS':x.m.id==='ncep_gefs025'?'GEFS':null;
   if(!source)continue;
   const minimum=source==='IFS ENS'?40:24,fields=x.m.p.zones?.[z]?.[type],raw=fields?.[String(base)]?.[i];
   const options=[...(raw?.upper?[{value:raw.upper.value,pct:raw.upper.pct,members:raw.members}]:[]),...Object.entries(fields||{}).flatMap(([threshold,arr])=>{const q=arr?.[i];return kfsProbaValidMemberResult(q)?[{value:Number(threshold),pct:q.pct,members:q.members}]:[];})];
   const valid=options.filter(q=>Number.isFinite(q.value)&&q.value>=0&&q.value<=(type==='vent'?350:500)&&Number.isFinite(q.pct)&&q.pct>=10&&q.pct<=100&&Number.isInteger(q.members)&&q.members>=minimum).sort((a,b)=>b.value-a.value||b.pct-a.pct);
   if(valid.length){const q=valid[0];scenarios.push([q.value,Math.round(q.pct),q.members,source]);}
  }
  if(scenarios.length)(row.scenarios??=new Map()).set(scenarioKey,scenarios);
 }
 if(type==='vent')kfsAlertRecordWind(row,amount,lat,lon,elevation);
 if(!row.values[type]||level>row.values[type].level||(type==='vent'&&level===row.values[type].level&&amount>row.values[type].amount))row.values[type]={level,amount,models:v.map(x=>x.m.name),lat,lon,type,elevation};}
 }}
 const [local,regional]=prepared&&!prepared.manual?[[],[]]:await Promise.all([(types.length===1&&types[0]==='vent'&&day<=2?Promise.resolve([]):kfsAlertLocal(rows,date,day,types).catch(()=>[])),zone!=='FR'?kfsAlertRegionalEnsemble(rows,date,day,types).catch(()=>[]):Promise.resolve([])]);for(const m of regional)used.add(m);
 if(types.includes('vent')&&day<=2&&!rollingToday){const fresh=await kfsAlertShortGusts(rows,date,day,used).catch(()=>false);const corsica=rows.filter(r=>['2A','2B'].includes(r.code));const mainland=rows.filter(r=>!['2A','2B'].includes(r.code));if(corsica.length&&!prepared?.publicOnly)await kfsAlertWindLive(corsica,date,day,used,'94').catch(e=>console.warn('KFS_ALERT_WIND_CORSE',String(e).slice(0,200)));if(!fresh&&(!prepared||prepared.manual)&&mainland.length)await kfsAlertWindLive(mainland,date,day,used,zone).catch(e=>console.warn('KFS_ALERT_WIND_LIVE',String(e).slice(0,200)));}
 if(types.includes('verglas'))await kfsAlertFreezingHourly(rows,date,day,used,rollingToday&&types.includes('vent'),hour).catch(()=>{});
 const denseSources=prepared?.publicOnly?(rollingToday?await kfsAddRemainingNativeEvidence(rows,date,hour,used,times,types):await kfsAddDenseDaily(rows,date,used,times,types)):[];
 for(const row of rows){if(!prepared||prepared.manual)for(const [t,ms] of Object.entries(row.local||{})){if(row.values[t]&&!(t==='vent'&&day<=2))continue;const ranked=day<=1?['ARÔME','ICON EU']:day===2?['ICON EU','ECMWF IFS']:['ECMWF IFS','GFS'];const model=t==='vent'&&day<=2?ranked.filter(m=>ms[m]).sort((a,b)=>ms[b].value-ms[a].value)[0]:ranked.find(m=>ms[m]);if(model){const v=ms[model];const old=row.values[t];if(!old||v.level>old.level||(t==='vent'&&v.level===old.level&&v.value>old.amount)){row.values[t]={...v,amount:v.value,models:[model],type:t,deterministic:true};used.add(model);}}}kfsAlertWindExtent(row);kfsAlertSpatialExtent(row);row.best=Object.values(row.values).sort((a,b)=>b.level-a.level||["orage","vent","neige_chutes","pluie","verglas","gel","chaleur"].indexOf(a.type)-["orage","vent","neige_chutes","pluie","verglas","gel","chaleur"].indexOf(b.type))[0]||null;}
 return {rows,features,date,used:[...used],times:[...times],local,windowStartHour:rollingToday?hour:null,denseSources};
}
// Prefer the thunderstorm symbol over rain at orange or above, without
// changing either hazard's computed severity or its underlying local values.
function kfsAlertDisplay(row){
 const best=row.best,storm=row.values?.orage;
 if(best?.type==='pluie'&&Number.isInteger(storm?.level)&&storm.level>=2&&Number.isFinite(storm.lat)&&Number.isFinite(storm.lon))
  return {...storm,level:best.level,stormLevel:storm.level,rainLevel:best.level,rainPriority:true};
 return best;
}
// Keep this grid and component filter synchronized with the public local renderer.
function kfsRiskZoneMaximum(d,points,field){
 const rings=d.split(/Z\s*/).filter(Boolean).map(r=>{const a=r.match(/-?\d+(?:\.\d+)?/g).map(Number);return a.filter((_,i)=>i%2===0).map((x,i)=>[x,a[2*i+1]])}), xy=rings.flat(), x0=Math.min(...xy.map(p=>p[0])),x1=Math.max(...xy.map(p=>p[0])),y0=Math.min(...xy.map(p=>p[1])),y1=Math.max(...xy.map(p=>p[1]));
 const pad=Math.max(x1-x0,y1-y0,1)*.12,step=.65,halo=12,gx=Math.floor((x0-pad-halo)/step)*step,gy=Math.floor((y0-pad-halo)/step)*step,nx=Math.ceil((x1+pad+halo-gx)/step),ny=Math.ceil((y1+pad+halo-gy)/step);
 const kmScale=111.195/59.43,rad=80/kmScale,thresholds={vent:[40,80,120,150],pluie:[10,50,90,150],gel:[0,-4,-10,-15],chaleur:[28,32,35,40]};
 if(!field.some(p=>p[2]>0&&p[0]>=x0-rad&&p[0]<=x1+rad&&p[1]>=y0-rad&&p[1]<=y1+rad))return {max:0,rawMax:0,type:null};
 const dedup=new Map(),groups=new Map();
 for(const p of [...field,...points]){if(p[0]<x0-65||p[0]>x1+65||p[1]<y0-65||p[1]>y1+65)continue;const key=p[0]+","+p[1]+","+p[3],old=dedup.get(key);if(!old||p[2]>old[2])dedup.set(key,p);}
 for(const p of dedup.values()){const a=groups.get(p[3])||[];a.push(p);groups.set(p[3],a);}
 const grade=(t,v)=>thresholds[t].reduce((n,a)=>n+(t==='gel'?v<=a:v>=a),0);
 const index=[...groups].map(([type,pts])=>{const bins=new Map();for(const p of pts){const k=Math.floor(p[0]/rad)+","+Math.floor(p[1]/rad),a=bins.get(k)||[];a.push(p);bins.set(k,a)}return {type,bins,physical:!!thresholds[type]}});
 function estimate(x,y,withType=false){let best=-1,winner=null;const bx=Math.floor(x/rad),by=Math.floor(y/rad);for(const g of index){let sum=0,weights=0,amount=0,dmin=Infinity,close=null,physical=g.physical;for(let dy=-1;dy<=1;dy++)for(let dx=-1;dx<=1;dx++)for(const p of g.bins.get((bx+dx)+","+(by+dy))||[]){const d2=(x-p[0])**2+(y-p[1])**2;if(d2>=rad*rad)continue;const dist=Math.sqrt(d2)*kmScale;if(dist<dmin){dmin=dist;close=p}const w=(1-dist/80)**2/Math.max(dist*dist,.01);weights+=w;sum+=w*p[2];if(physical&&Number.isFinite(p[4])&&grade(g.type,p[4])===p[2])amount+=w*p[4];else physical=false;}if(!close||dmin>45||!weights)continue;const lev=dmin<.02?close[2]:physical?grade(g.type,amount/weights):Math.max(0,Math.min(4,Math.round(sum/weights)));if(lev>best){best=lev;winner=g.type;}}return withType?winner:best<0?5:best}
 const raw=new Uint8Array(nx*ny);for(let j=0;j<ny;j++)for(let i=0;i<nx;i++)raw[j*nx+i]=estimate(gx+(i+.5)*step,gy+(j+.5)*step);
 const out=raw.slice(),seen=new Uint8Array(raw.length),queue=new Int32Array(raw.length),km=step*kmScale,limits=[260,500];
 for(let start=0;start<raw.length;start++){const level=raw[start];if(seen[start]||level>1)continue;let head=0,tail=1,edge=false,protectedRisk=false,boundary=0;queue[0]=start;seen[start]=1;while(head<tail){const at=queue[head++],x=at%nx,y=Math.floor(at/nx);if(x===0||y===0||x===nx-1||y===ny-1)edge=true;for(let dy=-1;dy<=1;dy++)for(let dx=-1;dx<=1;dx++){if(!dx&&!dy)continue;const xx=x+dx,yy=y+dy;if(xx<0||yy<0||xx>=nx||yy>=ny)continue;const k=yy*nx+xx,v=raw[k];if(v>=2)protectedRisk=true;if(v===1-level)boundary++;if(v===level&&!seen[k]){seen[k]=1;queue[tail++]=k}}}if(edge||protectedRisk||!boundary||tail*km*km>limits[level])continue;const component=new Set(queue.subarray(0,tail));let supported=false;for(const pts of groups.values()){const positions=new Set();for(const p of pts){if(p[2]!==level)continue;const x=Math.floor((p[0]-gx)/step),y=Math.floor((p[1]-gy)/step);if(x>=0&&y>=0&&x<nx&&y<ny&&component.has(y*nx+x)){positions.add(p[0]+","+p[1]);if(positions.size>=4){supported=true;break}}}if(supported)break}if(supported&&!(level===1&&tail*km*km<=150))continue;for(const k of component)out[k]=1-level;}
 function inside(x,y){let hit=false;for(const ring of rings)for(let i=0,j=ring.length-1;i<ring.length;j=i++){const a=ring[i],b=ring[j];if((a[1]>y)!==(b[1]>y)&&x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0])hit=!hit;}return hit}
 let max=-1,rawMax=-1,peak=null;for(let j=0;j<ny;j++)for(let i=0;i<nx;i++){const at=j*nx+i;if(!inside(gx+(i+.5)*step,gy+(j+.5)*step))continue;if(out[at]<5&&out[at]>max){max=out[at];peak=[gx+(i+.5)*step,gy+(j+.5)*step]}if(raw[at]<5)rawMax=Math.max(rawMax,raw[at]);}return {max,rawMax,type:peak?estimate(peak[0],peak[1],true):null,peak};
}
function renderRisk(d,day,date){
 const esc=v=>String(v??"").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;");
 const W=900,H=760,scale=Math.min(836/(15.8*Math.cos(46.4*Math.PI/180)),624/10.5),cos=Math.cos(46.4*Math.PI/180);
 const X=x=>450+(x-2.1)*cos*scale,Y=y=>340-(y-46.4)*scale;
 const symbols={vent:"💨",pluie:"🌧",neige_chutes:"❄",gel:"🌡",orage:"⚡",chaleur:"☀",verglas:"◇"};
 let svg='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 760" width="900" height="760" role="img"><rect width="900" height="760" fill="#091426"/><g stroke="#d7e5f0" stroke-width=".8" fill-rule="evenodd">';
 const renderRows=d.rows.map(row=>{
  const path=kfsProbaRings(row.f).map(r=>r.map((p,i)=>(i?"L":"M")+X(p[0]).toFixed(1)+" "+Y(p[1]).toFixed(1)).join(" ")+"Z").join(" ");
  const points=[...(row.points?.values()||[])].map(p=>[Number(X(p.lon).toFixed(1)),Number(Y(p.lat).toFixed(1)),p.level,p.type,Number.isFinite(p.amount)?Number(p.amount.toFixed(2)):null,Number.isFinite(p.elevation)?Math.round(p.elevation):null,p.duration??null,p.probability??null,!!p.deterministic,...(row.scenarios?.has(p.lat.toFixed(4)+','+p.lon.toFixed(4)+','+p.type)?[row.scenarios.get(p.lat.toFixed(4)+','+p.lon.toFixed(4)+','+p.type)]:[])]);
  return {row,path,points};
 });
 const field=renderRows.flatMap(r=>r.points),displayByCode=new Map();
 for(const {row,path,points} of renderRows){
  let v=kfsAlertDisplay(row);
  // Use the same retained areas as the intra-department view for low risk.
  // Higher published risks and point markers remain protected.
  if(v&&v.level<=1&&points.length){
   const zone=kfsRiskZoneMaximum(path,points,field);
   if(zone.max===0&&v.level===1)v={...v,level:0,zoneFiltered:true};
   else if(zone.max===1&&v.level===0){const t=zone.type||v.type;v={...(row.values[t]||v),type:t,level:1,zoneSupported:true};}
  }
  displayByCode.set(row.code,v);
  const title=row.name+" · "+(v?(v.rainPriority?KFS_ALERT_LEVEL_NAMES[v.level]+" · orage ("+KFS_ALERT_LEVEL_NAMES[v.stormLevel]+") / pluie ("+KFS_ALERT_LEVEL_NAMES[v.rainLevel]+")":KFS_ALERT_LEVEL_NAMES[v.level]+" · "+v.type):"Données indisponibles");
  svg+='<path d="'+path+'" data-kfs-dept="'+esc(row.code)+'" data-kfs-zone-level="'+esc(v?.level??5)+'" data-kfs-points="'+esc(JSON.stringify(points))+'" fill="rgb('+kfsAlertColor(v?.level).join(",") +')"><title>'+esc(title)+'</title></path>';
 }
 svg+='</g><g data-kfs-layer="risk-icons" pointer-events="none" text-anchor="middle" dominant-baseline="middle" font-family="system-ui,sans-serif" font-size="28">';
 const secondary=[];
 for(const row of d.rows){
  const v=displayByCode.get(row.code);if(!v||v.level<2||!Number.isFinite(v.lat)||!Number.isFinite(v.lon))continue;
  const x=X(v.lon).toFixed(1),y=Y(v.lat).toFixed(1);
  let icon="";
  if(v.type==="gel"){
   icon='<g transform="rotate(32 0 0)"><path d="M-3.4 2V-10a3.4 3.4 0 0 1 6.8 0V2a5.7 5.7 0 1 1 -6.8 0Z" fill="#f4f8ff" stroke="#34516c" stroke-width="1.4"/><path d="M0 -4V6" stroke="#2499ed" stroke-width="3.3" stroke-linecap="round"/><circle cx="0" cy="6.5" r="3.9" fill="#2499ed"/><path d="M1.4 -8H3M1.4 -4H3M1.4 0H3" stroke="#55728b" stroke-width=".9" stroke-linecap="round"/><path d="M-1.7 -9V-5" stroke="#fff" stroke-width="1" stroke-linecap="round"/></g>';
  }else if(v.type==="chaleur"){
   const color=v.type==="gel"?"#49baff":"#ff4b47";
   icon='<path d="M-3 -4V-9a3 3 0 0 1 6 0v5a6 6 0 1 1 -6 0Z" fill="#f3f8ff" stroke="#102030" stroke-width="1.4"/><path d="M0 -8V2" stroke="'+color+'" stroke-width="3.5" stroke-linecap="round"/><circle cx="0" cy="3" r="4" fill="'+color+'"/><path d="M4 -7h2M4 -3h2" stroke="#102030" stroke-width="1" stroke-linecap="round"/>';
  }else if(v.type==="pluie"){
   icon='<path d="M0 -11C-2.5 -7 -7 -2 -7 3A7 7 0 0 0 7 3C7 -2 2.5 -7 0 -11Z" fill="#39b9f5" stroke="#154c78" stroke-width="1.3"/><path d="M-3.8 1.5Q-5 5 -1.5 7" fill="none" stroke="#b9efff" stroke-width="1.5" stroke-linecap="round"/>';
  }else if(v.type==="verglas"){
   icon='<path d="M0 -12.5L12 9.5Q12.5 11 10.8 11H-10.8Q-12.5 11 -12 9.5Z" fill="#fff" stroke="#d52b2b" stroke-width="2.5" stroke-linejoin="round"/><g fill="#17212a" transform="rotate(-12 0 0)"><path d="M-4.5 -1L-3 -4.1H2.5L4.4 -1L5.1 .2V3.3H-5.1V.2Z"/><path d="M-2.5 -3.2H1.9L3 -.7H-3.5Z" fill="#fff"/><rect x="-4.6" y="2.5" width="2" height="1.8" rx=".4"/><rect x="2.6" y="2.5" width="2" height="1.8" rx=".4"/></g><path d="M-5 5C-2.5 3.5 -3.5 7.7 -6 8.1M2 5C4.8 3.5 4.1 7.7 1.5 8.2" fill="none" stroke="#17212a" stroke-width="1.15" stroke-linecap="round"/>';
  }else if(v.type==="vent"){
   icon='<path d="M-9 10V-9" stroke="#102030" stroke-width="4" stroke-linecap="round"/><path d="M-9 10V-9" stroke="#edf5fc" stroke-width="1.8" stroke-linecap="round"/><path d="M-8 -9L12 -5 12 0 -8 3Z" fill="#f6f8ff" stroke="#102030" stroke-width="1.3" stroke-linejoin="round"/><path d="M-8 -9L-3 -8 -3 2 -8 3Z M2 -7L7 -6 7 1 2 1.5Z" fill="#ef5348"/><path d="M-8 -9L12 -5 12 0 -8 3Z" fill="none" stroke="#102030" stroke-width="1.3" stroke-linejoin="round"/>';
  }else{
   icon='<text fill="#fff" stroke="#091426" stroke-width="2" paint-order="stroke">'+esc(symbols[v.type]||"!")+'</text>';
  }
  const iconScale=({gel:1.13,chaleur:1.25,pluie:1.40,verglas:1.12,vent:1.25})[v.type]||1;
  svg+='<g transform="translate('+x+' '+y+') scale('+iconScale+')"><title>'+esc(row.name+" · "+(v.rainPriority?"orage "+KFS_ALERT_LEVEL_NAMES[v.stormLevel]+" / pluie "+KFS_ALERT_LEVEL_NAMES[v.rainLevel]:v.type))+'</title>'+icon+'</g>';
  const ice=row.values.verglas;if(v.type!=='verglas'&&ice?.level>=2)secondary.push('<g transform="translate('+(Number(x)+29)+' '+(Number(y)+5)+') scale(1.12)"><title>'+esc(row.name+' · verglas')+'</title><path d="M0 -12.5L12 9.5Q12.5 11 10.8 11H-10.8Q-12.5 11 -12 9.5Z" fill="#fff" stroke="#d52b2b" stroke-width="2.5" stroke-linejoin="round"/><g fill="#17212a" transform="rotate(-12 0 0)"><path d="M-4.5 -1L-3 -4.1H2.5L4.4 -1L5.1 .2V3.3H-5.1V.2Z"/><path d="M-2.5 -3.2H1.9L3 -.7H-3.5Z" fill="#fff"/><rect x="-4.6" y="2.5" width="2" height="1.8" rx=".4"/><rect x="2.6" y="2.5" width="2" height="1.8" rx=".4"/></g><path d="M-5 5C-2.5 3.5 -3.5 7.7 -6 8.1M2 5C4.8 3.5 4.1 7.7 1.5 8.2" fill="none" stroke="#17212a" stroke-width="1.15" stroke-linecap="round"/></g>');
 }
 svg+=secondary.join('');
 // Preserve a visible severe local signal on the national map even when
 // its extent does not justify the departmental background colour.
 for(const row of d.rows){
  const v=displayByCode.get(row.code);if(!v)continue;
  const peak=[...(row.points?.values()||[])].filter(p=>p.level>=2&&p.level>v.level).sort((a,b)=>b.level-a.level)[0];
  if(!peak)continue;
  svg+='<circle cx="'+X(peak.lon).toFixed(1)+'" cy="'+Y(peak.lat).toFixed(1)+'" r="5.5" fill="rgb('+kfsAlertColor(peak.level).join(',')+')" stroke="#fff" stroke-width="1.7"><title>'+esc(row.name+' · maximum local '+KFS_ALERT_LEVEL_NAMES[peak.level]+' · '+peak.type+' ; niveau départemental '+KFS_ALERT_LEVEL_NAMES[v.level])+'</title></circle>';
 }

 svg+='</g><text x="450" y="22" fill="#fff" font-size="18" font-weight="bold" text-anchor="middle" font-family="system-ui,sans-serif">KFS MÉTÉO · RISQUES J+'+day+' · '+esc(date)+(day===0?(d.windowStartHour===null?' · journée entière':' · dès '+String(d.windowStartHour).padStart(2,'0')+' h'):'')+'</text>';
 const names=["Très faible","Faible","Modéré","Fort","Très fort","Indisponible"];
 for(let i=0;i<6;i++){const x=36+i*140;svg+='<rect x="'+x+'" y="684" width="18" height="18" rx="3" fill="rgb('+KFS_ALERT_COLORS[i].join(",")+')"/><text x="'+(x+24)+'" y="698" fill="#e3eef5" font-size="13" font-family="system-ui,sans-serif">'+names[i]+'</text>'}
 svg+='<circle cx="255" cy="713" r="4.5" fill="#f2972d" stroke="#fff" stroke-width="1.3"/><text x="266" y="717" fill="#e3eef5" font-size="12" font-family="system-ui,sans-serif">Repère coloré : maximum local supérieur au niveau départemental</text>';
 svg+='<text x="450" y="730" fill="#b3c9da" font-size="12" text-anchor="middle" font-family="system-ui,sans-serif">Sources : '+esc(d.used.join(" · "))+(d.sourceMode==='hourly-deterministic'?' · secours déterministe, orage non évalué':'')+' · risques modélisés, non officiels</text></svg>';

return svg;
}
(async()=>{
 const geoRes=await fetch('https://raw.githubusercontent.com/gregoiredavid/france-geojson/master/departements-version-simplifiee.geojson',{signal:AbortSignal.timeout(20000)});
 if(!geoRes.ok)throw Error('Contours HTTP '+geoRes.status);
 const geo=await geoRes.json(),ensemble=JSON.parse(await fs.readFile('proba/ensemble-probabilities.json','utf8'));
 if(ensemble.schema!==2||ensemble.provider!=='Open-Meteo ECMWF ENS + GEFS members'||ensemble.timezone!=='Europe/Paris')throw Error('Ensemble incompatible');
 const today=kfsProbaDay(0),out='proba/public-risks';
 await fs.mkdir(out,{recursive:true});
 const manifest={schema:1,risk_schema:11,today,generated_utc:new Date().toISOString(),days:{},remaining_hours:{}};
 const startHour=localHour(Date.now());
 for(let day=0;day<=5;day++){
  const date=kfsProbaDay(day);
  const d=await kfsAlertData(day,'FR',[...Object.keys(KFS_ALERT_RULES),'chaleur','verglas'],{geo,ensemble,publicOnly:true,windowHour:startHour});
  const count=d.rows.filter(r=>r.best).length;if(!d.used.length||!count){console.warn('No valid risks',day);continue}
  const svg=renderRisk(d,day,date),file=today+'-j'+day+'.svg';
  if(!svg.startsWith('<svg')||!svg.endsWith('</svg>')||Buffer.byteLength(svg)>3000000)throw Error('Invalid or oversized SVG');
  await fs.writeFile(path.join(out,file),svg);
  manifest.days[day]={date,file,models:d.used,coverage:count,ensemble_times:d.times,source_mode:d.sourceMode||'ensemble',dense_sources:d.denseSources||[],...(day===0?{window_start_hour:d.windowStartHour,window_mode:d.windowStartHour===null?'full-day-fallback':'remaining-day'}:{})};
  console.log(day,date,count,d.used.join(', '),svg.length);
 }
 // Publish exact remaining-day windows in advance; no full-day fallback for J0.
 for(let hour=startHour;hour<=23;hour++){
  if(hour===startHour&&manifest.days[0]?.window_start_hour===hour){manifest.remaining_hours[hour]=manifest.days[0];continue;}
  const d=await kfsAlertData(0,'FR',[...Object.keys(KFS_ALERT_RULES),'chaleur','verglas'],{geo,ensemble,publicOnly:true,windowHour:hour});
  const count=d.rows.filter(r=>r.best).length;if(!d.used.length||!count||d.windowStartHour!==hour)continue;
  const file=today+'-j0-h'+String(hour).padStart(2,'0')+'.svg',svg=renderRisk(d,0,today);
  if(!svg.startsWith('<svg')||!svg.endsWith('</svg>'))throw Error('Invalid hourly SVG');
  await fs.writeFile(path.join(out,file),svg);manifest.remaining_hours[hour]={date:today,file,models:d.used,coverage:count,ensemble_times:d.times,source_mode:d.sourceMode||'ensemble',dense_sources:d.denseSources||[],window_start_hour:hour,window_mode:'remaining-day'};
  console.log('Remaining J0',hour,count,d.used.join(', '),svg.length);
 }
 if(!manifest.days[0]||!manifest.remaining_hours[startHour])throw Error('No valid remaining-day risk map for current Paris hour');
 // Never publish mixed Paris dates if generation straddles midnight.
 if(kfsProbaDay(0)!==today)throw Error('Paris date changed during risk generation; retry with new date');
 const missingDays=[0,1,2,3,4,5].filter(day=>!manifest.days[day]);
 if(missingDays.length)console.warn('Risk coverage incomplete for days:',missingDays.join(','));
 await fs.writeFile(path.join(out,'manifest.json'),JSON.stringify(manifest));
 for(const file of await fs.readdir(out))if(/^\d{4}-\d{2}-\d{2}-j(?:[0-5]|0-h\d{2})\.svg$/.test(file)&&!file.startsWith(today+'-'))await fs.unlink(path.join(out,file));
})().catch(e=>{console.error(e);process.exitCode=1});
