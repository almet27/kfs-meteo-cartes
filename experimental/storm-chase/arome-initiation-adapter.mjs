/** Storm Chase: adapter for existing KFS ARÔME HD initiation diagnostic.
 * Schema checked against scripts/generate_arome_initiation.py on KFS main.
 * Sparse candidate grid is NOT a complete CAPE map. No listed candidate does not mean safe.
 * Time and quality gates are provisional; no routing or operational guidance.
 */
function sampleInitiation(manifest,frame,point,at,now=Date.now()){
 const absent=status=>({status,signal:null});
 const run=Date.parse(manifest?.run_utc),generated=Date.parse(manifest?.generated_utc),valid=Date.parse(frame?.valid_utc),t=Date.parse(at);
 if(manifest?.schema!==1||manifest.diagnostic_version!==2||manifest.source!=="Météo-France ARÔME 0.01 SP1/SP2"||!Number.isFinite(now)||!Number.isFinite(run)||!Number.isFinite(generated)||!Number.isFinite(valid)||!Number.isFinite(t)||run>generated||generated>now+120000||now-run>12*3600000||Math.abs(now-t)>720000||Math.abs(valid-t)>1800000)return absent("invalid_or_stale");
 if(frame.schema!==1||Date.parse(frame.run_utc)!==run||!Number.isFinite(frame.coverage)||frame.coverage<.8||frame.coverage>1||!Array.isArray(manifest.frames)||!manifest.frames.some(f=>Date.parse(f.valid_utc)===valid&&f.coverage===frame.coverage&&f.cin_available===frame.cin_available&&Number.isInteger(f.hour)&&valid===run+f.hour*3600000)||!Array.isArray(frame.cells)||frame.cells.length>70400)return absent("incoherent_frame");
 if(JSON.stringify(manifest.bounds)!=="[-6,10,41,52]"||JSON.stringify(manifest.origin)!=="[-6,52]"||Math.abs(manifest.resolution_degrees-.05)>1e-8||!Number.isFinite(point?.lon)||!Number.isFinite(point?.lat))return absent("invalid_grid");
 const x=Math.floor((point.lon+6)/.05+1e-8),y=Math.floor((52-point.lat)/.05+1e-8);
 if(x<0||x>=320||y<0||y>=220)return absent("outside_grid");
 const seen=new Set();let hit=null;
 for(const c of frame.cells){if(!Array.isArray(c)||c.length!==3||!Number.isInteger(c[0])||!Number.isInteger(c[1])||c[0]<0||c[0]>=320||c[1]<0||c[1]>=220||![1,2].includes(c[2]))return absent("invalid_cells");const key=c[0]+":"+c[1];if(seen.has(key))return absent("duplicate_cell");seen.add(key);if(c[0]===x&&c[1]===y)hit=c[2];}
 return {status:"experimental",signal:hit===2?"strong_candidate":hit===1?"candidate":"not_listed_unknown_local_coverage",source:manifest.source,validAt:frame.valid_utc,runAt:manifest.run_utc,offsetMinutes:Math.round((valid-t)/60000),cinAvailable:frame.cin_available===true,verticalVelocityAvailable:frame.sources?.vertical_velocity===true,conditionalOnly:true,probability:false,cell:{x,y,west:-6+x*.05,north:52-y*.05},warning:"Uncalibrated model candidate. Absence of a listed cell does not establish absence of convection."};
}

export {sampleInitiation};
