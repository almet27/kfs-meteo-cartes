/* KFS Live observed radar playback, independent of forecast timeline. */
(function(){
"use strict";
const hour=$("obs-hour"),controls=$("obs-hour-controls"),layer=$("obs-layer");
if(!hour||!controls||!layer)return;
let enabled=!matchMedia("(prefers-reduced-motion: reduce)").matches,playing=false,waits=0;
const row=document.createElement("div");row.id="kfs-radar-loop-controls";
row.style.cssText="display:flex;align-items:center;gap:8px;justify-content:space-between;margin:3px 0;color:inherit;font:600 .76rem system-ui";
const button=document.createElement("button");button.type="button";button.id="kfs-radar-loop-play";button.style.cssText="min-height:36px;padding:5px 10px;border:1px solid #4e7388;border-radius:8px;background:#142e41;color:#e4f0f7;touch-action:manipulation";
const label=document.createElement("span");label.style.fontVariantNumeric="tabular-nums";
row.append(button,label);controls.prepend(row);
const style=document.createElement("style");style.textContent="#kfs-radar-loop-controls[hidden]{display:none!important}";document.head.append(style);
const previousHD=kfsRadarHDActive;
kfsRadarHDActive=function(){return !playing&&previousHD();};
function eligible(){return !document.hidden&&Number(hour.value)===0&&layer.value==="temp"&&kfsRadarRequested()&&!obsHourlyWeather()&&kfsLiveRadarActive();}
function ready(){return obsRainFrames.length>1&&fresh(obsRainAt,obsRainFrames[0]?.source==="mf"?.25:.7);}
function paint(){
 const visible=Number(hour.value)===0&&layer.value==="temp"&&kfsRadarRequested()&&!obsHourlyWeather();
 row.hidden=!visible;
 button.disabled=!ready();button.textContent=enabled?"Ⅱ Pause radar":"▶ Lire radar";
 button.setAttribute("aria-label",enabled?"Mettre en pause le radar":"Lire l’animation radar");
 button.setAttribute("aria-pressed",String(enabled));
 const f=obsRainFrames[obsRainIndex];
 label.textContent=f?fmt(f.observation_utc)+" · "+(obsRainIndex+1)+"/"+obsRainFrames.length:"Radar en attente";
}
function stop(){playing=false;window.kfsRadarLoopActive=false;clearTimeout(obsRainTimer);obsRainTimer=null;waits=0;paint();}
function next(){
 obsRainTimer=null;
 if(!enabled||!eligible()||!ready()){stop();return;}
 const index=(obsRainIndex+1)%obsRainFrames.length,f=obsRainFrames[index],mode=kfsRadarMode();
 if(f.source==="mf"&&typeof window.kfsRadarPhaseReady==="function"&&!window.kfsRadarPhaseReady(f,mode)&&waits++<35){obsRainTimer=setTimeout(next,180);return;}
 waits=0;showObsRainFrame(index);paint();
 obsRainTimer=setTimeout(next,index===obsRainFrames.length-1?1450:650);
}
startObsRainAnimation=function(){
 clearTimeout(obsRainTimer);obsRainTimer=null;
 if(!enabled||!eligible()||!ready()){stop();return;}
 playing=true;window.kfsRadarLoopActive=true;waits=0;paint();
 obsRainTimer=setTimeout(next,obsRainIndex===obsRainFrames.length-1?1200:650);
};
button.addEventListener("click",()=>{enabled=!enabled;if(enabled){startObsRainAnimation();if(!ready())refreshObsRain();}else{stop();kfsRadarHDRefresh();kfsSyncSnowRadar();}paint();});
function reconcile(){
 if(!eligible()||!enabled||!ready()){if(playing)stop();else paint();return;}
 if(!playing||!obsRainTimer)startObsRainAnimation();else paint();
}
for(const id of ["obs-hour","obs-layer","obs-rain-overlay-toggle","obs-snow-only-toggle"])for(const event of ["input","change"])$(id)?.addEventListener(event,reconcile);
document.addEventListener("visibilitychange",reconcile);window.addEventListener("pagehide",stop);window.addEventListener("pageshow",reconcile);
window.addEventListener("hashchange",reconcile);
setInterval(reconcile,1500);paint();
})();