import assert from "node:assert/strict";
import test from "node:test";
import { chartImportSourceSchema } from "./chart-import";
const source={sessionId:"00000000-0000-4000-8000-000000000001",runId:"00000000-0000-4000-8000-000000000002",artifactId:"00000000-0000-4000-8000-000000000003"};
test("chart import identity cannot override domain or owner",()=>{
  assert.equal(chartImportSourceSchema.safeParse(source).success,true);
  assert.equal(chartImportSourceSchema.safeParse({...source,ownerId:"other"}).success,false);
  assert.equal(chartImportSourceSchema.safeParse({...source,domainId:"other"}).success,false);
});
