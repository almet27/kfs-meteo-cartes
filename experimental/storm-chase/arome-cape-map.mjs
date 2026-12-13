/** Experimental ARÔME CAPE_INS mean grid. No storm probabilities or route guidance. */
function aromeCapeMap(d,now=Date.now()){
 const bad=status=>({status,cells:[]});
 const run=Date.parse(d?.run_utc),valid=Date.parse(d?.valid_utc),generated=Date.parse(d?.generated_utc);
 if(!Number.isFinite(now)||!Number.isFinite(run)||!Number.isFinite(valid)||!Number.isFinite(generated)||run>generated||generated>now+120000||now-run>43200000||valid<now-3600000||valid>now+7200000||valid<=run)return bad("stale");
 if(d.schema!==1||d.experimental!==true||d.source!=="Météo-France ARÔME HD SP2"||d.width!==320||d.height!==220||d.resolution_degrees!==.05||d.native_resolution_degrees!==.01||JSON.stringify(d.origin_center)!=="[-5.98,51.98]"||d.row_order!=="north_to_south"||d.aggregation!=="mean of 5x5 source points, >=20 valid")return bad("invalid_grid");
 const f=d.fields?.cape,m=f?.metadata,a=f?.values;
 if(m?.short_name!=="CAPE_INS"||m.units!=="m**2 s**-2"||m.discipline!==0||m.category!==7||m.parameter!==6||!Array.isArray(a)||a.length!==70400||!Number.isFinite(f.coverage)||f.coverage<.8||f.coverage>1)return bad("invalid_field");
 const levels=[0,100,500,1000,2000,3000],paths=levels.map(()=>[]);let count=0,visible=0,missing=0;
 for(let y=0;y<220;y++)for(let x=0;x<320;x++){
  const v=a[y*320+x];if(v!==null&&(!Number.isFinite(v)||v<0||v>15000))return bad("invalid_value");
  if(v!==null)count++;
  const px=(-5.98+x*.05-.025+5.8)*46,py=(51.6-(51.98-y*.05+.025))*65;
  if(px+2.3<=0||px>=730||py+3.25<=0||py>=735)continue;visible++;
  if(v===null){missing++;continue}
  let l=0;for(let i=1;i<levels.length;i++)if(v>=levels[i])l=i;
  // Group adjacent same-category cells into horizontal runs to reduce SVG size.
  const row=paths[l],last=row.at(-1);
  if(last&&last.y===y&&last.end===x-1){last.end=x;last.w+=2.3}
  else row.push({x:px,py,y,end:x,w:2.3});
 }
 if(count/a.length<.8||Math.abs(count/a.length-f.coverage)>.00002)return bad("coverage");
 return {status:"experimental",levels,paths:paths.map(p=>p.map(c=>"M"+c.x.toFixed(2)+" "+c.py.toFixed(2)+"h"+c.w.toFixed(2)+"v3.25h-"+c.w.toFixed(2)+"Z").join(" ")),visible,missing,validAt:d.valid_utc,runAt:d.run_utc,coverage:f.coverage};
}
export {aromeCapeMap};
