import {failureInterval,meanCost,type Calibration,type Comparison} from "./twinCalibration";

function percent(data:Calibration){
  return data.tools ? 100*data.failed/data.tools : undefined;
}
function Check({title,forecast,actual,unit,digits=0}:{
  title:string;forecast?:number;actual?:number;unit:string;digits?:number;
}){
  function display(n?:number){
    return n===undefined?"—":n.toFixed(digits)+unit;
  }
  const gap=forecast===undefined||actual===undefined?undefined:actual-forecast;
  return <tr className="border-t border-line">
    <th className="py-2 text-left font-medium">{title}</th>
    <td>{display(forecast)}</td><td>{display(actual)}</td>
    <td>{gap===undefined?"—":(gap>0?"+":"")+gap.toFixed(digits)+(unit==="%"?" pp":unit)}</td>
  </tr>;
}

function Backtest({comparison:c}:{comparison:Comparison}){
  const {forecast,actual}=c;
  return <div className="space-y-2">
    <h4 className="font-medium">Forecast vs. {c.versioned?"latest observed deployment":"later unversioned traffic"}</h4>
    <p className="text-fg-muted">Previous baseline of {forecast.traces} traces compared with {actual.traces} new traces between {c.from.slice(0,10)} and {c.to.slice(0,10)} UTC. Deltas measure drift in the inputs, independent of your edits.</p>
    <div className="overflow-x-auto">
      <table className="w-full min-w-[320px] text-right tabular-nums">
        <thead className="text-fg-muted"><tr><th className="pb-2 text-left">Metric</th><th>Forecast</th><th>Observed</th><th>Delta</th></tr></thead>
        <tbody>
          <Check title="Tool errors" forecast={percent(forecast)} actual={percent(actual)} unit="%" digits={2}/>
          <Check title="P95 latency" forecast={forecast.latency.bins?.[18]} actual={actual.latency.bins?.[18]} unit=" ms"/>
          <Check title="Mean cost (USD)" forecast={meanCost(forecast)} actual={meanCost(actual)} unit="" digits={4}/>
        </tbody>
      </table>
    </div>
    <p className="text-fg-muted">Eligible samples (prior → later) · {forecast.tools} → {actual.tools} tool calls · {forecast.latency.n} → {actual.latency.n} timed traces · {forecast.cost.n} → {actual.cost.n} priced traces.</p>
  </div>;
}

export function TwinCalibrationPanel({data,comparison,demo}:{data?:Calibration;comparison?:Comparison|null;demo:boolean}){
  if(!data)return <p className="text-xs text-fg-muted">Legacy estimates · Refresh patterns to capture timing, cost and tool errors.</p>;
  const interval=failureInterval(data);
  const cost=meanCost(data);
  return <div className="space-y-3 border-t border-line pt-3 text-xs">
    <div className="grid gap-3 sm:grid-cols-3 tabular-nums">
      <div><p className="text-fg-muted">Tool errors · {data.tools} calls</p>
        <strong>{interval?percent(data)!.toFixed(2)+"%":"No calls"}</strong>
        {interval&&<span className="ml-2 text-fg-muted">95% range {interval.map(x=>(100*x).toFixed(1)).join("–")}%</span>}
      </div>
      <div><p className="text-fg-muted">P95 latency · {data.latency.n} timed</p>
        <strong>{data.latency.bins?Math.round(data.latency.bins[18])+" ms":"Using model estimate"}</strong></div>
      <div><p className="text-fg-muted">Mean cost · {data.cost.n} fully priced</p>
        <strong>{cost===undefined?"Using model estimate":"$"+cost.toFixed(4)}</strong></div>
    </div>
    <details>
      <summary className="cursor-pointer font-medium text-signal">{comparison?"Check forecast accuracy":"How calibration works"}{demo?" · simulated data":""}</summary>
      <div className="mt-3 space-y-3">
        {comparison?<Backtest comparison={comparison}/>:<p>Refresh after new traffic arrives to compare this forecast against later traces.</p>}
        <p className="text-fg-muted">Standard replays timing and cost distributions with at least 20 eligible traces per metric. Missing metrics use model estimates. The 95% Wilson interval assumes independent tool calls. It cannot predict candidate reliability.</p>
      </div>
    </details>
  </div>;
}
