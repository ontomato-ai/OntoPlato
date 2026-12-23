package io.ontomato.dataengine.schedules;

import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.identity.ScheduleIdentity;

import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberIdentitySnapshotLookup;

import static io.ontomato.dataengine.schedules.ScheduleJson.*;
import static org.awaitility.Awaitility.await;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.sun.net.httpserver.HttpServer;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.*;
import io.ontomato.dataengine.service.agent.AgentRuntimeClient;
import io.ontomato.dataengine.service.authorization.*;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import io.ontomato.dataengine.service.identity.UserCredentials;
import io.ontomato.dataengine.service.impl.ABCProgramServiceImpl;
import io.ontomato.dataengine.service.impl.ActionServiceImpl;
import io.ontomato.dataengine.service.impl.PythonExecuteServiceImpl;
import io.ontomato.dataengine.service.scheduling.OntologyScheduleReferences;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

class PlatformScheduleTest extends PostgresTestDatabase {
  private TaskStore store;
  private TransactionTemplate transactions;
  private final SaTokenIdentityService identities = mock(SaTokenIdentityService.class);
  private final ScheduleIdentity identity = mock(ScheduleIdentity.class);
  private final ScheduleApplications applications = mock(ScheduleApplications.class);
  private final ScheduleApplication provider = mock(ScheduleApplication.class);
  private final AuthorizationSubjects subjects = mock(AuthorizationSubjects.class);
  private final JdbcAuthorizationStore policy = mock(JdbcAuthorizationStore.class);
  private final ActionService actions = mock(ActionService.class);
  private final ActionAuthorization actionAccess = mock(ActionAuthorization.class);
  private final UserDetail alice = user("alice", "sales");
  private final UserDetail bob = user("bob", "sales");
  private UserCredentials credentials;
  private PlatformTasks tasks;
  private PlatformScheduler scheduler;
  private final MemberPrincipalDirectory principals = mock(MemberPrincipalDirectory.class);
  private MockMvc http;

  @BeforeEach
  void setup() {
    store = new TaskStore(jdbc, dataSource);
    store.initialize();
    transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
    credentials = new UserCredentials(jdbc, identity, "test-seal");
    var definitions = new CapabilityDefinitions(new AuthorizationService(subjects, policy,
        new ManagementOperations(List.of(new PlatformTasks.Operations(), new io.ontomato.dataengine.service.authorization.ObjectSave())), null, null), identities);
    when(actionAccess.standalone(any(), any(), any())).thenReturn(MemberCapabilityGrantLookup.Admission.ALL);
    var capabilities = new TriggerCapabilities(actions, actionAccess, mock(io.ontomato.dataengine.service.WorkflowService.class),
        mock(io.ontomato.dataengine.service.authorization.WorkflowStartAuthorization.class), "http://unused", "praxis-test-token");
    var action = new Action();
    action.setId("a");
    action.setName("Posting");
    action.setDomainId("sales");
    action.setStatus(Action.STATUS_PUBLISHED);
    var date = new Parameter();
    date.setName("at");
    date.setType(Parameter.TYPE_TIME);
    var function = new Function();
    function.setDomainId("sales");
    function.setOperation(Function.OPERATION_WRITE);
    function.setFiles(List.of(new io.ontomato.dataengine.bean.function.FunctionFile("main.py", "# ontomato-python:2\nprint('done')")));
    function.setParameters(List.of(date));
    action.setFunction(function);
    when(actions.queryById("a")).thenReturn(action);
    when(actions.queryList(eq(Action.STATUS_PUBLISHED), isNull(), isNull(), eq("sales"))).thenReturn(List.of(action));
    when(actions.queryList(isNull(), isNull(), isNull(), eq("sales"))).thenReturn(List.of(action));
    for (var member : List.of(alice, bob, user("alice", "another-domain"))) {
      when(identity.creator(member.getDomainId(), member.getId())).thenReturn(member);
      when(subjects.resolveRoles(member.getDomainId(), member.getId())).thenAnswer(call ->
          new RoleResolution(Set.of("schedule-role"), Set.of("schedule-role"), List.of(), Set.of(), Map.of(), false));
    }
    when(policy.policies(anyString(), eq(Set.of("schedule-role")))).thenReturn(List.of(
        new PolicyRef("schedule-role", "schedule-create", PolicyKind.OBJECT),
        new PolicyRef("schedule-role", "schedule-management", PolicyKind.MANAGEMENT)));
    when(policy.managementOperations(anyString(), eq(Set.of("schedule-management"))))
        .thenReturn(Set.of(io.ontomato.dataengine.service.authorization.ObjectSave.TRIGGER));
    when(identity.interactiveLogin()).thenReturn(true);
    when(identity.issueKey(alice)).thenReturn("alice-key");
    when(identity.issueKey(bob)).thenReturn("bob-key");
    when(identity.accepts("alice-key", "sales", "alice")).thenReturn(true);
    when(identity.accepts("bob-key", "sales", "bob")).thenReturn(true);
    when(applications.require("agents", "sales")).thenReturn(provider);
    when(applications.canEnter(eq("agents"), any())).thenReturn(true);
    when(provider.remote()).thenReturn(true);
    when(provider.asynchronous()).thenReturn(true);
    when(provider.validate(any(), any())).thenAnswer(call -> {
      TaskDefinition def = call.getArgument(0);
      return new ScheduleApplication.Validation(def.applicationValues(), def.formRevision(), def.timeZone(), array(), null);
    });
    when(principals.activePrincipalIds(eq("sales"), anyCollection())).thenAnswer(call -> {
      java.util.Collection<String> ids = call.getArgument(1);
      return ids.contains("bob") ? Set.of("bob") : Set.of();
    });
    auth(alice);
    tasks = new PlatformTasks(store, identities, identity, credentials, applications, capabilities, definitions, transactions, new DomainCoauthorValidator(principals));
    ReflectionTestUtils.setField(tasks, "configuredZone", "Asia/Shanghai");
    scheduler = new PlatformScheduler(store, transactions, applications, capabilities, credentials, identity, mock(TaskMail.class));
    http = MockMvcBuilders.standaloneSetup(new PlatformTaskController(tasks, mock(io.ontomato.dataengine.service.LangService.class))).build();
  }

  @Test
  void praxisCoordinateIsReservedOnceAndResolvesTheAdmittedExecutor() {
    var taskId = UUID.randomUUID().toString();
    var definition = TaskDefinition.input(workflowInput(), "Asia/Shanghai", true);
    assertTrue(store.insert(taskId, "sales", "alice", "alice", List.of(), definition,
        null, array(), "en", "PUBLISHED", "alice", null, false));
    UUID eventId = UUID.randomUUID();
    var admitted = store.admit(store.get(taskId, false), "bob", eventId, "manual", null);
    UUID coordinate = store.reservePraxisHandle(admitted.execution());

    assertNotEquals(eventId, coordinate);
    assertEquals(coordinate, store.reservePraxisHandle(admitted.execution()));
    assertEquals("bob", store.praxisRun("sales", coordinate, false).orElseThrow().snapshot().executorId());
    assertTrue(store.praxisRun("sales", coordinate, true).isEmpty());
    assertTrue(store.praxisRun("another-domain", coordinate, false).isEmpty());
  }

  @AfterEach void stop() { scheduler.stop(); }

  private static UserDetail user(String id, String domain) {
    var user = new UserDetail();
    user.setId(id);
    user.setLoginCode(id + "-login");
    user.setDomainId(domain);
    user.setEnable(true);
    return user;
  }

  private void auth(User user) { when(identities.getCurrentUser()).thenReturn(user); }

  private static ObjectNode actionInput() {
    return object("title", "Post balances",
        "content", object(
            "source", object("kind", "schedule"),
            "activation", object(
                "kind", "action",
                "id", "a",
                "parameters", object("id", 17),
                "runStartParameters", List.of("at"))),
        "frequency", object("kind", "interval", "every", 1, "unit", "hour"), "notifyEmail", null);
  }

  private static ObjectNode workflowInput() {
    return object("title", "Start a review",
        "content", object(
            "source", object("kind", "schedule"),
            "activation", object("kind", "workflow", "id", "wf-review", "inputs", object())),
        "frequency", object("kind", "interval", "every", 1, "unit", "hour"), "notifyEmail", null);
  }

  private static ObjectNode appInput() {
    return object("title", "Ask the agent",
        "content", object(
            "source", object("kind", "schedule"),
            "activation", object(
                "kind", "application",
                "id", "agents",
                "formRevision", "v1",
                "values", object("question", "Find anomalies"))),
        "frequency", object("kind", "interval", "every", 1, "unit", "hour"), "notifyEmail", null);
  }

  private static ObjectNode eventInput() {
    return object("title", "Review queued work",
        "content", object(
            "source", object("kind", "event",
                "ingress", object("kind", "http", "eventTypes", List.of("work.item.queued"))),
            "activation", object(
                "kind", "agentMailbox",
                "id", "agent-duty",
                "instruction", "Review the queued item.")),
        "frequency", object("kind", "event"), "notifyEmail", null);
  }

  private static ObjectNode publicEventInput(int maxPerMinute) {
    return object("title", "Collect feedback",
        "content", object(
            "source", object("kind", "event",
                "ingress", object("kind", "http", "access", "public", "maxPerMinute", maxPerMinute,
                    "eventTypes", List.of("feedback.submitted"))),
            "activation", object(
                "kind", "agentMailbox",
                "id", "agent-duty",
                "instruction", "Register the feedback.")),
        "frequency", object("kind", "event"), "notifyEmail", null);
  }

  private static String cloudEvent(UUID id, String type, String text) {
    return object("specversion", "1.0", "id", id.toString(), "source", "report-skill", "type", type,
        "data", object("text", text)).toString();
  }

  @Test
  void publicHttpIngressAdmitsAnonymousEventsAsItsExecutorWithinItsLimitAndAnswersOnlyTheRun() throws Exception {
    // Opening a trigger to anyone is publishing it beyond its author: it needs the trigger change operation.
    var key = UUID.randomUUID();
    assertThrows(ResponseStatusException.class, () -> tasks.create(key, publicEventInput(1), "en", true));
    when(policy.managementOperations(anyString(), eq(Set.of("schedule-management"))))
        .thenReturn(Set.of(io.ontomato.dataengine.service.authorization.ObjectSave.TRIGGER, PlatformTasks.CHANGE));
    assertEquals("alice", tasks.create(key, publicEventInput(1), "en", true).task().path("reviewedBy").asText());
    var larger = publicEventInput(1);
    ((ObjectNode) larger.at("/content/source/ingress")).put("maxEventKiB", 128);
    String configured = tasks.create(UUID.randomUUID(), larger, "en", true).task().path("id").asText();
    String member = tasks.create(UUID.randomUUID(), eventInput(), "en", true).task().path("id").asText();
    var language = mock(LangService.class);
    when(language.get(anyString(), anyString())).thenReturn("at most {limit}");
    var anonymous = MockMvcBuilders.standaloneSetup(new PlatformTaskController(tasks, language)).build();
    auth(null);

    UUID first = UUID.randomUUID();
    for (int attempt = 0; attempt < 2; attempt++) {
      // The same event sent again replays its run and does not use up the limit.
      anonymous.perform(post("/platform/triggers/{id}/events", key).contentType(MediaType.APPLICATION_JSON)
              .content(cloudEvent(first, "feedback.submitted", "Export is slow")))
          .andExpect(status().isAccepted())
          .andExpect(content().json("{\"id\":\"" + first + "\",\"status\":\"queued\"}", true));
    }
    assertEquals("alice", store.run(first).snapshot().executorId());
    anonymous.perform(post("/platform/triggers/{id}/events", key).contentType(MediaType.APPLICATION_JSON)
            .content(cloudEvent(UUID.randomUUID(), "feedback.submitted", "Charts are blank")))
        .andExpect(status().isTooManyRequests())
        .andExpect(jsonPath("$.error.code").value("RATE_LIMITED"))
        .andExpect(jsonPath("$.error.message").value("at most 1"));
    anonymous.perform(post("/platform/triggers/{id}/events", key).contentType(MediaType.APPLICATION_JSON)
            .content(cloudEvent(UUID.randomUUID(), "feedback.submitted", "x".repeat(TaskDefinition.DEFAULT_EVENT_KIB * 1024))))
        .andExpect(status().isPayloadTooLarge())
        .andExpect(jsonPath("$.error.code").value("EVENT_TOO_LARGE"));
    anonymous.perform(post("/platform/triggers/{id}/events", configured).contentType(MediaType.APPLICATION_JSON)
            .content(cloudEvent(UUID.randomUUID(), "feedback.submitted", "x".repeat(70 * 1024))))
        .andExpect(status().isAccepted());
    // A trigger that keeps its ingress for members still needs a signed-in caller.
    anonymous.perform(post("/platform/triggers/{id}/events", member).contentType(MediaType.APPLICATION_JSON)
            .content(cloudEvent(UUID.randomUUID(), "work.item.queued", "Queued")))
        .andExpect(status().isUnauthorized());
    auth(alice);
    UUID signedIn = UUID.randomUUID();
    http.perform(post("/platform/triggers/{id}/events", member).contentType(MediaType.APPLICATION_JSON)
            .content(cloudEvent(signedIn, "work.item.queued", "Queued")))
        .andExpect(status().isAccepted())
        .andExpect(jsonPath("$.snapshot.executorId").value("alice"));
    assertEquals(3, jdbc.queryForObject("SELECT count(*) FROM trigger_run", Integer.class));
  }

  @Test
  void enabledEventTriggerDoesNotScheduleAWallClockRun() {
    var key = UUID.randomUUID();
    var created = tasks.create(key, eventInput(), "en", true).task();
    assertTrue(created.path("nextRunAt").isNull());
    assertNull(store.get(key.toString(), false).nextRunAt());
  }

  @Test
  void textIdOwnerAndCoauthorsShareOneDefinitionButNotPrivateResults() throws Exception {
    var def = TaskDefinition.input(actionInput(), "Asia/Shanghai", false);
    String id = "trigger-post-balances";
    store.insert(id, "sales", "alice", "alice", List.of("bob"), def, null, array(), "en", "PUBLISHED", null, null, false);
    assertEquals(Set.of(id), store.registeredIds("sales", Set.of(id, "missing-trigger")));
    assertTrue(store.registeredIds("another-domain", Set.of(id)).isEmpty());
    var runId = UUID.randomUUID();
    var privateResult = "Alice's private result";
    transactions.executeWithoutResult(tx -> store.admit(store.get(id, true), "alice", runId, "manual", null));
    jdbc.update("UPDATE trigger_run SET status='completed',finished_at=now(),result=?,result_summary=?,result_link=?::jsonb WHERE id=?",
        privateResult, privateResult, object("appId", "agents", "path", "/private").toString(), runId);
    http.perform(get("/platform/triggers/{id}/runs/{run}", id, runId)).andExpect(status().isOk())
        .andExpect(jsonPath("$.result").value(privateResult)).andExpect(jsonPath("$.snapshot.executorId").value("alice"));
    auth(bob);
    http.perform(get("/platform/triggers/{id}", id)).andExpect(status().isOk())
        .andExpect(jsonPath("$.targetName").value("Posting"))
        .andExpect(jsonPath("$.lastRun.status").value("completed"))
        .andExpect(jsonPath("$.lastRun.resultSummary").value(org.hamcrest.Matchers.nullValue()))
        .andExpect(jsonPath("$.lastRun.resultLink").value(org.hamcrest.Matchers.nullValue()))
        .andExpect(jsonPath("$.latestResult").value(org.hamcrest.Matchers.nullValue()));
    http.perform(get("/platform/triggers/{id}/runs/{run}", id, runId)).andExpect(status().isNotFound());
    http.perform(get("/platform/triggers/{id}/runs", id)).andExpect(jsonPath("$.runs.length()").value(0));
    http.perform(get("/platform/triggers").param("countOnly", "true")).andExpect(jsonPath("$.total").value(1));
    http.perform(put("/platform/triggers/{id}", id).contentType(MediaType.APPLICATION_JSON)
        .content(actionInput().put("revision", 1).toString())).andExpect(status().isForbidden());
    auth(user("alice", "another-domain"));
    http.perform(get("/platform/triggers/{id}", id)).andExpect(status().isNotFound());
    http.perform(get("/platform/triggers").param("countOnly", "true")).andExpect(jsonPath("$.total").value(0));
  }

  @Test
  void altersTargetAndRetainsSnapshotWhileManualDispatchUsesClicker() throws Exception {
    var body = appInput().put("executorId", "bob");
    var key = UUID.randomUUID();
    when(policy.managementOperations("sales", Set.of("schedule-management"))).thenReturn(Set.of("trigger.lifecycle.change", io.ontomato.dataengine.service.authorization.ObjectSave.TRIGGER));
    var created = tasks.create(key, body, "en", false).task();
    assertEquals("PENDING_REVIEW", created.path("status").asText());
    String id = key.toString();
    var runId = UUID.randomUUID();
    var response = tasks.manual(id, runId, "en", false);
    assertEquals("alice", response.at("/snapshot/executorId").asText());
    assertEquals(response, tasks.manual(id, runId, "en", false));
    var revision = actionInput().put("revision", 1);
    assertEquals("TASK_RUNNING", assertThrows(ScheduleException.class, () -> tasks.update(id, revision, "en")).code);
    when(provider.start(any(), any())).thenReturn(ScheduleForms.execution("completed").put("result", "done"));
    scheduler.dispatch(runId);
    verify(provider).start(argThat(exec -> "alice".equals(exec.executorId())), argThat(actor -> "alice-key".equals(actor.apiKey())));
    assertEquals("action", tasks.update(id, revision, "en").path("targetKind").asText());
    assertEquals("agents", tasks.detail(id, runId).at("/snapshot/appId").asText());
    assertEquals("done", tasks.detail(id, runId).path("result").asText());
    assertEquals("REVISION_CONFLICT", assertThrows(ScheduleException.class, () -> tasks.update(id, revision, "en")).code);
  }

  @Test
  void coauthorMayEditDraftAndDelegatedPublishSchedulesWithoutPauseUntilAutoIssue() throws Exception {
    var key = UUID.randomUUID();
    var draft = appInput().put("executorId", "bob");
    draft.set("coauthorIds", JSON.valueToTree(List.of("bob")));
    tasks.create(key, draft, "en", false);
    String id = key.toString();
    var publish = object("revision", 1, "status", "PUBLISHED");
    assertThrows(CapabilityDefinitions.Denied.class, () -> tasks.status(id, publish, "en"));
    when(policy.managementOperations("sales", Set.of("schedule-management"))).thenReturn(Set.of("trigger.lifecycle.change", io.ontomato.dataengine.service.authorization.ObjectSave.TRIGGER));
    var published = tasks.status(id, publish, "en");
    assertEquals("alice", published.path("reviewedBy").asText());
    assertTrue(published.path("pause").isNull());
    assertFalse(published.path("nextRunAt").isNull());
    assertFalse(credentials.hasValidKey("sales", "bob"));

    var runId = UUID.randomUUID();
    transactions.executeWithoutResult(tx -> store.admit(store.get(id, true), "bob", runId, "schedule", Instant.now()));
    when(provider.start(any(), any())).thenReturn(ScheduleForms.execution("completed").put("result", "ok"));
    scheduler.dispatch(runId);
    assertTrue(credentials.hasValidKey("sales", "bob"));
    verify(provider).start(argThat(exec -> "bob".equals(exec.executorId())), argThat(actor -> "bob-key".equals(actor.apiKey())));

    // Creating or enabling a trigger for oneself still requires an interactive login session.
    when(identity.interactiveLogin()).thenReturn(false);
    var selfCreate = UUID.randomUUID();
    assertEquals("INTERACTIVE_LOGIN_REQUIRED",
        assertThrows(io.ontomato.dataengine.service.agent.AgentHttpException.class,
            () -> tasks.create(selfCreate, appInput(), "en", true)).code());
    // Legacy renewal endpoint and credentialStatus filter are removed.
    http.perform(post("/platform/triggers/credential/renew")).andExpect(status().isNotFound());
    http.perform(get("/platform/triggers").param("includeCredentialStatus", "true")).andExpect(status().isBadRequest());
  }

  @Test
  void freezesEmailAttributionAtAdmissionAndChangesItOnlyWithTheAddress() {
    var key = UUID.randomUUID();
    String id = key.toString();
    String firstEmail = "alice@example.test";
    var input = appInput().put("executorId", "bob").put("notifyEmail", firstEmail);
    input.putArray("coauthorIds").add("bob");
    var created = tasks.create(key, input, "en", false).task();
    assertFalse(created.has("notifyEmailSetBy"));
    assertEquals("alice", store.get(id, false).notifyEmailSetBy());

    var runId = UUID.randomUUID();
    var admission = tasks.manual(id, runId, "en", false);
    assertFalse(admission.path("snapshot").has("notifyEmailSetBy"));
    when(provider.start(any(), any())).thenReturn(ScheduleForms.execution("completed").put("result", "done"));
    scheduler.dispatch(runId);

    auth(bob);
    tasks.update(id, input.put("revision", 1).put("title", "Updated task"), "en");
    assertEquals("alice", store.get(id, false).notifyEmailSetBy());

    tasks.update(id, input.put("revision", 2).put("notifyEmail", "bob@example.test"), "en");
    assertEquals("bob", store.get(id, false).notifyEmailSetBy());
    var snapshot = store.run(runId).snapshot();
    assertEquals("alice", snapshot.executorId());
    assertEquals("alice", snapshot.notifyEmailSetBy());
    assertEquals(firstEmail, snapshot.definition().notifyEmail());

    tasks.update(id, input.put("revision", 3).putNull("notifyEmail"), "en");
    var task = store.get(id, false);
    assertNull(task.definition().notifyEmail());
    assertNull(task.notifyEmailSetBy());
  }

  @Test
  void validatesOnlyNewCoauthorsAgainstActiveDomainMembership() {
    var key = UUID.randomUUID();
    String id = key.toString();
    var input = actionInput();
    for (String invalid : List.of("overseas", "disabled", "unknown")) {
      input.putArray("coauthorIds").add(invalid);
      assertThrows(org.springframework.web.server.ResponseStatusException.class, () -> tasks.create(key, input, "en", false));
      assertNull(store.get(id, false));
    }

    input.putArray("coauthorIds").add("bob");
    tasks.create(key, input, "en", false);
    when(principals.activePrincipalIds("sales", List.of("bob"))).thenReturn(Set.of());
    assertFalse(tasks.create(key, input, "en", false).created());

    input.put("revision", 1).putArray("coauthorIds").add("bob").add("overseas");
    assertThrows(org.springframework.web.server.ResponseStatusException.class, () -> tasks.update(id, input, "en"));
    assertEquals(1, store.get(id, false).revision());

    input.putArray("coauthorIds").add("bob");
    tasks.update(id, input, "en");
    assertEquals(List.of("bob"), store.get(id, false).coauthors());
  }

  @Test
  void dueSlotAdvancesAndRecordsSkipWhenManualRunIsActive() {
    String id = UUID.randomUUID().toString();
    tasks.create(UUID.fromString(id), appInput(), "en", true);
    var manual = UUID.randomUUID();
    tasks.manual(id, manual, "en", false);
    jdbc.update("UPDATE trigger_run SET dispatched_at=now(),deadline=now()+interval '1 hour' WHERE id=?", manual);
    var slot = Instant.now().minusSeconds(120).truncatedTo(java.time.temporal.ChronoUnit.SECONDS);
    jdbc.update("UPDATE trigger_def SET next_run_at=? WHERE id=?", TaskStore.timestamp(slot), id);
    when(provider.status(any(), any())).thenReturn(ScheduleForms.execution("running"));
    scheduler.tick();
    assertEquals(slot, store.get(id, false).lastFiredAt());
    assertTrue(store.get(id, false).nextRunAt().isAfter(Instant.now()));
    var last = tasks.history(id, null, 20).path("runs").get(0);
    assertEquals("skipped", last.path("status").asText());
    assertEquals("prior_run_active", last.at("/error/code").asText());
  }

  @Test
  void targetRejectionOfPlatformAcceptedKeyDoesNotRotateSharedKeyOrAffectSiblingTask() {
    credentials.prepareForSetup(alice);
    reset(identity);
    when(identity.creator("sales", "alice")).thenReturn(alice);
    when(identity.creator("sales", "bob")).thenReturn(bob);
    when(identity.interactiveLogin()).thenReturn(true);
    when(identity.accepts("alice-key", "sales", "alice")).thenReturn(true);
    when(identity.issueKey(alice)).thenReturn("alice-key-rotated");
    when(identity.accepts("alice-key-rotated", "sales", "alice")).thenReturn(true);

    var badTask = UUID.randomUUID();
    var goodTask = UUID.randomUUID();
    tasks.create(badTask, appInput().put("title", "Rejecting target"), "en", true);
    tasks.create(goodTask, appInput().put("title", "Healthy target"), "en", true);

    var badRun = UUID.randomUUID();
    var goodRun = UUID.randomUUID();
    transactions.executeWithoutResult(tx -> {
      store.admit(store.get(badTask.toString(), true), "alice", badRun, "schedule", Instant.now());
      store.admit(store.get(goodTask.toString(), true), "alice", goodRun, "schedule", Instant.now());
    });
    when(provider.start(argThat(exec -> exec != null && badTask.toString().equals(exec.taskId())), any()))
        .thenThrow(new ScheduleException(401, "UNAUTHENTICATED", "Target rejected key"));
    when(provider.start(argThat(exec -> exec != null && goodTask.toString().equals(exec.taskId())), any()))
        .thenReturn(ScheduleForms.execution("completed").put("result", "sibling ok"));

    scheduler.dispatch(badRun);
    assertEquals("credential_invalid", tasks.detail(badTask.toString(), badRun).at("/error/code").asText());
    assertEquals("Target rejected a valid background credential",
        tasks.detail(badTask.toString(), badRun).at("/error/message").asText());
    assertTrue(tasks.detail(badTask.toString()).path("pause").isNull());
    assertTrue(credentials.hasValidKey("sales", "alice"));
    verify(identity, never()).issueKey(alice);

    scheduler.dispatch(goodRun);
    assertEquals("completed", tasks.detail(goodTask.toString(), goodRun).path("status").asText());
    verify(provider).start(argThat(exec -> exec != null && goodTask.toString().equals(exec.taskId())),
        argThat(actor -> "alice-key".equals(actor.apiKey())));
  }

  @Test
  void autoReissuesOnceForActiveMemberOnInvalidKeyAndNeverLoops() {
    var id = UUID.randomUUID();
    tasks.create(id, appInput(), "en", true);
    jdbc.update("UPDATE platform_task_credential SET valid=false WHERE domain_id='sales' AND creator_id='alice'");

    reset(identity);
    when(identity.creator("sales", "alice")).thenReturn(alice);
    when(identity.issueKey(alice)).thenReturn("alice-key-v2");
    when(identity.accepts("alice-key-v2", "sales", "alice")).thenReturn(true);

    // 1. Invalidated credential is automatically reissued once and run completes.
    var run1 = UUID.randomUUID();
    transactions.executeWithoutResult(tx -> store.admit(store.get(id.toString(), true), "alice", run1, "schedule", Instant.now()));
    when(provider.start(any(), any())).thenReturn(ScheduleForms.execution("completed").put("result", "reissued ok"));
    scheduler.dispatch(run1);
    assertEquals("completed", tasks.detail(id.toString(), run1).path("status").asText());
    verify(identity, times(1)).issueKey(alice);
    verify(provider).start(any(), argThat(actor -> "alice-key-v2".equals(actor.apiKey())));

    // 2. Stored key becomes unaccepted by platform during start -> reissues once and retries once.
    reset(identity, provider);
    when(identity.creator("sales", "alice")).thenReturn(alice);
    when(identity.issueKey(alice)).thenReturn("alice-key-v3");
    when(identity.accepts("alice-key-v2", "sales", "alice")).thenReturn(true, false);
    when(identity.accepts("alice-key-v3", "sales", "alice")).thenReturn(true);
    when(provider.remote()).thenReturn(true);
    when(provider.asynchronous()).thenReturn(true);
    when(provider.start(any(), argThat(actor -> actor != null && "alice-key-v2".equals(actor.apiKey()))))
        .thenThrow(new ScheduleException(401, "UNAUTHENTICATED", "Stale key"));
    when(provider.start(any(), argThat(actor -> actor != null && "alice-key-v3".equals(actor.apiKey()))))
        .thenReturn(ScheduleForms.execution("completed").put("result", "retried ok"));
    var run2 = UUID.randomUUID();
    transactions.executeWithoutResult(tx -> store.admit(store.get(id.toString(), true), "alice", run2, "schedule", Instant.now()));
    scheduler.dispatch(run2);
    assertEquals("completed", tasks.detail(id.toString(), run2).path("status").asText());
    verify(identity, times(1)).issueKey(alice);

    // 3. Reissue once and retry still rejected with unaccepted key -> fails once, never loops, does not pause.
    reset(identity, provider);
    when(identity.creator("sales", "alice")).thenReturn(alice);
    when(identity.issueKey(alice)).thenReturn("alice-key-v4");
    when(identity.accepts("alice-key-v3", "sales", "alice")).thenReturn(true, false);
    when(identity.accepts("alice-key-v4", "sales", "alice")).thenReturn(true, false);
    when(provider.remote()).thenReturn(true);
    when(provider.asynchronous()).thenReturn(true);
    when(provider.start(any(), any())).thenThrow(new ScheduleException(401, "UNAUTHENTICATED", "Rejected again"));
    var run3 = UUID.randomUUID();
    transactions.executeWithoutResult(tx -> store.admit(store.get(id.toString(), true), "alice", run3, "schedule", Instant.now()));
    scheduler.dispatch(run3);
    assertEquals("failed", tasks.detail(id.toString(), run3).path("status").asText());
    assertEquals("credential_invalid", tasks.detail(id.toString(), run3).at("/error/code").asText());
    assertTrue(tasks.detail(id.toString()).path("pause").isNull());
    verify(identity, times(1)).issueKey(alice);
    verify(provider, times(2)).start(any(), any());
  }

  @Test
  void disabledOrRemovedExecutorNeverGetsReissuedAndAutoRecoversWhenReenabled() {
    var id = UUID.randomUUID();
    tasks.create(id, appInput(), "en", true);
    jdbc.update("UPDATE platform_task_credential SET valid=false WHERE domain_id='sales' AND creator_id='alice'");

    // Disable executor -> pauses with creator_unavailable and never issues a key.
    reset(identity);
    var disabledAlice = user("alice", "sales");
    disabledAlice.setEnable(false);
    when(identity.creator("sales", "alice")).thenReturn(disabledAlice);
    var runDisabled = UUID.randomUUID();
    transactions.executeWithoutResult(tx -> store.admit(store.get(id.toString(), true), "alice", runDisabled, "schedule", Instant.now()));
    scheduler.dispatch(runDisabled);
    assertEquals("failed", store.run(runDisabled).status());
    assertEquals("creator_unavailable", store.run(runDisabled).error().code());
    var paused = store.get(id.toString(), false);
    assertEquals("creator_unavailable", paused.pause().code());
    assertNull(paused.nextRunAt());
    verify(identity, never()).issueKey(any());

    // Periodic check while still disabled keeps it paused.
    scheduler.resumeRecoveredPausedTriggers(Instant.now());
    assertEquals("creator_unavailable", store.get(id.toString(), false).pause().code());

    // Removed from domain also keeps it paused and never issues a key.
    when(identity.creator("sales", "alice")).thenReturn(null);
    scheduler.resumeRecoveredPausedTriggers(Instant.now());
    assertEquals("creator_unavailable", store.get(id.toString(), false).pause().code());
    assertThrows(UserCredentials.MemberUnavailable.class, () -> credentials.reissueForActiveMember("sales", "alice", null));
    verify(identity, never()).issueKey(any());

    // Re-enable executor -> recovery unpauses with a future slot without eagerly issuing a key.
    when(identity.creator("sales", "alice")).thenReturn(alice);
    when(identity.issueKey(alice)).thenReturn("alice-key-recovered");
    when(identity.accepts("alice-key-recovered", "sales", "alice")).thenReturn(true);
    Instant beforeResume = Instant.now();
    scheduler.resumeRecoveredPausedTriggers(beforeResume);
    var resumed = store.get(id.toString(), false);
    assertNull(resumed.pause());
    assertNotNull(resumed.nextRunAt());
    assertTrue(resumed.nextRunAt().isAfter(beforeResume));
    verify(identity, never()).issueKey(any());

    // Next due run automatically reissues the key and completes.
    var runRecovered = UUID.randomUUID();
    transactions.executeWithoutResult(tx -> store.admit(store.get(id.toString(), true), "alice", runRecovered, "schedule", Instant.now()));
    when(provider.start(any(), any())).thenReturn(ScheduleForms.execution("completed").put("result", "recovered ok"));
    scheduler.dispatch(runRecovered);
    assertEquals("completed", store.run(runRecovered).status());
    verify(identity, times(1)).issueKey(alice);
    verify(provider).start(any(), argThat(actor -> "alice-key-recovered".equals(actor.apiKey())));
  }

  @Test
  void unregisteredApplicationPausesOnceThenAutoRecoversWhenRegisteredWithoutCatchUp() {
    var id = UUID.randomUUID();
    tasks.create(id, appInput(), "en", true);
    jdbc.update("UPDATE platform_task_credential SET valid=false WHERE domain_id='sales' AND creator_id='alice'");
    reset(identity, applications);
    when(identity.creator("sales", "alice")).thenReturn(alice);
    when(identity.issueKey(alice)).thenReturn("alice-key-boot");
    when(identity.accepts("alice-key-boot", "sales", "alice")).thenReturn(true);
    when(applications.canEnter("agents", alice)).thenReturn(true);

    // Simulate first boot before workbench registers the agents application.
    var missing = new ScheduleException(404, "APPLICATION_NOT_FOUND",
        "The scheduled application is not installed in this domain");
    doThrow(missing).when(applications).require("agents", "sales");
    var missedSlot = Instant.now().minusSeconds(120).truncatedTo(ChronoUnit.SECONDS);
    var firstRun = UUID.randomUUID();
    transactions.executeWithoutResult(tx -> store.admit(store.get(id.toString(), true), "alice", firstRun, "schedule", missedSlot));
    scheduler.dispatch(firstRun);
    assertEquals("failed", store.run(firstRun).status());
    assertEquals("application_unavailable", store.run(firstRun).error().code());
    var paused = store.get(id.toString(), false);
    assertEquals("application_unavailable", paused.pause().code());
    assertNull(paused.nextRunAt());
    verify(identity, never()).issueKey(any());

    // Recovery check while application is still missing keeps the trigger paused.
    scheduler.resumeRecoveredPausedTriggers(Instant.now());
    assertEquals("application_unavailable", store.get(id.toString(), false).pause().code());
    assertEquals(1, tasks.history(id.toString(), null, 20).path("runs").size());

    // Workbench registers the application -> unified recovery clears pause and schedules next future slot (no catch-up).
    doReturn(provider).when(applications).require("agents", "sales");
    Instant beforeResume = Instant.now();
    scheduler.resumeRecoveredPausedTriggers(beforeResume);
    var resumed = store.get(id.toString(), false);
    assertNull(resumed.pause());
    assertNotNull(resumed.nextRunAt());
    assertTrue(resumed.nextRunAt().isAfter(beforeResume));
    assertEquals(1, tasks.history(id.toString(), null, 20).path("runs").size());
    verify(identity, never()).issueKey(any());

    // Next due run succeeds and auto-reissues the credential on demand.
    var recoveredRun = UUID.randomUUID();
    transactions.executeWithoutResult(tx -> store.admit(store.get(id.toString(), true), "alice", recoveredRun, "schedule", resumed.nextRunAt()));
    when(provider.start(any(), any())).thenReturn(ScheduleForms.execution("completed").put("result", "app recovered"));
    scheduler.dispatch(recoveredRun);
    assertEquals("completed", store.run(recoveredRun).status());
    verify(identity, times(1)).issueKey(alice);
  }

  @Test
  void uninstalledApplicationAndManualPauseReasonsStayPausedAcrossRecovery() {
    var uninstalledId = UUID.randomUUID();
    var permissionId = UUID.randomUUID();
    var targetId = UUID.randomUUID();
    var changedId = UUID.randomUUID();
    tasks.create(uninstalledId, appInput().put("title", "Uninstalled app"), "en", true);
    tasks.create(permissionId, appInput().put("title", "Permission denied"), "en", true);
    tasks.create(targetId, actionInput().put("title", "Target unavailable"), "en", true);
    tasks.create(changedId, appInput().put("title", "Definition changed"), "en", true);

    jdbc.update("UPDATE trigger_def SET pause_code='application_unavailable',pause_message='App uninstalled',next_run_at=NULL WHERE id=?",
        uninstalledId.toString());
    jdbc.update("UPDATE trigger_def SET pause_code='permission_denied',pause_message='Entry denied',next_run_at=NULL WHERE id=?",
        permissionId.toString());
    jdbc.update("UPDATE trigger_def SET pause_code='target_unavailable',pause_message='Target removed',next_run_at=NULL WHERE id=?",
        targetId.toString());
    jdbc.update("UPDATE trigger_def SET pause_code='definition_changed',pause_message='Form changed',next_run_at=NULL WHERE id=?",
        changedId.toString());

    // Uninstalled app stays unavailable; everything else (member, action, permissions) is healthy.
    when(applications.require("agents", "sales")).thenThrow(
        new ScheduleException(404, "APPLICATION_NOT_FOUND", "The scheduled application is not installed in this domain"));

    scheduler.resumeRecoveredPausedTriggers(Instant.now());

    for (var entry : Map.of(
        uninstalledId.toString(), "application_unavailable",
        permissionId.toString(), "permission_denied",
        targetId.toString(), "target_unavailable",
        changedId.toString(), "definition_changed").entrySet()) {
      var trigger = store.get(entry.getKey(), false);
      assertNotNull(trigger.pause(), entry.getValue());
      assertEquals(entry.getValue(), trigger.pause().code());
      assertNull(trigger.nextRunAt(), entry.getValue());
      assertEquals(1, trigger.revision(), entry.getValue());
    }
  }

  @Test
  void transientDependencyFailureDoesNotPauseTrigger() {
    var id = UUID.randomUUID();
    tasks.create(id, appInput(), "en", true);
    var runId = UUID.randomUUID();
    transactions.executeWithoutResult(tx -> store.admit(store.get(id.toString(), true), "alice", runId, "schedule", Instant.now()));
    when(provider.start(any(), any())).thenThrow(new ScheduleException(503, "DEPENDENCY_UNAVAILABLE", "Workbench restarting"));
    scheduler.dispatch(runId);
    assertEquals("failed", store.run(runId).status());
    assertEquals("dependency_unavailable", store.run(runId).error().code());
    var trigger = store.get(id.toString(), false);
    assertNull(trigger.pause());
    assertNotNull(trigger.nextRunAt());
  }

  @Test
  void missingApplicationPermissionPausesWithoutIssuingCredential() {
    var id = UUID.randomUUID();
    tasks.create(id, appInput(), "en", true);
    jdbc.update("UPDATE platform_task_credential SET valid=false WHERE domain_id='sales' AND creator_id='alice'");
    reset(identity);
    when(identity.creator("sales", "alice")).thenReturn(alice);
    when(applications.canEnter("agents", alice)).thenReturn(false);

    var runId = UUID.randomUUID();
    transactions.executeWithoutResult(tx -> store.admit(store.get(id.toString(), true), "alice", runId, "schedule", Instant.now()));
    scheduler.dispatch(runId);
    assertEquals("permission_denied", store.run(runId).error().code());
    assertEquals("permission_denied", store.get(id.toString(), false).pause().code());
    verify(identity, never()).issueKey(any());
  }

  @Test
  void aLateFailureCannotRepauseATriggerItsAuthorAlreadyDisabled() {
    var key = UUID.randomUUID();
    var runId = UUID.randomUUID();
    String id = key.toString();
    tasks.create(key, appInput(), "en", true);
    tasks.manual(id, runId, "en", false);
    when(provider.start(any(), any())).thenReturn(ScheduleForms.execution("running"));
    scheduler.dispatch(runId);
    assertEquals("running", store.run(runId).status());
    tasks.enabled(id, object("enabled", false, "revision", 1), "en");

    var reason = object("code", "permission_denied", "message", "Provider access revoked");
    var refusal = ScheduleForms.execution("failed");
    refusal.set("error", reason);
    refusal.set("pause", reason);
    when(provider.status(any(), any())).thenReturn(refusal);
    scheduler.settle(Instant.now());

    assertEquals("failed", store.run(runId).status());
    assertEquals("permission_denied", store.run(runId).error().code());
    var trigger = store.get(id, false);
    assertFalse(trigger.enabled());
    assertNull(trigger.pause());
    assertNull(trigger.nextRunAt());
    assertEquals(2, trigger.revision());
  }

  @Test
  void previewManualRunIsRefusedBeforeAdmissionForEveryTargetWhileRegistrationIsNot() throws Exception {
    var preview = "preview";
    // Registering a trigger is building: a preview saves it as any caller does.
    var application = UUID.randomUUID();
    http.perform(post("/platform/triggers").header("Idempotency-Key", application).header(PreviewExecution.HEADER, preview)
            .contentType(MediaType.APPLICATION_JSON).content(appInput().toString()))
        .andExpect(status().isCreated());
    var action = UUID.randomUUID();
    tasks.create(action, actionInput(), "en", true);
    String workflow = "trigger-start-review";
    store.insert(workflow, "sales", "alice", "alice", List.of(), TaskDefinition.input(workflowInput(), "Asia/Shanghai", false),
        null, array(), "en", "PUBLISHED", null, null, false);
    // Running one now is running: refused for an Action, an application and a workflow alike, before any run exists.
    for (var id : List.of(action.toString(), application.toString(), workflow)) {
      http.perform(post("/platform/triggers/{id}/runs", id).header("Idempotency-Key", UUID.randomUUID())
              .header(PreviewExecution.HEADER, preview))
          .andExpect(status().isUnprocessableEntity())
          .andExpect(jsonPath("$.error.code").value(PreviewExecution.WRITE_CODE))
          .andExpect(jsonPath("$.error.message").value(PreviewExecution.WRITE_MESSAGE));
      assertEquals(0, tasks.history(id, null, 20).path("runs").size(), id);
    }
    assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM trigger_run", Integer.class));
    verify(actions, never()).executeScheduled(any(), any(), any(), any(), any(), anyInt(), any());
    verify(provider, never()).start(any(), any());
    // The same manual run without the preview identity is admitted as before.
    http.perform(post("/platform/triggers/{id}/runs", application).header("Idempotency-Key", UUID.randomUUID()))
        .andExpect(status().isAccepted());
  }

  @Test
  void actionAdmissionRefusesUngrantableTargetsAndPausesWhenTheGrantIsRevoked() throws Exception {
    var id = UUID.randomUUID();
    tasks.create(id, actionInput(), "en", true);
    var runId = UUID.randomUUID();
    tasks.manual(id.toString(), runId, "en", false);

    var denied = new ActionAuthorization.Denied("ACTION_NOT_GRANTED", "No role grants this action");
    when(actionAccess.standalone(any(), any(), any())).thenReturn(MemberCapabilityGrantLookup.Admission.DENIED);
    when(actionAccess.requireExecution(any(), any(), any(), any())).thenThrow(denied);
    http.perform(get("/platform/triggers/targets")).andExpect(status().isOk())
        .andExpect(jsonPath("$.actions").isEmpty());
    http.perform(post("/platform/triggers/{id}/runs", id).header("Idempotency-Key", UUID.randomUUID()))
        .andExpect(status().isForbidden()).andExpect(jsonPath("$.error.code").value("PERMISSION_DENIED"))
        .andExpect(jsonPath("$.error.message").value(denied.getMessage()));

    when(actions.executeScheduled(any(), any(), any(), any(), any(), anyInt(), any())).thenThrow(denied);
    scheduler.dispatch(runId);
    assertEquals("permission_denied", store.run(runId).error().code());
    assertEquals(denied.getMessage(), store.run(runId).error().message());
    assertEquals("permission_denied", store.get(id.toString(), false).pause().code());
  }

  @Test
  void dueActionSignsAndVerifiesARealRuntimeGrantForItsExecutor() throws Exception {
    var grants = new QueryGrantService(jdbc, "test-signing", new WorkbenchServiceAuthentication("service"));
    grants.initialize();
    var permissions = mock(UserPermissionSvc.class);
    var bobPermission = new UserDataPermission();
    bobPermission.setFullData(true);
    when(permissions.getDataPermission("bob", "sales")).thenReturn(bobPermission);
    when(identity.dataPermission("sales", "bob")).thenReturn(bobPermission);
    var scheduleOperations = Set.of("trigger.lifecycle.change", io.ontomato.dataengine.service.authorization.ObjectSave.TRIGGER);
    var target = new ObjectTarget("sales", Kind.ACTION, "a");
    jdbc.execute("CREATE TABLE action (id text PRIMARY KEY, domain_id text, status text, created_by text, coauthor_ids text)");
    jdbc.update("INSERT INTO action VALUES (?, ?, ?, 'author', '[]')", target.id(), target.domainId(), Action.STATUS_PUBLISHED);
    var scheduledPolicy = spy(new JdbcAuthorizationStore(jdbc, null));
    doReturn(List.of(new PolicyRef("schedule-role", "schedule-management", PolicyKind.MANAGEMENT)))
        .when(scheduledPolicy).policies("sales", Set.of("schedule-role"));
    doReturn(scheduleOperations).when(scheduledPolicy).managementOperations("sales", Set.of("schedule-management"));
    when(subjects.resolveRoles("sales", "bob")).thenReturn(
        new RoleResolution(Set.of("poster"), Set.of("poster"), List.of(), Set.of(), Map.of(), false));
    doReturn(List.of(new PolicyRef("poster", "posting", PolicyKind.OBJECT)))
        .when(scheduledPolicy).policies("sales", Set.of("poster"));
    doReturn(List.of(new ObjectGrant("posting", target, Verb.EXECUTE, GrantScope.ALL)))
        .when(scheduledPolicy).objectGrants(target, Verb.EXECUTE, Set.of("posting"));
    var authorization = new AuthorizationService(subjects, scheduledPolicy,
        new ManagementOperations(List.of(new PlatformTasks.Operations(), new io.ontomato.dataengine.service.authorization.ObjectSave())), null, null);
    var definitions = new CapabilityDefinitions(authorization, identities);
    var actionAccess = new ActionAuthorization(authorization, mock(AdminService.class));
    var programs = new ABCProgramServiceImpl();
    var realActions = scheduledActionService(actionAccess, programs);
    var capabilities = new TriggerCapabilities(realActions, actionAccess, mock(WorkflowService.class),
        mock(io.ontomato.dataengine.service.authorization.WorkflowStartAuthorization.class), "http://unused", "praxis-test-token");
    var service = new PlatformTasks(store, identities, identity, credentials, applications, capabilities, definitions, transactions, new DomainCoauthorValidator(principals));
    ReflectionTestUtils.setField(service, "configuredZone", "Asia/Shanghai");
    var key = UUID.randomUUID();
    var input = actionInput().put("executorId", "bob");
    input.set("content", object(
        "source", object("kind", "schedule"),
        "activation", object(
            "kind", "action",
            "id", "a",
            "parameters", object("org_id", null, "up", null, "tags", array(), "amounts", array(), "dates", array()),
            "runStartParameters", List.of("cutoff"))));
    var mvc = MockMvcBuilders.standaloneSetup(new PlatformTaskController(service, mock(io.ontomato.dataengine.service.LangService.class))).build();
    mvc.perform(post("/platform/triggers").header("Idempotency-Key", key).contentType(MediaType.APPLICATION_JSON)
        .content(input.toString())).andExpect(status().isCreated())
        .andExpect(jsonPath("$.creatorId").value("alice")).andExpect(jsonPath("$.executorId").value("bob"));
    var slot = Instant.now().minusSeconds(30).truncatedTo(ChronoUnit.SECONDS);
    jdbc.update("UPDATE trigger_def SET next_run_at=? WHERE id=?", TaskStore.timestamp(slot), key.toString());

    var signed = new AtomicReference<JSONObject>();
    var cutoff = new AtomicReference<Instant>();
    var fixtureError = new AtomicReference<Throwable>();
    var fixture = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    fixture.createContext("/v1/code-executions", exchange -> {
      try {
        String output;
        if (exchange.getRequestMethod().equals("POST")) {
          var body = com.alibaba.fastjson2.JSON.parseObject(exchange.getRequestBody().readAllBytes());
          var params = runtimeFile(body, "parameters.json");
          for (String name : List.of("org_id", "up")) {
            assertTrue(params.containsKey(name));
            assertNull(params.get(name));
          }
          for (String name : List.of("tags", "amounts", "dates")) assertTrue(params.getJSONArray(name).isEmpty());
          cutoff.set(Instant.parse(params.getString("cutoff")));
          var delivered = runtimeFile(body, "identity.json");
          assertEquals("bob", delivered.getString("principalId"));
          assertEquals("sales", delivered.getString("domainId"));
          String token = body.getJSONObject("environment").getJSONObject("secrets").getString("ONTOMATO_TK");
          String runId = exchange.getRequestHeaders().getFirst("Idempotency-Key");
          var claims = grants.verifyRequest(token, runId, "POST", "/writeFunctionOperation/update");
          assertThrows(ResponseStatusException.class,
              () -> grants.verifyRequest(token, UUID.randomUUID().toString(), "POST", "/writeFunctionOperation/update"));
          var callback = new MockHttpServletRequest();
          callback.addHeader("tk", token);
          callback.setAttribute(QueryGrantService.ATTRIBUTE, claims);
          var access = new QueryAccessService(identities, permissions, grants).access(callback);
          assertEquals("bob", access.user().getId());
          assertEquals("sales", access.user().getDomainId());
          assertEquals(bobPermission, access.permission());
          grants.requireActionOwner(claims, bob, realActions);
          assertThrows(OwnerRefusal.class, () -> grants.requireActionOwner(claims, alice, realActions));
          assertThrows(OwnerRefusal.class, () -> grants.requireActionOwner(claims, user("bob", "another-domain"), realActions));
          var limit = QueryGrantService.limit(callback);
          assertTrue(limit.permits(new AuthorizationService.Data(List.of("Ledger"))));
          assertTrue(limit.permits(new AuthorizationService.Data(List.of("AnotherClass"))));
          QueryGrantService.requireWriteClasses(claims, "Ledger");
          assertThrows(ResponseStatusException.class,
              () -> QueryGrantService.requireWriteClasses(claims, "AnotherClass"));
          signed.set(claims);
          output = "{}";
        } else if (exchange.getRequestURI().getPath().endsWith("/outputs/stdout")) {
          output = "done";
        } else {
          output = "{\"status\":\"stopped\",\"exitCode\":0,\"outputs\":[{\"name\":\"stdout\"}]}";
        }
        byte[] payload = output.getBytes(StandardCharsets.UTF_8);
        exchange.sendResponseHeaders(200, payload.length);
        exchange.getResponseBody().write(payload);
      } catch (Throwable failure) {
        fixtureError.set(failure);
        exchange.sendResponseHeaders(500, -1);
      } finally {
        exchange.close();
      }
    });
    fixture.start();
    var scheduled = new PlatformScheduler(store, transactions, applications, capabilities, credentials, identity, mock(TaskMail.class));
    var previousEntrance = ReflectionTestUtils.getField(BackendSessionEntrance.class, "instance");
    try {
      var entrance = new BackendSessionEntrance();
      ReflectionTestUtils.setField(entrance, "sessionRegistryService", mock(SessionRegistryService.class));
      entrance.publishInstance();
      var runtime = new AgentRuntimeClient("http://127.0.0.1:" + fixture.getAddress().getPort(), "host", "http://fixture");
      ReflectionTestUtils.setField(programs, "pythonExecuteService", new PythonExecuteServiceImpl(new RuntimeCodeClient(runtime), grants));
      scheduled.tick();
      var trigger = store.get(key.toString(), false);
      await().atMost(Duration.ofSeconds(20)).untilAsserted(() -> {
        var runs = store.history(trigger, "bob", null, null, 1);
        assertEquals(1, runs.size());
        assertNotEquals("running", runs.getFirst().status());
      });
      var run = store.history(trigger, "bob", null, null, 1).getFirst();
      assertNull(fixtureError.get(), String.valueOf(fixtureError.get()));
      assertEquals("completed", run.status(), String.valueOf(run.error()));
      assertEquals("schedule", run.trigger());
      assertEquals(slot, run.scheduledAt());
      assertEquals("done", run.result());
      assertEquals("alice", run.snapshot().creatorId());
      assertEquals("bob", run.snapshot().executorId());
      assertTrue(cutoff.get().isAfter(slot));
      assertEquals(cutoff.get(), Instant.parse(run.executionDetails().at("/parameters/cutoff").asText()));
      var verified = signed.get();
      assertTrue(QueryGrantService.isActionExecution(verified));
      assertEquals(run.id().toString(), verified.getString("runId"));
      assertEquals("live", verified.getString("target"));
      assertEquals("sales", verified.getString("domainId"));
      assertEquals("bob", verified.getString("userId"));
      assertEquals(QueryGrantService.SCOPE_CALLER, verified.getString("classScopeMode"));
      assertEquals(List.of(), verified.getList("classNames", String.class));
      assertEquals(List.of("Ledger"), verified.getList("writeClassNames", String.class));
      var actionExecution = verified.getJSONObject("actionExecution");
      assertEquals("a", actionExecution.getString("actionId"));
      assertNull(actionExecution.get("workflowStep"));
    } finally {
      scheduled.stop();
      fixture.stop(0);
      ReflectionTestUtils.setField(BackendSessionEntrance.class, "instance", previousEntrance);
    }
  }

  private ActionServiceImpl scheduledActionService(ActionAuthorization authorization, ABCProgramServiceImpl programs) {
    var action = new Action();
    action.setId("a");
    action.setName("Action posting");
    action.setDomainId("sales");
    action.setStatus(Action.STATUS_PUBLISHED);
    var function = new Function();
    function.setId("f");
    function.setName("Post balances");
    function.setDomainId("sales");
    function.setOperation(Function.OPERATION_WRITE);
    function.setFiles(List.of(new io.ontomato.dataengine.bean.function.FunctionFile("main.py", "# ontomato-python:2\nprint('done')")));
    function.setFrozenWriteClasses(List.of("Ledger"));
    function.setParameters(com.alibaba.fastjson2.JSON.parseArray("""
        [{"name":"org_id","type":"TYPE_STRING"},{"name":"up","type":"TYPE_NUMBER"},
         {"name":"tags","type":"TYPE_STRING_ARRAY"},{"name":"amounts","type":"TYPE_NUMBER_ARRAY"},
         {"name":"dates","type":"TYPE_TIME_ARRAY"},{"name":"cutoff","type":"TYPE_TIME"}]
        """, Parameter.class));
    action.setFunction(function);
    var service = spy(new ActionServiceImpl(mock(DomainCoauthorValidator.class)));
    doReturn(action).when(service).queryById("a");
    doReturn(List.of(action)).when(service).queryList(null, null, null, "sales");
    var queries = mock(OntologyQueryService.class);
    var snapshots = mock(MemberIdentitySnapshotLookup.class);
    when(snapshots.snapshot(any(), anyString())).thenAnswer(call -> JSONObject.of(
        "principalId", ((User) call.getArgument(0)).getId(), "domainId", call.getArgument(1), "roles", List.of()));
    ReflectionTestUtils.setField(service, "authorization", authorization);
    ReflectionTestUtils.setField(service, "abcProgramService", programs);
    ReflectionTestUtils.setField(service, "queries", queries);
    ReflectionTestUtils.setField(service, "langService", mock(LangService.class));
    ReflectionTestUtils.setField(service, "preconditions", new ActionPreconditionService(mock(DslService.class), mock(AdminService.class), queries));
    ReflectionTestUtils.setField(service, "identitySnapshots", snapshots);
    return service;
  }

  private static JSONObject runtimeFile(JSONObject body, String name) {
    return body.getJSONArray("files").stream().map(JSONObject::from).filter(file -> name.equals(file.getString("path")))
        .map(file -> com.alibaba.fastjson2.JSON.parseObject(file.getString("content"))).findFirst().orElseThrow();
  }

  @Test
  void deletingTargetsSeesReferencesThroughTheActualActionFunctionBinding() {
    jdbc.execute("CREATE TABLE action(id text PRIMARY KEY,domain_id text,function_id text)");
    jdbc.execute("INSERT INTO action VALUES('a','sales','f')");
    var id = UUID.randomUUID();
    tasks.create(id, actionInput(), "en", false);
    var references = new OntologyScheduleReferences(jdbc);
    assertTrue(references.referencesAction("a"));
    assertTrue(references.references("f"));
    assertEquals(List.of("f"), references.referencedFunctions());
    tasks.delete(id.toString(), "\"1\"");
    assertFalse(references.referencesAction("a"));
    assertFalse(references.references("f"));
  }

  @Test
  void cancellingTriggerRunLeavesErrorColumnsNullAcrossDatabaseListAndHistory() throws Exception {
    var taskId = UUID.randomUUID().toString();
    var definition = TaskDefinition.input(eventInput(), "Asia/Shanghai", false);
    assertTrue(store.insert(taskId, "sales", "alice", "alice", List.of(), definition,
        null, array(), "en", "PUBLISHED", "alice", null, true));
    var runId = UUID.randomUUID();
    var admitted = store.admitEvent(store.get(taskId, false), "alice", runId, "http", definition, null);
    assertNotNull(admitted);

    http.perform(post("/platform/triggers/{id}/runs/{runId}/cancel", taskId, runId)
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"reason\":\"Stopped by operator\"}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.id").value(runId.toString()))
        .andExpect(jsonPath("$.status").value("cancelled"))
        .andExpect(jsonPath("$.finishedAt").isNotEmpty())
        .andExpect(jsonPath("$.error").value(org.hamcrest.Matchers.nullValue()));

    var row = jdbc.queryForMap("SELECT status, error_code, error_message, finished_at FROM trigger_run WHERE id = ?", runId);
    assertEquals("cancelled", row.get("status"));
    assertNull(row.get("error_code"));
    assertNull(row.get("error_message"));
    assertNotNull(row.get("finished_at"));

    http.perform(get("/platform/triggers"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.tasks[0].id").value(taskId))
        .andExpect(jsonPath("$.tasks[0].lastRun.id").value(runId.toString()))
        .andExpect(jsonPath("$.tasks[0].lastRun.status").value("cancelled"))
        .andExpect(jsonPath("$.tasks[0].lastRun.finishedAt").isNotEmpty())
        .andExpect(jsonPath("$.tasks[0].lastRun.error").value(org.hamcrest.Matchers.nullValue()));

    http.perform(get("/platform/triggers/{id}/runs", taskId))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.runs[0].id").value(runId.toString()))
        .andExpect(jsonPath("$.runs[0].status").value("cancelled"))
        .andExpect(jsonPath("$.runs[0].finishedAt").isNotEmpty())
        .andExpect(jsonPath("$.runs[0].error").value(org.hamcrest.Matchers.nullValue()));
  }
}
