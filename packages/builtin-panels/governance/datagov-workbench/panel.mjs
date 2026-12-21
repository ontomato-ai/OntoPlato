import {mountPanel,usePanelContext,usePanelOperation} from '@ontomato/sdk/panel';
import {provide,shallowRef} from 'vue';
await mountPanel({ setup(){
 const ctx=usePanelContext();
 const targets={...{"newObjectType":"draft","editObjectType":"platform:ObjectType","newRelationship":"draft","editRelationship":"platform:Relationship","newAttribute":"draft","editAttribute":"platform:Attribute","deleteObjectType":"platform:ObjectType","deleteAttribute":"platform:Attribute","deleteRelationship":"platform:Relationship"},createSession:'platform:AgentDefinition',send:'platform:AgentSession',answer:'platform:AgentSession',cancel:'platform:AgentSession',rename:'platform:AgentSession',stageFile:'platform:AgentSession',archiveTitle:'platform:AgentSession'};
 const inst=ctx.instance
 const op=name=>inst.operationIdOf('modeling','gewu_'+name)
 const read=name=>async(...args)=>{
   const response=await inst.readOperation(op(name),{input:{args}})
   if(response.kind!=='json')throw Error('未收到格物数据')
   return response.value
 }
 async function submit(name,input){
   const answer=await inst.writeOperation(op(name),{call:{target:null,input}})
   if(answer.decision==='cancel')throw Error('已取消操作')
   const outcome=answer.response?.outcome
   if(outcome?.kind!=='success')throw Error(answer.response?.message||outcome?.message||'格物操作未完成')
   return outcome.data.result
 }
 const write=name=>(...args)=>submit(name,{args})
 // Keep the mounted agent surface distinct from the human form commands.
 // No model commit, lock, mapping, source administration or release entry.
 for(const name of ['sourceOverview','tableSchema','readOntologyModel','readMappings',
   'readModelingScope','readGovernanceTodos','readWorkbenchCoverage','manualCanvasPreview']){
   usePanelOperation('modeling','gewu_'+name)
 }
 const canvas=shallowRef(null)
 for(const name of ['directMappingProposal','readModelingDraft','previewModelingDraft','saveModelingDraft']){
   const receipts=new WeakMap()
   usePanelOperation('modeling','gewu_'+name,{
     available:()=>!!canvas.value?.ready(name),
     prepareInput(input){
       if(!canvas.value?.ready(name))throw Error('当前会话未连接建模画布')
       const call=canvas.value.prepare(name,input.args)
       receipts.set(call.args,call.receive)
       return {args:call.args}
     },
     async onSettled(result,{input}){
       const delivery=receipts.get(input.args)
       if(!delivery)throw Error('无法确认建模操作所属的画布，请重新读取')
       receipts.delete(input.args)
       if(result.kind==='json')await delivery(result.value)
       else if(result.response?.outcome?.kind==='success')await delivery(result.response.outcome.data.result)
     }
   })
 }
 const methods={
   attachCanvas(target){
     canvas.value=target
     return ()=>{if(canvas.value===target)canvas.value=null}
   },
   listProjectChanges:read('listProjectChanges'),
   composerOptions:read('composerOptions'),
   conversationAgentId:read('conversationAgentId'),
   readCanvasProject:read('readCanvasProject'),
   readModelingScope:read('readModelingScope'),
   readCompositionDrafts:read('readCompositionDrafts'),
   validateCanvasIdentity:read('validateCanvasIdentity'),
   previewCompoundMapping:read('previewCompoundMapping'),
   readMappingTrial:read('readMappingTrial'),
   compareMappingTrial:read('compareMappingTrial'),
   validateMappingRuleCanvas:read('validateMappingRuleCanvas'),
   readDataSources:read('readDataSources'),
   readPermissionSnapshot:read('readPermissionSnapshot'),
   readMappings:read('readMappings'),
   manualCanvasPreview:read('manualCanvasPreview'),
   listWizardSources:read('listWizardSources'),
   readWizardDraft:read('readWizardDraft'),
   readExpectedMatch:read('readExpectedMatch'),
   directMappingProposal:read('directMappingProposal'),
   directMappingCommit:write('directMappingCommit'),
   manualModelingDraft:read('manualModelingDraft'),
   manualCanvasCommit:write('manualCanvasCommit'),
   saveMapping:write('saveMapping'),
   deleteMapping:write('deleteMapping'),
   mappingTransformAdvice:read('mappingTransformAdvice'),
   createAttribute:write('createAttribute'),
   updateAttribute:write('updateAttribute'),
   deleteAttribute:write('deleteAttribute'),
   fetchAttributeTypeOptions:read('fetchAttributeTypeOptions'),
   createObjectType:write('createObjectType'),
   updateObjectType:write('updateObjectType'),
   deleteObjectType:write('deleteObjectType'),
   validateClassIdentity:read('validateClassIdentity'),
   createModelRelation:write('createModelRelation'),
   updateModelRelation:write('updateModelRelation'),
   deleteModelRelation:write('deleteModelRelation'),
   previewModelRelation:read('previewModelRelation'),
   readModelRelationValidation:read('readModelRelationValidation'),
   createDomain:write('createDomain'),
   saveDomain:write('saveDomain'),
   deleteDomain:write('deleteDomain'),
   jointInspect:read('jointInspect'),
   jointStart:write('jointStart'),
   jointStatus:read('jointStatus'),
   jointRetry:write('jointRetry'),
   listModelingDrafts:read('listModelingDrafts'),
   saveModelingDraft:write('saveModelingDraft'),
   readModelingDraft:read('readModelingDraft'),
   previewModelingDraft:read('previewModelingDraft'),
   applyModelingDraft:write('applyModelingDraft'),
   discardModelingDraft:write('discardModelingDraft'),
   readLayout:read('readLayout'),
   saveLayout:write('saveLayout'),
   readLocks:read('readLocks'),
   lockTargets:write('lockTargets'),
   unlockTargets:write('unlockTargets'),
   validateRelation:read('validateRelation'),
   readOntologyModel:read('readOntologyModel'),
   readGovernanceTodos:read('readGovernanceTodos'),
   readWorkbenchCoverage:read('readWorkbenchCoverage'),
   readWorkbenchChecks:read('readWorkbenchChecks'),
   startWorkbenchCheck:write('startWorkbenchCheck'),
   setWorkbenchIssueDisposition:write('setWorkbenchIssueDisposition'),
   updateQualityFindingStatus:write('updateQualityFindingStatus'),
   readSourceChanges:read('readSourceChanges'),
   readLatestQualityReport:read('readLatestQualityReport'),
   createSqlDataset:write('createSqlDataset'),
   readLifecycleSummary:read('readLifecycleSummary'),
   listReleaseCandidates:read('listReleaseCandidates'),
   getReleaseCandidate:read('getReleaseCandidate'),
   getNextReleaseVersion:read('getNextReleaseVersion'),
   listValidationSnapshots:read('listValidationSnapshots'),
   getValidationSnapshot:read('getValidationSnapshot'),
   listValidationFindings:read('listValidationFindings'),
   getDestinationStatus:read('getDestinationStatus'),
   readVersions:read('readVersions'),
   getVersionDetail:read('getVersionDetail'),
   readRollbackRecords:read('readRollbackRecords'),
   diffOntology:read('diffOntology'),
   getReleasePackage:read('getReleasePackage'),
   getWaiverDetail:read('getWaiverDetail'),
   createReleaseCandidate:write('createReleaseCandidate'),
   startCandidateValidation:write('startCandidateValidation'),
   confirmReleaseCandidate:write('confirmReleaseCandidate'),
   publishReleaseCandidate:write('publishReleaseCandidate'),
   confirmAndPublishReleaseCandidate:write('confirmAndPublishReleaseCandidate'),
   cancelReleaseCandidate:write('cancelReleaseCandidate'),
   publishCurrent:write('publishCurrent'),
   publishOntology:write('publishOntology'),
   createReleaseWaiver:write('createReleaseWaiver'),
   revokeReleaseWaiver:write('revokeReleaseWaiver'),
   initializeDestination:write('initializeDestination'),
   rollbackOntology:write('rollbackOntology'),
   listInstanceExtractionVersions:read('listInstanceExtractionVersions'),
   extractionDependencies:read('extractionDependencies'),
   previewCanvasCompositionDataset:read('previewCanvasCompositionDataset'),
   createCanvasCompositionDataset:write('createCanvasCompositionDataset'),
   previewInstanceDataset:read('previewInstanceDataset'),
   previewData:read('previewData'),
   readConnectors:read('readConnectors'),
   previewSource:read('previewSource'),
   sourceAction:write('sourceAction'),
   saveDatasource:write('saveDatasource'),
   testDatabaseConnection:read('testDatabaseConnection'),
   testApiSource:read('testApiSource'),
   discoverApiSourceResources:read('discoverApiSourceResources'),
   fetchApiSourceSchema:read('fetchApiSourceSchema'),
   previewApiSource:read('previewApiSource'),
   updateRelationship:write('updateRelationship'),
   deleteRelationship:write('deleteRelationship'),
   confirmRelationships:write('confirmRelationships'),
   previewModelingScopeImpact:read('previewModelingScopeImpact'),
   updateModelingScope:write('updateModelingScope'),
   sourceChanges:{
     getChange:read('getChange'),
     getChangeRows:read('getChangeRows'),
     getSourceChangeRenameCandidates:read('getSourceChangeRenameCandidates'),
     bindSourceChangeRename:write('bindSourceChangeRename'),
     previewSourceChangeImpact:read('previewSourceChangeImpact'),
     approveSourceChange:write('approveSourceChange'),
     applySourceChange:write('applySourceChange'),
     createSourceChangeSync:write('createSourceChangeSync'),
     rejectSourceChange:write('rejectSourceChange'),
     handleChange:write('handleChange'),
   },
   async uploadSourceFile(file){
     const {uploadId}=await inst.uploadFile(op('uploadSourceFile'),file,{input:'/file'})
     return submit('uploadSourceFile',{file:{kind:'upload',uploadId}})
   },
   currentPage:async()=>inst.pageSkill,
   refresh:()=>ctx.refreshObjects(),
   saveSource(values){return methods.saveDatasource(values)},
   upload(key,file){
     const inst=ctx.instance;
     if(!key||!file?.size||file.size>52428800)throw new Error('附件或会话无效');
     return inst.uploadFile(inst.operationIdOf('modeling','stageFile'),file,{input:'/file',target:{kind:'object',objectType:'platform:AgentSession',primaryKey:key}});
   },
   run(name,call){
     if(!Object.hasOwn(targets,name)||(targets[name]==='draft'?call?.target?.kind!=='draft':call?.target?.kind!=='object'||call.target.objectType!==targets[name]||!call.target.primaryKey))throw new Error('无效的操作目标');
     const inst=ctx.instance,slot='modeling',path=inst.memberPathOf(slot);
     return inst.writeOperation(inst.operationIdOf(slot,name),{call},path.length>1||path[0]?.selection?{memberPath:path}:undefined);
   }
 }
 provide('gewu.modeling.ops.v1',Object.freeze(methods))
 return {}
}})
