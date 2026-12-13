/** KFS Storm Chase V0.7. Experimental retrospective association, no storm confirmation or operational navigation.
 * MTG-LI optical flashes are not ground strikes. Nearby flashes are not attributed to an individual cell.
 * Negative counts are not evidence of absence; contiguous product coverage is not verified by this adapter.
 */
function lightningNear(doc,point,at,now=Date.now()){
 const unavailable=status=>({status,count:null});
 const t=Date.parse(at),end=Date.parse(doc?.latest_product_end_utc),updated=Date.parse(doc?.updated_utc);
 if(doc?.schema!==1||doc.provider!=="EUMETSAT-MTG-LI-LFL"||doc.kind!=="optical_lightning_flash_not_ground_impact"||doc.state!=="ready"||doc.truncated!==false||!Number.isFinite(t)||!Number.isFinite(now)||!Number.isFinite(end)||!Number.isFinite(updated)||updated<end||updated>now+120000||Math.abs(now-t)>720000||end<t-600000||end>now+120000||!Number.isFinite(doc.retained_minutes)||doc.retained_minutes<20||!Array.isArray(doc.flashes)||doc.flashes.length>100000)return unavailable("invalid_or_stale");
 const b=doc.area_wsen;if(!Array.isArray(b)||b.length!==4||!b.every(Number.isFinite)||!Number.isFinite(point?.lat)||!Number.isFinite(point?.lon)||point.lat<b[1]+.3||point.lat>b[3]-.3||point.lon<b[0]+.4||point.lon>b[2]-.4)return unavailable("outside_or_edge");
 const start=t-15*60000,stop=Math.min(end,t);if(end-doc.retained_minutes*60000>start||stop<=start)return unavailable("insufficient_window");
 const r=Math.PI/180;let count=0;const unique=new Set();
 for(const f of doc.flashes){
  if(!Number.isFinite(f?.ts)||!Number.isFinite(f?.lat)||!Number.isFinite(f?.lon)||Math.abs(f.lat)>90||Math.abs(f.lon)>180)return unavailable("invalid_flash");
  const ms=f.ts*1000;if(ms<start||ms>stop)continue;
  const h=Math.sin((f.lat-point.lat)*r/2)**2+Math.cos(point.lat*r)*Math.cos(f.lat*r)*Math.sin((f.lon-point.lon)*r/2)**2;
  if(12742*Math.asin(Math.sqrt(Math.min(1,h)))<=20){const k=[f.ts,f.lat,f.lon].join(":");if(!unique.has(k)){unique.add(k);count++}}
 }
 return {status:"experimental",count,windowStart:new Date(start).toISOString(),windowEnd:new Date(stop).toISOString(),radiusKm:20,source:doc.provider,coverageVerified:false,interpretation:count>0?"nearby_optical_activity_detected":"no_flashes_reported_not_proof_of_absence"};
}

function summarizeEvidence(track,ifs,arome,lightning){
 const radar=track?.trend?.signal??"unknown",env=ifs?.status==="experimental"?ifs.environment?.values?.severe_environment:null,init=arome?.status==="experimental"?arome.signal:null;
 const detected=lightning?.status==="experimental"&&lightning.count>0;
 return {radarTrend:radar,environmentClass:Number.isInteger(env)&&env>=0&&env<=3?env:null,initiationSignal:init,nearbyOpticalActivity:detected?"detected":"not_established",stormConfirmed:false,assessment:detected?"nearby_electrical_activity":radar==="echo_growth"&&["candidate","strong_candidate"].includes(init)?"growing_echo_in_model_candidate":radar==="echo_growth"?"growing_precipitation_echo":"insufficient_or_mixed_evidence",probability:null,operational:false};
}

export {lightningNear,summarizeEvidence};
