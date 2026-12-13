/** KFS Storm Chase — prototype indépendant, non déployé.
 * Entrée : deux frames de détections radar normalisées (UTC, centroïdes, km², dBZ).
 * Aucun accès aux données réelles ni calcul d’itinéraire. Une nouvelle détection
 * n’est pas une preuve d’initiation convective. Mouvement sur 2 images : faible confiance.
 * Ne jamais utiliser ce module pour la navigation ou les décisions de sécurité.
 */
function distanceKm(a,b){const r=Math.PI/180,dy=(b.lat-a.lat)*r,dx=(b.lon-a.lon)*r;const h=Math.sin(dy/2)**2+Math.cos(a.lat*r)*Math.cos(b.lat*r)*Math.sin(dx/2)**2;return 6371*2*Math.asin(Math.sqrt(Math.min(1,h)));}

function bearing(a,b){const r=Math.PI/180,l=(b.lon-a.lon)*r,x=Math.sin(l)*Math.cos(b.lat*r),y=Math.cos(a.lat*r)*Math.sin(b.lat*r)-Math.sin(a.lat*r)*Math.cos(b.lat*r)*Math.cos(l);return (Math.atan2(x,y)/r+360)%360;}

function validCell(c){return c&&Number.isFinite(c.lat)&&Math.abs(c.lat)<=90&&Number.isFinite(c.lon)&&Math.abs(c.lon)<=180&&Number.isFinite(c.areaKm2)&&c.areaKm2>0&&Number.isFinite(c.maxDbz);}

function matchCells(previous,current,now=Date.now()){if(!Array.isArray(previous?.cells)||!Array.isArray(current?.cells)||!Number.isFinite(now))return {status:"invalid",tracks:[]};const a=Date.parse(previous.at),b=Date.parse(current.at),minutes=(b-a)/60000;if(!Number.isFinite(minutes)||minutes<2||minutes>15||now-b>12*60000||b>now+60000)return {status:"stale_or_gap",tracks:[]};const old=previous.cells.filter(validCell),fresh=current.cells.filter(validCell),gate=2+minutes*2.5;const candidates=[];for(let i=0;i<old.length;i++)for(let j=0;j<fresh.length;j++){const d=distanceKm(old[i],fresh[j]);if(d<=gate)candidates.push({i,j,d});}const countOld=new Map(),countNew=new Map();for(const e of candidates){countOld.set(e.i,(countOld.get(e.i)||0)+1);countNew.set(e.j,(countNew.get(e.j)||0)+1);}const tracks=fresh.map((c,j)=>{const edges=candidates.filter(e=>e.j===j);const base={lat:c.lat,lon:c.lon,areaKm2:c.areaKm2,maxDbz:c.maxDbz,at:current.at};if(edges.length!==1||countOld.get(edges[0]?.i)!==1)return {...base,state:edges.length?"ambiguous":"new_detection",motion:null,trend:null};const e=edges[0],p=old[e.i],deltaDbz=c.maxDbz-p.maxDbz,areaRatio=c.areaKm2/p.areaKm2;return {...base,state:"matched",motion:{speedKmh:Math.round(e.d*60/minutes),bearingDeg:e.d>=1?Math.round(bearing(p,c)):null,samples:2,confidence:"low"},trend:{deltaDbz,areaRatio,signal:deltaDbz>=3&&areaRatio>=1.15?"strengthening":deltaDbz<=-3&&areaRatio<=.85?"weakening":"uncertain"}};});return {status:"experimental",tracks};}

export {matchCells};
