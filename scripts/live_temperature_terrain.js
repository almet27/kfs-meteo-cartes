/* KFS Live : interpolation d'altitude expérimentale, sans altérer les stations.
 * DEM Mapzen Terrain Tiles, source : https://github.com/tilezen/joerd/blob/master/docs/attribution.md
 * L'altitude est en mètres dans la projection de la carte. La pente, positive
 * ou négative, est estimée sur les observations, jamais imposée.
 */
function kfsTemperatureTerrainModel(points, altitude, radius=62) {
  const r2=radius*radius;
  const pts=points.map(p=>({...p,z:altitude(p.x,p.y)})).filter(p=>Number.isFinite(p.z)&&p.z>-100&&p.z<5000);
  // Same distance weighting as original surface. A slope needs enough independent
  // nearby observations and altitude variation; extrapolation is curtailed.
  function estimate(x,y,z,near,skip=null) {
    let n=0,w=0,w2=0,v=0,h=0,h2=0,hv=0,zmin=Infinity,zmax=-Infinity;
    for(const p of near){
      if(p===skip)continue;
      const d=(p.x-x)**2+(p.y-y)**2;
      if(d>r2)continue;
      const q=1/(d+16);
      n++;w+=q;w2+=q*q;v+=q*p.v;h+=q*p.z;h2+=q*p.z*p.z;hv+=q*p.z*p.v;
      zmin=Math.min(zmin,p.z);zmax=Math.max(zmax,p.z);
    }
    if(!w)return null;
    const base=v/w,mean=h/w,variance=Math.max(0,h2/w-mean*mean);
    if(n<6||w*w/w2<3.5||zmax-zmin<250||variance<10000)return {base,correction:0,eligible:false};
    const cov=hv/w-mean*base;
    const slope=Math.max(-.012,Math.min(.012,cov/(variance+6400)));
    const limited=Math.max(zmin-250,Math.min(zmax+250,z));
    const correction=Math.max(-4,Math.min(4,slope*(limited-mean)));
    return {base,correction,eligible:true,slope};
  }
  // Withheld-station validation prevents imposing a generic lapse rate or
  // extrapolating valley inversions into areas without observational support.
  for(const p of pts){
    const e=estimate(p.x,p.y,p.z,pts,p);
    if(e?.eligible){
      p.cvBase=Math.abs(e.base-p.v);
      p.cvTerrain=Math.abs(e.base+e.correction-p.v);
    }
  }
  const eligible=pts.filter(p=>Number.isFinite(p.cvBase));
  const stats={stations:pts.length,validated:eligible.length,baseMAE:eligible.length?eligible.reduce((a,p)=>a+p.cvBase,0)/eligible.length:null,terrainMAE:eligible.length?eligible.reduce((a,p)=>a+p.cvTerrain,0)/eligible.length:null};
  // Space buckets keep the per-pixel search bounded.
  const cell=36,buckets=new Map(),memo=new Map();
  for(const p of pts){const k=Math.floor(p.x/cell)+':'+Math.floor(p.y/cell);if(!buckets.has(k))buckets.set(k,[]);buckets.get(k).push(p);}
  function local(x,y){
    const bx=Math.floor(x/cell),by=Math.floor(y/cell),key=bx+':'+by;
    if(!memo.has(key)){
      const a=[];for(let dy=-2;dy<=2;dy++)for(let dx=-2;dx<=2;dx++)for(const p of buckets.get((bx+dx)+':'+(by+dy))||[])a.push(p);
      memo.set(key,a);
    }
    return memo.get(key);
  }
  function correction(x,y){
    const z=altitude(x,y);if(!Number.isFinite(z)||z< -100||z>5000)return 0;
    const near=local(x,y),e=estimate(x,y,z,near);
    if(!e?.eligible)return 0;
    let a=0,b=0,w=0,n=0;
    for(const p of near){
      if(!Number.isFinite(p.cvBase))continue;
      const d=(p.x-x)**2+(p.y-y)**2;if(d>r2)continue;
      const q=1/(d+100);w+=q;a+=q*p.cvBase;b+=q*p.cvTerrain;n++;
    }
    if(n<5||!w||a<=0)return 0;
    // Shrink at the boundaries of validated areas; no adjustment if local
    // withholding tests show no benefit.
    const gain=(a-b)/a;
    const trust=Math.max(0,Math.min(1,(gain-.03)/.22));
    return trust*e.correction;
  }
  return {correction,stats};
}
