function clampView(base,box,maxZoom=32){
 const z=Math.max(1,Math.min(maxZoom,base.w/box.w)),w=base.w/z,h=base.h/z;
 return {x:Math.min(base.x+base.w-w,Math.max(base.x,box.x)),y:Math.min(base.y+base.h-h,Math.max(base.y,box.y)),w,h};
}
function zoomView(base,box,factor,anchor,next=anchor){
 const z=Math.max(1,Math.min(32,base.w/box.w*factor)),w=base.w/z,h=base.h/z;
 return clampView(base,{x:anchor.x-(next.x-box.x)*w/box.w,y:anchor.y-(next.y-box.y)*h/box.h,w,h});
}
function attachReplayZoom(map,onChange){
 let base={x:0,y:0,w:730,h:735},box={...base},points=new Map(),gesture=null,moved=false,down=null;
 const set=b=>{box=clampView(base,b);map.setAttribute("viewBox",[box.x,box.y,box.w,box.h].join(" "));onChange({...box},base.w/box.w)};
 const local=p=>{const m=map.getScreenCTM();return m?new DOMPoint(p.x,p.y).matrixTransform(m.inverse()):null};
 const state=()=>{const p=[...points.values()];if(p.length===1)return {x:p[0].x,y:p[0].y,d:0};if(p.length>=2)return{x:(p[0].x+p[1].x)/2,y:(p[0].y+p[1].y)/2,d:Math.hypot(p[0].x-p[1].x,p[0].y-p[1].y)};return null};
 // Touch events are handled independently of pointer events, including iOS Safari.
 let touchPrevious=null,touchMoved=false;
 const touchState=e=>{const p=Array.from(e.touches);if(!p.length)return null;if(p.length===1)return{x:p[0].clientX,y:p[0].clientY,d:0};return{x:(p[0].clientX+p[1].clientX)/2,y:(p[0].clientY+p[1].clientY)/2,d:Math.hypot(p[0].clientX-p[1].clientX,p[0].clientY-p[1].clientY)}};
 const transform=(before,after)=>{if(!before||!after)return;const a=local(before),b=local(after);if(a&&b)set(zoomView(base,box,before.d>0&&after.d>0?after.d/before.d:1,a,b))};
 map.addEventListener("touchstart",e=>{touchPrevious=touchState(e);if(e.touches.length===1){touchMoved=false;moved=false}else{touchMoved=true;moved=true;e.preventDefault()}},{passive:false});
 map.addEventListener("touchmove",e=>{const n=touchState(e);if(!n||!touchPrevious)return;if(!touchMoved&&n.d===0&&Math.hypot(n.x-touchPrevious.x,n.y-touchPrevious.y)<4)return;touchMoved=true;moved=true;e.preventDefault();transform(touchPrevious,n);touchPrevious=n},{passive:false});
 const finishTouch=e=>{touchPrevious=touchState(e);if(touchMoved&&e.cancelable)e.preventDefault();if(!e.touches.length)touchMoved=false};
 map.addEventListener("touchend",finishTouch,{passive:false});map.addEventListener("touchcancel",finishTouch,{passive:false});
 map.addEventListener("pointerdown",e=>{if(e.pointerType==="touch"||e.button!==0)return;points.set(e.pointerId,{x:e.clientX,y:e.clientY});moved=false;down={x:e.clientX,y:e.clientY};gesture=state()});
 map.addEventListener("pointermove",e=>{if(e.pointerType==="touch"||!points.has(e.pointerId))return;points.set(e.pointerId,{x:e.clientX,y:e.clientY});const n=state();if(!gesture||!n)return;if(!moved&&down&&Math.hypot(n.x-down.x,n.y-down.y)<4)return;moved=true;try{map.setPointerCapture(e.pointerId)}catch{}transform(gesture,n);gesture=n;e.preventDefault()});
 const end=e=>{if(e.pointerType==="touch")return;points.delete(e.pointerId);gesture=state();if(!points.size)down=null};
 map.addEventListener("pointerup",end);map.addEventListener("pointercancel",end);map.addEventListener("lostpointercapture",end);
 map.addEventListener("click",e=>{if(moved){e.preventDefault();e.stopImmediatePropagation();moved=false}},true);
 const zoom=(factor,anchor={x:box.x+box.w/2,y:box.y+box.h/2})=>set(zoomView(base,box,factor,anchor));
 map.addEventListener("wheel",e=>{if(!e.ctrlKey&&!e.metaKey)return;e.preventDefault();const p=local({x:e.clientX,y:e.clientY});if(p)zoom(Math.exp(-e.deltaY*.005),p)},{passive:false});
 return {reset(b=base){base={...b};points.clear();gesture=null;touchPrevious=null;touchMoved=false;moved=false;set(base)},zoom,view:()=>({...box})};
}
export {clampView,zoomView,attachReplayZoom};
