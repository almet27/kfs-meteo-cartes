/** Numerical IFS grid visualization. Not observations, hazard thresholds or storm probabilities. Null cells remain transparent. */
function environmentMap(doc,step,key,now=Date.now()){
 const bad=status=>({status,cells:[]});
 const specs={mucape_jkg:{levels:[0,100,500,1000,2000,3000],unit:"J/kg",label:"MUCAPE"},shear_10m_6km_ms:{levels:[0,10,15,20,25,30],unit:"m/s",label:"Cisaillement 10 m – 6 km"},shear_10m_1km_ms:{levels:[0,5,10,15,20,25],unit:"m/s",label:"Cisaillement 10 m – 1 km"},surface_lcl_approx_agl_m:{levels:[0,500,1000,1500,2000,2500],unit:"m",label:"LCL approximatif"}};
 const spec=Object.hasOwn(specs,key)?specs[key]:null,run=Date.parse(doc?.run_utc),generated=Date.parse(doc?.generated_utc),s=doc?.steps?.[step],valid=Date.parse(s?.valid_utc);
 if(!spec||!Number.isFinite(now)||!Number.isFinite(run)||!Number.isFinite(generated)||!Number.isFinite(valid)||run>generated||generated>now+120000||now-run>129600000||valid<now-10800000||valid>now+10800000)return bad("invalid_or_stale");
 if(doc.schema!==1||doc.source!=="ECMWF IFS Open Data / KFS Orages Expert"||doc.experimental!==true||doc.probability!==false||doc.conditional_only!==true||doc.coverage_mode!=="3h_samples_h03_h48"||!/^\d+$/.test(step)||Number(step)<3||Number(step)>48||valid!==run+Number(step)*3600000||!Array.isArray(doc.lat)||doc.lat.length!==45||!doc.lat.every((v,i)=>v===41+i*.25)||!Array.isArray(doc.lon)||doc.lon.length!==65||!doc.lon.every((v,i)=>v===-6+i*.25))return bad("invalid_grid");
 const a=s.fields?.[key];if(!Array.isArray(a)||a.length!==2925)return bad("missing_field");
 const cells=[];let missing=0,visible=0;
 for(let iy=0;iy<45;iy++)for(let ix=0;ix<65;ix++){
 const x=(doc.lon[ix]-.125+5.8)*46,y=(51.6-doc.lat[iy]-.125)*65;
 if(x+11.5<=0||x>=730||y+16.25<=0||y>=735)continue;visible++;
 const v=a[iy*65+ix];
 if(!Number.isFinite(v)||v<0){missing++;continue}
 let level=0;for(let j=1;j<spec.levels.length;j++)if(v>=spec.levels[j])level=j;
 cells.push({x,y,level});
 }
 return {status:"experimental",cells,missing,visible,levels:spec.levels,label:spec.label,unit:spec.unit,validAt:s.valid_utc,runAt:doc.run_utc};
}
export {environmentMap};
