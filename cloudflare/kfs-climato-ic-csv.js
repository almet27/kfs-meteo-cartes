async function kfsWebIcCsvV1(city,year,month,rubrique,base){
 const id=city.icStationId;if(!/^[A-Za-z0-9_-]{1,40}$/.test(id||""))return base;
 const supported=["bilan","complet","mensuel","journalier","diagrammes","temperature","pluie","vent","static"];if(!supported.includes(rubrique))return base;
 const current=new Intl.DateTimeFormat("sv-SE",{timeZone:"Europe/Paris",year:"numeric",month:"2-digit"}).format(new Date());
 const ym=month==="annee"?null:month==="en_cours"?current:String(year)+"-"+String(Number(month)).padStart(2,"0");
 if(ym&&!ym.startsWith(String(year)+"-"))return base;
 try{
 const res=await fetch("https://raw.githubusercontent.com/almet27/kfs-meteo-cartes/main/climato/infoclimat/daily/"+id+"/"+year+".json",{cf:{cacheEverything:true,cacheTtlByStatus:{"200-299":120,"400-599":0}},signal:AbortSignal.timeout(5000)});
 if(!res.ok)return base;const data=await res.json();
 if(data.schema!==1||data.station?.id!==id||!["0","1"].includes(data.station.license)||data.year!==year||data.timezone!=="UTC"||!Array.isArray(data.days)||data.days.length>366)return base;
 const val=(v,lo,hi)=>typeof v==="number"&&Number.isFinite(v)&&v>=lo&&v<=hi;
 const dates=new Set(),days=[];
 for(const d of data.days){
 if(typeof d.date!=="string"||!/^\d{4}-\d{2}-\d{2}$/.test(d.date)||!d.date.startsWith(String(year)+"-")||dates.has(d.date)||!(Number.isInteger(d.n_obs)&&d.n_obs>=24)||!val(d.tn,-50,55)||!val(d.tx,d.tn,55)||!val(d.tm,d.tn,d.tx))continue;
 dates.add(d.date);if(ym&&!d.date.startsWith(ym))continue;
 days.push({date:d.date,tn:d.tn,tx:d.tx,tm:d.tm,rr:val(d.rr,0,2000)?d.rr:null,wind:null,gust:null});
 }
 if(!days.length)return base;days.sort((a,b)=>a.date.localeCompare(b.date));
 const expected=ym?new Date(Date.UTC(year,Number(ym.slice(5)),0)).getUTCDate():(Date.UTC(year+1,0,1)-Date.UTC(year,0,1))/86400000;
 const a=kfsQAggregate(days),series=kfsWebSeries(days,year,ym?Number(ym.slice(5)):0);
 const cover=days.length+"/"+expected+" jours du calendrier · bilan partiel, UTC, sans extrapolation.";
 const label="Complément CSV Infoclimat — "+(ym||year);
 const fmt=(v,u)=>Number.isFinite(v)?kfsQR(v,u):"indisponible";
 if(base){
 // Preserve existing historical statistics; fill only unreported diagram cells.
 if(base.series?.kind===series.kind&&Array.isArray(base.series.rows)){
 const byLabel=new Map(series.rows.filter(r=>r.days>0).map(r=>[r.label,r]));
 for(const row of base.series.rows){const added=byLabel.get(row.label);if(added&&row.tn==null&&row.tm==null&&row.tx==null&&row.rr==null)Object.assign(row,added);}
 }
 base.description=(base.description||"")+"\nComplément CSV : "+days[0].date+" au "+days[days.length-1].date+" · "+days.length+" jours supplémentaires importés (distincts du bilan mensuel).";
 if(!base.series&&["mensuel","journalier","diagrammes","temperature","pluie","vent"].includes(rubrique)&&ym)base.series=series;
 base.fields=[...(base.fields||[]),{name:label,value:cover+" T° min. "+fmt(a.mostCold?.tn," °C")+", max. "+fmt(a.mostHot?.tx," °C")+", pluie observée "+fmt(a.rainSum," mm")+", "+a.frost+" jours de gel observés. Non inclus dans les moyennes des mois historiques.",inline:false}];
 base.footer={text:(base.footer?.text||"Infoclimat")+" · Complément CSV Open Data / bilans partiels UTC."};return base;
 }
 const field=(name,v)=>({name,value:v,inline:true});
 let fields=[field("🌡️ Température moyenne",fmt(a.meanTm," °C")+" · moyenne des extrema quotidiens"),field("Tmin moyenne",fmt(a.meanTn," °C")),field("Tmax moyenne",fmt(a.meanTx," °C")),field("🌧️ Cumul de pluie partiel",fmt(a.rainSum," mm")+" · "+a.counts.rr+" jours"),field("❄️ Jours de gel",String(a.frost)+" · jours observés"),field("🔥 Journée la plus chaude",fmt(a.mostHot?.tx," °C")+" — "+(a.mostHot?.date||"")),field("❄️ Journée la plus froide",fmt(a.mostCold?.tn," °C")+" — "+(a.mostCold?.date||""))];
 if(rubrique==="temperature")fields=fields.filter(f=>/Température|Tmin|Tmax|gel|chaude|froide/.test(f.name));
 if(rubrique==="pluie")fields=fields.filter(f=>f.name.includes("pluie"));
 if(rubrique==="vent")fields=[field("Vent","Données non publiées dans ce complément CSV.")];
 if(["mensuel","journalier","diagrammes"].includes(rubrique))fields=[];
 fields.push({name:"Couverture des observations",value:cover,inline:false});
 return {title:"Climatologie observée — "+data.station.name+" · Infoclimat",description:"Station : "+data.station.name+" ("+id+") · "+(ym||year)+" · "+cover,fields,series:["mensuel","journalier","diagrammes","temperature","pluie","vent"].includes(rubrique)?series:null,footer:{text:"Source : Infoclimat / StatIC — CSV Open Data · mesures non certifiées · https://www.infoclimat.fr/stations/metadonnees.php?id="+id}};
 }catch(e){console.warn("KFS_IC_CSV",String(e).slice(0,120));return base;}
}
