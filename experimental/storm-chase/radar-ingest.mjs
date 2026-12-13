/** Prototype indépendant. Grille numérique géoréférencée de taux de pluie en mm/h, jamais dBZ.
 * Les pixels absents doivent être NaN. Cellules = échos de précipitations, pas orages confirmés.
 * Surface par pixel constante : uniquement pour une grille à aire uniforme vérifiée.
 * Aucun décodage PNG, aucune utilisation opérationnelle. Seuils exploratoires non calibrés.
 */
function segmentRainGrid(grid,options={}){
 const {width:w,height:h,rates,cellKm2,latitudes,longitudes}=grid??{};
 const threshold=options.thresholdMmH??10,minArea=options.minAreaKm2??4;
 if(!Number.isInteger(w)||!Number.isInteger(h)||w<1||h<1||w*h>4000000||rates?.length!==w*h||latitudes?.length!==w*h||longitudes?.length!==w*h||!(Number.isFinite(cellKm2)&&cellKm2>0)||!Number.isFinite(threshold)||threshold<=0||!Number.isFinite(minArea)||minArea<=0)throw Error("Invalid georeferenced precipitation grid");
 const n=w*h,seen=new Uint8Array(n),queue=new Int32Array(n),cells=[];let valid=0;
 const usable=i=>Number.isFinite(rates[i])&&rates[i]>=0&&Number.isFinite(latitudes[i])&&Math.abs(latitudes[i])<=90&&Number.isFinite(longitudes[i])&&Math.abs(longitudes[i])<=180;
 for(let i=0;i<n;i++)if(usable(i))valid++;
 for(let i=0;i<n;i++){
  if(seen[i]||!usable(i)||rates[i]<threshold)continue;
  let head=0,tail=1,sum=0,lat=0,lonX=0,lonY=0,max=0;queue[0]=i;seen[i]=1;
  while(head<tail){
   const j=queue[head++],r=rates[j],x=j%w,y=Math.floor(j/w),lon=longitudes[j]*Math.PI/180;
   sum+=r;lat+=latitudes[j];lonX+=Math.cos(lon);lonY+=Math.sin(lon);max=Math.max(max,r);
   for(const k of [x>0?j-1:-1,x<w-1?j+1:-1,y>0?j-w:-1,y<h-1?j+w:-1]){
    if(k<0||seen[k]||!usable(k)||rates[k]<threshold)continue;seen[k]=1;queue[tail++]=k;
   }
  }
  if(tail*cellKm2>=minArea)cells.push({lat:lat/tail,lon:Math.atan2(lonY,lonX)*180/Math.PI,areaKm2:tail*cellKm2,maxRateMmH:max,meanRateMmH:sum/tail,pixels:tail,classification:"precipitation_echo_unconfirmed"});
 }
 return {status:"experimental",coverage:valid/n,thresholdMmH:threshold,minAreaKm2:minArea,cells};
}

function radarFrames(manifest,now=Date.now()){
 if(manifest?.schema!==1||manifest.source!=="Météo-France ACRR 500m"||manifest.web_projection!=="KFS-stations-730x735-v2"||manifest.render_unit!=="mm/h equivalent over 5 min"||!Array.isArray(manifest.web_frames)||!Number.isFinite(now))return {status:"invalid",frames:[]};
 const frames=manifest.web_frames.filter(f=>{const t=Date.parse(f.observation_utc);return Number.isFinite(t)&&t<=now+120000&&f.palette==="piaf-wcs-v1"&&/^radar-\d{12}-2920\.png$/.test(f.hd_file)&&f.hd_file==="radar-"+new Date(t).toISOString().slice(0,16).replace(/[-T:]/g,"")+"-2920.png";}).sort((a,b)=>Date.parse(a.observation_utc)-Date.parse(b.observation_utc));
 const unique=[...new Map(frames.map(f=>[Date.parse(f.observation_utc),f])).values()];const last=unique.at(-1),latest=Date.parse(manifest.derniere_observation_utc);
 if(!last||Date.parse(last.observation_utc)!==latest||now-latest>12*60000)return {status:"stale_or_missing",frames:[]};
 const pair=unique.slice(-2);if(pair.length!==2||Date.parse(pair[1].observation_utc)-Date.parse(pair[0].observation_utc)!==300000)return {status:"gap",frames:[]};
 return {status:"experimental",frames:pair.map(f=>({at:f.observation_utc,file:f.hd_file,measurement:"rain_rate_mm_h_equivalent",projection:manifest.web_projection,palette:f.palette}))};
}

export {segmentRainGrid,radarFrames};
