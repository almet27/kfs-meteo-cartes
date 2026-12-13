function clampView(base,box,maxZoom=8){
 const z=Math.max(1,Math.min(maxZoom,base.w/box.w)),w=base.w/z,h=base.h/z;
 return {x:Math.min(base.x+base.w-w,Math.max(base.x,box.x)),y:Math.min(base.y+base.h-h,Math.max(base.y,box.y)),w,h};
}
function zoomView(base,box,factor,anchor,next=anchor){
 const z=Math.max(1,Math.min(8,base.w/box.w*factor)),w=base.w/z,h=base.h/z;
 return clampView(base,{x:anchor.x-(next.x-box.x)*w/box.w,y:anchor.y-(next.y-box.y)*h/box.h,w,h});
}
function attachReplayZoom(map,onChange){
 let base={x:0,y:0,w:730,h:735},box={...base},points=new Map(),gesture=null,moved=false,down=null;
 const set=b=>{box=clampView(base,b);map.setAttribute("viewBox",[box.x,box.y,box.w,box.h].join(" "));onChange({...box},base.w/box.w)};
 const local=p=>{const m=map.getScreenCTM();return m?new DOMPoint(p.x,p.y).matrixTransform(m.inverse()):null};
 const state=()=>{const p=[...points.values()];if(p.length===1)return {x:p[0].x,y:p[0].y,d:0};if(p.length>=2)return{x:(p[0].x+p[1].x)/2,y:(p[0].y+p[1].y)/2,d:Math.hypot(p[0].x-p[1].x,p[0].y-p[1].y)};return null};
 map.addEventListener("pointerdown",e=>{if(e.pointerType==="mouse"&&e.button!==0)return;points.set(e.pointerId,{x:e.clientX,y:e.clientY});if(points.size===1){moved=false;down={x:e.clientX,y:e.clientY}}if(points.size>1)moved=true;gesture=state();});
 map.addEventListener("pointermove",e=>{if(!points.has(e.pointerId))return;points.set(e.pointerId,{x:e.clientX,y:e.clientY});const n=state();if(!gesture||!n)return;if(!moved&&down&&Math.hypot(n.x-down.x,n.y-down.y)<4)return;moved=true;try{map.setPointerCapture(e.pointerId)}catch{}const a=local(gesture),b=local(n);if(a&&b){set(zoomView(base,box,gesture.d>0&&n.d>0?n.d/gesture.d:1,a,b));gesture=n}e.preventDefault();});
 const end=e=>{points.delete(e.pointerId);gesture=state();if(!points.size)down=null};
 map.addEventListener("pointerup",end);map.addEventListener("pointercancel",end);map.addEventListener("lostpointercapture",end);
 map.addEventListener("click",e=>{if(moved){e.preventDefault();e.stopImmediatePropagation();moved=false}},true);
 const zoom=(factor,anchor={x:box.x+box.w/2,y:box.y+box.h/2})=>set(zoomView(base,box,factor,anchor));
 map.addEventListener("wheel",e=>{if(!e.ctrlKey&&!e.metaKey)return;e.preventDefault();const p=local({x:e.clientX,y:e.clientY});if(p)zoom(Math.exp(-e.deltaY*.005),p)},{passive:false});
 return {reset(b=base){base={...b};points.clear();gesture=null;moved=false;set(base)},zoom,view:()=>({...box})};
}
export {clampView,zoomView,attachReplayZoom};
