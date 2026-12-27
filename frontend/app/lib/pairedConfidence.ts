// Up to 500 paired trials per release comparison. Use binomial masses rather than
// factorials, including for the exact test at small samples.
function append(mass:number[], probability:number) {
  for(let i=mass.length;i>=0;--i)
    mass[i]=(mass[i]??0)*(1-probability)+(mass[i-1]??0)*probability;
}

export function signTest(lower:number,higher:number) {
  const n=lower+higher;
  if(!n) return null;
  const nullMass=[1];
  for(let i=0;i<n;i++) append(nullMass,.5);
  const p=Math.min(1,2*nullMass.slice(0,Math.min(lower,higher)+1).reduce((a,b)=>a+b,0));
  const z=1.96, center=lower+z*z/2, radius=z*Math.sqrt(lower*higher/n+z*z/4);
  const interval=[(center-radius)/(n+z*z),(center+radius)/(n+z*z)];
  const verdict=p>.05?"Inconclusive":lower>higher?"Improved":"Regressed";
  return {p, interval, verdict};
}

// Find the first fixed design reaching 80% power. Average conditional power across
// the possible numbers of groups changing direction under the planning model.
export function plan(changed:number, favored:number) {
  const nullMass=[1], altMass=[1], changes=[1], powerByCount=[0];
  for(let n=1;n<=500;n++){
    append(nullMass,.5);
    append(altMass,favored);
    append(changes,changed);
    let tail=0, conditional=0;
    for(let k=0;k<=n/2;k++) {
      tail+=nullMass[k];
      if(2*tail>.05) break;
      conditional+=altMass[k]+altMass[n-k];
    }
    powerByCount.push(conditional);
    const power=changes.reduce((sum,mass,i)=>sum+mass*powerByCount[i],0);
    if(power>=.8) return {n,power};
  }
  return null;
}
