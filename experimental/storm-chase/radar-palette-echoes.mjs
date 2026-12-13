/** Storm Chase: experimental connected components of >=15 mm/h precipitation colour classes.
 * Palette verified against scripts/kfs_mf_radar_hd.py on KFS main. PNG classes, not raw measurements or dBZ.
 * Areas approximate in geographic projection. No storm identification or navigation guidance.
 */
function detectRadarEchoes(rgba,w,h){
 if(!Number.isInteger(w)||!Number.isInteger(h)||w<1||h<1||w*h>2300000||rgba?.length!==4*w*h)throw Error("Invalid raster");
 const n=w*h,classes=new Uint8Array(n),visited=new Uint8Array(n),queue=new Int32Array(n);
 const palette=[[72,61,138,190],[33,28,201,210],[0,163,224,230],[0,130,185,235],[255,221,0,245],[255,129,0,250],[193,0,0,255],[125,145,160,100]];
 let unknown=0,covered=0;
 for(let i=0;i<n;i++){const j=i*4,a=rgba[j+3];if(a===0){covered++;continue}let match=-1;for(let k=0;k<palette.length;k++){const p=palette[k];if(a===p[3]&&Math.abs(rgba[j]-p[0])<=3&&Math.abs(rgba[j+1]-p[1])<=3&&Math.abs(rgba[j+2]-p[2])<=3){match=k;break}}if(match<0){unknown++;continue}if(match===7)continue;covered++;classes[i]=match+1;}
 if(unknown/n>.001)return {status:"incompatible_palette",unknownFraction:unknown/n,coverage:covered/n,echoes:[]};
 const echoes=[];let total=0;
 for(let i=0;i<n;i++){if(visited[i]||classes[i]<6)continue;let head=0,tail=1,xx=0,yy=0,area=0,peak=0;queue[0]=i;visited[i]=1;
 while(head<tail){const k=queue[head++],x=k%w,y=Math.floor(k/w),px=(x+.5)*730/w,py=(y+.5)*735/h,lat=51.6-py/65;xx+=px;yy+=py;area+=(730/w/46)*111.195*Math.cos(lat*Math.PI/180)*(735/h/65)*111.195;peak=Math.max(peak,classes[k]);
 for(const j of [x>0?k-1:-1,x<w-1?k+1:-1,y>0?k-w:-1,y<h-1?k+w:-1])if(j>=0&&!visited[j]&&classes[j]>=6){visited[j]=1;queue[tail++]=j;}}
 if(area<8)continue;total++;if(echoes.length<1000)echoes.push({x:xx/tail,y:yy/tail,areaKm2:Math.round(area*10)/10,peakLowerBoundMmH:peak===7?30:15,pixels:tail});
 }
 return {status:total>1000?"limited":"experimental",coverage:covered/n,unknownFraction:unknown/n,echoes,total};
}
export {detectRadarEchoes};
