import {mountPanel,usePanelContext,usePanelOperation} from '@ontomato/sdk/panel';
import {provide,shallowRef} from 'vue';
await mountPanel({ setup(){
 const ctx=usePanelContext();
 const targets={createSession:'platform:AgentDefinition',send:'platform:AgentSession',answer:'platform:AgentSession',cancel:'platform:AgentSession',rename:'platform:AgentSession',stageFile:'platform:AgentSession',archiveTitle:'platform:AgentSession'};
 const inst=ctx.instance
 const op=(name,slot='modeling')=>inst.operationIdOf(slot,'gewu_'+name)
 const read=(name,slot)=>async(...args)=>{
   const response=await inst.readOperation(op(name,slot),{input:{args}})
   if(response.kind!=='json')throw Error('未收到格物数据')
   return response.value
 }
 async function submit(name,input,slot){
   const answer=await inst.writeOperation(op(name,slot),{call:{target:null,input}})
   if(answer.decision==='cancel'){const failure=Error('已取消操作');failure.code='USER_CANCELLED';failure.outcomeKind='cancelled';throw failure}
   const outcome=answer.response?.outcome
   if(outcome?.kind!=='success'){
     const failure=Error(answer.response?.message||outcome?.message||'格物操作未完成')
     failure.code=outcome?.code||answer.response?.code||''
     failure.outcomeKind=outcome?.kind||answer.response?.kind||''
     failure.outcome=outcome
     throw failure
   }
   return outcome.data.result
 } const write=(name,slot)=>(...args)=>submit(name,{args},slot)
 // Keep the mounted agent surface distinct from the human form commands.
 // Source deletion is exposed only through the fixed op=delete contract below; never expose sourceAction.
 for(const name of ['sourceOverview','tableSchema','readModelingScope','previewStructure','previewObjectComposition','materializeObjectComposition']){
   usePanelOperation('modeling','gewu_'+name)
 }
 usePanelOperation('sources','gewu_deleteDatasources',{
   prepareInput(input){
     const payload=input?.args?.[0]
     if(input?.args?.length!==1||!payload||typeof payload!=='object'||Array.isArray(payload)||payload.op!=='delete'||payload.user_confirmed!==false)
       throw Error('数据源删除必须先由平台发起影响面确认；初次调用仅允许 op=delete 且 user_confirmed=false')
     return {args:[payload]}
   }
 })
 usePanelOperation('checks','gewu_readGovernanceTodos')
 usePanelOperation('checks','gewu_readWorkbenchChecks')
 usePanelOperation('wizard','gewu_readExpectedMatch')
 usePanelOperation('report','gewu_readWorkbenchCoverage')
 for(const name of ['readCompositionDrafts','previewCanvasCompositionDataset','createCanvasCompositionDataset']){
   usePanelOperation('canvas','gewu_'+name)
 }
 // Bind each callback to the originating session; refresh only from DataGov.
 const canvas=shallowRef(null)
 for(const name of ['reviewOntologyRemoval','readOntologyModel','readMappings','modelingPrescan','directMappingProposal','writeOntology']){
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
   // Output for observe_display only. Never resolve a project, source or
   // write target from this public, non-addressable page state.
   reportCanvasDisplay(target,summary){
     if(canvas.value!==target)return
     return inst.state.set('canvasDisplay',summary)
   },
   listProjectChanges:read('listProjectChanges','changes'),
   composerOptions:read('composerOptions'),
   searchContextResources:read('searchContextResources'),
   conversationAgentId:read('conversationAgentId'),
   readCanvasProject:read('readCanvasProject','canvas'),
   readModelingScope:read('readModelingScope'),
   readCompositionDrafts:read('readCompositionDrafts','canvas'),
   validateCanvasIdentity:read('validateCanvasIdentity','canvas'),
   previewCompoundMapping:read('previewCompoundMapping','canvas'),
   readMappingTrial:read('readMappingTrial','canvas'),
   compareMappingTrial:read('compareMappingTrial','canvas'),
   validateMappingRuleCanvas:read('validateMappingRuleCanvas','canvas'),
   readDataSources:read('readDataSources','sources'),
   readPermissionSnapshot:read('readPermissionSnapshot'),
   readMappings:read('readMappings'),
   manualCanvasPreview:read('manualCanvasPreview','canvas'),
   listWizardSources:read('listWizardSources','wizard'),
   readWizardDraft:read('readWizardDraft','wizard'),
   readExpectedMatch:read('readExpectedMatch','wizard'),
   directMappingProposal:read('directMappingProposal'),
   directMappingCommit:write('directMappingCommit','wizard'),
   manualModelingDraft:read('manualModelingDraft','canvas'),
   manualCanvasCommit:write('manualCanvasCommit','canvas'),
   saveMapping:write('saveMapping','canvas'),
   deleteMapping:write('deleteMapping','canvas'),
   mappingTransformAdvice:read('mappingTransformAdvice','canvas'),
   createAttribute:write('createAttribute','graph'),
   updateAttribute:write('updateAttribute','graph'),
   deleteAttribute:write('deleteAttribute','graph'),
   fetchAttributeTypeOptions:read('fetchAttributeTypeOptions','graph'),
   ensureWorkspace:write('ensureWorkspace','modeling'),
   createObjectType:write('createObjectType','graph'),
   updateObjectType:write('updateObjectType','graph'),
   deleteObjectType:write('deleteObjectType','graph'),
   validateClassIdentity:read('validateClassIdentity','graph'),
   createModelRelation:write('createModelRelation','graph'),
   updateModelRelation:write('updateModelRelation','graph'),
   deleteModelRelation:write('deleteModelRelation','graph'),
   previewModelRelation:read('previewModelRelation','graph'),
   readModelRelationValidation:read('readModelRelationValidation','graph'),
   createDomain:write('createDomain','graph'),
   saveDomain:write('saveDomain','graph'),
   deleteDomain:write('deleteDomain','graph'),
   jointInspect:read('jointInspect','canvas'),
   jointStart:write('jointStart','canvas'),
   jointStatus:read('jointStatus','canvas'),
   jointRetry:write('jointRetry','canvas'),
   listModelingDrafts:read('listModelingDrafts','canvas'),
   saveModelingDraft:write('saveModelingDraft','canvas'),
   readModelingDraft:read('readModelingDraft','canvas'),
   previewModelingDraft:read('previewModelingDraft','canvas'),
   applyModelingDraft:write('applyModelingDraft','canvas'),
   discardModelingDraft:write('discardModelingDraft','canvas'),
   readLayout:read('readLayout','graph'),
   saveLayout:write('saveLayout','graph'),
   readLocks:read('readLocks','locks'),
   lockTargets:write('lockTargets','locks'),
   unlockTargets:write('unlockTargets','locks'),
   validateRelation:read('validateRelation','graph'),
   readOntologyModel:read('readOntologyModel'),
   reviewOntologyRemoval:read('reviewOntologyRemoval'),
   deleteOntologyModel:write('deleteOntologyModel'),
   readGovernanceTodos:read('readGovernanceTodos','checks'),
   readWorkbenchCoverage:read('readWorkbenchCoverage','report'),
   readWorkbenchChecks:read('readWorkbenchChecks','checks'),
   readBusinessQuestions:read('readBusinessQuestions'),
   readQuestionValidations:read('readQuestionValidations','questions'),
   saveBusinessQuestion:write('saveBusinessQuestion'),
   deleteBusinessQuestion:write('deleteBusinessQuestion'),
   searchQuestionSupportPaths:read('searchQuestionSupportPaths'),
   saveQuestionValidation:write('saveQuestionValidation'),
   startWorkbenchCheck:write('startWorkbenchCheck','checks'),
   setWorkbenchIssueDisposition:write('setWorkbenchIssueDisposition','checks'),
   updateQualityFindingStatus:write('updateQualityFindingStatus','checks'),
   readSourceChanges:read('readSourceChanges','changes'),
   readLatestQualityReport:read('readLatestQualityReport','report'),
   createSqlDataset:write('createSqlDataset','sources'),
   readLifecycleSummary:read('readLifecycleSummary','versions'),
   listReleaseCandidates:read('listReleaseCandidates','versions'),
   getReleaseCandidate:read('getReleaseCandidate','versions'),
   getNextReleaseVersion:read('getNextReleaseVersion','publish'),
   listValidationSnapshots:read('listValidationSnapshots','versions'),
   getValidationSnapshot:read('getValidationSnapshot','versions'),
   listValidationFindings:read('listValidationFindings','versions'),
   getDestinationStatus:read('getDestinationStatus','publish'),
   previewIdentityRebuild:read('previewIdentityRebuild','versions'),
   acceptIdentityRebuild:write('acceptIdentityRebuild','versions'),
   readVersions:read('readVersions','versions'),
   getVersionDetail:read('getVersionDetail','versions'),
   readRollbackRecords:read('readRollbackRecords','versions'),
   diffOntology:read('diffOntology','diff'),
   getReleasePackage:read('getReleasePackage','versions'),
   getWaiverDetail:read('getWaiverDetail','waiver'),
   createReleaseCandidate:write('createReleaseCandidate','publish'),
   startCandidateValidation:write('startCandidateValidation','versions'),
   confirmReleaseCandidate:write('confirmReleaseCandidate','versions'),
   publishReleaseCandidate:write('publishReleaseCandidate','versions'),
   confirmAndPublishReleaseCandidate:write('confirmAndPublishReleaseCandidate','publish'),
   cancelReleaseCandidate:write('cancelReleaseCandidate','versions'),
   publishCurrent:write('publishCurrent','publish'),
   publishOntology:write('publishOntology','publish'),
   previewPlatformOntologyPublish:read('previewPlatformOntologyPublish','publish'),
   publishPlatformOntology:write('publishPlatformOntology','publish'),
   createReleaseWaiver:write('createReleaseWaiver','waiver'),
   revokeReleaseWaiver:write('revokeReleaseWaiver','waiver'),
   initializeDestination:write('initializeDestination','publish'),
   rollbackOntology:write('rollbackOntology','versions'),
   listInstanceExtractionVersions:read('listInstanceExtractionVersions','canvas'),
   extractionDependencies:read('extractionDependencies','canvas'),
   previewCanvasCompositionDataset:read('previewCanvasCompositionDataset','canvas'),
   createCanvasCompositionDataset:write('createCanvasCompositionDataset','canvas'),
   previewInstanceDataset:read('previewInstanceDataset','canvas'),
   previewData:read('previewData','canvas'),
   readConnectors:read('readConnectors','sources'),
   previewSource:read('previewSource','sources'),
   getDatasourceDeletionImpact:read('getDatasourceDeletionImpact','sources'),
   sourceAction:write('sourceAction','sources'),
   deleteDatasources:write('deleteDatasources','sources'),
   saveDatasource:write('saveDatasource','sources'),
   testDatabaseConnection:read('testDatabaseConnection','sources'),
   testApiSource:read('testApiSource','sources'),
   discoverApiSourceResources:read('discoverApiSourceResources','sources'),
   fetchApiSourceSchema:read('fetchApiSourceSchema','sources'),
   previewApiSource:read('previewApiSource','sources'),
   updateRelationship:write('updateRelationship','sources'),
   deleteRelationship:write('deleteRelationship','sources'),
   confirmRelationships:write('confirmRelationships','sources'),
   previewModelingScopeImpact:read('previewModelingScopeImpact','sources'),
   updateModelingScope:write('updateModelingScope','sources'),
   sourceChanges:{
     getChange:read('getChange','changes'),
     getChangeRows:read('getChangeRows','changes'),
     getSourceChangeRenameCandidates:read('getSourceChangeRenameCandidates','changes'),
     bindSourceChangeRename:write('bindSourceChangeRename','changes'),
     previewSourceChangeImpact:read('previewSourceChangeImpact','changes'),
     approveSourceChange:write('approveSourceChange','changes'),
     applySourceChange:write('applySourceChange','changes'),
     createSourceChangeSync:write('createSourceChangeSync','changes'),
     rejectSourceChange:write('rejectSourceChange','changes'),
     handleChange:write('handleChange','changes'),
   },
   async uploadSourceFile(file){
     const {uploadId}=await inst.uploadFile(op('uploadSourceFile','sources'),file,{input:'/file'})
     return submit('uploadSourceFile',{file:{kind:'upload',uploadId}},'sources')
   },
   currentPage:async()=>inst.pageSkill,
   saveSource(values){return methods.saveDatasource(values)},
   upload(key,file){
     const inst=ctx.instance;
     if(!key||!file?.size||file.size>52428800)throw new Error('附件或会话无效');
     return inst.uploadFile(inst.operationIdOf('modeling','stageFile'),file,{input:'/file',target:{kind:'object',objectType:'platform:AgentSession',primaryKey:key}});
   },
   run(name,call){
     if(!Object.hasOwn(targets,name)||call?.target?.kind!=='object'||call.target.objectType!==targets[name]||!call.target.primaryKey)throw new Error('无效的操作目标');
     const inst=ctx.instance,slot='modeling',path=inst.memberPathOf(slot);
     return inst.writeOperation(inst.operationIdOf(slot,name),{call},path.length>1||path[0]?.selection?{memberPath:path}:undefined);
   }
 }
 provide('gewu.modeling.ops.v1',Object.freeze(methods))
 return {}
}})
