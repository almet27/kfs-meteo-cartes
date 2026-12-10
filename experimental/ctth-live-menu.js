(function kfsExperimentalInitiation(){
  "use strict";
  const base=document.getElementById("obs-svg");
  const outlines=base?[...base.querySelectorAll(":scope > path")].map(p=>p.cloneNode(false)):[];
  let dialog,request=0;
  const node=(tag,txt)=>{const n=document.createElement(tag);if(txt)n.textContent=txt;return n};
  const ns="http://www.w3.org/2000/svg";
  const svg=(tag,attrs)=>{const n=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,String(v));return n};
  const colors={unconfirmed_two_scan_growth:"#f6c94a",unconfirmed_persistent_growth:"#ff9244",existing_activity_nearby:"#ad8aff"};
  const labels={unconfirmed_two_scan_growth:"Développement potentiel",unconfirmed_persistent_growth:"Développement persistant",existing_activity_nearby:"Activité déjà détectée à proximité"};
  const fmt=t=>new Intl.DateTimeFormat("fr-FR",{timeZone:"Europe/Paris",dateStyle:"short",timeStyle:"short"}).format(new Date(t));
  function init(){
    dialog=node("dialog");dialog.id="kfs-initiation-experimental-dialog";
    dialog.setAttribute("aria-labelledby","kfs-initiation-experimental-title");
    dialog.style.cssText="box-sizing:border-box;width:min(720px,94vw);max-height:92dvh;overflow:auto;padding:16px;border:1px solid #516174;border-radius:15px;background:#151b22;color:#f2f5f8;z-index:2147483647";
    const close=node("button","Fermer ×");close.type="button";close.style.cssText="float:right;padding:8px 12px;border-radius:8px;background:#303b4b;color:white;border:1px solid #607085";close.onclick=()=>dialog.close();
    const title=node("h2","⚡ Initiation orageuse – EXPÉRIMENTAL");title.id="kfs-initiation-experimental-title";title.style.cssText="font-size:1.2rem;margin:4px 0 12px";
    const warning=node("p","Prototype non validé. Carte du dernier test, pas une prévision ni une alerte. Les positions et les signaux peuvent être erronés. Consultez la vigilance officielle.");warning.style.cssText="font-size:.85rem;line-height:1.4;color:#f6c94a";
    const status=node("p");status.id="kfs-initiation-experimental-status";status.setAttribute("role","status");
    const map=svg("svg",{viewBox:"0 0 730 735",role:"img","aria-label":"Carte expérimentale des détections satellitaires"});map.id="kfs-initiation-experimental-map";map.style.cssText="display:block;width:100%;max-height:50dvh;background:#182331;border-radius:10px";
    const details=node("div");details.id="kfs-initiation-experimental-details";details.style.fontSize=".85rem";
    const legend=node("div");legend.style.cssText="display:flex;flex-wrap:wrap;gap:10px;margin:10px 0;font-size:.8rem";
    for(const k of Object.keys(colors)){const item=node("span");const dot=node("span","● ");dot.style.color=colors[k];item.append(dot,document.createTextNode(labels[k]));legend.append(item)}
    const refresh=node("button","Actualiser le dernier test");refresh.type="button";refresh.onclick=load;
    dialog.append(close,title,warning,status,map,legend,details,refresh);document.body.append(dialog);
  }
  async function load(){
    const serial=++request,status=document.getElementById("kfs-initiation-experimental-status"),map=document.getElementById("kfs-initiation-experimental-map"),details=document.getElementById("kfs-initiation-experimental-details");
    map.replaceChildren();details.replaceChildren();status.textContent="Chargement du dernier test…";
    for(const p of outlines){const q=p.cloneNode(false);q.removeAttribute("id");q.removeAttribute("class");q.setAttribute("fill","#263746");q.setAttribute("stroke","#7e92a3");q.setAttribute("stroke-width",".7");map.append(q)}
    if(!outlines.length){status.textContent="Fond de carte indisponible.";return}
    try{
      const res=await fetch("https://raw.githubusercontent.com/almet27/kfs-meteo-cartes/kfs-initiation-hybride-v1/experimental/ctth-live-preview.json",{cache:"no-store",signal:AbortSignal.timeout(10000)});
      if(!res.ok)throw Error("source");
      const data=await res.json(),t=Date.parse(data.observation_utc),issued=Date.parse(data.issued_utc);
      if(serial!==request)return;
      if(data.schema!==1||data.experimental!==true||data.quality_validated!==false||data.eligible_for_publication!==false||!Number.isFinite(t)||!Number.isFinite(issued)||issued<t||!Array.isArray(data.candidates)||data.candidates.length>2000)throw Error("format");
      const age=(Date.now()-t)/60000;
      if(age< -5)throw Error("horodatage");
      status.textContent="Dernier test : "+fmt(t)+" (Paris) · "+data.candidates.length+" signal(s) brut(s) · "+(age>45?"archive, données anciennes":"données expérimentales")+" · calcul à "+fmt(issued);
      let count=0;
      for(const p of data.candidates){
        if(!Object.hasOwn(colors,p.classification)||!Number.isFinite(p.lon)||!Number.isFinite(p.lat)||p.lon< -5.8||p.lon>10||p.lat<41||p.lat>51.6)continue;
        const x=(p.lon+5.8)*46,y=(51.6-p.lat)*65;
        if(x<0||x>730||y<0||y>735)continue;
        const mark=svg("circle",{cx:x,cy:y,r:7,fill:colors[p.classification],stroke:"#131923","stroke-width":2,opacity:age>45?.65:1});
        const tip=svg("title",{});tip.textContent=labels[p.classification]+" · "+p.lat.toFixed(2)+"°, "+p.lon.toFixed(2)+"°";mark.append(tip);map.append(mark);
        const text=labels[p.classification]+" · "+p.lat.toFixed(2)+"° N, "+p.lon.toFixed(2)+"°"+(Number.isFinite(p.cooling_K15)?" · refroidissement "+p.cooling_K15.toFixed(1)+" °C/15 min":"")+(Number.isFinite(p.height_change_m_s)?" · variation apparente du sommet "+p.height_change_m_s.toFixed(1)+" m/s":"");
        if(count++<30)details.append(node("p",text));
      }
      if(!count)details.append(node("p","Aucun signal représentable dans ce test. Cela ne signifie pas absence de risque orageux."));
    }catch(e){if(serial===request)status.textContent="Données du prototype indisponibles. Aucun diagnostic actuel."}
  }
  window.kfsOpenExperimentalInitiation=()=>{if(!dialog)init();if(!dialog.open)dialog.showModal();load()};
})();
