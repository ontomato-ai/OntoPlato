import crypto from 'node:crypto';
import { waitFor } from './client.mjs';

export async function runExperience(client, state, save) {
  if (!state.agentId) throw Error('Install the sample first');
  if (!state.experience) {
    const sessionId=crypto.randomUUID(),runId=crypto.randomUUID();
    await client.request('/api/assistant/sessions',{agentId:state.agentId},'POST',{'Idempotency-Key':sessionId});
    await client.request(`/api/assistant/sessions/${sessionId}`,{title:'Manufacturing Demo | Reports, Presentations, and Dashboards'},'PATCH');
    state.experience={sessionId,runId,status:'created',boards:{},cards:{}};save();
  }
  const e=state.experience;
  if(e.status==='created') {
    await client.request(`/api/assistant/sessions/${e.sessionId}/runs`,{message:`Complete the manufacturing operations demo analysis in English and save outputs/ artifacts:
1. Use ontoplato-query run-metric to execute the following published metrics. Read their current revisions first and save registered datasets. Metric IDs: ${JSON.stringify(state.metrics)}.
2. Write outputs/reports/manufacturing/report.md and complete work/report-review.json. Use valid orders for January-November 2026. Explain East region sales and gross margin, supplier delays, inventory screening risks, and open work orders. State the fictional-data notice, snapshot 2026-12-06, distinction between customer and plant regions, exclusion of December, and potentially overlapping downtime.
3. Use ontoplato-report to create report.pptx in the same directory. Use white backgrounds, dark blue headings, blue accents, and editable charts and shapes. Generate OOXML with the Python standard library; do not install pip packages or python-pptx.
4. Use ontoplato-chart and the registered datasets to create outputs/growth.chart.json (monthly net order value by four regions), outputs/supply.chart.json (supplier average delay, horizontal bars), and outputs/equipment.chart.json (high-temperature alerts by plant). Read actual field names first, retain metric provenance, and do not recalculate business metrics. All titles, labels, explanations, report text, and presentation text must be English; use USD for currency.
Generate and deliver these files and registered datasets only. Do not create dashboards or probe artifact APIs. After the run ends the installer will use registered artifact IDs to save dashboards. Do not execute maintenance actions, enable schedules, or publish applications.`},'POST',{'Idempotency-Key':e.runId});
    e.status='submitted';save();
  }
  console.log(`Real generation session: ${client.url}/#/agents/chat?sessionId=${e.sessionId}`);
  await waitFor(()=>client.request(`/api/assistant/sessions/${e.sessionId}/runs/${e.runId}/chain`),x=>x.settled,'experience run',1800000);
  const snapshot=await client.request(`/api/assistant/sessions/${e.sessionId}`);
  if(snapshot.latestRun?.run?.errorMessage)throw Error('Experience run failed; inspect the saved session');
  const artifacts=snapshot.latestRun?.artifacts??[];
  const artifact=suffix=>{const matches=artifacts.filter(a=>a.path.endsWith(suffix));if(!matches.length)throw Error(`Missing real artifact: ${suffix}; inspect the saved session`);return matches.sort((a,b)=>(a.seq??0)-(b.seq??0)).at(-1);};
  artifact('/report.md');artifact('/report.pptx');
  const sourceRunId=snapshot.latestRun.run.id;
  const datasets=[];
  for(const entry of artifacts.filter(a=>a.path.endsWith('.dataset.json'))){
    const content=await client.request(`/api/assistant/sessions/${e.sessionId}/artifacts/${entry.id}/content`);
    if(content.recipe?.kind==='metric')datasets.push({artifact:entry,metricId:content.recipe.metricId});
  }
  const plans=[
    {key:'growth',name:'DEMO | Business Growth Dashboard',dataset:'monthly_regions'},
    {key:'supply',name:'DEMO | Supply Chain and Inventory Risk',dataset:'inventory'},
    {key:'equipment',name:'DEMO | Equipment Maintenance Dashboard',dataset:'open_work'},
  ];
  e.boards??={};e.cards??={};
  for(const plan of plans){
    const chart=artifact(`/${plan.key}.chart.json`);
    const matching=datasets.filter(d=>d.metricId===state.metrics[plan.dataset]);
    if(!matching.length)throw Error(`No formal dataset for ${plan.dataset}`);
    const dataset=matching.at(-1).artifact;
    if(!e.boards[plan.key]){
      const matches=(await client.request('/api/dashboards')).filter(b=>b.name===plan.name);
      if(matches.length>1)throw Error(`Ambiguous dashboard: ${plan.name}`);
      if(matches.length){
        const board=await client.request('/api/dashboards/'+matches[0].id);
        if(board.groups.some(g=>(g.charts?.length??0)+(g.metrics?.length??0)+(g.tables?.length??0)>0))throw Error('Existing dashboard has content; inspect before adopting');
        const groupId=crypto.randomUUID();
        await client.request('/api/dashboards/modifyLayout',{id:board.id,groups:[{id:groupId,title:plan.name,charts:[],metrics:[],tables:[]}]});
        e.boards[plan.key]={id:board.id,groupId};
      }else{
        const created=await client.request('/api/dashboards/create-from-dataset',{sessionId:e.sessionId,datasetArtifactId:dataset.id,name:plan.name});
        e.boards[plan.key]={id:created.dashboardId??created.id,groupId:created.groupId};
        e.cards[plan.key+':table']=true;
      }
      save();
    }
    const target=e.boards[plan.key];
    if(!target.groupId){const d=await client.request('/api/dashboards/'+target.id);target.groupId=d.groups[0]?.id;if(!target.groupId)throw Error('Created dashboard has no group');save();}
    if(!e.cards[plan.key+':table']){
      await client.request('/api/dashboards/add-dataset',{sessionId:e.sessionId,datasetArtifactId:dataset.id,dashboardId:target.id,groupId:target.groupId});
      e.cards[plan.key+':table']=true;save();
    }
    if(!e.cards[plan.key+':chart']){
      await client.request('/api/dashboards/add-chart-file',{source:{sessionId:e.sessionId,runId:chart.runId??sourceRunId,artifactId:chart.id},target:{dashboardId:target.id,groupId:target.groupId}});
      e.cards[plan.key+':chart']=true;save();
    }
    const board=await client.request('/api/dashboards/'+target.id);
    const groups=board.groups.map(g=>({id:g.id,title:g.title,charts:g.charts.map(c=>({id:c.id,layout:{colSpan:24,rowSpan:1}})),metrics:g.metrics.map(c=>({id:c.id,layout:{colSpan:12,rowSpan:1}})),tables:(g.tables??[]).map(c=>({id:c.id,layout:{colSpan:24,rowSpan:1}}))}));
    await client.request('/api/dashboards/modifyLayout',{id:target.id,groups});
    for(const g of board.groups)for(const c of [...g.charts,...g.metrics,...(g.tables??[])])await client.request('/api/dashboards/query-card',{dashboardId:board.id,cardId:c.id});
  }
  e.status='verified';state.dashboards=plans.map(p=>({id:e.boards[p.key].id,name:p.name}));save();
  await client.request('/api/platform/home/favorites',{items:[{kind:'agent',id:state.agentId},{kind:'application',id:'dashboards'},{kind:'application',id:'app-builder'}]},'PUT');
  await client.request('/api/platform/home/dashboards',{ids:state.dashboards.map(b=>b.id)},'PUT');
  console.log('Verified real report/PPT artifacts and all saved dashboard cards.');
}
