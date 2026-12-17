package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;

import com.alibaba.fastjson2.*;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.agent.*;
import jakarta.servlet.http.HttpServletRequest;
import java.util.*;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.web.bind.annotation.*;

@RestController
@Owned
@RequestMapping("/platform/agent-channel")
public class AgentChannelController {
  private static final Logger LOG = LoggerFactory.getLogger(AgentChannelController.class);
  private static final String TARGET_LIST_GRANT = "target-list";
  private final OntologyAgentAccess access;
  private final AgentCaller callers;
  private final AgentDirectory directory;
  private final OntologyRetrievalService retrieval;
  private final RetrievalTasks retrievalTasks;
  private final OntologyGenerationService generation;
  private final OntologyAgentStore store;
  private final AgentRuntimeClient runtime;
  private final WorkbenchServiceAuthentication services;
  private final OntologyAgentDefinitions definitions;

  @org.springframework.beans.factory.annotation.Autowired
  public AgentChannelController(AgentCaller callers,AgentDirectory directory,OntologyAgentStore store,AgentRuntimeClient runtime,WorkbenchServiceAuthentication services,OntologyRetrievalService retrieval,RetrievalTasks retrievalTasks,OntologyGenerationService generation,OntologyAgentAccess access,OntologyAgentDefinitions definitions) {
    this.access=access;
    this.retrieval=retrieval;this.retrievalTasks=retrievalTasks;this.generation=generation;
    this.callers=callers; this.directory=directory; this.store=store; this.runtime=runtime; this.services=services;
    this.definitions=definitions;
  }

  public AgentChannelController(AgentCaller callers,AgentDirectory directory,OntologyAgentStore store,AgentRuntimeClient runtime,WorkbenchServiceAuthentication services,OntologyRetrievalService retrieval,RetrievalTasks retrievalTasks,OntologyGenerationService generation,OntologyAgentAccess access) {
    this(callers,directory,store,runtime,services,retrieval,retrievalTasks,generation,access,null);
  }
  private JSONObject body(Map<String,Object> body) { return JSONObject.from(body); }
  private String domain(HttpServletRequest request) {
    services.authenticate(request);
    String domain=request.getHeader("X-Domain-Id");
    if (domain==null || domain.isBlank()) throw AgentHttpException.invalid("Domain is required");
    return domain;
  }
  private JSONObject taskActor(String task,OntologyAgentAccess.Context context) throws Exception {
    var ref=runtime.json(context.owner().domainId(),task,"/v1/channel/tasks/"+AgentJson.id(task)+"/actor","GET",null,null).getJSONObject("actor");
    callers.authorize(ref,context.owner());return ref;
  }
  private JSONObject sessionActor(JSONObject session,String domain) throws Exception {
    AgentJson.fields(session,"providerId","sessionId");
    String provider=AgentJson.text(session,"providerId"),id=AgentJson.id(session.getString("sessionId"));
    return runtime.json(domain,id,"/v1/channel/providers/"+java.net.URLEncoder.encode(provider,java.nio.charset.StandardCharsets.UTF_8)+"/sessions/"+id+"/actor","GET",null,null).getJSONObject("actor");
  }
  private JSONObject sessionActor(JSONObject session,OntologyAgentAccess.Context context) throws Exception {
    var ref=sessionActor(session,context.owner().domainId());
    callers.authorize(ref,context.owner());return ref;
  }
  /** Service-only ownership reference read through this provider's existing gateway capability. */
  @PostMapping("/session-actor")
  public JSONObject sessionActor(@RequestBody Map<String,Object> input,HttpServletRequest request) throws Exception {
    return sessionActor(body(input),domain(request));
  }
  private String validateCommand(JSONObject command) {
    String op=AgentJson.text(command,"op");
    switch(op) {
      case "list" -> AgentJson.fields(command,"op","query");
      case "start" -> { AgentJson.fields(command,"op","agent","message","title","context");
        if(!(command.get("agent") instanceof Map)) throw AgentHttpException.invalid("agent must be an object");
        var ref=command.getJSONObject("agent");AgentJson.fields(ref,"providerId","agentId");AgentJson.text(ref,"providerId");AgentJson.text(ref,"agentId");AgentJson.text(command,"message"); }
      case "send" -> { AgentJson.fields(command,"op","session","message","steer","needsInput","replyTo","defaultAssumption","options");
        if(!(command.get("session") instanceof Map)) throw AgentHttpException.invalid("An external caller must name a provider/sessionId");
        var ref=command.getJSONObject("session");AgentJson.fields(ref,"providerId","sessionId");AgentJson.text(ref,"providerId");AgentJson.id(ref.getString("sessionId"));AgentJson.text(command,"message");
        if(command.containsKey("replyTo")) AgentJson.id(command.getString("replyTo"));
        if(command.getBooleanValue("needsInput")) AgentJson.text(command,"defaultAssumption");
        if(command.containsKey("options")) { if(!command.getBooleanValue("needsInput")) throw AgentHttpException.invalid("Options belong to a question"); validateOptions(command.get("options")); } }
      case "read" -> { AgentJson.fields(command,"op","taskId","view","cursor","limit","files");AgentJson.id(command.getString("taskId")); }
      case "cancel" -> { AgentJson.fields(command,"op","taskId");AgentJson.id(command.getString("taskId")); }
      default -> throw AgentHttpException.invalid("Unknown agent command");
    }
    return op;
  }
  @PostMapping("/commands")
  public Object commands(@RequestBody Map<String,Object> input,HttpServletRequest request) throws Exception {
    // The entry for callers outside the product. A run's commands go through its own runtime channel, never through here.
    OntologyAgentAccess.refuseAgentExecution(request);
    var command=body(input);String op=validateCommand(command);var context=access.authenticated(request);
    JSONObject actor;
    if(op.equals("read") || op.equals("cancel")) actor=taskActor(command.getString("taskId"),context);
    else {
      if(op.equals("send")) sessionActor(command.getJSONObject("session"),context);
      actor=callers.open(UUID.randomUUID().toString(),context);
    }
    // An agent a preview starts or messages here runs as the preview, as one it delegates to does.
    String executionKind=PreviewExecution.isPreview(request)?"preview":"live";
    return runtime.json(context.owner().domainId(),actor.getString("id"),"/v1/channel/commands","POST",JSONObject.of("actor",actor,"authority",JSONObject.of("classNames",List.of(),"executionKind",executionKind),"language",context.language(),"command",command,"credential",AgentChannelRuns.credential(context)),null);
  }
  @GetMapping("/tasks/{task}/events")
  public org.springframework.http.ResponseEntity<org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody> events(@PathVariable String task,HttpServletRequest request) throws Exception {
    var context=access.authenticated(request);var actor=taskActor(AgentJson.id(task),context);
    var upstream=runtime.stream(context.owner().domainId(),task,"/v1/channel/tasks/"+task+"/events?actorId="+actor.getString("id"));
    return org.springframework.http.ResponseEntity.ok().contentType(org.springframework.http.MediaType.TEXT_EVENT_STREAM).header("Cache-Control","no-cache, no-transform").header("X-Accel-Buffering","no")
      .body(output -> { try(var body=upstream.body()) {body.transferTo(output);} });
  }
  @GetMapping("/tasks/{task}/files/{file}")
  public org.springframework.http.ResponseEntity<org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody> file(@PathVariable String task,@PathVariable String file,HttpServletRequest request) throws Exception {
    var context=access.authenticated(request);var actor=taskActor(AgentJson.id(task),context);
    var upstream=runtime.stream(context.owner().domainId(),task,"/v1/channel/tasks/"+task+"/files/"+AgentJson.id(file)+"?actorId="+actor.getString("id"));
    return org.springframework.http.ResponseEntity.ok().contentType(org.springframework.http.MediaType.parseMediaType(upstream.headers().firstValue("content-type").orElse("application/octet-stream")))
      .body(output -> {try(var body=upstream.body()) {body.transferTo(output);} });
  }
  @PostMapping("/callers")
  public JSONObject open(@RequestBody Map<String,Object> input) {
    var body=body(input); AgentJson.fields(body,"id");
    return callers.open(AgentJson.id(body.getString("id")));
  }
  @PostMapping("/restore")
  public JSONObject restore(@RequestBody Map<String,Object> input,HttpServletRequest request) {
    var body=body(input); return callers.workbench(body.getJSONObject("actor"),domain(request),body.getBooleanValue("readOnly"));
  }
  private static boolean isTargetListGrant(JSONObject body) {
    Object value = body.get("delegationGrant");
    if (value == null) return false;
    if (TARGET_LIST_GRANT.equals(value)) return true;
    throw AgentHttpException.invalid("Unknown delegationGrant");
  }
  private static Set<String> listedAgentIds(JSONObject body) {
    Object value = body.get("listedAgentIds");
    if (value == null) return null;
    if (!(value instanceof List<?> items)) throw AgentHttpException.invalid("listedAgentIds must be an array");
    var ids = new LinkedHashSet<String>();
    for (Object item : items) {
      if (!(item instanceof String text) || text.isBlank()) throw AgentHttpException.invalid("listedAgentIds entries must be non-empty strings");
      ids.add(text);
    }
    return ids;
  }
  @PostMapping("/list")
  public JSONObject list(@RequestBody Map<String,Object> input,HttpServletRequest request) {
    var body=body(input); AgentJson.fields(body,"providerId","actor","language","executionActor","agentId","listedAgentIds");
    if (!"ontology".equals(AgentJson.text(body,"providerId"))) throw AgentHttpException.missing();
    String agentId=body.get("agentId")==null?null:AgentJson.text(body,"agentId");
    Set<String> listed=listedAgentIds(body);
    if (agentId==null && listed==null) {
      return directory.list(body.getJSONObject("actor"),domain(request),AgentJson.text(body,"language"),body.getJSONObject("executionActor"));
    }
    return directory.list(body.getJSONObject("actor"),domain(request),AgentJson.text(body,"language"),body.getJSONObject("executionActor"),agentId,listed);
  }
  @PostMapping("/prepare")
  public JSONObject prepare(@RequestBody Map<String,Object> input,HttpServletRequest request) throws Exception {
    // Retrieval conditions distinguish a missing mapping from an explicit null on the wire.
    var body=AgentJson.copy(new JSONObject(input)); validatePrepare(body); String domain=domain(request);
    var ref=body.getJSONObject("agent");
    if(!"ontology".equals(ref.getString("providerId"))) throw AgentHttpException.missing();
    String agent=ref.getString("agentId"),session=AgentJson.id(body.getString("sessionId")),run=AgentJson.id(body.getString("runId"));
    String kind=OntologyGenerationService.kindForAgent(agent);
    if(!OntologyAgentStore.isKnownAgent(agent)) throw AgentHttpException.missing();
    // A delegated run keeps the identity its caller runs with: a preview's reads its data, and its runs are refused where
    // they would run.
    var authority=body.getJSONObject("authority");
    var actor=body.getJSONObject("actor");String language=body.getString("language");
    var requestedBy=body.getJSONObject("requestedBy");
    var root=body.getJSONObject("root");
    var executionActor=body.getJSONObject("executionActor");
    boolean steer="steer".equals(body.getString("mode"));
    boolean listedGrant=isTargetListGrant(body);
    var reader=visibilityReader(body,requestedBy,session);
    if(OntologyAgentStore.RETRIEVER.equals(agent)) {
      var effectiveExecutionActor = resolveRetrieverExecutionActor(body, domain, authority, executionActor, steer);
      var context=listedGrant
          ? callers.retrieval(actor,domain,language,authority,requestedBy,root,effectiveExecutionActor,true)
          : callers.retrieval(actor,domain,language,authority,requestedBy,root,effectiveExecutionActor);
      if(steer) return retrieval.prepareSteer(session,run,body.getJSONObject("input"),context);
      var prepared=retrieval.prepareRun(session,run,body.getJSONObject("input"),body.getString("inputId"),
          body.getJSONObject("context"),root.getString("runId"),context,authority.getString("executionKind"));
      prepared.put("executionActor",effectiveExecutionActor);
      return OntologyAgentDefinitions.withVisibility(prepared,reader);
    }
    if (kind == null) throw AgentHttpException.missing();
    var context=callers.generation(actor,domain,language,authority,requestedBy,root,executionActor);
    if(steer) {store.run(session,run,context.owner());return JSONObject.of("accepted",true);}
    var prepared=generation.prepare(session,run,kind,body.getJSONObject("input"),body.getJSONObject("context"),context);
    var narrowed=AgentJson.copy(authority);
    if(context.access()!=null) {
      narrowed.put("classNames",context.access().classNames());
    }
    prepared.put("authority",narrowed);prepared.put("executionActor",executionActor);
    return OntologyAgentDefinitions.withVisibility(prepared,reader);
  }
  private JSONObject resolveRetrieverExecutionActor(JSONObject body, String domain, JSONObject authority,
      JSONObject executionActor, boolean steer) {
    if (steer || definitions == null) return executionActor;
    boolean preview = "preview".equals(authority.getString("executionKind"));
    if (preview && body.containsKey("executionActor")) return executionActor;
    if (body.get("userRecipient") != null) return executionActor;
    String configured = definitions.readRetrieverDefinition(domain).getString("executionUserId");
    if (configured != null && !configured.isBlank()) {
      return JSONObject.of("userId", configured, "domainId", domain);
    }
    return executionActor;
  }

  private AgentVisibilityPrompt.Reader visibilityReader(JSONObject body, JSONObject requestedBy, String session) {
    if (requestedBy != null) return AgentVisibilityPrompt.Reader.DELEGATED;
    var recipient=body.get("userRecipient");
    if (recipient == null) return null;
    if (!(recipient instanceof Map<?,?> human) || !(human.get("session") instanceof Map<?,?> addressed))
      throw AgentHttpException.invalid("userRecipient must address a session");
    return "ontology".equals(addressed.get("providerId")) && session.equals(addressed.get("sessionId"))
        ? AgentVisibilityPrompt.Reader.USER : null;
  }
  private void validatePrepare(JSONObject body) {
    AgentJson.fields(body,"mode","language","agent","sessionId","runId","actor","inputId","input","authority","requestedBy","root","context","executionActor","userRecipient","delegationGrant");
    String mode=AgentJson.text(body,"mode");
    AgentJson.text(body,"language");
    AgentJson.id(body.getString("inputId"));
    if (!List.of("run","steer").contains(mode)) throw AgentHttpException.invalid("Unknown prepare mode");
    if (isTargetListGrant(body) && body.get("requestedBy") == null) throw AgentHttpException.invalid("delegationGrant requires a delegated run");
    for (String field:List.of("agent","actor","input","authority","root")) if (!(body.get(field) instanceof Map)) throw AgentHttpException.invalid(field+" must be an object");
    var input=body.getJSONObject("input");
    String role=AgentJson.text(input,"role");
    if (!List.of("user","notification").contains(role)) throw AgentHttpException.invalid("Unknown input role");
    AgentJson.text(input,"content");
    if(input.containsKey("options")) validateOptions(input.get("options"));
    if (role.equals("notification")) {
      if (!List.of("agent-message","agent-result","agent-question","agent-answer").contains(input.getString("kind"))) throw AgentHttpException.invalid("Unknown notification kind");
      if (input.containsKey("replyTo")) AgentJson.id(input.getString("replyTo"));
    }
  }
  private static void validateOptions(Object value) {
    if(!(value instanceof List<?> options) || options.isEmpty()) throw AgentHttpException.invalid("options must be a nonempty array");
    int defaults=0;
    for(Object option:options) {
      if(!(option instanceof Map<?,?>)) throw AgentHttpException.invalid("option must be an object");
      var item=JSONObject.from(option);AgentJson.fields(item,"label","description","isDefault");AgentJson.text(item,"label");
      if(item.containsKey("isDefault") && !(item.get("isDefault") instanceof Boolean)) throw AgentHttpException.invalid("isDefault must be boolean");
      if(item.containsKey("description") && !(item.get("description") instanceof String)) throw AgentHttpException.invalid("description must be a string");
      if(item.getBooleanValue("isDefault")) defaults++;
    }
    if(defaults!=1) throw AgentHttpException.invalid("Exactly one option must be the default");
  }
  private record Execution(String session,String run,String agent,AgentCaller.Actor actor) {}
  private Execution execution(JSONObject body,HttpServletRequest request) {
    var actor=callers.restore(body.getJSONObject("actor"),domain(request),false);
    var execution=body.getJSONObject("execution"); var session=execution.getJSONObject("session");
    if (!"ontology".equals(session.getString("providerId"))) throw AgentHttpException.missing();
    String id=AgentJson.id(session.getString("sessionId")),run=AgentJson.id(execution.getString("runId"));
    var record=store.session(id,actor.owner());
    String agent=record.getString("agent_id");
    if(!OntologyAgentStore.isKnownAgent(agent)) throw AgentHttpException.missing();
    store.run(id,run,actor.owner());
    return new Execution(id,run,record.getString("agent_id"),actor);
  }
  @PostMapping("/settle")
  public JSONObject settle(@RequestBody Map<String,Object> input,HttpServletRequest request) throws Exception {
    var execution=execution(body(input),request);
    store.run(execution.session(),execution.run(),execution.actor().owner());
    if(OntologyAgentStore.RETRIEVER.equals(execution.agent())) {
      store.update("UPDATE ontology_agent_runs SET runtime_admitted=true WHERE id=?",UUID.fromString(execution.run()));
      retrieval.reconcile(execution.session(),execution.run(),execution.actor().owner(),runtime.run(execution.actor().owner().domainId(),execution.run()));
    } else generation.settleProvider(execution.session(),execution.run(),execution.actor().owner());
    return JSONObject.of("accepted",true);
  }
  @PostMapping("/cancel")
  public JSONObject cancel(@RequestBody Map<String,Object> input,HttpServletRequest request) {
    var execution=execution(body(input),request);
    if(OntologyAgentStore.RETRIEVER.equals(execution.agent())) retrieval.cancelProvider(execution.session(),execution.run(),execution.actor().owner());
    else generation.cancelProvider(execution.session(),execution.run(),execution.actor().owner());
    return JSONObject.of("accepted",true);
  }
  @PostMapping("/read")
  public Object read(@RequestBody Map<String,Object> input,HttpServletRequest request) throws Exception {
    var payload=body(input);
    boolean listedGrant=isTargetListGrant(payload);
    var execution=execution(payload,request); var owner=execution.actor().owner();
    if(OntologyAgentStore.RETRIEVER.equals(execution.agent())) {
      if (listedGrant) {
        LOG.info("Delegated retrieval read admitted via target-list grant: domain={}, initiator={}, session={}, run={}, target={}",
            owner.domainId(), owner.userId(), execution.session(), execution.run(), OntologyAgentStore.RETRIEVER);
      } else {
        retrieval.requireUse(owner);
      }
    }
    String fileId=payload.getString("fileId");
    if(fileId!=null) {
      AgentJson.id(fileId);
      if(OntologyAgentStore.RETRIEVER.equals(execution.agent())) {
        boolean delivered=retrieval.deliveries(execution.session(),execution.run(),owner).stream().anyMatch(delivery -> delivery.getJSONObject("data").getJSONArray("datasets").stream().map(JSONObject::from).anyMatch(dataset -> fileId.equals(dataset.getString("id"))));
        if(!delivered) throw AgentHttpException.missing();
        return org.springframework.http.ResponseEntity.ok().contentType(org.springframework.http.MediaType.APPLICATION_JSON).body(retrieval.datasetContent(execution.session(),fileId,owner));
      }
      var files=runtime.json(owner.domainId(),execution.run(),"/v1/runs/"+execution.run()+"/artifacts","GET",null,null).getJSONArray("artifacts");
      var artifact=files.stream().map(JSONObject::from).filter(file -> fileId.equals(file.getString("id")) && execution.run().equals(file.getString("runId")) && file.getString("path").startsWith("outputs/")).findFirst().orElseThrow(AgentHttpException::missing);
      return org.springframework.http.ResponseEntity.ok().contentType(org.springframework.http.MediaType.parseMediaType(artifact.getString("mediaType"))).body(runtime.bytes(owner.domainId(),execution.run(),"/v1/artifacts/"+fileId+"/content"));
    }
    if(OntologyAgentStore.RETRIEVER.equals(execution.agent())) {
      var projection=retrievalTasks.read(execution.session(),execution.run(),owner);
      var files=new ArrayList<JSONObject>();
      for(var delivery:retrieval.deliveries(execution.session(),execution.run(),owner)) for(Object item:delivery.getJSONObject("data").getJSONArray("datasets")) {
        var dataset=JSONObject.from(item);String id=dataset.getString("id");
        files.add(JSONObject.of("id",id,"name",id+".dataset.json","mediaType","application/json","href","/platform/agent-channel/tasks/"+execution.run()+"/files/"+id));
      }
      var run=store.run(execution.session(),execution.run(),owner);
      boolean admitted=run.getBooleanValue("runtime_admitted");
      Object process=admitted?JSONObject.of("mode","inline","runtimeSessionId",execution.session(),"runtimeRunId",execution.run()):JSONObject.of("mode","none");
      return JSONObject.of("settled",projection.getBooleanValue("settled"),"status",projection.getString("status"),"process",process,"results",List.of(),"files",files);
    }
    var status=runtime.status(owner.domainId(),execution.run());
    String state="running".equals(status.getString("status"))?"running":"aborted".equals(status.getString("stopReason"))?"cancelled":"stop".equals(status.getString("stopReason"))?"completed":"failed";
    Object process=JSONObject.of("mode","inline","runtimeSessionId",execution.session(),"runtimeRunId",execution.run());
    var results=new ArrayList<JSONObject>();
    var files=new ArrayList<JSONObject>();
    for(Object item:runtime.json(owner.domainId(),execution.run(),"/v1/runs/"+execution.run()+"/artifacts","GET",null,null).getJSONArray("artifacts")) {
      var file=JSONObject.from(item);String path=file.getString("path");
      if(execution.run().equals(file.getString("runId")) && path.startsWith("outputs/")) files.add(JSONObject.of("id",file.getString("id"),"name",path.substring(path.lastIndexOf('/')+1),"mediaType",file.getString("mediaType"),"href","/platform/agent-channel/tasks/"+execution.run()+"/files/"+file.getString("id")));
    }
    return JSONObject.of("settled",!"running".equals(state),"status",state,"process",process,"results",results,"files",files);
  }
}
