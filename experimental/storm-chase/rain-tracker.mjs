/** Storm Chase V0.3 — observed rain echo history only, experimental.
 * mm/h equivalent, no conversion to reflectivity, no storm confirmation or forecast.
 * Tracking IDs are local to the supplied sequence; thresholds uncalibrated.
 * No operational navigation, interception or safety decision support.
 */
function distance(a,b){const r=Math.PI/180,dlat=(b.lat-a.lat)*r,dlon=(b.lon-a.lon)*r;const h=Math.sin(dlat/2)**2+Math.cos(a.lat*r)*Math.cos(b.lat*r)*Math.sin(dlon/2)**2;return 12742*Math.asin(Math.sqrt(Math.min(1,h)));}

function direction(a,b){const r=Math.PI/180,l=(b.lon-a.lon)*r;return (Math.atan2(Math.sin(l)*Math.cos(b.lat*r),Math.cos(a.lat*r)*Math.sin(b.lat*r)-Math.sin(a.lat*r)*Math.cos(b.lat*r)*Math.cos(l))/r+360)%360;}

function trackRainEchoes(frames,now=Date.now()){
 const bad=status=>({status,tracks:[]});
 if(!Array.isArray(frames)||frames.length<2||frames.length>12||!Number.isFinite(now))return bad("invalid");
 const valid=c=>c&&Number.isFinite(c.lat)&&Math.abs(c.lat)<=90&&Number.isFinite(c.lon)&&Math.abs(c.lon)<=180&&Number.isFinite(c.areaKm2)&&c.areaKm2>0&&Number.isFinite(c.maxRateMmH)&&c.maxRateMmH>=0&&Number.isFinite(c.meanRateMmH)&&c.meanRateMmH>=0&&c.meanRateMmH<=c.maxRateMmH;
 const times=frames.map(f=>Date.parse(f?.at));
 if(times.some((t,i)=>!Number.isFinite(t)||(i>0&&t-times[i-1]!==300000))||now-times.at(-1)>720000||times.at(-1)>now+120000)return bad("stale_or_gap");
 if(frames.some(f=>!Array.isArray(f.cells)||f.cells.length>2000||!f.cells.every(valid)||!Number.isFinite(f.coverage)||f.coverage<.85||f.coverage>1))return bad("insufficient_coverage_or_invalid");
 let counter=0,tracks=frames[0].cells.map(c=>({id:++counter,state:"initial",history:[{...c,at:frames[0].at}]}));
 for(let k=1;k<frames.length;k++){
  const fresh=frames[k].cells,old=tracks,byOld=old.map(()=>[]),byNew=fresh.map(()=>[]);
  for(let i=0;i<old.length;i++)for(let j=0;j<fresh.length;j++){
   const p=old[i].history.at(-1),q=fresh[j];
   // Broad association gate; ambiguous merges/splits never get a motion estimate.
   if(distance(p,q)<=14.5){byOld[i].push(j);byNew[j].push(i)}
  }
  tracks=fresh.map((c,j)=>{
   const candidates=byNew[j],point={...c,at:frames[k].at};
   if(candidates.length===1&&byOld[candidates[0]].length===1){
    const p=old[candidates[0]];return {id:p.id,state:"matched",history:[...p.history,point]};
   }
   return {id:++counter,state:candidates.length?"ambiguous":"new_detection",history:[point]};
  });
 }
 return {status:"experimental",tracks:tracks.map(t=>{
  const h=t.history,a=h[0],b=h.at(-1),n=h.length,elapsed=(Date.parse(b.at)-Date.parse(a.at))/3600000;
  let motion=null,trend=null;
  if(n>=2){
   const d=distance(a,b),speeds=[],directions=[];
   for(let i=1;i<n;i++){const dd=distance(h[i-1],h[i]);speeds.push(dd*12);if(dd>=1)directions.push(direction(h[i-1],h[i]));}
   const course=d>=1?direction(a,b):null;
   const deviation=course===null||!directions.length?null:Math.max(...directions.map(v=>Math.abs(((v-course+540)%360)-180)));
   motion={observedSpeedKmh:Math.round(d/elapsed),observedBearingDeg:course===null?null:Math.round(course)%360,samples:n,spreadKmh:Math.round(Math.max(...speeds)-Math.min(...speeds)),maxDirectionDeviationDeg:deviation===null?null:Math.round(deviation),confidence:n>=3&&deviation!==null&&deviation<=30&&Math.max(...speeds)-Math.min(...speeds)<=20?"consistent_unvalidated":"low"};
   const areaRatio=b.areaKm2/a.areaKm2,rateDelta=b.meanRateMmH-a.meanRateMmH;
   trend={areaRatio,meanRateDeltaMmH:rateDelta,signal:n<3?"insufficient_history":areaRatio>=1.2&&rateDelta>=3?"echo_growth":areaRatio<=.8&&rateDelta<=-3?"echo_weakening":"uncertain"};
  }
  return {id:t.id,state:t.state,classification:"precipitation_echo_unconfirmed",latest:b,history:h,motion,trend};
 })};
}

export {trackRainEchoes};
