// Experimental local translation tracker for CTTH grids, not production ready.
// Requires independent quality masking and geolocation/parallax correction upstream.
// Coordinates are grid indices; dx/dy locate the corresponding previous patch.
// No result means motion is ambiguous or missing, not no convective risk.
// 5x5 patch by default; thermal texture correlation after subtracting each mean.
function trackPatch({current,previous,nx,ny,x,y,radius=2,maxShift=4,stepDeg=.05,dtMinutes=10}){
 if(!Number.isInteger(nx)||!Number.isInteger(ny)||nx<1||ny<1||current?.length!==nx*ny||previous?.length!==nx*ny||!Number.isInteger(x)||!Number.isInteger(y)||!Number.isInteger(radius)||radius<2||radius>4||!Number.isInteger(maxShift)||maxShift<1||maxShift>8||dtMinutes<5||dtMinutes>20||stepDeg!==.05)return null;
 const get=(g,i,j)=>i>=0&&i<nx&&j>=0&&j<ny&&Number.isFinite(g[j*nx+i])&&g[j*nx+i]>=170&&g[j*nx+i]<=330?g[j*nx+i]:NaN;
 if(!Number.isFinite(get(current,x,y)))return null;
 const size=(radius*2+1)**2,candidates=[];
 for(let dy=-maxShift;dy<=maxShift;dy++)for(let dx=-maxShift;dx<=maxShift;dx++){
  const a=[],b=[];
  for(let j=-radius;j<=radius;j++)for(let i=-radius;i<=radius;i++){const v=get(current,x+i,y+j),w=get(previous,x+i+dx,y+j+dy);if(Number.isFinite(v)&&Number.isFinite(w)){a.push(v);b.push(w)}}
  if(a.length<Math.ceil(.8*size)||!Number.isFinite(get(previous,x+dx,y+dy)))continue;
  const ma=a.reduce((p,q)=>p+q,0)/a.length,mb=b.reduce((p,q)=>p+q,0)/b.length;let aa=0,bb=0,ab=0,err=0;
  for(let i=0;i<a.length;i++){const da=a[i]-ma,db=b[i]-mb;aa+=da*da;bb+=db*db;ab+=da*db;err+=(da-db)**2;}
  if(Math.sqrt(aa/a.length)<1.5||Math.sqrt(bb/a.length)<1.5)continue;
  const corr=ab/Math.sqrt(aa*bb),rmse=Math.sqrt(err/a.length);if(!Number.isFinite(corr)||corr<.85||rmse>4)continue;
  candidates.push({dx,dy,corr,rmse,n:a.length,coolingK15:(mb-ma)*15/dtMinutes,centerCoolingK15:(get(previous,x+dx,y+dy)-get(current,x,y))*15/dtMinutes});
 }
 candidates.sort((a,b)=>b.corr-a.corr||a.rmse-b.rmse);
 const best=candidates[0],second=candidates[1];if(!best||best.corr<.9||second&&best.corr-second.corr<.04)return null;
 if(Math.abs(best.coolingK15-best.centerCoolingK15)>4)return null;
 return {...best,motionMatched:true,experimental:true};
}
export {trackPatch};
