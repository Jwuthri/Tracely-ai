"""Cross-store issue evidence. Aggregate the traffic denominator inside the span store."""

from tracely.infrastructure import spans
from tracely.infrastructure.clickhouse import async_reader as ch
from tracely.infrastructure.clickhouse.client import get_client
from tracely.infrastructure.spans import _pg


def _read(pg, clickhouse, params):
    if spans.POSTGRES:
        return _pg.query(pg, params)
    with get_client() as client:
        result = client.query(clickhouse, parameters=params)
        return [dict(zip(result.column_names, row)) for row in result.result_rows]


def population(project, ids, start, end, model="", version=""):
    if not ids:
        return [], {}
    # A production conversation is counted once per agent even if many turns fail.
    # One row per matching failure and one aggregate row per agent for other traffic.
    # Only the member traces need a span-level join unless traffic is filtered
    # by model or release. In the common case count traffic on the traces rollup.
    member_filter = "" if model or version else "AND t.trace_id=ANY(:ids)"
    cohort = (
        "matched WHERE"
        if model or version
        else ("traces WHERE project_id=:p AND internal_kind='' AND ts_min>=:lo AND ts_min<:hi AND")
    )
    pg = f"""
        WITH runs AS (
          SELECT t.trace_id,t.agent_id,t.env,t.thread_id,t.ts_min AS ts,
            max(e.user_id) AS uid,array_remove(array_agg(DISTINCT e.model_id),'') AS models,
            array_remove(array_agg(DISTINCT e.agent_version_id)
                FILTER (WHERE e.agent_id=t.agent_id),'') AS versions
          FROM traces t JOIN events e USING(project_id,trace_id)
          WHERE t.project_id=:p AND t.internal_kind='' AND t.ts_min>=:lo AND t.ts_min<:hi {member_filter}
          GROUP BY t.project_id,t.trace_id
        ), matched AS (
          SELECT * FROM runs WHERE (:m='' OR :m=ANY(models)) AND (:v='' OR :v=ANY(versions))
        )
        SELECT *,0 AS population FROM matched WHERE trace_id=ANY(:ids)
        UNION ALL
        SELECT '',agent_id,'','',NULL,'','{{}}','{{}}',count(DISTINCT thread_id)
        FROM {cohort} env IN ('prod','production') GROUP BY agent_id
    """
    clickhouse = (
        """
        WITH runs AS (
          SELECT trace_id,"""
        + ch._TRACE_AGENT
        + """ AS owner,max(env) AS environment,
            if(max(conversation_id)='',trace_id,max(conversation_id)) AS thread_id,
            min(start_time) AS ts,max(user_id) AS uid,
            groupUniqArrayIf(model_id,model_id!='') AS models,
            arrayMap(x -> x.2,arrayFilter(x -> x.1=owner,
              groupUniqArrayIf((agent_id,agent_version_id),agent_version_id!=''))) AS versions
          FROM events FINAL
          WHERE project_id={p:String} AND is_deleted=0
          """
        + ch._started_in("{lo:DateTime64(6)}", "{hi:DateTime64(6)}")
        + """
          GROUP BY trace_id HAVING max(internal_kind)='' AND ts>={lo:DateTime64(6)}
            AND ts<{hi:DateTime64(6)} AND ({m:String}='' OR has(models,{m:String}))
            AND ({v:String}='' OR has(versions,{v:String}))
        )
        SELECT trace_id,owner AS agent_id,environment AS env,thread_id,ts,uid,models,versions,0 AS population
        FROM runs WHERE trace_id IN {ids:Array(String)}
        UNION ALL
        SELECT '',owner,'','',NULL,'',[],[],uniqExact(thread_id)
        FROM runs WHERE environment IN ('prod','production') GROUP BY owner
    """
    )
    rows = _read(pg, clickhouse, dict(p=project, ids=ids, lo=start, hi=end, m=model, v=version))
    return (
        [r for r in rows if r["trace_id"]],
        {r["agent_id"]: r["population"] for r in rows if not r["trace_id"]},
    )


def passing(project, agent, env, advisory):
    """Require a graded pass, no blocking failures, and no error spans."""
    return _read(
        """
        SELECT t.trace_id FROM traces t
        WHERE t.project_id=:p AND t.agent_id=:a AND t.env=:env AND t.internal_kind=''
          AND NOT t.has_error AND t.trace_id IN (
          SELECT trace_id FROM scores WHERE project_id=:p AND source='EVAL'
          AND evaluation_case_id='' AND name<>ALL(:adv) GROUP BY trace_id
          HAVING bool_or(verdict='PASS') AND NOT bool_or(verdict='FAIL'))
        ORDER BY ts_min DESC LIMIT 30
    """,
        """
        SELECT trace_id FROM events FINAL WHERE project_id={p:String} AND is_deleted=0
          AND trace_id IN (SELECT trace_id FROM scores FINAL WHERE project_id={p:String}
            AND is_deleted=0 AND source='EVAL' AND evaluation_case_id=''
            AND name NOT IN {adv:Array(String)} GROUP BY trace_id
            HAVING countIf(verdict='PASS')>0 AND countIf(verdict='FAIL')=0)
        GROUP BY trace_id HAVING max(internal_kind)='' AND max(env)={env:String}
          AND max(level='ERROR')=0 AND """
        + ch._TRACE_AGENT
        + """={a:String}
        ORDER BY min(start_time) DESC LIMIT 30
    """,
        dict(p=project, a=agent, env=env, adv=advisory),
    )
