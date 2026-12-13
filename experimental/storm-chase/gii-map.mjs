/** Satellite retrieval points only. No spatial interpolation or operational hazard classification. */
function giiMap(d,key,now=Date.now()){
 const bad=status=>({status,points:[]});
 const specs={lifted_index:{min:-20,max:40,breaks:[-20,-6,-3,0,3,6],colors:["#b94bc0","#e35d58","#e99a45","#e5d65a","#83b98e","#8496ac"],label:"Lifted Index",unit:"°C"},k_index:{min:-30,max:70,breaks:[-30,15,20,25,30,35],colors:["#8496ac","#76c5bd","#6cc66b","#eed54e","#ee9143","#ce5bc4"],label:"K-Index",unit:"°C"},prec_water_total:{min:0,max:100,breaks:[0,10,20,30,40,50],colors:["#8496ac","#76c5bd","#6cc66b","#eed54e","#ee9143","#ce5bc4"],label:"Eau précipitable totale",unit:"mm"}};
 const s=Object.hasOwn(specs,key)?specs[key]:null,st=Date.parse(d?.observed_start_utc),end=Date.parse(d?.observed_end_utc),gen=Date.parse(d?.generated_utc);
 if(!s||!Number.isFinite(now)||!Number.isFinite(st)||!Number.isFinite(end)||!Number.isFinite(gen)||end-st!==600000||end>gen||gen>now+120000||now-end>2400000)return bad("stale");
 if(d.schema!==1||d.experimental!==true||d.source!=="EUMETSAT MTG FCI GII"||d.collection!=="EO:EUM:DAT:0683"||d.native_centres!==true||d.interpolated!==false||JSON.stringify(d.bounds_wsen)!=="[-6,41,10,52]"||d.cloud_free_min_percent!==50||d.quality?.product_completeness?.value!==100||d.quality?.product_timeliness?.value!==100)return bad("invalid");
 const f=d.fields?.[key],a=d.lat,b=d.lon,c=d.percent_cloud_free,v=f?.values;
 if(!Array.isArray(a)||!a.length||a.length>20000||![b,c,v].every(x=>Array.isArray(x)&&x.length===a.length)||f.unit!==(key.endsWith("index")?"deg Celsius":"kg m-2"))return bad("invalid_grid");
 const points=[];let valid=0;
 for(let i=0;i<a.length;i++){
  if(!Number.isFinite(a[i])||a[i]<41||a[i]>52||!Number.isFinite(b[i])||b[i]<-6||b[i]>10||c[i]!==null&&(!Number.isFinite(c[i])||c[i]<0||c[i]>100))return bad("invalid_coordinate");
  if(v[i]===null)continue;
  if(!Number.isFinite(v[i])||v[i]<s.min||v[i]>s.max||c[i]===null||c[i]<50)return bad("invalid_value");
  valid++;
  const x=(b[i]+5.8)*46,y=(51.6-a[i])*65;
  if(x<0||x>730||y<0||y>735)continue;
  let level=0;for(let j=1;j<s.breaks.length;j++)if(v[i]>=s.breaks[j])level=j;
  points.push({x,y,level});
 }
 if(valid!==f.valid_count)return bad("count");
 return {status:"experimental",points,total:a.length,valid,breaks:s.breaks,colors:s.colors,label:s.label,unit:s.unit,observedEnd:d.observed_end_utc,quality:d.quality?.product_quality?.value??null};
}
export {giiMap};
