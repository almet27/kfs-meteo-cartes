function roadGraph(d){
 if(d?.schema!==1||d.case!=="laigle-20260814-15"||!(d.requested_snapshot_utc==="2026-08-14T16:00:00Z"||d.provider==="Geofabrik"&&d.snapshot_label==="2026-01-01"&&d.snapshot_precision==="dated regional extract, not exact event date")||d.source!=="OpenStreetMap contributors"||d.license!=="ODbL 1.0"||!Array.isArray(d.ways)||d.ways.length>30000)return null;
 const nodes=new Map(),edges=new Map(),classes=new Set(["primary","secondary","tertiary","unclassified","residential","primary_link","secondary_link","tertiary_link"]);
 const add=(a,b,w)=>{const p=nodes.get(a),q=nodes.get(b),km=Math.hypot((q.lon-p.lon)*111.195*Math.cos((p.lat+q.lat)*Math.PI/360),(q.lat-p.lat)*111.195);if(km<=.00001)return;const es=edges.get(a)||[];if(!es.some(e=>e.to===b))es.push({to:b,km,name:w.name||w.highway});edges.set(a,es)};
 for(const w of d.ways){
  if(!classes.has(w.highway)||!Array.isArray(w.nodes)||!Array.isArray(w.geometry)||w.nodes.length!==w.geometry.length||w.nodes.length<2||!["yes","1","true","no","0","false","-1"].includes(w.oneway))continue;
  if(w.geometry.some((p,i)=>!Array.isArray(p)||p.length!==2||!Number.isFinite(p[0])||!Number.isFinite(p[1])||!Number.isSafeInteger(w.nodes[i])))return null;
  for(let i=0;i<w.nodes.length;i++){const id=w.nodes[i],p=w.geometry[i],q=nodes.get(id);if(q&&(Math.abs(q.lon-p[0])>.000002||Math.abs(q.lat-p[1])>.000002))return null;nodes.set(id,{lon:p[0],lat:p[1]})}
  const forward=w.oneway!=="-1",reverse=w.oneway==="-1"||!["yes","1","true"].includes(w.oneway)&&w.junction!=="roundabout";
  for(let i=1;i<w.nodes.length;i++){const a=w.nodes[i-1],b=w.nodes[i];if([nodes.get(a),nodes.get(b)].some(p=>p.lon<.35||p.lon>.95||p.lat<48.5||p.lat>49))continue;if(forward)add(a,b,w);if(reverse)add(b,a,w)}
 }
 return {nodes,edges};
}
function roadChoices(graph,at,previous=null){
 return (graph?.edges.get(at)||[]).filter(e=>e.to!==previous||graph.edges.get(at).length===1).map(e=>{const a=graph.nodes.get(at),b=graph.nodes.get(e.to);return {...e,heading:(Math.atan2((b.lon-a.lon)*Math.cos(a.lat*Math.PI/180),b.lat-a.lat)*180/Math.PI+360)%360}});
}
function virtualRoadStep(graph,state,minutes,speed){
 if(!graph||!Number.isFinite(minutes)||minutes<0||!Number.isFinite(speed)||speed<0||speed>90||!state)return null;
 let remaining=minutes*speed/60,dist=0,s={...state};
 for(let i=0;i<10000&&remaining>1e-8;i++){
  if(s.to==null){const next=roadChoices(graph,s.at,s.previous);if(next.length!==1)break;s.to=next[0].to;s.progress=0}
  const e=graph.edges.get(s.at)?.find(e=>e.to===s.to);if(!e||!Number.isFinite(s.progress)||s.progress<0||s.progress>e.km)return null;
  const travel=Math.min(remaining,e.km-s.progress);dist+=travel;remaining-=travel;s.progress+=travel;
  if(s.progress>=e.km-1e-8){s.previous=s.at;s.at=s.to;s.to=null;s.progress=0}else break;
 }
 const a=graph.nodes.get(s.at);if(!a)return null;let position={...a};
 if(s.to!=null){const b=graph.nodes.get(s.to),e=graph.edges.get(s.at).find(e=>e.to===s.to),f=s.progress/e.km;position={lat:a.lat+(b.lat-a.lat)*f,lon:a.lon+(b.lon-a.lon)*f}}
 return {state:s,position,distance:dist,remaining,waiting:s.to==null&&roadChoices(graph,s.at,s.previous).length!==1};
}
function nearestRoadNode(graph,p,maxKm=1.5){
 if(!graph||!Number.isFinite(p?.lat)||!Number.isFinite(p?.lon))return null;
 let best=null,dist=maxKm;
 for(const [id,q] of graph.nodes){if(!graph.edges.get(id)?.length)continue;const km=Math.hypot((q.lon-p.lon)*111.195*Math.cos((q.lat+p.lat)*Math.PI/360),(q.lat-p.lat)*111.195);if(km<=dist){dist=km;best={id,position:{...q},km}}}
 return best;
}
function roadHeading(graph,state){
 if(state?.to==null)return null;
 const a=graph?.nodes.get(state.at),b=graph?.nodes.get(state.to);if(!a||!b)return null;
 return (Math.atan2((b.lon-a.lon)*Math.cos(a.lat*Math.PI/180),b.lat-a.lat)*180/Math.PI+360)%360;
}
export {roadGraph,roadChoices,virtualRoadStep,nearestRoadNode,roadHeading};
