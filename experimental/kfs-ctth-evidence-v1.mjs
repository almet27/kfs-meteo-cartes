// CTTH retrieval temperature is distinct from IR brightness temperature.
// Never promote an isolated cold top or use an unmatched pixel difference.
// The caller must supply validated product quality and motion-tracked object IDs.
// Thresholds are experimental. Model level is supplied by the original ARÔME grid.
// Radar and lightning availability/existing-cell exclusion must be applied first.
function ctthEvidence(current,previous,now){const time=x=>Date.parse(x?.time),t=time(current),p=time(previous),valid=x=>x?.qualityValidated===true&&Number.isFinite(x.kelvin)&&x.kelvin>=170&&x.kelvin<=330&&Number.isFinite(time(x));if(!valid(current)||t>now+120000||now-t>35*60000)return {state:"unavailable",tempC:null,coolingK15:null};const tempC=Math.round((current.kelvin-273.15)*10)/10;const dt=(t-p)/60000;const matched=valid(previous)&&current.trackId!=null&&current.trackId===previous.trackId&&current.motionMatched===true&&dt>=5&&dt<=20;const cooling=matched?Math.round((previous.kelvin-current.kelvin)*15/dt*10)/10:null;return {state:matched?"tracked":"temperature_only",tempC,coolingK15:cooling,coldTop:current.kelvin<=253.15,rapidCooling:cooling!==null&&cooling>=4};}
function hybridCtth(base,evidence){if(!base||!["model_only","hybrid_candidate"].includes(base.state))return base;const convergence=base.convergence?.ratePerS>=.0001;const rapid=evidence?.rapidCooling===true;return {...base,ctth:evidence,state:convergence||rapid?"hybrid_candidate":"model_only",level:convergence&&rapid&&base.modelLevel===2?2:convergence||rapid?1:0};}
export {ctthEvidence,hybridCtth};
