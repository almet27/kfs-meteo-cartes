function distanceKm(a,b){return Math.hypot((b.lon-a.lon)*111.195*Math.cos((a.lat+b.lat)*Math.PI/360),(b.lat-a.lat)*111.195)}
function driveVirtual(p,heading,speed,minutes){
 if(![p.lat,p.lon,heading,speed,minutes].every(Number.isFinite)||speed<0||speed>90||minutes<0)return null;
 const a=heading*Math.PI/180,km=speed*minutes/60,lat=p.lat+Math.cos(a)*km/111.195,lon=p.lon+Math.sin(a)*km/(111.195*Math.cos(p.lat*Math.PI/180));
 if(lat<47.5||lat>50||lon< -1||lon>2.5)return null;
 return {lat,lon};
}
function echoZone(queue,w,width,height,step){
 if(!queue.length)return "";
 const dx=step/width*161,dy=step/height*162.5;
 const points=queue.map(k=>[220.8+(k%w*step+2.5)/width*161,104+(Math.floor(k/w)*step+2.5)/height*162.5]);
 const cx=points.reduce((s,p)=>s+p[0],0)/points.length,cy=points.reduce((s,p)=>s+p[1],0)/points.length;
 let xx=0,yy=0,xy=0;
 for(const [x,y] of points){xx+=(x-cx)**2;yy+=(y-cy)**2;xy+=(x-cx)*(y-cy)}
 const angle=.5*Math.atan2(2*xy,xx-yy),c=Math.cos(angle),s=Math.sin(angle);
 let u0=Infinity,u1=-Infinity,v0=Infinity,v1=-Infinity;
 const corners=[];
 for(const [x,y] of points)for(const ox of [-dx/2,dx/2])for(const oy of [-dy/2,dy/2]){
  const a=x-cx+ox,b=y-cy+oy,u=a*c+b*s,v=-a*s+b*c;
  corners.push([u,v]);u0=Math.min(u0,u);u1=Math.max(u1,u);v0=Math.min(v0,v);v1=Math.max(v1,v);
 }
 const um=(u0+u1)/2,vm=(v0+v1)/2,rx0=Math.max(dx,(u1-u0)/2),ry0=Math.max(dy,(v1-v0)/2);
 let factor=1;for(const [u,v] of corners)factor=Math.max(factor,Math.hypot((u-um)/rx0,(v-vm)/ry0));
 const rx=rx0*factor+dx*.6,ry=ry0*factor+dy*.6,x=cx+um*c-vm*s,y=cy+um*s+vm*c;
 const f=v=>v.toFixed(3),a=f(angle*180/Math.PI),start=f(x+rx*c)+" "+f(y+rx*s),end=f(x-rx*c)+" "+f(y-rx*s);
 return "M"+start+"A"+f(rx)+" "+f(ry)+" "+a+" 0 1 "+end+"A"+f(rx)+" "+f(ry)+" "+a+" 0 1 "+start+"Z";
}
// Les seuils décrivent une morphologie du composite OPERA. Ils ne mesurent
// ni le nombre d'ascendances, ni la rotation. Travailler avant la limite des 40 échos.
function radarStructures(strong,envelopes,hot,w,h){
 const owner=new Int32Array(w*h).fill(-1),parent=new Int32Array(w*h).fill(-1);
 strong.forEach((c,i)=>{for(const k of c.queue)owner[k]=i});
 envelopes.forEach((c,i)=>{for(const k of c.queue)parent[k]=i});
 const point=c=>({x:c.sx/c.queue.length,y:c.sy/c.queue.length});
 // Pas en km au centre du domaine, sur la grille sous-échantillonnée.
 const dx=3.5*111.195*Math.cos(48.75*Math.PI/180)/w,dy=2.5*111.195/162.5;
 const km=(a,b)=>Math.hypot((a.x-b.x)*dx,(a.y-b.y)*dy);
 const nodes=strong.map(c=>{
  let left=w,right=0,top=h,bottom=0;
  for(const k of c.queue){
   const x=k%w,y=Math.floor(k/w);
   left=Math.min(left,x);right=Math.max(right,x);top=Math.min(top,y);bottom=Math.max(bottom,y);
  }
  return {center:point(c),env:parent[c.queue[0]],maxima:[],
   edge:left<=1||right>=w-2||top<=1||bottom>=h-2,
   margin:Math.min(left*dx,(w-1-right)*dx,top*dy,(h-1-bottom)*dy),
   compact:c.queue.length*dx*dy<=250&&Math.max((right-left+1)*dx,(bottom-top+1)*dy)<=25};
 });
 // Deux maxima à 55 dBZ dans le même écho à 45 dBZ doivent être
 // suffisamment étendus et séparés pour ne pas compter les pixels isolés.
 for(const c of hot.sort((a,b)=>b.queue.length-a.queue.length)){
  const n=nodes[owner[c.queue[0]]];if(!n)continue;
  const p=point(c);if(n.maxima.every(q=>km(p,q)>=8))n.maxima.push(p);
 }
 const seen=new Set();
 for(const root of nodes){
  if(seen.has(root))continue;
  const group=[root];seen.add(root);
  for(const n of group)for(const m of nodes){
   if(seen.has(m)||n.env!==m.env||km(n.center,m.center)>30)continue;
   group.push(m);seen.add(m);
  }
  const cores=group.flatMap(n=>n.maxima.length?n.maxima:[n.center]);
  // Axe principal du groupe en km. Un écho allongé seul ne définit pas une ligne.
  let lineKm=0;
  if(cores.length>=4){
   const cx=cores.reduce((s,p)=>s+p.x,0)/cores.length,cy=cores.reduce((s,p)=>s+p.y,0)/cores.length;
   const xy=cores.map(p=>[(p.x-cx)*dx,(p.y-cy)*dy]);
   let xx=0,yy=0,xySum=0;
   for(const [x,y] of xy){xx+=x*x;yy+=y*y;xySum+=x*y}
   const a=.5*Math.atan2(2*xySum,xx-yy),c=Math.cos(a),s=Math.sin(a);
   const u=xy.map(([x,y])=>x*c+y*s).sort((a,b)=>a-b),length=u.at(-1)-u[0];
   if(length>=50&&u.every((v,i)=>!i||v-u[i-1]<=30)&&xy.every(([x,y])=>Math.abs(y*c-x*s)<=Math.min(8,length*.11)))lineKm=Math.round(length);
  }
  const edge=group.some(n=>n.edge);
  const isolated=cores.length===1&&root.compact&&root.margin>=15&&
   !nodes.some(m=>m!==root&&(m.env===root.env||km(root.center,m.center)<25));
  const structure={cores:cores.length,linked:group.length,lineKm,edge,isolated};
  for(const n of group)n.structure=structure;
 }
 return nodes.map(n=>n.structure);
}
function radarEchoes(rgba,width,height){
 if(width!==644||height!==650||rgba.length!==width*height*4)return [];
 const step=4,w=161,h=162,mask=new Uint8Array(w*h),used=new Uint8Array(w*h);
 const palette=[[246,211,45,235,35],[246,126,37,240,45],[215,43,47,250,55],[177,55,203,255,65]];
 for(let y=0;y<h;y++)for(let x=0;x<w;x++){
  const i=((y*step+2)*width+x*step+2)*4;
  for(const [r,g,b,a,v] of palette)if(Math.abs(rgba[i]-r)<=3&&Math.abs(rgba[i+1]-g)<=3&&Math.abs(rgba[i+2]-b)<=3&&Math.abs(rgba[i+3]-a)<=2){mask[y*w+x]=v;break}
 }
 const out=[];
 function components(threshold,minSize=4){
  used.fill(0);const results=[];
  for(let i=0;i<mask.length;i++){
   if(used[i]||mask[i]<threshold)continue;
   const queue=[i];used[i]=1;let sx=0,sy=0,peak=0;
   for(let j=0;j<queue.length;j++){
    const k=queue[j],x=k%w,y=Math.floor(k/w);sx+=x;sy+=y;peak=Math.max(peak,mask[k]);
    for(let dy=-1;dy<=1;dy++)for(let dx=-1;dx<=1;dx++){const xx=x+dx,yy=y+dy;if(xx<0||xx>=w||yy<0||yy>=h)continue;const n=yy*w+xx;if(mask[n]>=threshold&&!used[n]){used[n]=1;queue.push(n)}}
   }
   if(queue.length>=minSize)results.push({queue,sx,sy,peak,threshold})
  }
  return results;
 }
 const strong=components(45),accepted=new Set(strong.flatMap(c=>c.queue));
 const envelopes=components(35),moderate=envelopes.filter(c=>!c.queue.some(k=>accepted.has(k)));
 const structures=radarStructures(strong,envelopes,components(55,2),w,h);
 strong.forEach((c,i)=>c.structure=structures[i]);
 for(const {queue,sx,sy,peak,threshold,structure} of [...strong,...moderate]){
  const lon=-1+(sx/queue.length*step+2.5)/width*3.5,lat=50-(sy/queue.length*step+2.5)/height*2.5;
  out.push({lat,lon,peak,threshold,structure,zone:echoZone(queue,w,width,height,step),area:queue.length*3.5/width*step*111.195*Math.cos(lat*Math.PI/180)*2.5/height*step*111.195});
 }
 return out.sort((a,b)=>b.area-a.area).slice(0,40);
}
function radarTracks(frames){
 if(frames.length!==3||frames.some((f,i)=>!Array.isArray(f.echoes)||i>0&&f.t-frames[i-1].t!==300000))return [];
 const [old,mid,now]=frames.map(f=>f.echoes);
 function unique(p,arr){const near=arr.filter(q=>q.threshold===p.threshold).map(q=>({q,d:distanceKm(p,q)})).filter(x=>x.d<=14).sort((a,b)=>a.d-b.d);return near.length&&(!near[1]||near[1].d-near[0].d>3)?near[0].q:null}
 return now.map(p=>{
  const b=unique(p,mid);if(!b||unique(b,now)!==p)return {...p,motion:null,trend:mid.some(q=>distanceKm(p,q)<=14)?'indéterminée':'nouveau noyau détecté'};
  const a=unique(b,old);if(!a||unique(a,mid)!==b)return {...p,motion:null,trend:'indéterminée'};
  const ratio=p.area/Math.max(1,a.area),trend=p.peak>a.peak&&ratio>=.8||ratio>=1.5&&p.peak>=a.peak?'renforcement':p.peak<a.peak&&ratio<=1.2||ratio<=.65&&p.peak<=a.peak?'affaiblissement':'peu évolutif';
  const east=(p.lon-a.lon)*111.195*Math.cos(p.lat*Math.PI/180)*6,north=(p.lat-a.lat)*111.195*6,speed=Math.hypot(east,north);
  const e1=(b.lon-a.lon)*111.195*Math.cos(p.lat*Math.PI/180)*12,n1=(b.lat-a.lat)*111.195*12,e2=(p.lon-b.lon)*111.195*Math.cos(p.lat*Math.PI/180)*12,n2=(p.lat-b.lat)*111.195*12;
  const intensityDelta=p.peak-a.peak;
  if(speed<8||speed>130||Math.hypot(e1-e2,n1-n2)>35)return {...p,motion:null,trend,intensityDelta,areaRatio:ratio};
  return {...p,trend,intensityDelta,areaRatio:ratio,motion:{speed,heading:(Math.atan2(east,north)*180/Math.PI+360)%360,lat:p.lat+north*.5/111.195,lon:p.lon+east*.5/(111.195*Math.cos(p.lat*Math.PI/180))}};
 });
}
function cellEnvironment(e,d,at){
 if(!d||Date.parse(d.available_utc)>at||!Array.isArray(d.points))return null;
 const i=d.valid_utc.findIndex(t=>Date.parse(t)>=at&&Date.parse(t)-at<=3600000);
 if(i<0)return null;
 const best=d.points.map(p=>({p,km:distanceKm(e,p)})).sort((a,b)=>a.km-b.km)[0];
 if(!best||best.km>(d.sample_step_deg===.05?5:18))return null;
 const cape=best.p.fields.cape[i];if(!Number.isFinite(cape))return null;
 return {cape,km:best.km,valid:d.valid_utc[i],run:d.run_utc,step:d.sample_step_deg};
}
function closestVirtualApproach(cell,car,heading,speed,observedAt,at){
 if(!cell?.motion||![observedAt,at,cell.motion.speed,cell.motion.heading,cell.lat,cell.lon,car.lat,car.lon,heading,speed].every(Number.isFinite)||at<observedAt||at-observedAt>600000||speed<0||speed>90||cell.motion.speed<8||cell.motion.speed>130)return null;
 const age=(at-observedAt)/60000,horizon=Math.floor(30-age),a=cell.motion.heading*Math.PI/180,rows=[];
 for(let minute=0;minute<=horizon;minute++){
  const km=cell.motion.speed*(minute+age)/60;
  const storm={lat:cell.lat+Math.cos(a)*km/111.195,lon:cell.lon+Math.sin(a)*km/(111.195*Math.cos(cell.lat*Math.PI/180))};
  const vehicle=driveVirtual(car,heading,speed,minute);
  if(!vehicle||storm.lat<47.5||storm.lat>50||storm.lon< -1||storm.lon>2.5)break;
  rows.push({minute,distance:distanceKm(vehicle,storm),storm,vehicle});
 }
 if(rows.length<2)return null;
 const best=rows.reduce((a,b)=>a.distance<=b.distance?a:b);
 return {best,rows,horizon:rows.at(-1).minute,age,atLimit:best.minute===rows.at(-1).minute};
}
function zoneGeometry(e){
 const m=e?.zone?.match(/^M(-?[\d.]+) (-?[\d.]+)A([\d.]+) ([\d.]+) (-?[\d.]+) 0 1 (-?[\d.]+) (-?[\d.]+)A/);
 if(!m)return null;
 const [sx,sy,rx,ry,angle,ex,ey]=m.slice(1).map(Number);
 if(![sx,sy,rx,ry,angle,ex,ey].every(Number.isFinite)||rx<=0||ry<=0)return null;
 const a=angle*Math.PI/180,ca=Math.cos(a),sa=Math.sin(a);
 return {x:(sx+ex)/2,y:(sy+ey)/2,rx,ry,ca,sa,top:Math.hypot(rx*sa,ry*ca)};
}
function attachedTrack(e){
 const g=zoneGeometry(e);
 if(!g||!e.motion||![e.lat,e.lon,e.motion.lat,e.motion.lon,e.motion.speed].every(Number.isFinite)||e.motion.speed<8||e.motion.speed>130)return null;
 const vx=(e.motion.lon-e.lon)*46,vy=-(e.motion.lat-e.lat)*65,L=Math.hypot(vx,vy);
 if(L<.01)return null;
 const ux=vx/L,uy=vy/L,r=1/Math.hypot((ux*g.ca+uy*g.sa)/g.rx,(-ux*g.sa+uy*g.ca)/g.ry);
 const x=g.x+ux*r,y=g.y+uy*r;
 return {x,y,x2:x+vx,y2:y+vy,ux,uy};
}
function evolutionScore(e){
 if(!Number.isFinite(e?.intensityDelta)||!Number.isFinite(e?.areaRatio)||e.areaRatio<=0)return null;
 return Math.max(-5,Math.min(5,Math.round(2*e.intensityDelta/10+3*Math.log2(e.areaRatio))));
}
function matchEcho(p,arr){
 const near=arr.filter(q=>q.threshold===p.threshold).map(q=>({q,d:distanceKm(p,q)})).filter(x=>x.d<=14).sort((a,b)=>a.d-b.d);
 return near.length&&(!near[1]||near[1].d-near[0].d>3)?near[0].q:null;
}
function cellHistory(frames,selected){
 const rows=[...frames].sort((a,b)=>b.t-a.t);if(!rows.length)return [];
 let p=rows[0].echoes.find(e=>e.lat===selected.lat&&e.lon===selected.lon&&e.threshold===selected.threshold);if(!p)return [];
 const out=[{...p,t:rows[0].t}];
 for(let i=1;i<rows.length;i++){
  if(rows[i-1].t-rows[i].t!==300000)break;
  const q=matchEcho(p,rows[i].echoes);if(!q||matchEcho(q,rows[i-1].echoes)!==p)break;
  p=q;out.push({...p,t:rows[i].t});
 }
 return out.reverse();
}
// Même fenêtre de 10 min pour la carte, le volet et la fiche.
// cellHistory impose des associations réciproques et s'arrête aux lacunes.
export function cellNature(frames,e){
 const unknown=reason=>({kind:'unknown',label:'Structure indéterminée',reason});
 const s=e?.structure;
 if(!s||e.threshold!==45)return unknown('Écho modéré de 35 à 44 dBZ. Sa nature orageuse reste incertaine.');
 if(s.edge)return unknown('La structure touche le bord de la zone radar. Une partie peut manquer.');
 const history=cellHistory(frames.slice(-3),e);
 if(history.length<3)return unknown('Il faut trois images successives avec un suivi sans ambiguïté sur 10 min.');
 const shapes=history.map(row=>row.structure);
 if(shapes.some(v=>!v||v.edge))return unknown('Le suivi traverse le bord du domaine radar.');
 if(shapes.every(v=>v.lineKm>0))return {kind:'line',label:'Organisation en ligne',
  reason:s.cores+' noyaux alignés sur environ '+s.lineKm+' km. L’alignement persiste sur les trois dernières images.'};
 if(shapes.every(v=>v.cores>=2)){
  const reason=s.linked>1?s.cores+' noyaux dans une même enveloppe radar à 35 dBZ.':
   s.cores+' maxima distincts à 55 dBZ ou plus dans le même écho.';
  return {kind:'multi',label:'Aspect multicellulaire',reason:reason+' Plusieurs noyaux sont visibles depuis au moins 10 min.'};
 }
 if(shapes.every(v=>v.isolated))return {kind:'mono',label:'Aspect monocellulaire',
  reason:'Un seul noyau compact à 45 dBZ ou plus sur les trois images, sans autre noyau marqué à moins de 25 km.'};
 if(shapes.every(v=>v.cores===1)&&!s.isolated)return unknown('Le noyau est trop étendu, proche d’un autre écho ou trop près du bord pour conclure à une cellule isolée.');
 return unknown('L’organisation des noyaux change au cours des 10 dernières minutes.');
}
function zoneContains(e,lat,lon,dx=0,dy=0){
 const g=zoneGeometry(e);if(!g||![lat,lon,dx,dy].every(Number.isFinite))return false;
 const x=(lon+5.8)*46-g.x-dx,y=(51.6-lat)*65-g.y-dy;
 return ((x*g.ca+y*g.sa)/g.rx)**2+((-x*g.sa+y*g.ca)/g.ry)**2<=1;
}
function cellFlashHistory(history,points,intervals){
 if(history.length<2)return [];
 const out=[];
 for(let i=1;i<history.length;i++){
  const a=history[i-1].t,b=history[i].t;
  let cursor=a;for(const [lo,hi] of [...intervals].sort((x,y)=>x[0]-y[0])){if(lo>cursor)break;if(hi>cursor)cursor=hi;if(cursor>=b)break}
  const complete=cursor>=b;
  let n=0;if(complete)for(const p of points){const t=p.ts*1000;if(t<a||t>=b)continue;const e=t-a<=b-t?history[i-1]:history[i];if(zoneContains(e,p.lat,p.lon))n++}
  out.push({t:b,count:complete?n:null});
 }
 return out;
}
function historicalCityScenario(e,cities,observedAt,at){
 if(!e?.motion||!zoneGeometry(e)||![observedAt,at,e.motion.lat,e.motion.lon,e.motion.speed].every(Number.isFinite)||e.motion.speed<8||e.motion.speed>130||at<observedAt||at-observedAt>600000)return [];
 const age=(at-observedAt)/60000,dx=(e.motion.lon-e.lon)*46/30,dy=-(e.motion.lat-e.lat)*65/30;
 const groups=[[],[]],seen=new Set();
 for(const c of cities){
  if(!Array.isArray(c)||typeof c[0]!=="string"||!Number.isFinite(c[1])||!Number.isFinite(c[2])||zoneContains(e,c[2],c[1],dx*age,dy*age))continue;
  for(let m=Math.ceil(age)+1;m<=60;m++){
   if(!zoneContains(e,c[2],c[1],dx*m,dy*m))continue;
   const key=c[0].toLowerCase();if(seen.has(key))break;seen.add(key);
   const p={lat:e.lat+(e.motion.lat-e.lat)*m/30,lon:e.lon+(e.motion.lon-e.lon)*m/30};
   if(p.lat<47.5||p.lat>50||p.lon< -1||p.lon>2.5)break;
   groups[m<=30?0:1].push({name:c[0],distance:distanceKm(p,{lat:c[2],lon:c[1]}),minute:m});break;
  }
 }
 return groups.map((rows,i)=>({from:i*30,to:(i+1)*30,cities:rows.sort((a,b)=>a.distance-b.distance||a.minute-b.minute).slice(0,5).map(r=>r.name)}));
}
export {evolutionScore,cellHistory,zoneContains,cellFlashHistory,historicalCityScenario,zoneGeometry,attachedTrack,echoZone,distanceKm,driveVirtual,radarEchoes,radarTracks,cellEnvironment,closestVirtualApproach};
