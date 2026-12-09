#!/usr/bin/env node
const fs=require('node:fs');
const path=require('node:path');
const root=path.resolve(__dirname,'..');
const source=fs.readFileSync(path.join(root,'cloudflare/kfs-proba-module.js'),'utf8');
const api=new Function(source+';return {KFS_PROBA_RULES,KFS_PROBA_BLEND_MODELS,kfsProbaDay,kfsProbaValidMemberResult};')();
api.KFS_PROBA_RULES.neige_chutes.allowed.push(100/7);
function merge(shards){
 const points=JSON.parse(fs.readFileSync(path.join(root,'proba/points-ecmwf.json'),'utf8')).zones;
 const output={schema:2,provider:'Open-Meteo ECMWF ENS + GEFS members',timezone:'Europe/Paris',
  generated_at_utc:new Date().toISOString(),zone_points:points,models:{},
  method:'Each ensemble is reduced member by member over the same Paris civil period; probabilities and mean quantities receive equal 50/50 model weights at display time.',
  source:'https://open-meteo.com/en/docs/ensemble-api',license:'CC BY 4.0',
  notice:'Experimental uncalibrated proportions. Acquisition times are NOT model initialization times.'};
 for(const [name,id] of api.KFS_PROBA_BLEND_MODELS){
  const parts=shards.filter(s=>s.partition?.model===id),seen=new Set(),partIndices=new Set();
  if(parts.length!==2)throw Error('Missing shards for '+id);
  const model=output.models[id]={name,generated_at_utc:null,periods:{}};
  for(const j of parts){
   const partition=j.partition,m=j.models?.[id],age=Date.now()-Date.parse(m?.generated_at_utc);
   if(j.schema!==2||j.provider!==output.provider||j.timezone!=='Europe/Paris'||partition.total!==2||
    ![0,1].includes(partition.index)||partIndices.has(partition.index)||!Number.isFinite(age)||age<0||age>6*3600000||
    JSON.stringify(j.zone_points)!==JSON.stringify(points))throw Error('Invalid shard metadata: '+id);
   partIndices.add(partition.index);
   if(!model.generated_at_utc||m.generated_at_utc<model.generated_at_utc)model.generated_at_utc=m.generated_at_utc;
   for(const {zone,index} of partition.points){
    const key=zone+'/'+index;
    if(!points[zone]?.[index]||seen.has(key))throw Error('Duplicate or unknown shard point: '+key);
    seen.add(key);
    for(const jour of [0,1,2,3,4,5,6]){
     const start=api.kfsProbaDay(jour===6?1:jour),end=api.kfsProbaDay(jour===6?5:jour);
     const period=m.periods?.[jour];
     if(period?.start_day!==start||period.end_day!==end)throw Error('Wrong shard forecast period');
     const target=model.periods[jour]??={start_day:start,end_day:end,zones:{}};
     const types=target.zones[zone]??={};
     for(const [type,rule] of Object.entries(api.KFS_PROBA_RULES)){
      const fields=types[type]??={};
      for(const threshold of rule.allowed){
       const input=period.zones?.[zone]?.[type]?.[threshold],value=input?.[index];
       if(!Array.isArray(input)||input.length!==points[zone].length||
        (value!==null&&!api.kfsProbaValidMemberResult(value)))throw Error('Invalid shard values');
       const values=fields[threshold]??=new Array(points[zone].length).fill(null);
       values[index]=value;
      }
     }
     if(!api.kfsProbaValidMemberResult(types.pluie['1'][index])||!api.kfsProbaValidMemberResult(types.gel['0'][index]))
      throw Error('Missing core forecast');
    }
    // Optional rolling windows: publish only when every shard has them.
    if(m.risk_j0){
     model.risk_j0??={};
     for(let hour=0;hour<24;hour++){
      const input=m.risk_j0[hour],date=api.kfsProbaDay(0);
      if(input?.start_day!==date||input.end_day!==date||input.start_hour!==hour)throw Error('Wrong rolling risk window');
      const target=model.risk_j0[hour]??={start_day:date,end_day:date,start_hour:hour,zones:{}};
      const zoneTarget=target.zones[zone]??={};
      for(const [type,thresholds] of Object.entries({pluie:[40],vent:[100],gel:[0,-10],neige_chutes:[5],orage:[4],verglas:[1]})){
       const fields=zoneTarget[type]??={};
       for(const threshold of thresholds){
        const arr=input.zones?.[zone]?.[type]?.[threshold],v=arr?.[index];
        if(!Array.isArray(arr)||arr.length!==points[zone].length||(v!==null&&!api.kfsProbaValidMemberResult(v)))throw Error('Invalid rolling risk values');
        (fields[threshold]??=new Array(points[zone].length).fill(null))[index]=v;
       }
      }
     }
    }
   }
  }
  if(parts.some(j=>!j.models?.[id]?.risk_j0))delete model.risk_j0;
  const count=Object.values(points).reduce((n,p)=>n+p.length,0);
  if(seen.size!==count)throw Error('Incomplete shard coverage');
 }
 return output;
}
function writePublicArchives(data){
 const directory=path.join(root,'proba/public-ensembles');
 fs.mkdirSync(directory,{recursive:true});
 for(const key of Object.keys(Object.values(data.models)[0].periods)){
  for(const [zone,points] of Object.entries(data.zone_points)){
   const models=Object.fromEntries(Object.entries(data.models).map(([id,model])=>{
    const p=model.periods[key];
    const types=Object.fromEntries(Object.entries(p.zones[zone]).map(([type,thresholds])=>[type,Object.fromEntries(Object.entries(thresholds).map(([threshold,values])=>[threshold,values.map(v=>v?[v.pct,v.amount,v.members,v.wetPct??null,v.stormPct??null]:null)]))]));
    return [id,{generated_at_utc:model.generated_at_utc,start_day:p.start_day,end_day:p.end_day,types}];
   }));
   const file=path.join(directory,key+'-'+zone+'.json');
   fs.writeFileSync(file+'.tmp',JSON.stringify({schema:1,zone,points,models})+'\n');
   fs.renameSync(file+'.tmp',file);
  }
 }
}
if(require.main===module){
 const directory=process.argv[2]||path.join(root,'ensemble-shards');
 const files=fs.readdirSync(directory,{recursive:true}).filter(f=>/^ensemble-shard.*\.json$/.test(path.basename(f)));
 const result=merge(files.map(f=>JSON.parse(fs.readFileSync(path.join(directory,f),'utf8'))));
 const filename=path.join(root,'proba/ensemble-probabilities.json');
 fs.writeFileSync(filename+'.tmp',JSON.stringify(result)+'\n');fs.renameSync(filename+'.tmp',filename);
 writePublicArchives(result);
 console.log('Published validated ECMWF ENS + GEFS dataset:',fs.statSync(filename).size,'bytes');
}
module.exports={merge};
