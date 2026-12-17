package io.ontomato.dataengine.schedules;

import static io.ontomato.dataengine.schedules.ScheduleJson.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.sun.net.httpserver.HttpServer;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.service.ActionService;
import io.ontomato.dataengine.service.WorkflowService;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.WorkflowStartAuthorization;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.http.HttpRequest;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Flow;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

class TriggerExecutionTest {
  private final ActionService actions = mock(ActionService.class);
  private final TriggerCapabilities capabilities = new TriggerCapabilities(actions, mock(ActionAuthorization.class),
      mock(WorkflowService.class), mock(WorkflowStartAuthorization.class), "http://praxis:18600/", "praxis-test-token");

  @Test void workflowUsesExecutorCredentialAndPreservesPraxisRequesterRules() {
    var def = definition("Review", "workflow", "review-case",
        object("requester", "requesting-member", "inputs", object("step", object("key", 1))));
    var actor = actor("actual-executor", "executor-login");
    var scheduledAt = Instant.parse("2026-11-26T10:00:00Z");
    var dispatch = execution(def, actor, "schedule", scheduledAt);
    UUID praxisId = UUID.randomUUID();
    var request = capabilities.praxisRunRequest(dispatch, actor, praxisId);
    assertEquals("http://praxis:18600/runs", request.uri().toString());
    assertEquals("domain", request.headers().firstValue("x-ontomato-domain-id").orElseThrow());
    assertEquals("owner-key", request.headers().firstValue("x-api-key").orElseThrow());
    assertEquals("praxis-test-token", request.headers().firstValue("x-ontopraxis-admin-token").orElseThrow());
    assertEquals(praxisId.toString(), request.headers().firstValue("x-ontopraxis-trigger-run").orElseThrow());
    var scheduled = parse(requestBody(request));
    assertEquals("requesting-member", scheduled.path("requester").asText());
    assertEquals("review-case", scheduled.path("workflowId").asText());
    assertEquals("trigger:trigger-text-id", scheduled.path("triggerRef").asText());
    assertEquals(1, scheduled.at("/inputs/step/key").asInt());
    var clicker = actor("a-clicker", "clicker-login");
    var manual = capabilities.praxisRunRequest(execution(def, clicker, "manual", null), clicker, UUID.randomUUID());
    assertEquals("clicker-login", parse(requestBody(manual)).path("requester").asText());
  }

  @Test void workflowRequestCarriesTypedVariablesForAgentTasks() {
    var def = definition("Agent review", "workflow", "agent-review",
        object("requester", "requesting-member", "inputs", object("agent-step", object("batch", 4))));
    var actor = actor("actual-executor", "executor-login");
    var request = capabilities.praxisRunRequest(execution(def, actor, "schedule", Instant.now()), actor, UUID.randomUUID());
    var body = parse(requestBody(request));
    assertEquals(4, body.at("/inputs/agent-step/batch").asInt());
    assertTrue(body.has("variables"));
  }

  @Test void manualSourceKeepsTheOriginalManualInvocationPath() {
    var input = object("title", "Manual review", "notifyEmail", null, "content", object(
        "source", object("kind", "manual"),
        "activation", object("kind", "workflow", "id", "review-case",
            "inputs", object("step", object("key", 1)))),
        "frequency", object("kind", "daily", "time", "09:00"));
    var def = TaskDefinition.input(input, "UTC", false);
    assertFalse(def.scheduled());
    assertFalse(def.eventDriven());
    assertEquals("manual", def.mode());

    var actor = actor("a-clicker", "clicker-login");
    var request = capabilities.praxisRunRequest(execution(def, actor, "manual", null), actor, UUID.randomUUID());
    assertEquals("clicker-login", parse(requestBody(request)).path("requester").asText());
  }

  @Test void workflowStartSettlesAnAlreadyFailedPraxisRunAsFailed() throws Exception {
    var praxisId = UUID.randomUUID();
    var failure = "ValueError at main.py line 18";
    var server = praxisServer(201, failedRun(praxisId, failure));
    try {
      var workflows = mock(WorkflowService.class);
      var workflowStart = mock(WorkflowStartAuthorization.class);
      var workflow = new Workflow();
      workflow.setId("review-case");
      when(workflows.queryActiveById("review-case", "domain")).thenReturn(workflow);
      when(workflowStart.decide("actual-executor", workflow, "en"))
          .thenReturn(WorkflowStartAuthorization.Decision.ALLOWED);
      var client = new TriggerCapabilities(actions, mock(ActionAuthorization.class), workflows, workflowStart,
          "http://127.0.0.1:" + server.getAddress().getPort(), "praxis-test-token");
      var def = definition("Review", "workflow", "review-case", object());
      var actor = actor("actual-executor", "executor-login");

      var state = client.start(execution(def, actor, "manual", null), actor, praxisId);

      assertEquals("failed", state.path("status").asText());
      assertEquals("workflow_failed", state.at("/error/code").asText());
      assertEquals(failure, state.at("/error/message").asText());
      assertEquals(praxisId.toString(), state.at("/executionDetails/workflowRunId").asText());
      assertTrue(state.path("handle").isNull());
    } finally {
      server.stop(0);
    }
  }

  @Test void workflowStatusSettlesFailedRunWhoseErrorIsOnlyOnItsWorkItem() throws Exception {
    var runId = UUID.randomUUID();
    var failure = "ValueError at main.py line 18";
    var server = praxisServer(200, failedRun(runId, failure));
    try {
      var def = definition("Review", "workflow", "review-case", object());
      var actor = actor("actual-executor", "executor-login");
      var client = new TriggerCapabilities(actions, mock(ActionAuthorization.class), mock(WorkflowService.class),
          mock(WorkflowStartAuthorization.class), "http://127.0.0.1:" + server.getAddress().getPort(),
          "praxis-test-token");

      var state = client.workflowStatus(execution(def, actor, "manual", null), actor,
          object("workflowRunId", runId.toString()));

      assertEquals("failed", state.path("status").asText());
      assertEquals("workflow_failed", state.at("/error/code").asText());
      assertEquals(failure, state.at("/error/message").asText());
      assertEquals(runId.toString(), state.at("/executionDetails/workflowRunId").asText());
    } finally {
      server.stop(0);
    }
  }

  @Test void workflowStatusUsesStableFallbackWhenFailedRunHasNoErrorMessage() throws Exception {
    var runId = UUID.randomUUID();
    var body = object("id", runId.toString(), "status", "failed", "error", null,
        "nodes", array(), "workItems", array(), "steps", array());
    var server = praxisServer(200, body);
    try {
      var def = definition("Review", "workflow", "review-case", object());
      var actor = actor("actual-executor", "executor-login");
      var client = new TriggerCapabilities(actions, mock(ActionAuthorization.class), mock(WorkflowService.class),
          mock(WorkflowStartAuthorization.class), "http://127.0.0.1:" + server.getAddress().getPort(),
          "praxis-test-token");

      var state = client.workflowStatus(execution(def, actor, "manual", null), actor,
          object("workflowRunId", runId.toString()));

      assertEquals("failed", state.path("status").asText());
      assertEquals("workflow_failed", state.at("/error/code").asText());
      assertEquals("Workflow run failed", state.at("/error/message").asText());
    } finally {
      server.stop(0);
    }
  }

  @Test void workflowStatusKeepsThePraxisHandleWhileTheRunIsStillActive() throws Exception {
    var runId = UUID.randomUUID();
    var server = praxisServer(200, object("id", runId.toString(), "status", "running"));
    try {
      var def = definition("Review", "workflow", "review-case", object());
      var actor = actor("actual-executor", "executor-login");
      var client = new TriggerCapabilities(actions, mock(ActionAuthorization.class), mock(WorkflowService.class),
          mock(WorkflowStartAuthorization.class), "http://127.0.0.1:" + server.getAddress().getPort(),
          "praxis-test-token");

      var state = client.workflowStatus(execution(def, actor, "manual", null), actor,
          object("workflowRunId", runId.toString()));

      assertEquals("running", state.path("status").asText());
      assertEquals(runId.toString(), state.at("/handle/workflowRunId").asText());
      assertEquals(runId.toString(), state.at("/executionDetails/workflowRunId").asText());
    } finally {
      server.stop(0);
    }
  }

  @Test void eventTriggerAcceptsAnEventPayloadAndUsesEventFrequency() {
    var input = object("title", "Queue review", "notifyEmail", null, "content", object(
        "source", object("kind", "event",
            "ingress", object("kind", "http", "eventTypes", List.of("employee.review.requested")),
            "orderingKey", "/employeeId", "maxConcurrency", 3),
        "activation", object("kind", "workflow", "id", "agent-review",
            "inputs", object(), "variables", object("tenant", "north"))),
        "frequency", object("kind", "event"));
    var def = TaskDefinition.input(input, "UTC", false);
    assertTrue(def.eventDriven());
    assertFalse(def.scheduled());
    assertEquals("workflow", def.activation().kind());
    assertEquals("agent-review", def.activation().id());
    assertEquals("event", def.source().kind());
    assertEquals("http", def.source().ingressKind());
    assertEquals("/employeeId", def.source().orderingKey());
    assertEquals(3, def.source().maxConcurrency());
    var eventId = UUID.randomUUID();
    var cloudEvent = CloudEvent.parse(object(
        "specversion", "1.0", "id", eventId, "source", "hr-system",
        "type", "employee.review.requested", "data",
        object("orderId", "o-1", "employeeId", "staff-1")), null);
    var withEvent = def.withEvent(cloudEvent);
    assertEquals("staff-1", def.orderingKey(cloudEvent.data()));
    var actor = actor("actual-executor", "executor-login");
    var request = capabilities.praxisRunRequest(execution(withEvent, actor, "http", null), actor, UUID.randomUUID());
    var body = parse(requestBody(request));
    assertEquals("north", body.at("/variables/tenant").asText());
    assertEquals(eventId.toString(), body.at("/variables/event/id").asText());
    assertEquals("o-1", body.at("/variables/event/data/orderId").asText());
  }

  @Test void agentMailboxActivationBuildsAnIdempotentPullTask() {
    var input = object("title", "Agent inbox scan", "notifyEmail", null,
        "content", object(
            "source", object("kind", "schedule"),
            "activation", object("kind", "agentMailbox", "id", "agent-duty",
                "instruction", "Review the employee's pending tasks.",
                "outputMode", "json", "timeoutMs", 30000,
                "input", object("scope", "self"))),
        "frequency", object("kind", "daily", "time", "09:00"));
    var def = TaskDefinition.input(input, "UTC", false);
    var actor = actor("actual-executor", "executor-login");
    var execution = execution(def, actor, "schedule", Instant.parse("2026-11-30T01:00:00Z"));

    var request = capabilities.agentMailboxRequest(execution, actor, UUID.randomUUID());
    var body = parse(requestBody(request));
    assertEquals("agent-duty", def.activation().id());
    assertEquals(execution.runId().toString(), request.headers().firstValue("Idempotency-Key").orElseThrow());
    assertEquals("agent-duty", body.path("agentId").asText());
    assertEquals("actual-executor", body.path("executeAs").asText());
    assertEquals("self", body.at("/input/scope").asText());
  }

  @Test void agentMailboxActivationRefusesUndelegatedProxyExecution() {
    var input = object("title", "Agent inbox scan", "notifyEmail", null,
        "content", object(
            "source", object("kind", "schedule"),
            "activation", object("kind", "agentMailbox", "id", "agent-duty",
                "instruction", "Review another employee's tasks.", "executeAs", "someone-else")),
        "frequency", object("kind", "daily", "time", "09:00"));
    var def = TaskDefinition.input(input, "UTC", false);
    var actor = actor("actual-executor", "executor-login");
    var execution = execution(def, actor, "schedule", Instant.parse("2026-11-30T01:00:00Z"));

    var denied = assertThrows(ScheduleException.class,
        () -> capabilities.agentMailboxRequest(execution, actor, UUID.randomUUID()));
    assertEquals("PERMISSION_DENIED", denied.code);
  }

  @Test void eventTriggersRejectUnknownSourceFields() {
    var input = object("title", "Queue review", "notifyEmail", null, "content", object(
        "source", object("kind", "event", "ingress", object("kind", "http"), "windowSeconds", 10),
        "activation", object("kind", "workflow", "id", "review", "inputs", object())),
        "frequency", object("kind", "event"));

    var error = assertThrows(ScheduleException.class, () -> TaskDefinition.input(input, "UTC", false));
    assertTrue(error.getReason().contains("windowSeconds"));
  }

  @Test void bindsOneActualStartTimeToEveryDynamicDateWithoutChangingStaticParameters() throws Exception {
    var action = new Action();
    action.setDomainId("domain");
    action.setStatus(Action.STATUS_PUBLISHED);
    var function = new Function();
    function.setDomainId("domain");
    function.setFiles(List.of(new io.ontomato.dataengine.bean.function.FunctionFile("main.py", "# ontomato-python:2\nprint('done')")));
    function.setParameters(List.of(date("first"), date("second")));
    action.setFunction(function);
    when(actions.queryById("post")).thenReturn(action);
    var output = new PythonExecuteResult();
    output.setResult("published");
    when(actions.executeScheduled(eq(action), any(), eq("en"), any(), isNull(), eq(60), any())).thenReturn(output);
    var def = definition("Posting", "action", "post",
        object("parameters", object("category", "debit"), "runStartParameters", List.of("first", "second")));
    var actor = actor("actual-executor", "executor-login");
    var execution = execution(def, actor, "schedule", Instant.parse("2026-11-26T10:00:00Z"));
    var result = capabilities.start(execution, actor, null);
    var sent = ArgumentCaptor.forClass(JSONObject.class);
    verify(actions).executeScheduled(eq(action), sent.capture(), eq("en"), same(actor.user()), isNull(), eq(60), eq(execution.runId()));
    assertEquals("debit", sent.getValue().getString("category"));
    String started = result.at("/executionDetails/executionAt").asText();
    assertEquals(started, sent.getValue().getString("first"));
    assertEquals(started, sent.getValue().getString("second"));
    assertNotEquals(execution.scheduledAt(), Instant.parse(started));
    assertEquals("completed", result.path("status").asText());
    assertEquals("published", result.path("result").asText());
  }

  @Test void actionUsingTheRetiredProtocolIsRefusedBeforeDispatch() throws Exception {
    var action = new Action();
    action.setDomainId("domain");
    action.setStatus(Action.STATUS_PUBLISHED);
    var function = new Function();
    function.setDomainId("domain");
    function.setFiles(List.of(new io.ontomato.dataengine.bean.function.FunctionFile("main.py", "print('retired')")));
    action.setFunction(function);
    when(actions.queryById("post")).thenReturn(action);
    var def = definition("Posting", "action", "post", object("parameters", object()));
    var actor = actor("executor", "executor-login");
    var execution = execution(def, actor, "schedule", Instant.now());

    var refused = assertThrows(ScheduleException.class, () -> capabilities.start(execution, actor, null));
    assertEquals("TARGET_UNAVAILABLE", refused.code);
    assertEquals(io.ontomato.dataengine.service.PythonProgramProtocol.unavailableReason(
        io.ontomato.dataengine.service.FunctionPackage.entryContent(function.getFiles()), "en"),
        refused.getReason());
    verify(actions, never()).executeScheduled(any(), any(), any(), any(), any(), anyInt(), any());
  }

  @Test void malformedDynamicFieldsAreRefusedBeforeSaving() {
    var input = object("title", "Test", "notifyEmail", null,
        "frequency", object("kind", "daily", "time", "09:00"),
        "content", object(
            "source", object("kind", "schedule"),
            "activation", object("kind", "action", "id", "action",
                "parameters", object("at", "already-bound"), "runStartParameters", List.of("at"))));
    assertThrows(ScheduleException.class, () -> TaskDefinition.input(input, "UTC", false));
  }

  @Test void monthlySlotsPastTheMonthEndRunOnItsLastDay() {
    var def = new TaskDefinition("Monthly", null,
        object("source", object("kind", "schedule"),
            "activation", object("kind", "action", "id", "post", "parameters", object())),
        null, object("kind", "monthly", "day", 31, "time", "09:00"),
        "Asia/Shanghai", null, null, "action", "post");
    var now = Instant.parse("2026-02-01T00:00:00Z");
    assertEquals(Instant.parse("2026-02-28T01:00:00Z"), def.next(now, now));
  }

  @Test void applicationValuesAreRequiredOnlyForApplicationsAndUsedAcrossValidationAndExecution() {
    var missingValues = object("title", "Ask agent", "notifyEmail", null,
        "frequency", object("kind", "daily", "time", "09:00"),
        "content", object(
            "source", object("kind", "schedule"),
            "activation", object("kind", "application", "id", "agents", "formRevision", "agents-v1")));
    assertThrows(ScheduleException.class, () -> TaskDefinition.input(missingValues, "UTC", false));

    var valuesOnWorkflow = object("title", "Run flow", "notifyEmail", null,
        "frequency", object("kind", "daily", "time", "09:00"),
        "content", object(
            "source", object("kind", "schedule"),
            "activation", object("kind", "workflow", "id", "wf-1", "inputs", object(), "values", object())));
    assertThrows(ScheduleException.class, () -> TaskDefinition.input(valuesOnWorkflow, "UTC", false));

    var valid = TaskDefinition.input(object("title", "Ask agent", "notifyEmail", null,
        "frequency", object("kind", "daily", "time", "09:00"),
        "content", object(
            "source", object("kind", "schedule"),
            "activation", object("kind", "application", "id", "agents", "formRevision", "agents-v1",
                "values", object("agentId", "agent-1", "instruction", "Summarize")))), "UTC", false);
    assertEquals("agent-1", valid.applicationValues().path("agentId").asText());
    assertEquals(object("agentId", "agent-1", "instruction", "Summarize"),
        execution(valid, actor("u1", "u1"), "manual", null).wire().path("content"));

    var form = ScheduleForms.form("agents", "agents-v1",
        ScheduleJson.array().add(object("key", "agentId", "label", "Agent", "type", "text", "required", true))
            .add(object("key", "instruction", "label", "Instruction", "type", "text", "required", true)),
        object("agentId", "agent-1", "instruction", "Summarize"));
    var validated = ScheduleForms.validate(valid, form);
    var updated = valid.validated(validated);
    assertEquals("schedule", updated.mode());
    assertEquals("agents", updated.activation().id());
    assertEquals("Summarize", updated.applicationValues().path("instruction").asText());

    var blankInstruction = TaskDefinition.input(object("title", "Ask agent", "notifyEmail", null,
        "frequency", object("kind", "daily", "time", "09:00"),
        "content", object(
            "source", object("kind", "schedule"),
            "activation", object("kind", "application", "id", "agents", "formRevision", "agents-v1",
                "values", object("agentId", "agent-1", "instruction", "  ")))), "UTC", false);
    var invalid = assertThrows(ScheduleException.class, () -> ScheduleForms.validate(blankInstruction, form));
    assertEquals(422, invalid.getStatusCode().value());
    var fields = ScheduleJson.JSON.valueToTree(invalid.details.get("fields"));
    assertEquals("/content/activation/values/instruction", fields.at("/0/field").asText());
  }

  private static Parameter date(String name) {
    var parameter = new Parameter();
    parameter.setName(name);
    parameter.setType(Parameter.TYPE_TIME);
    return parameter;
  }

  private static TaskDefinition definition(
      String title,
      String kind,
      String id,
      ObjectNode activation
  ) {
    activation.put("kind", kind);
    activation.put("id", id);
    return new TaskDefinition(
        title,
        null,
        object("source", object("kind", "schedule"), "activation", activation),
        null,
        object(),
        "UTC",
        null,
        null,
        kind,
        id
    );
  }

  private static ScheduleApplication.Actor actor(String id, String login) {
    var user = new UserDetail();
    user.setId(id);
    user.setLoginCode(login);
    user.setDomainId("domain");
    return new ScheduleApplication.Actor(user, null, null, "owner-key", "en");
  }

  private static ScheduleApplication.Execution execution(TaskDefinition def, ScheduleApplication.Actor actor, String trigger, Instant slot) {
    return new ScheduleApplication.Execution("trigger-text-id", UUID.randomUUID(), actor.domain(), actor.user().getId(),
        def, "en", trigger, slot, Instant.now());
  }

  private static String requestBody(HttpRequest request) {
    var body = new CompletableFuture<String>();
    var bytes = new java.io.ByteArrayOutputStream();
    request.bodyPublisher().orElseThrow().subscribe(new Flow.Subscriber<>() {
      @Override public void onSubscribe(Flow.Subscription sub) { sub.request(Long.MAX_VALUE); }
      @Override public void onNext(ByteBuffer buffer) { byte[] data = new byte[buffer.remaining()]; buffer.get(data); bytes.writeBytes(data); }
      @Override public void onError(Throwable error) { body.completeExceptionally(error); }
      @Override public void onComplete() { body.complete(bytes.toString(StandardCharsets.UTF_8)); }
    });
    return body.join();
  }

  private static ObjectNode failedRun(UUID runId, String failure) {
    return object("id", runId.toString(), "status", "failed", "error", null,
        "nodes", array().add(object("id", "submit", "status", "failed", "error", null)),
        "workItems", array().add(object("id", UUID.randomUUID().toString(), "status", "failed", "error", failure)));
  }

  private static HttpServer praxisServer(int status, ObjectNode response) throws IOException {
    var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    server.createContext("/runs", exchange -> {
      byte[] bytes = response.toString().getBytes(StandardCharsets.UTF_8);
      exchange.getResponseHeaders().set("Content-Type", "application/json");
      exchange.sendResponseHeaders(status, bytes.length);
      try (var body = exchange.getResponseBody()) {
        body.write(bytes);
      } finally {
        exchange.close();
      }
    });
    server.start();
    return server;
  }
}
