/** Experimental tracking of categorical precipitation echoes, not individual storms.
 * No quantitative mean rate inferred from PNG classes; no forecast or navigation.
 * Motion only after three consecutive frames with coherent one-to-one associations.
 */
function trackPaletteEchoes(frames,now=Date.now()){
 const bad=status=>({status,tracks:[]});
 if(!Array.isArray(frames)||frames.length<2||frames.length>3||!Number.isFinite(now))return bad("invalid");
 const valid=e=>e&&Number.isFinite(e.x)&&e.x>=0&&e.x<=730&&Number.isFinite(e.y)&&e.y>=0&&e.y<=735&&Number.isFinite(e.areaKm2)&&e.areaKm2>=8&&[15,30].includes(e.peakLowerBoundMmH);
 const times=frames.map(f=>Date.parse(f?.at));
 if(times.some((t,i)=>!Number.isFinite(t)||(i&&t-times[i-1]!==300000))||now-times.at(-1)>720000||times.at(-1)>now+120000)return bad("stale_or_gap");
 if(frames.some(f=>!Number.isFinite(f.coverage)||f.coverage<.85||f.coverage>1||!Array.isArray(f.echoes)||f.echoes.length>1000||!f.echoes.every(valid)))return bad("coverage_or_invalid");
 const distance=(a,b)=>{const dy=(b.y-a.y)*111.195/65,dx=(b.x-a.x)*111.195*Math.cos((51.6-(a.y+b.y)/130)*Math.PI/180)/46;return Math.hypot(dx,dy)};
 const bearing=(a,b)=>{const dy=-(b.y-a.y)*111.195/65,dx=(b.x-a.x)*111.195*Math.cos((51.6-(a.y+b.y)/130)*Math.PI/180)/46;return (Math.atan2(dx,dy)*180/Math.PI+360)%360};
 let tracks=frames[0].echoes.map(e=>({history:[{...e,at:frames[0].at}],state:"initial"}));
 for(let k=1;k<frames.length;k++){
  const old=tracks,fresh=frames[k].echoes,byOld=old.map(()=>[]),byNew=fresh.map(()=>[]);
  for(let i=0;i<old.length;i++)for(let j=0;j<fresh.length;j++){
    const a=old[i].history.at(-1),b=fresh[j];
    if(distance(a,b)<=14.5){byOld[i].push(j);byNew[j].push(i)}
  }
  tracks=fresh.map((e,j)=>{
   const p={...e,at:frames[k].at},m=byNew[j];
   if(m.length===1&&byOld[m[0]].length===1)return {history:[...old[m[0]].history,p],state:"matched",association:{predecessors:1,successors:1}};
   const split=m.some(i=>byOld[i].length>1);
   const state=!m.length?"new_detection":m.length>1&&split?"ambiguous":m.length>1?"possible_merge":"possible_split";
   return {history:[p],state,association:{predecessors:m.length,successors:m.length?Math.max(...m.map(i=>byOld[i].length)):0}};
  });
 }
 return {status:"experimental",tracks:tracks.map(t=>{
  const h=t.history,a=h[0],b=h.at(-1);let motion=null,areaTrend=null,variability=null;
  if(h.length===3){
   const speeds=[distance(h[0],h[1])*12,distance(h[1],h[2])*12];
   const dirs=[bearing(h[0],h[1]),bearing(h[1],h[2])];
   const delta=Math.abs(((dirs[0]-dirs[1]+540)%360)-180);
   const ratio=b.areaKm2/a.areaKm2;
   variability={minSpeedKmh:Math.round(Math.min(...speeds)),maxSpeedKmh:Math.round(Math.max(...speeds)),bearingChangeDeg:speeds.every(v=>v>=12)?Math.round(delta):null};
   areaTrend={percent:Math.round((ratio-1)*100),signal:ratio>=1.2?"expanding":ratio<=.8?"shrinking":"uncertain"};
   if(speeds.every(s=>s>=12)&&Math.abs(speeds[0]-speeds[1])<=20&&delta<=30&&distance(a,b)>=2)motion={speedKmh:Math.round(distance(a,b)*6),bearingDeg:Math.round(bearing(a,b))%360,confidence:"consistent_unvalidated",minutes:10};
  }
  return {...t,latest:b,motion,areaTrend,variability,classification:"precipitation_echo_unconfirmed"};
 })};
}
export {trackPaletteEchoes};
