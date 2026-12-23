import assert from "node:assert/strict";
import test from "node:test";
import {dashboardAuthoring,dashboardOperationSchema} from "./dashboard";
import {
  dashboardAddChartFileSchema,
  dashboardAddDatasetSchema,
  dashboardCreateFromDatasetSchema,
} from "./dashboard-artifacts";
const forms={
  "dashboard.layout":{id:"board",groups:[{id:"group",title:"Group",charts:[],metrics:[]}]},
  "dashboard.rename":{id:"board",name:"Renamed"},
  "dashboard.chart.rename":{id:"board",chartId:"chart",resultSetName:"Chart"},
  "dashboard.metric.rename":{id:"board",metricId:"number",metricName:"Number"},
  "dashboard.group.rename":{id:"board",groupId:"group",dimensionName:"Group"},
  "dashboard.card.parameters":{dashboardId:"board",cardId:"card",revision:"revision",values:{year:"2026"}},
};
test("each dashboard operation validates its own original save body",()=>{
  for(const [name,form] of Object.entries(forms)){
    const operation=dashboardOperationSchema.parse(name);
    assert.equal(dashboardAuthoring[operation].schema.safeParse(form).success,true);
    assert.equal(dashboardAuthoring[operation].schema.safeParse({...form,query:{metricId:"other"}}).success,false);
  }
  assert.equal(dashboardAuthoring["dashboard.rename"].schema.safeParse({id:"board",name:"   "}).success,false);
  assert.equal(dashboardAuthoring["dashboard.card.parameters"].schema.safeParse({...forms["dashboard.card.parameters"],values:{year:2026}}).success,false);
});

test("dashboard artifact card-creation contracts match ontoplato-dashboard CLI expectations",()=>{
  const sessionId="11111111-1111-4111-8111-111111111111";
  const runId="22222222-2222-4222-8222-222222222222";
  const artifactId="33333333-3333-4333-8333-333333333333";

  assert.equal(dashboardAddChartFileSchema.safeParse({
    source:{sessionId,runId,artifactId},
    title:"Top 5",
    target:{dashboardId:"board",groupId:"group"},
  }).success,true);
  assert.equal(dashboardAddChartFileSchema.safeParse({
    source:{sessionId,runId,artifactId},
    target:{name:"New Board"},
  }).success,true);
  assert.equal(dashboardAddChartFileSchema.safeParse({
    source:{sessionId:"not-a-uuid",runId,artifactId},
    target:{dashboardId:"board",groupId:"group"},
  }).success,false);
  assert.equal(dashboardAddChartFileSchema.safeParse({
    source:{sessionId,runId,artifactId},
    target:{dashboardId:"board",groupId:"group",extra:true},
  }).success,false);

  assert.equal(dashboardAddDatasetSchema.safeParse({
    sessionId,
    datasetArtifactId:artifactId,
    dashboardId:"board",
    groupId:"group",
    name:"Faculty table",
  }).success,true);
  assert.equal(dashboardAddDatasetSchema.safeParse({
    sessionId,
    datasetArtifactId:"not-a-uuid",
    dashboardId:"board",
    groupId:"group",
  }).success,false);
  assert.equal(dashboardAddDatasetSchema.safeParse({
    sessionId,
    datasetArtifactId:artifactId,
    dashboardId:"board",
    groupId:"group",
    extra:1,
  }).success,false);

  assert.equal(dashboardCreateFromDatasetSchema.safeParse({
    sessionId,
    datasetArtifactId:artifactId,
    name:"Staff board",
  }).success,true);
  assert.equal(dashboardCreateFromDatasetSchema.safeParse({
    sessionId,
    datasetArtifactId:artifactId,
    extra:1,
  }).success,false);
});
