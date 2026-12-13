function lightningReplayWindow(m,at){
 if(m?.schema!==1||!["laigle-20260814-15","normandie-20260626-27"].includes(m.case)||m.source!=="EUMETSAT MTG LI LFL"||!Array.isArray(m.frames)||m.frames.length>86||!Number.isFinite(at))return null;
 const from=at-1800000,seen=new Set(),rows=[],start=Date.parse(m.case==="normandie-20260626-27"?"2026-06-26T16:00:00Z":"2026-08-14T16:00:00Z"),end=start+840*60000;
 for(const r of m.frames){
  const a=Date.parse(r?.start_utc),b=Date.parse(r?.end_utc),c=Date.parse(r?.availability_utc);
  if(!Number.isFinite(a)||!Number.isFinite(b)||!Number.isFinite(c)||b-a<570000||b-a>630000||c<b||b<=start||a>=end||r.file!=="li-"+new Date(b).toISOString().slice(0,19).replace(/[-T:]/g,"")+".json"||!Number.isInteger(r.count)||r.count<0||r.count>20000||seen.has(r.file))return null;
  seen.add(r.file);
  if(c<=at&&b>from&&a<at)rows.push(r);
 }
 return {from,at,rows,caseId:m.case};
}
function lightningReplayPoints(window,docs){
 const points=new Map(),intervals=[];
 if(!window||!Array.isArray(docs))return null;
 for(const {row,doc} of docs){
  if(!window.rows.includes(row)||doc?.schema!==1||doc.case!==window.caseId||doc.source!=="EUMETSAT MTG LI LFL"||doc.mode!=="historical_observed"||doc.kind!=="optical_lightning_flash_not_ground_impact"||doc.parallax!=="EUMETSAT-SSP0-ice-CTH-2005-2018"||doc.start_utc!==row.start_utc||doc.end_utc!==row.end_utc||doc.availability_utc!==row.availability_utc||!Array.isArray(doc.points)||doc.points.length!==row.count)continue;
  const a=Date.parse(row.start_utc),b=Date.parse(row.end_utc);
  if(doc.points.some(p=>!Number.isFinite(p?.lat)||!Number.isFinite(p?.lon)||p.lat<47.5||p.lat>50||p.lon< -1||p.lon>2.5||!Number.isInteger(p.ts)||p.ts*1000<a||p.ts*1000>=b||typeof p.id!=="string"))continue;
  intervals.push([Math.max(a,window.from),Math.min(b,window.at)]);
  for(const p of doc.points)if(p.ts*1000>=window.from&&p.ts*1000<=window.at)points.set(p.id,p);
 }
 let covered=0,cursor=window.from;
 for(const [a,b] of intervals.sort((x,y)=>x[0]-y[0])){if(b>cursor){covered+=b-Math.max(a,cursor);cursor=b}}
 return {points:[...points.values()],coverage:covered/1800000,decoded:intervals.length};
}
export {lightningReplayWindow,lightningReplayPoints};

function lightningHistory(m,at,start){
 if(!m||!Array.isArray(m.frames)||!Number.isFinite(at)||!Number.isFinite(start)||at<start)return [];
 const rows=[];
 for(const r of m.frames){
  const a=Date.parse(r.start_utc),b=Date.parse(r.end_utc),c=Date.parse(r.availability_utc);
  if(![a,b,c].every(Number.isFinite)||b<=a||c<b||!Number.isInteger(r.count)||r.count<0||b<=start||c>at)continue;
  rows.push({a,b,c,count:r.count});
 }
 return rows.sort((a,b)=>a.b-b.b);
}
export {lightningHistory};
