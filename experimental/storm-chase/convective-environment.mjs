/** KFS Storm Chase V0.4 — read-only experimental environment annotation.
 * Verified row-major layout from KFS producer commit 96647d6336563d9651d706601c9992864a863e69.
 * No probabilities, storm confirmation, routing or safety decisions. No extrapolation.
 * Freshness and time tolerances are provisional, not validated meteorological skill thresholds.
 */
function sampleEnvironment(doc,point,at,now=Date.now()){
 const no=status=>({status,environment:null});
 const run=Date.parse(doc?.run_utc),generated=Date.parse(doc?.generated_utc),t=Date.parse(at);
 if(doc?.schema!==1||doc.source!=="ECMWF IFS Open Data / KFS Orages Expert"||doc.experimental!==true||doc.probability!==false||doc.conditional_only!==true||!["3h_samples_h03_h48","discrete_samples_only"].includes(doc.coverage_mode)||!Number.isFinite(now)||!Number.isFinite(t)||!Number.isFinite(run)||!Number.isFinite(generated)||generated<run||generated>now+120000||run>now+120000||now-run>36*3600000||Math.abs(now-t)>12*60000)return no("invalid_or_stale");
 const y=doc.lat,x=doc.lon;
 if(!Array.isArray(y)||!Array.isArray(x)||y.length!==45||x.length!==65||!y.every((v,i)=>v===41+i*.25)||!x.every((v,i)=>v===-6+i*.25)||!Number.isFinite(point?.lat)||!Number.isFinite(point?.lon)||point.lat<41||point.lat>52||point.lon< -6||point.lon>10)return no("outside_or_invalid_grid");
 const steps=Object.entries(doc.steps??{}).map(([k,s])=>({k,s,v:Date.parse(s?.valid_utc)})).filter(o=>/^\d+$/.test(o.k)&&Number(o.k)>=3&&Number(o.k)<=48&&o.v===run+Number(o.k)*3600000&&Date.parse(o.s.convective_interval_start_utc)===o.v-10800000).sort((a,b)=>Math.abs(a.v-t)-Math.abs(b.v-t)||a.v-b.v);
 const best=steps[0];if(!best||Math.abs(best.v-t)>90*60000)return no("no_nearby_valid_time");
 const iy=Math.round((point.lat-41)/.25),ix=Math.round((point.lon+6)/.25),i=iy*x.length+ix;
 const keys=["mucape_jkg","shear_10m_6km_ms","shear_10m_1km_ms","srh_10m_3km_approx_m2s2","surface_lcl_approx_agl_m","severe_environment","lightning_environment","hail_environment","large_hail_environment","tornado_environment","convective_3h_mm"];
 const values={};for(const k of keys){const a=best.s.fields?.[k],v=Array.isArray(a)&&a.length===2925?a[i]:null;values[k]=Number.isFinite(v)&&(k.endsWith("_environment")?Number.isInteger(v)&&v>=0&&v<=3:k==="srh_10m_3km_approx_m2s2"||v>=0)?v:null;}
 const core=["mucape_jkg","shear_10m_6km_ms","severe_environment"];
 const complete=core.every(k=>values[k]!==null);
 return {status:complete?"experimental":"incomplete",environment:{source:doc.source,runAt:doc.run_utc,validAt:best.s.valid_utc,offsetMinutes:Math.round((best.v-t)/60000),gridPoint:{lat:y[iy],lon:x[ix]},resolutionDeg:.25,values,conditionalOnly:true,probability:false,convectiveInterval:{start:best.s.convective_interval_start_utc,end:best.s.valid_utc},warning:"Forecast environment, not storm confirmation; no local operational risk or navigation guidance."}};
}

function annotateEchoes(tracked,doc,now=Date.now()){
 if(tracked?.status!=="experimental"||!Array.isArray(tracked.tracks))return {status:"unavailable",tracks:[]};
 return {status:"experimental",tracks:tracked.tracks.map(t=>({...t,environment:sampleEnvironment(doc,t.latest,t.latest?.at,now),stormConfirmed:false,classification:"precipitation_echo_unconfirmed"}))};
}

export {sampleEnvironment,annotateEchoes};
