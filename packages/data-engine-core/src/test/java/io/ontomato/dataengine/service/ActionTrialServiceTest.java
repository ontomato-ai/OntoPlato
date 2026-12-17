package io.ontomato.dataengine.service;

import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberIdentitySnapshotLookup;

import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.action.ActionTarget;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.service.FunctionCodeExplanationService.ExplainedFunction;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.impl.ABCProgramServiceImpl;
import io.ontomato.dataengine.service.impl.FunctionExplanations;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.sql.ResultSet;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowCallbackHandler;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.web.server.ResponseStatusException;

class ActionTrialServiceTest {
  private static final String CODE = "# ontomato-python:2\nprint('ok')";
  private static final String DOMAIN = "domain";
  private static final String USER = "author";
  private static final String ACTION = "action";
  private static final String SANDBOX = "sandbox";
  private static final QueryAccessService.GrantUser CALLER = new QueryAccessService.GrantUser(USER, DOMAIN);

  private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
  private final JSONRuleDao schemas = mock(JSONRuleDao.class);
  private final LangService messages = mock(LangService.class);
  private final ActionService actions = mock(ActionService.class);
  private final ActionAuthorization authorization = mock(ActionAuthorization.class);
  private final DataSandboxService sandboxes = mock(DataSandboxService.class);
  private final ActionPreconditionService preconditions = mock(ActionPreconditionService.class);
  private final MemberIdentitySnapshotLookup snapshots = mock(MemberIdentitySnapshotLookup.class);
  private final ABCProgramService programs = mock(ABCProgramService.class);
  private final UserDataPermission permission = new UserDataPermission();
  private final ActionTrialStore store = new ActionTrialStore(jdbc, schemas, messages);
  private final ActionTrialService trials =
      new ActionTrialService(store, messages, actions, authorization, sandboxes, preconditions, snapshots, programs);
  private final FunctionCodeExplanationService explainer = mock(FunctionCodeExplanationService.class);

  @BeforeEach
  void setup() {
    ReflectionTestUtils.setField(trials, "explanations", new FunctionExplanations(mock(FunctionDao.class), explainer,
        new FunctionExplanationStatus(), mock(PlatformTransactionManager.class)));
    when(authorization.requireExecution(any(), any(), any(), any())).thenReturn(MemberCapabilityGrantLookup.Admission.ALL);
    when(schemas.query(DOMAIN)).thenReturn(Map.of("classDef",
        List.of(Map.of("className", "Order"), Map.of("className", "/Invoice"))));
    when(messages.get(eq("en"), anyString())).thenAnswer(call -> call.getArgument(1));
    when(sandboxes.validateSample(any(), eq(Map.of()), eq(DOMAIN))).thenAnswer(call -> call.getArgument(0));
    when(sandboxes.open(eq(DOMAIN), eq(USER), startsWith("action-trial:"), anyLong(), anyList())).thenReturn(SANDBOX);
    when(preconditions.evaluate(any(), any(), eq(CALLER), eq(permission), any()))
        .thenReturn(ActionPreconditionService.Verdict.pass());
    when(snapshots.snapshot(CALLER, DOMAIN)).thenReturn(JSONObject.of("userId", USER));
    permission.setFullData(true);
  }

  @Test
  void digestBindsTheDefinitionAndWriteClassesWithoutParameterValues() {
    var files = List.of(new FunctionFile("main.py", CODE));
    var changedFiles = List.of(new FunctionFile("main.py", CODE + "\nprint(2)"));
    var order = new ActionTarget("Order", "id");
    var id = parameter("id", Parameter.TYPE_STRING, List.of("Invoice", "/Order"), "first");
    String digest = store.digest(DOMAIN, files, order, List.of(id), List.of("Order"));

    assertEquals(digest, store.digest(DOMAIN, files, new ActionTarget("/Order", "id"),
        List.of(parameter("id", Parameter.TYPE_STRING, List.of("Order", "/Invoice"), "second")),
        List.of("/Order")));
    assertNotEquals(digest, store.digest(DOMAIN, files, order, List.of(id), List.of("Order", "Invoice")));
    assertNotEquals(digest, store.digest(DOMAIN, files, order, List.of(id), List.of()));
    assertNotEquals(digest, store.digest(DOMAIN, files, new ActionTarget("Invoice", "id"), List.of(id), List.of("Order")));
    assertNotEquals(digest, store.digest(DOMAIN, files, new ActionTarget("Order", "otherId"), List.of(id), List.of("Order")));
    assertNotEquals(digest, store.digest(DOMAIN, files, null, List.of(id), List.of("Order")));
    assertNotEquals(digest, store.digest(DOMAIN, changedFiles, order, List.of(id), List.of("Order")));
    assertNotEquals(digest, store.digest(DOMAIN, files, order,
        List.of(parameter("otherId", id.getType(), id.getClassNames(), id.getValue())), List.of("Order")));
    assertNotEquals(digest, store.digest(DOMAIN, files, order,
        List.of(parameter("id", Parameter.TYPE_NUMBER, id.getClassNames(), 1)), List.of("Order")));
    assertNotEquals(digest, store.digest(DOMAIN, files, order,
        List.of(parameter("id", id.getType(), List.of("Order"), id.getValue())), List.of("Order")));
  }

  @Test
  void trialBindsParametersLoadsSamplesAndRecordsItsAnswerBeforeClosing() throws Exception {
    Action action = action(Action.STATUS_PENDING_REVIEW, parameter("id", Parameter.TYPE_STRING, List.of("Order"), "saved"));
    action.setTarget(new ActionTarget("Order", "id"));
    when(actions.queryById(ACTION)).thenReturn(action);
    var result = new PythonExecuteResult();
    result.setSpendTime(12L);
    when(programs.execute(anyString(), any(Function.class), eq(USER), eq(permission), eq(SANDBOX),
        eq("en"), eq(1), eq(DOMAIN), any())).thenAnswer(call -> {
          Function bound = call.getArgument(1);
          assertEquals("trial-id", bound.getParameters().getFirst().getValue());
          var context = call.<ABCProgramService.ExecutionContext>getArgument(8);
          assertNull(context.executionId());
          assertEquals(JSONObject.of("userId", USER), context.identity());
          assertEquals(List.of("Order"), context.target().classNames());
          assertEquals(SANDBOX, context.target().sandboxId());
          assertTrue(context.target().actionTrial());
          assertEquals(new ActionRuntimeGrant(DOMAIN, USER, ACTION,
              new ActionRuntimeGrant.Row("Order", "trial-id"), null), context.action());
          return new Object[]{List.of("ok"), result};
        });
    var sample = sample("Order");

    var receipt = trial(sample, JSONObject.of("id", "trial-id"));

    assertEquals("saved", action.getFunction().getParameters().getFirst().getValue());
    assertEquals("PASSED", receipt.getString("status"));
    assertEquals("passed", receipt.getString("trialStatus"));
    assertEquals("Action.sandboxTrial.passed", receipt.getString("trialStatusLabel"));
    assertTrue(receipt.getBooleanValue("passed"));
    assertEquals("{\"answer\":[\"ok\"]}", receipt.getString("result"));
    assertNull(receipt.get("error"));
    assertEquals(12L, receipt.getLong("spendTime"));
    Instant.parse(receipt.getString("testedAt"));
    var order = inOrder(sandboxes, programs, jdbc);
    order.verify(sandboxes).open(eq(DOMAIN), eq(USER), eq("action-trial:" + receipt.getString("trialId")),
        anyLong(), eq(List.of("Order")));
    order.verify(sandboxes).replaceClasses(SANDBOX, List.of("Order"), sample, DOMAIN);
    order.verify(sandboxes).reset(SANDBOX, DOMAIN);
    order.verify(programs).execute(eq(receipt.getString("trialId")), any(Function.class), eq(USER), eq(permission),
        eq(SANDBOX), eq("en"), eq(1), eq(DOMAIN), any());
    order.verify(jdbc).update(contains("INSERT INTO action_trials"), eq(receipt.getString("trialId")),
        eq(DOMAIN), eq(ACTION), eq(receipt.getString("digest")), eq("PASSED"), eq(receipt.getString("result")),
        isNull(), isNull(), isNull(), eq(12L), eq(USER), any(OffsetDateTime.class));
    order.verify(sandboxes).close(SANDBOX, DOMAIN);
  }

  @Test
  void failedPythonResultIsRecordedEvenWhenTheSandboxCloseFails() throws Exception {
    when(actions.queryById(ACTION)).thenReturn(action(Action.STATUS_UNUSED));
    var result = new PythonExecuteResult();
    result.setError("invalid order");
    result.setResult("incomplete output");
    result.setSpendTime(27L);
    when(programs.execute(anyString(), any(Function.class), eq(USER), eq(permission), eq(SANDBOX),
        eq("en"), eq(1), eq(DOMAIN), any())).thenReturn(new Object[]{null, result});
    doThrow(new IllegalStateException("drop failed")).when(sandboxes).close(SANDBOX, DOMAIN);

    var receipt = trial(null, null);

    assertEquals("FAILED", receipt.getString("status"));
    assertFalse(receipt.getBooleanValue("passed"));
    assertEquals("invalid order", receipt.getString("error"));
    assertNull(receipt.get("result"));
    verify(jdbc).update(contains("INSERT INTO action_trials"), eq(receipt.getString("trialId")),
        eq(DOMAIN), eq(ACTION), eq(receipt.getString("digest")), eq("FAILED"), isNull(),
        eq("invalid order"), isNull(), eq("invalid order"), eq(27L), eq(USER), any(OffsetDateTime.class));
    verify(sandboxes).close(SANDBOX, DOMAIN);
  }

  @Test
  void closesTheSandboxIfExecutionThrowsAnUnexpectedException() throws Exception {
    when(actions.queryById(ACTION)).thenReturn(action(Action.STATUS_PUBLISHED));
    when(programs.execute(anyString(), any(Function.class), eq(USER), eq(permission), eq(SANDBOX),
        eq("en"), eq(1), eq(DOMAIN), any())).thenThrow(new InterruptedException("request interrupted"));

    assertThrows(InterruptedException.class, () -> trial(null, null));

    verify(sandboxes).close(SANDBOX, DOMAIN);
    verifyNoInteractions(jdbc);
  }

  @Test
  void trialCarriesTheCallerTokenInTheRuntimeExecutionContext() throws Exception {
    when(actions.queryById(ACTION)).thenReturn(action(Action.STATUS_PUBLISHED));
    var executed = new PythonExecuteResult();
    executed.setResult("{\"completed\":true}");
    when(programs.execute(anyString(), any(Function.class), eq(USER), eq(permission), eq(SANDBOX),
        eq("en"), eq(1), eq(DOMAIN), any())).thenAnswer(call -> {
          var context = call.<ABCProgramService.ExecutionContext>getArgument(8);
          assertEquals("trial-caller-token", context.callerToken());
          return new Object[]{null, executed};
        });

    var receipt = trials.trialSavedAction(ACTION, null, null, "en", CALLER, permission, 1,
        ActionCallerCredential.ofToken("trial-caller-token"));

    assertEquals("PASSED", receipt.getString("status"));
    verify(sandboxes).close(SANDBOX, DOMAIN);
  }

  @Test
  void trialCarriesTheCallerApiKeyInTheRuntimeExecutionContext() throws Exception {
    when(actions.queryById(ACTION)).thenReturn(action(Action.STATUS_PUBLISHED));
    var executed = new PythonExecuteResult();
    executed.setResult("{\"completed\":true}");
    when(programs.execute(anyString(), any(Function.class), eq(USER), eq(permission), eq(SANDBOX),
        eq("en"), eq(1), eq(DOMAIN), any())).thenAnswer(call -> {
          var context = call.<ABCProgramService.ExecutionContext>getArgument(8);
          assertEquals("trial-api-key", context.callerApiKey());
          assertNull(context.callerToken());
          return new Object[]{null, executed};
        });

    var receipt = trials.trialSavedAction(ACTION, null, null, "en", CALLER, permission, 1,
        ActionCallerCredential.ofApiKey("trial-api-key"));

    assertEquals("PASSED", receipt.getString("status"));
    verify(sandboxes).close(SANDBOX, DOMAIN);
  }

  @Test
  void emptySampleRunsInAnActionTrialGrantThatRefusesEveryDataCall() throws Exception {
    when(actions.queryById(ACTION)).thenReturn(action(Action.STATUS_PUBLISHED));
    var runtimeJdbc = mock(JdbcTemplate.class);
    when(runtimeJdbc.queryForObject(contains("SELECT count(*)"), eq(Integer.class),
        anyString(), anyString(), eq(DOMAIN), anyLong())).thenReturn(1);
    var grants = new QueryGrantService(runtimeJdbc, "trial-key", mock(WorkbenchServiceAuthentication.class));
    ReflectionTestUtils.setField(grants, "contexts", sandboxes);
    when(sandboxes.requireActionTrial(SANDBOX, USER, DOMAIN))
        .thenAnswer(call -> ExecutionTarget.actionTrial(SANDBOX, List.of(), System.currentTimeMillis() + 60_000));
    var abc = new ABCProgramServiceImpl();
    var python = mock(PythonExecuteService.class);
    ReflectionTestUtils.setField(abc, "pythonExecuteService", python);
    when(programs.execute(anyString(), any(Function.class), eq(USER), eq(permission), eq(SANDBOX),
        eq("en"), eq(1), eq(DOMAIN), any())).thenAnswer(call -> abc.execute(call.getArgument(0), call.getArgument(1),
            USER, permission, SANDBOX, "en", 1, DOMAIN, call.getArgument(8)));
    when(python.executeFiles(anyString(), anyList(), eq(1), eq("en"), any(), any()))
        .thenAnswer(call -> {
          String run = call.getArgument(0);
          var authority = call.<PythonAuthority>getArgument(4);
          assertTrue(authority.target().testing());
          assertEquals(SANDBOX, authority.sandboxId());
          assertTrue(authority.classNames().isEmpty());
          var token = grants.issueExecution(authority, run, System.currentTimeMillis() + 60_000);
          for (String path : List.of("/ontology/query/execute-dsl", "/writeFunctionOperation/insert")) {
            var error = assertThrows(ResponseStatusException.class, () -> grants.verifyRequest(token, run, "POST", path));
            assertEquals(HttpStatus.FORBIDDEN, error.getStatusCode());
          }
          return new PythonExecuteResult();
        });

    var receipt = trial(null, null);

    assertEquals("PASSED", receipt.getString("status"));
    assertEquals("{\"completed\":true}", receipt.getString("result"));
    verify(sandboxes).open(eq(DOMAIN), eq(USER), anyString(), anyLong(), eq(List.of()));
    verify(sandboxes, never()).replaceClasses(any(), any(), any(), any());
    verify(sandboxes, never()).reset(any(), any());
    verify(sandboxes).close(SANDBOX, DOMAIN);
  }

  @Test
  void partialSampleGrantsStayScopedAndCannotStartLiveMetricExecution() {
    var runtimeJdbc = mock(JdbcTemplate.class);
    when(runtimeJdbc.queryForObject(contains("SELECT count(*)"), eq(Integer.class),
        anyString(), anyString(), eq(DOMAIN), anyLong())).thenReturn(1);
    var grants = new QueryGrantService(runtimeJdbc, "trial-key", mock(WorkbenchServiceAuthentication.class));
    ReflectionTestUtils.setField(grants, "contexts", sandboxes);
    long expires = System.currentTimeMillis() + 60_000;
    var target = ExecutionTarget.actionTrial(SANDBOX, List.of("Order"), expires);
    when(sandboxes.requireActionTrial(SANDBOX, USER, DOMAIN)).thenReturn(target);
    var authority = PythonAuthority.write(USER, DOMAIN, SANDBOX).withTarget(target);
    String token = grants.issueExecution(authority, "trial-run", expires);

    for (String path : List.of("/ontology/query/execute-dsl", "/writeFunctionOperation/insert")) {
      var claims = grants.verifyRequest(token, "trial-run", "POST", path);
      assertEquals(SANDBOX, claims.getString("contextId"));
      assertEquals(SANDBOX, claims.getString("sandboxId"));
      assertEquals(List.of("Order"), claims.getList("classNames", String.class));
    }
    var error = assertThrows(ResponseStatusException.class,
        () -> grants.verifyRequest(token, "trial-run", "POST", "/ontology/query/metrics/execute"));
    assertEquals(HttpStatus.FORBIDDEN, error.getStatusCode());
  }

  @Test
  void aMissingTargetKeyOrAnUnsatisfiedPreconditionRecordsFailure() throws Exception {
    Action action = action(Action.STATUS_PENDING_REVIEW, parameter("id", Parameter.TYPE_STRING, List.of("Order"), null));
    action.setTarget(new ActionTarget("Order", "id"));
    when(actions.queryById(ACTION)).thenReturn(action);
    assertTrue(trial(sample("Order"), null).getString("error").contains("explicit string value for id"));

    when(preconditions.evaluate(eq(action), eq(JSONObject.of("id", "123")), eq(CALLER), eq(permission),
        argThat(target -> target.actionTrial() && SANDBOX.equals(target.sandboxId()))))
        .thenReturn(new ActionPreconditionService.Verdict(false, List.of("order must be open")));
    assertEquals("Action.preconditionFailed: order must be open",
        trial(sample("Order"), JSONObject.of("id", "123")).getString("error"));

    verifyNoInteractions(programs);
    verify(sandboxes, times(2)).close(SANDBOX, DOMAIN);
  }

  @Test
  void sandboxProvisioningRefusalDoesNotRecordACodeFailure() {
    when(actions.queryById(ACTION)).thenReturn(action(Action.STATUS_PENDING_REVIEW));
    when(sandboxes.open(eq(DOMAIN), eq(USER), anyString(), anyLong(), eq(List.of())))
        .thenThrow(new ResponseStatusException(HttpStatus.UNPROCESSABLE_ENTITY, "SANDBOX_UNSUPPORTED"));
    var unsupported = assertThrows(OwnerRefusal.class, () -> trial(null, null));
    assertEquals("ACTION_TRIAL_SANDBOX_UNAVAILABLE", unsupported.code());
    assertTrue(unsupported.getMessage().contains("SANDBOX_UNSUPPORTED"));

    doThrow(new SandboxException(HttpStatus.UNPROCESSABLE_ENTITY, "SANDBOX_SCHEMA_FAILED: permission denied for schema"))
        .when(sandboxes).reset(SANDBOX, DOMAIN);
    var denied = assertThrows(OwnerRefusal.class, () -> trial(sample("Order"), null));
    assertEquals("ACTION_TRIAL_SANDBOX_UNAVAILABLE", denied.code());
    assertTrue(denied.getMessage().contains("permission denied for schema"));

    verify(sandboxes).close(SANDBOX, DOMAIN);
    verifyNoInteractions(programs, jdbc);
  }

  @Test
  void rejectsForeignActionsDeniedCallersAndInvalidOrOutOfScopeInputBeforeOpening() {
    when(actions.queryById(ACTION)).thenReturn(action(Action.STATUS_PENDING_REVIEW));
    var foreign = action(Action.STATUS_PUBLISHED);
    foreign.setDomainId("another-domain");
    when(actions.queryById("foreign")).thenReturn(foreign);
    assertEquals("ACTION_NOT_FOUND", assertThrows(OwnerRefusal.class,
        () -> trials.trialSavedAction("foreign", null, null, "en", CALLER, permission, 1)).code());

    doThrow(new ActionAuthorization.Denied("ACTION_TRIAL_FORBIDDEN", "Denied")).when(authorization).requireEdit(any(), any());
    assertEquals("ACTION_TRIAL_FORBIDDEN", assertThrows(OwnerRefusal.class, () -> trial(null, null)).code());
    doNothing().when(authorization).requireEdit(any(), any());

    when(sandboxes.validateSample(eq(JSONObject.of("objDatas", "bad")), eq(Map.of()), eq(DOMAIN)))
        .thenThrow(AgentHttpException.invalid("objDatas: expected an array"));
    assertEquals("ACTION_TRIAL_INVALID", assertThrows(OwnerRefusal.class,
        () -> trial(JSONObject.of("objDatas", "bad"), null)).code());
    assertEquals("ACTION_TRIAL_INVALID", assertThrows(OwnerRefusal.class,
        () -> trial(null, JSONObject.of("unknown", 1))).code());
    permission.setFullData(false);
    assertEquals("ACTION_TRIAL_FORBIDDEN", assertThrows(OwnerRefusal.class, () -> trial(sample("Order"), null)).code());

    verify(sandboxes, never()).open(any(), any(), any(), anyLong(), anyList());
    verifyNoInteractions(programs, jdbc);
  }

  @Test
  void displayBlockChecksOnlyTheLatestTrialBecausePublishPreparesTheExplanation() {
    Action action = action(Action.STATUS_PENDING_REVIEW);
    action.setCodeSegments(null);
    action.setCodeHash(null);
    action.setExplanationVersion(null);
    var failed = new ActionTrialStore.TrialSummary("failed", "FAILED", null, "bad", 12L, Instant.EPOCH);
    var passed = new ActionTrialStore.TrialSummary("passed", "PASSED", null, null, 12L, Instant.EPOCH);
    assertEquals("ACTION_TRIAL_REQUIRED", store.publishBlock(action, null, "en").code());
    assertEquals("ACTION_TRIAL_FAILED", store.publishBlock(action, failed, "en").code());
    assertNull(store.publishBlock(action, passed, "en"));
    action.setStatus(Action.STATUS_PUBLISHED);
    assertNull(store.publishBlock(action, failed, "en"));
  }

  @Test
  void batchUsesOneSchemaReadAndOneLatestTrialQueryForSharedDigests() throws Exception {
    Action first = action(Action.STATUS_PENDING_REVIEW);
    Action second = action(Action.STATUS_PENDING_REVIEW);
    second.setId("other");
    var missingFunction = new Action();
    missingFunction.setId("missing");
    String digest = store.digest(first);
    clearInvocations(schemas);
    doAnswer(call -> {
      String sql = call.getArgument(0);
      assertTrue(sql.contains("action_id=candidate.action_id"));
      assertFalse(sql.contains("action_id IS NULL"));
      assertTrue(sql.contains("ORDER BY created_at DESC, id DESC LIMIT 1"));
      var candidates = JSON.parseArray(call.<String>getArgument(2));
      assertEquals(List.of(
          JSONObject.of("action_id", ACTION, "digest", digest),
          JSONObject.of("action_id", "other", "digest", digest)), candidates);
      var rows = call.<RowCallbackHandler>getArgument(1);
      rows.processRow(trialRow(ACTION, "saved-trial", "FAILED"));
      rows.processRow(trialRow("other", "saved-trial-2", "PASSED"));
      return null;
    }).when(jdbc).query(anyString(), any(RowCallbackHandler.class), anyString(), eq(DOMAIN));

    var results = store.latestByActions(DOMAIN, List.of(first, second, missingFunction));

    assertEquals("saved-trial", results.get(ACTION).id());
    assertEquals("failed", store.statusCode(results.get(ACTION)));
    assertEquals("saved-trial-2", results.get("other").id());
    assertEquals("passed", store.statusCode(results.get("other")));
    assertNull(results.get("missing"));
    verify(schemas).query(DOMAIN);
    verify(jdbc).query(anyString(), any(RowCallbackHandler.class), anyString(), eq(DOMAIN));
  }

  @Test
  void trialExplainsAnUnexplainedDraftBeforeRunningItsWriteScope() throws Exception {
    Action unexplained = action(Action.STATUS_PENDING_REVIEW);
    JSONArray segments = JSONArray.of(JSONObject.of("id", "s1", "file", "main.py", "kind", "CREATE_OBJECT",
        "class", "Order", "title", "Create order", "codeRange", JSONObject.of("start", 1, "end", 2)));
    unexplained.setCodeSegments(null);
    unexplained.setCodeHash(null);
    unexplained.setExplanationVersion(null);
    when(actions.queryById(ACTION)).thenReturn(unexplained);
    when(explainer.explainFunction(unexplained.getFunction(), "en")).thenReturn(new ExplainedFunction(null, segments,
        null, null, FunctionPackage.hash(unexplained.getFunction().getFiles()), Function.EXPLANATION_VERSION));
    var executed = new PythonExecuteResult();
    when(programs.execute(anyString(), any(Function.class), eq(USER), eq(permission), eq(SANDBOX),
        eq("en"), eq(1), eq(DOMAIN), any())).thenReturn(new Object[]{null, executed});

    var receipt = trial(null, null);

    assertEquals("PASSED", receipt.getString("status"));
    assertEquals(segments, unexplained.getCodeSegments());
    assertEquals(store.digest(DOMAIN, unexplained.getFunction().getFiles(), null, List.of(), List.of("Order")),
        receipt.getString("digest"));
  }

  @Test
  void trialFailsWithTheReasonWhenNoUsableExplanationCanBeProduced() throws Exception {
    Action unexplained = action(Action.STATUS_PENDING_REVIEW);
    unexplained.setCodeSegments(null);
    unexplained.setCodeHash(null);
    unexplained.setExplanationVersion(null);
    when(actions.queryById(ACTION)).thenReturn(unexplained);
    when(explainer.explainFunction(unexplained.getFunction(), "en")).thenThrow(
        new OwnerRefusal("FUNCTION_EXPLANATION_OUTPUT_INVALID", "The explanation has no code segments"));

    OwnerRefusal refused = assertThrows(OwnerRefusal.class, () -> trial(null, null));

    assertEquals("FUNCTION_EXPLANATION_FAILED", refused.code());
    assertEquals("Code explanation failed: The explanation has no code segments", refused.getMessage());
    verifyNoInteractions(sandboxes, programs);
  }

  @Test
  void actionTrialGrantsProvisionedSampleClassesEvenWhenWriteScopeIsEmpty() throws Exception {
    var python = mock(PythonExecuteService.class);
    var executed = new PythonExecuteResult();
    executed.setResult("{\"completed\":true}");
    when(python.executeFiles(anyString(), anyList(), eq(1), eq("en"), any(PythonAuthority.class), any()))
        .thenReturn(executed);
    var abc = new io.ontomato.dataengine.service.impl.ABCProgramServiceImpl();
    org.springframework.test.util.ReflectionTestUtils.setField(abc, "pythonExecuteService", python);

    var function = action(Action.STATUS_PENDING_REVIEW, parameter("id", Parameter.TYPE_STRING, null, "t1")).getFunction();
    var withSample = ExecutionTarget.actionTrial(SANDBOX, List.of("Order", "Customer"), System.currentTimeMillis() + 60_000L);
    abc.execute("t-sample", function, USER, permission, SANDBOX, "en", 1, DOMAIN,
        new ABCProgramService.ExecutionContext(null, JSONObject.of(), withSample));
    verify(python).executeFiles(eq("t-sample"), eq(function.getFiles()), eq(1), eq("en"),
        argThat(authority -> List.of("Order", "Customer").equals(authority.classNames())), any());

    var emptySample = ExecutionTarget.actionTrial(SANDBOX, List.of(), System.currentTimeMillis() + 60_000L);
    abc.execute("t-empty", function, USER, permission, SANDBOX, "en", 1, DOMAIN,
        new ABCProgramService.ExecutionContext(null, JSONObject.of(), emptySample));
    verify(python).executeFiles(eq("t-empty"), eq(function.getFiles()), eq(1), eq("en"),
        argThat(authority -> authority.classNames().isEmpty()), any());
  }

  private static ResultSet trialRow(String actionId, String id, String status) throws Exception {
    var row = mock(ResultSet.class);
    when(row.getString("action_id")).thenReturn(actionId);
    when(row.getString("id")).thenReturn(id);
    when(row.getString("status")).thenReturn(status);
    when(row.getObject("created_at", OffsetDateTime.class)).thenReturn(OffsetDateTime.parse("2026-11-25T00:00:00Z"));
    return row;
  }

  private JSONObject trial(JSONObject sample, JSONObject parameters) throws Exception {
    return trials.trialSavedAction(ACTION, sample, parameters, "en", CALLER, permission, 1);
  }

  private static Action action(String status, Parameter... parameters) {
    var action = new Action();
    action.setId(ACTION);
    action.setDomainId(DOMAIN);
    action.setStatus(status);
    var function = new Function();
    function.setDomainId(DOMAIN);
    function.setOperation(Function.OPERATION_WRITE);
    function.setParameters(List.of(parameters));
    var files = List.of(new FunctionFile("main.py", CODE));
    function.setFiles(files);
    function.setCodeSegments(JSONArray.of(JSONObject.of("id", "s1", "file", "main.py", "kind", "COMPUTE",
        "title", "Run action", "codeRange", JSONObject.of("start", 1, "end", 2))));
    function.setCodeHash(FunctionPackage.hash(files));
    function.setExplanationVersion(Function.EXPLANATION_VERSION);
    if (Action.STATUS_PUBLISHED.equals(status)) {
      function.setFrozenWriteClasses(List.of());
    }
    action.setFunction(function);
    return action;
  }

  @Test
  void missingSandboxSampleDataForTargetReturnsLocalizedTier2MessageAndTechnicalDetail() throws Exception {
    when(messages.get("zh-CN", "Action.trialMissingSampleData"))
        .thenReturn("沙箱里缺少对象类型「{0}」的数据，无法完成试跑。请展开试跑表单底部的「自定义样例数据（JSON）」补充几条样例记录后再试。");
    when(messages.get("zh-CN", "Action.sandboxTrial.failed")).thenReturn("沙箱试跑：失败");
    Action action = action(Action.STATUS_PENDING_REVIEW, parameter("id", Parameter.TYPE_STRING, List.of("Order"), null));
    action.setTarget(new ActionTarget("Order", "id"));
    when(actions.queryById(ACTION)).thenReturn(action);

    var receipt = trials.trialSavedAction(ACTION, null, JSONObject.of("id", "ORD-1"), "zh-CN", CALLER, permission, 1);

    assertEquals("FAILED", receipt.getString("status"));
    assertFalse(receipt.getBooleanValue("passed"));
    assertEquals(ActionTrialService.CODE_MISSING_SAMPLE_DATA, receipt.getString("errorCode"));
    assertEquals(JSONObject.of("classNames", "Order"), receipt.getJSONObject("errorParams"));
    assertTrue(receipt.getString("error").contains("Order"));
    assertTrue(receipt.getString("error").contains("自定义样例数据（JSON）"));
    assertEquals(receipt.getString("error"), receipt.getString("userMessage"));
    assertTrue(receipt.getString("technicalDetail").contains("SANDBOX_FORBIDDEN"));
    verifyNoInteractions(programs);
  }

  @Test
  void missingSandboxSampleDataInPythonQueryExtractsMissingClasses() throws Exception {
    when(messages.get("en", "Action.trialMissingSampleData"))
        .thenReturn("The sandbox has no sample data for object type \"{0}\". Expand \"Custom sample data (JSON)\" to add records.");
    Action action = action(Action.STATUS_PENDING_REVIEW);
    when(actions.queryById(ACTION)).thenReturn(action);
    var pythonResult = new PythonExecuteResult();
    pythonResult.setError("HTTP 403: {\"code\":\"SANDBOX_FORBIDDEN\",\"message\":\"SANDBOX_FORBIDDEN\",\"missingClasses\":[\"Customer\"]}");
    pythonResult.setSpendTime(18L);
    when(programs.execute(anyString(), any(Function.class), eq(USER), eq(permission), eq(SANDBOX),
        eq("en"), eq(1), eq(DOMAIN), any())).thenReturn(new Object[]{null, pythonResult});

    var receipt = trial(null, null);

    assertEquals("FAILED", receipt.getString("status"));
    assertEquals(ActionTrialService.CODE_MISSING_SAMPLE_DATA, receipt.getString("errorCode"));
    assertEquals(JSONObject.of("classNames", "Customer"), receipt.getJSONObject("errorParams"));
    assertTrue(receipt.getString("error").contains("Customer"));
    assertTrue(receipt.getString("technicalDetail").contains("SANDBOX_FORBIDDEN"));
  }

  @Test
  void publishedActionWithoutFrozenWriteScopeIsRefusedInTrial() {
    Action unfrozen = action(Action.STATUS_PUBLISHED);
    unfrozen.getFunction().setFrozenWriteClasses(null);
    when(actions.queryById(ACTION)).thenReturn(unfrozen);

    OwnerRefusal refused = assertThrows(OwnerRefusal.class, () -> trial(null, null));
    assertEquals("ACTION_NOT_EXECUTABLE", refused.code());
    assertTrue(refused.getMessage().contains("not frozen"), refused.getMessage());
    verifyNoInteractions(sandboxes, programs);
  }

  private static Parameter parameter(String name, String type, List<String> classes, Object value) {
    var parameter = new Parameter();
    parameter.setName(name);
    parameter.setType(type);
    parameter.setClassNames(classes);
    parameter.setValue(value);
    return parameter;
  }

  private static JSONObject sample(String className) {
    return JSONObject.of("objDatas", List.of(JSONObject.of("className", className, "rows", List.of())),
        "relDatas", List.of(), "vectorDatas", List.of());
  }
}
