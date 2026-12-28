type Distribution={n:number; bins?:number[]};
export type Calibration={
  traces:number; tools:number; failed:number;
  latency:Distribution; cost:Distribution;
};
export type Comparison={
  forecast:Calibration; actual:Calibration; versioned:boolean; from:string; to:string;
};
export type Load="normal"|"spike"|"outage";

// Fictional, equally weighted 5% buckets. Latency uses upper edges, spend uses means.
export const demoCalibration:Calibration={
  traces:500, tools:1190, failed:40,
  latency:{n:500,bins:[450,550,675,740,785,842,900,933,975,1034,1102,1190,1289,1345,1510,1660,1870,2020,2410,3690]},
  cost:{n:480,bins:[1,2,3,3,4,4,4,5,5,6,7,7,8,9,10,12,13,15,19,33].map(v=>v/1000)},
};
export const demoComparison:Comparison={
  forecast:{
    traces:480,tools:1200,failed:30,
    latency:{n:480,bins:demoCalibration.latency.bins!.map(v=>v-150)},
    cost:{n:455,bins:demoCalibration.cost.bins!.map(v=>v*.9)},
  },
  actual:demoCalibration,versioned:true,from:"2026-05-01T00:00:00Z",to:"2026-05-08T00:00:00Z",
};

export function meanCost(data:Calibration) {
  const bins=data.cost.bins;
  return bins ? bins.reduce((total,x)=>total+x,0)/bins.length : undefined;
}

// Wilson score interval for the source rate only, never for synthetic outcomes.
export function failureInterval({tools:n,failed}:Calibration) {
  if(!n)return null;
  const p=failed/n,z=1.96;
  const center=p+z*z/(2*n), margin=z*Math.sqrt((p*(1-p)+z*z/(4*n))/n);
  return [Math.max(0,(center-margin)/(1+z*z/n)),Math.min(1,(center+margin)/(1+z*z/n))];
}
