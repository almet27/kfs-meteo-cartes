import {aromeCapeMap} from './arome-cape-map.mjs';
import {giiMap} from './gii-map.mjs';
/** Validate full source grids once per radar frame, not once per echo. */
function prepareContext(cape,gii,now=Date.now()){
 let c=null,g=null;
 try{const a=aromeCapeMap(cape,now);if(a.status==="experimental")c={validAt:a.validAt,runAt:a.runAt,values:cape.fields.cape.values}}catch{}
 try{const keys=["lifted_index","k_index","prec_water_total"];const checks=keys.map(k=>giiMap(gii,k,now));if(checks.every(x=>x.status==="experimental"))g={end:gii.observed_end_utc,lat:gii.lat,lon:gii.lon,cloud:gii.percent_cloud_free,quality:checks[0].quality,fields:Object.fromEntries(keys.map(k=>[k,gii.fields[k].values]))}}catch{}
 return {cape:c,gii:g};
}
function sampleContext(cape,gii,p,at,now=Date.now()){
 const out={cape:null,satellite:null};
 if(!Number.isFinite(p?.lat)||!Number.isFinite(p?.lon)||!Number.isFinite(at)||!Number.isFinite(now)||at>now+120000||now-at>720000)return out;
 if(cape&&Math.abs(Date.parse(cape.validAt)-at)<=3600000){
  const x=Math.round((p.lon+5.98)/.05),y=Math.round((51.98-p.lat)/.05);
  if(x>=0&&x<320&&y>=0&&y<220){const v=cape.values[y*320+x];if(Number.isFinite(v))out.cape={value:v,validAt:cape.validAt,offsetMinutes:Math.round((Date.parse(cape.validAt)-at)/60000),runAt:cape.runAt};}
 }
 if(gii&&Date.parse(gii.end)<=at&&at-Date.parse(gii.end)<=1800000){
  let best=-1,dist=Infinity;
  for(let i=0;i<gii.lat.length;i++){const dy=(gii.lat[i]-p.lat)*111.195,dx=(gii.lon[i]-p.lon)*111.195*Math.cos((gii.lat[i]+p.lat)/2*Math.PI/180),r=Math.hypot(dx,dy);if(r<dist){best=i;dist=r}}
  if(best>=0&&dist<=12){const values={};for(const k of Object.keys(gii.fields))values[k]=gii.fields[k][best];out.satellite={values,distanceKm:Math.round(dist*10)/10,observedEnd:gii.end,cloud:gii.cloud[best],quality:gii.quality};}
 }
 return out;
}
export {prepareContext,sampleContext};
