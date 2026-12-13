function selectReplayFrame(rows,at,kind){
 if(!Array.isArray(rows)||!Number.isFinite(at))return null;
 const eligible=rows.filter(r=>{const t=Date.parse(kind==="gii"?r.observed_end_utc:r.at),a=kind==="gii"?Date.parse(r.availability_utc):t;return Number.isFinite(t)&&Number.isFinite(a)&&t<=a&&a<=at&&at-t<=(kind==="gii"?1800000:300000)});
 return eligible.sort((a,b)=>Date.parse(kind==="gii"?b.observed_end_utc:b.at)-Date.parse(kind==="gii"?a.observed_end_utc:a.at))[0]??null;
}
export {selectReplayFrame};
