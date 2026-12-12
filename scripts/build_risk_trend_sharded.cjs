#!/usr/bin/env node
// Experimental regional risk outlook; deliberately independent of operational J0–J5.
const fs=require('node:fs/promises');
const path=require('node:path');
const root=path.resolve(__dirname,'..');
const models=[['ECMWF ENS','ecmwf_ifs025_ensemble'],['GEFS','ncep_gefs025']];
const specs=[
 ['vent',80,'Rafales ≥ 80 km/h','≋'],['pluie',50,'Pluie ≥ 50 mm/24 h','☂'],
 ['neige_chutes',50/7,'Neige fraîche ≥ 5 cm/24 h en plaine','❄'],
 ['gel',-4,'Gel marqué ≤ −4 °C en plaine','−°'],
 ['chaleur',32,'Chaleur ≥ 32 °C en plaine','+°'],
 ['orage',3,'Potentiel orageux modéré ou supérieur','⚡'],
 ['verglas',1,'Pluie verglaçante ≥ 1 mm','◇']
];
const fmt=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Paris',year:'numeric',month:'2-digit',day:'2-digit'});
function dateAt(day,now=new Date()){const d=fmt.format(now);return new Date(Date.parse(d+'T12:00:00Z')+day*86400000).toISOString().slice(0,10)}
function distance(a,b){return 111.195*Math.hypot(a.lat-b.lat,(a.lon-b.lon)*Math.cos((a.lat+b.lat)*Math.PI/360))}
function esc(s){return String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')}
function consensus(a,b){return a&&b&&a.members>=10&&b.members>=10&&Number.isFinite(a.pct)&&Number.isFinite(b.pct)&&a.pct>=0&&a.pct<=100&&b.pct>=0&&b.pct<=100?{pct:(a.pct+b.pct)/2,signal:a.pct>=20&&b.pct>=20&&(a.pct+b.pct)/2>=35}:null}
function pickMarkers(points){
 const out=[];
 for(const [type] of specs){
  const candidates=points.filter(p=>p.type===type&&p.signal);
  const supported=candidates.filter(p=>candidates.some(q=>q!==p&&distance(p,q)>=25&&distance(p,q)<=155));
  supported.sort((a,b)=>b.pct-a.pct||a.lat-b.lat||a.lon-b.lon);
  for(const p of supported)if(!out.some(q=>q.type===type&&distance(p,q)<145))out.push(p);
 }
 return out;
}
function heat(hourly,date,threshold){
 const ids=hourly.time.flatMap((t,i)=>String(t).slice(0,10)===date?[i]:[]);
 // December and ordinary 24h days; DST days are deliberately unevaluated.
 if(ids.length!==24||new Set(ids.map(i=>String(hourly.time[i]).slice(11,13))).size!==24)return null;
 let members=0,pass=0;
 for(const key of Object.keys(hourly).filter(k=>/^temperature_2m_member\d+$/.test(k))){
  const v=ids.map(i=>hourly[key][i]);if(!v.every(Number.isFinite))continue;
  members++;if(Math.max(...v)>=threshold)pass++;
 }
 return members?{pct:100*pass/members,members}:null;
}
function ice(hourly,date,threshold){
 const ids=hourly.time.flatMap((t,i)=>String(t).slice(0,10)===date?[i]:[]);
 if(ids.length!==24||new Set(ids.map(i=>String(hourly.time[i]).slice(11,13))).size!==24)return null;
 let members=0,pass=0;
 for(const key of Object.keys(hourly).filter(k=>/^weather_code_member\d+$/.test(k))){
  const suffix=key.slice('weather_code_'.length),rain=hourly['rain_'+suffix];
  if(!rain||!ids.every(i=>Number.isFinite(hourly[key][i])&&Number.isFinite(rain[i])&&rain[i]>=0))continue;
  members++;const amount=ids.reduce((sum,i)=>sum+([56,57,66,67].includes(hourly[key][i])?rain[i]:0),0);
  if(amount>=threshold)pass++;
 }
 return members?{pct:100*pass/members,members}:null;
}
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function getJson(url){const res=await fetch(url,{signal:AbortSignal.timeout(90000)});if(!res.ok)throw Error('HTTP '+res.status+' '+new URL(url).hostname+' '+(await res.text()).slice(0,500));return res.json()}
function rings(f){return f.geometry.type==='Polygon'?f.geometry.coordinates:f.geometry.coordinates.flatMap(p=>p)}
function render(geo,day,date,markers,coverage,total){
 const X=lon=>450+(lon-2.1)*Math.cos(46.4*Math.PI/180)*59,Y=lat=>340-(lat-46.4)*59;
 const svg=['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 760" role="img" aria-label="Tendance risques J+'+day+'"><rect width="900" height="760" fill="#f4f6f8"/>',
 '<g fill="#e1e6ea" stroke="#a2adb7" stroke-width=".8" fill-rule="evenodd">'];
 for(const f of geo.features)svg.push('<path d="'+rings(f).map(r=>r.map(([x,y],i)=>(i?'L':'M')+X(x).toFixed(1)+' '+Y(y).toFixed(1)).join(' ')+'Z').join(' ')+'"/>');
 svg.push('</g><g text-anchor="middle" dominant-baseline="central" font-family="system-ui,sans-serif" font-weight="bold" font-size="25">');
 const placed=[];
 for(const p of markers){const spec=specs.find(s=>s[0]===p.type);let x=X(p.lon),y=Y(p.lat);
  const options=[[0,0],[25,0],[-25,0],[0,25],[0,-25],[22,22],[-22,-22]];
  const off=options.find(([dx,dy])=>placed.every(q=>Math.hypot(q.x-x-dx,q.y-y-dy)>=25));
  if(!off)continue;x+=off[0];y+=off[1];placed.push({x,y});
  svg.push('<g transform="translate('+x.toFixed(1)+' '+y.toFixed(1)+')"><title>'+esc(spec[2]+' · proportion moyenne des membres '+Math.round(p.pct)+' % · non calibrée')+'</title><circle r="13" fill="#fff" stroke="#8795a2"/><text fill="#20374c">'+esc(spec[3])+'</text></g>');
 }
 svg.push('</g><g font-family="system-ui,sans-serif" fill="#20374c"><text x="450" y="25" text-anchor="middle" font-size="22" font-weight="bold">KFS MÉTÉO · TENDANCE RISQUES J+'+day+' · '+date+'</text>');
 for(let i=0;i<specs.length;i++){const [type,,label,glyph]=specs[i],col=i%2,row=Math.floor(i/2);svg.push('<text x="'+(28+col*440)+'" y="'+(631+row*21)+'" font-size="13">'+esc(glyph+' '+label+(coverage[type]===total?'':coverage[type]===0?' · non évalué':' · couverture partielle'))+'</text>')}
 svg.push('<text x="450" y="724" text-anchor="middle" font-size="14">'+(markers.length?'Signaux régionaux indicatifs, sans niveau de vigilance':Object.values(coverage).some(n=>n>=Math.ceil(total*.5))?'Aucun signal régional retenu sur les données suffisamment couvertes':'Données insuffisantes : tendance non évaluée')+'</text><text x="450" y="745" text-anchor="middle" font-size="12">ECMWF ENS + GEFS · tendance expérimentale · pas une vigilance officielle</text></g></svg>');
 return svg.join('');
}
async function main(){
 const source=await fs.readFile(path.join(root,'cloudflare/kfs-proba-module.js'),'utf8');
 const api=new Function(source+';return {kfsProbaNormalizeHourly,kfsProbaMemberProbability,kfsProbaStormMembers};')();
 const raw=JSON.parse(await fs.readFile(path.join(root,'proba/points-ecmwf.json'),'utf8')).zones;
 const grid=new Map();
 for(const [lat,lon] of Object.values(raw).flat()){
  if(!Number.isFinite(lat)||!Number.isFinite(lon)||lat<41||lat>52||lon< -6||lon>10)continue;
  const key=Math.floor(lat/.9)+','+Math.floor(lon/1.2);
  const score=Math.hypot(lat-(Math.floor(lat/.9)+.5)*.9,lon-(Math.floor(lon/1.2)+.5)*1.2);
  if(!grid.has(key)||grid.get(key).score>score)grid.set(key,{lat,lon,score});
 }
 const points=[...grid.values()],today=dateAt(0),dates=Array.from({length:6},(_,i)=>dateAt(i+5));
 if(points.length<40)throw Error('Insufficient regional sample points');
 const mode=process.env.RISK_TREND_MODEL||'merge';
 const dataDir=path.join(root,'proba/risk-trend-input');await fs.mkdir(dataDir,{recursive:true});
 const fileFor=id=>path.join(dataDir,id+'.json');
 const chosen=models.filter(([,id])=>id===mode);
 if(mode!=='merge'&&chosen.length!==1)throw Error('Unknown risk trend model');
 const values=new Map(),failures=[];
 const fields='rain,snowfall,temperature_2m,wind_gusts_10m,cape,precipitation,dew_point_2m,weather_code';
 for(const [name,id] of chosen){
  for(let offset=0;offset<points.length;offset+=12){
   const batch=points.slice(offset,offset+12);
   if(offset>0)await sleep(65000);
   console.log(name,'batch',offset+1,'/',points.length);
   const query=new URLSearchParams({latitude:batch.map(p=>p.lat).join(','),longitude:batch.map(p=>p.lon).join(','),models:id,hourly:fields,start_date:dates[0],end_date:dates.at(-1),timezone:'Europe/Paris',timeformat:'unixtime',temporal_resolution:'hourly_1'});
   let docs;
   try{let d;for(let attempt=0;attempt<3;attempt++){try{d=await getJson('https://ensemble-api.open-meteo.com/v1/ensemble?'+query);break}catch(e){if(attempt===2||(!/fetch failed|timeout|HTTP 5\d\d|Minutely/i.test(e.message)))throw e;await sleep(65000)}}docs=Array.isArray(d)?d:[d];if(docs.length!==batch.length)throw Error('Unexpected point count')}
   catch(e){const error=name+' batch '+offset+': '+e.message+' '+(e.cause?.code||'');failures.push(error);console.warn(error);if(/daily quota|daily API/i.test(e.message))break;continue}
   for(let i=0;i<docs.length;i++){
    const doc=docs[i];if(!doc.hourly)continue;
    const h=api.kfsProbaNormalizeHourly(doc.hourly);
    for(const date of dates)for(const [type,threshold] of specs){
     if(['vent','gel','chaleur','neige_chutes','verglas'].includes(type)&&(!Number.isFinite(doc.elevation)||doc.elevation>400))continue;
     const value=type==='verglas'?ice(h,date,threshold):type==='chaleur'?heat(h,date,threshold):type==='orage'?api.kfsProbaStormMembers(h,date,threshold):api.kfsProbaMemberProbability(h,date,type,threshold);
     if(value)values.set([id,offset+i,date,type].join('|'),value);
    }
   }
  }
 }
 if(dateAt(0)!==today)throw Error('Paris date changed during generation');
 if(mode!=='merge'){
  const payload={schema:1,today,model:mode,points,dates,values:[...values],failures,generated_utc:new Date().toISOString()};
  await fs.writeFile(fileFor(mode),JSON.stringify(payload));console.log(mode,'values',values.size,'failures',failures.length);return;
 }
 for(const [,id] of models){const d=JSON.parse(await fs.readFile(fileFor(id),'utf8'));if(d.schema!==1||d.today!==today||d.model!==id||JSON.stringify(d.points)!==JSON.stringify(points)||JSON.stringify(d.dates)!==JSON.stringify(dates)||!Array.isArray(d.values)||!Number.isFinite(Date.parse(d.generated_utc))||Date.now()-Date.parse(d.generated_utc)>3*3600000)throw Error('Incompatible model artifact '+id);for(const [k,v] of d.values){if(!k.startsWith(id+'|'))throw Error('Unexpected model key');values.set(k,v)}failures.push(...d.failures);}
 const geo=await getJson('https://raw.githubusercontent.com/gregoiredavid/france-geojson/master/departements-version-simplifiee.geojson');
 const out=path.join(root,'proba/risk-trend');await fs.mkdir(out,{recursive:true});
 const manifest={schema:1,today,generated_utc:new Date().toISOString(),experimental:true,models:models.map(m=>m[0]),thresholds:specs.map(([type,threshold,label])=>({type,threshold,label})),points:points.length,failures,days:{}};
 for(let j=0;j<dates.length;j++){
  const date=dates[j],day=j+5,coverage=Object.fromEntries(specs.map(([type])=>[type,0])),candidates=[];
  for(let i=0;i<points.length;i++)for(const [type] of specs){
   const v=consensus(...models.map(([,id])=>values.get([id,i,date,type].join('|'))));if(!v)continue;
   coverage[type]++;candidates.push({...points[i],type,...v});
  }
  const adequate=Object.values(coverage).some(n=>n>=Math.ceil(points.length*.5));
  const markers=adequate?pickMarkers(candidates.filter(p=>coverage[p.type]>=Math.ceil(points.length*.5))):[],file=today+'-j'+day+'.svg';
  await fs.writeFile(path.join(out,file),render(geo,day,date,markers,coverage,points.length));
  manifest.days[day]={date,file,coverage,markers:markers.map(({lat,lon,type,pct})=>({lat,lon,type,pct:Math.round(pct)})),status:adequate?'available':'insufficient'};
 }
 console.log(JSON.stringify({failures,coverage:Object.fromEntries(Object.entries(manifest.days).map(([d,v])=>[d,v.coverage])),points:points.length}));
 if(!Object.values(manifest.days).some(d=>d.status==='available'))throw Error('No adequate two-model coverage; do not publish');
 await fs.writeFile(path.join(out,'manifest.json.tmp'),JSON.stringify(manifest)+'\n');await fs.rename(path.join(out,'manifest.json.tmp'),path.join(out,'manifest.json'));
 console.log(JSON.stringify({today,points:points.length,days:Object.fromEntries(Object.entries(manifest.days).map(([d,v])=>[d,{status:v.status,markers:v.markers.length}])),failures}));
}
if(require.main===module)main().catch(e=>{console.error(e);process.exitCode=1});
module.exports={consensus,pickMarkers,heat,ice,dateAt,render};
