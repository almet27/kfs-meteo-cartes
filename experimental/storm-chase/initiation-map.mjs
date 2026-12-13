/** Read-only model initiation overlay; not observed cells, not a probability.
 * Sparse 0.05 degree grid; empty cells do not establish absence of convection.
 */
function initiationMap(manifest,frame,now=Date.now()){
 const bad=status=>({status,cells:[]});
 const run=Date.parse(manifest?.run_utc),generated=Date.parse(manifest?.generated_utc),at=Date.parse(frame?.valid_utc);
 if(!Number.isFinite(now)||!Number.isFinite(run)||!Number.isFinite(generated)||!Number.isFinite(at)||run>generated||generated>now+120000||now-run>43200000||at<now-3600000||at>now+14400000)return bad("stale");
 if(manifest.schema!==1||manifest.diagnostic_version!==2||manifest.source!=="Météo-France ARÔME 0.01 SP1/SP2"||JSON.stringify(manifest.bounds)!=="[-6,10,41,52]"||JSON.stringify(manifest.origin)!=="[-6,52]"||Math.abs(manifest.resolution_degrees-.05)>1e-8||frame.schema!==1||Date.parse(frame.run_utc)!==run||!Number.isFinite(frame.coverage)||frame.coverage<.8||frame.coverage>1||!Array.isArray(manifest.frames)||!manifest.frames.some(f=>Date.parse(f.valid_utc)===at&&f.coverage===frame.coverage&&f.cin_available===frame.cin_available&&Number.isInteger(f.hour)&&run+f.hour*3600000===at)||!Array.isArray(frame.cells)||frame.cells.length>70400)return bad("invalid");
 const seen=new Set(),cells=[];
 for(const c of frame.cells){
 if(!Array.isArray(c)||c.length!==3||!Number.isInteger(c[0])||!Number.isInteger(c[1])||c[0]<0||c[0]>=320||c[1]<0||c[1]>=220||![1,2].includes(c[2]))return bad("invalid_cell");
 const id=c[1]*320+c[0];if(seen.has(id))return bad("duplicate");seen.add(id);
 const x=(-6+c[0]*.05+5.8)*46,y=(51.6-(52-c[1]*.05))*65;
 if(x+2.3<=0||x>=730||y+3.25<=0||y>=735)continue;
 cells.push({x,y,level:c[2]});
 }
 return {status:"experimental",cells,validAt:frame.valid_utc,runAt:manifest.run_utc,coverage:frame.coverage,cinAvailable:frame.cin_available===true};
}
export {initiationMap};
