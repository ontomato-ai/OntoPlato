package io.ontomato.dataengine.service;

import static io.ontomato.dataengine.service.authorization.CapabilityDefinitionTestSupport.subject;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.action.BusinessMeaning;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.bean.function.ReturnDef;
import io.ontomato.dataengine.controller.ActionController;
import io.ontomato.dataengine.controller.WriteFunctionOperationController;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.impl.ABCProgramServiceImpl;
import io.ontomato.dataengine.service.impl.FunctionExplanations;
import io.ontomato.dataengine.service.impl.ActionServiceImpl;
import io.ontomato.dataengine.service.impl.FunctionCodeExplanationValidator;
import io.ontomato.dataengine.service.scheduling.OntologyScheduleReferences;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Supplier;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

/**
 * Contract tests for Batch 3 (778 final design):
 * 1. Fail-closed #1: when code explanation omits a written class, BOTH sandbox trial and live
 *    execution reject writes to that class with a clear "Code explanation did not list this write"
 *    message, even if parameter or legacy returnDef classNames include it.
 * 2. Fail-closed #2: when code explanation fabricates a class absent from domain schema,
 *    explanation validation rejects it with FUNCTION_EXPLANATION_WRITE_SCOPE_INVALID.
 * 3. Publish freeze & re-explain immutability: publishing locks frozenWriteClasses on Function;
 *    subsequent re-explanation never alters live write scope and only surfaces writeScopeDrift.
 */
class ActionWriteScopeFreezeTest {
  private static final String DOMAIN = "domain-freeze";
  private static final String USER = "operator-1";
  private static final String SIGNING_KEY = "freeze-signing-key";
  private static final List<FunctionFile> FILES = List.of(
      new FunctionFile("main.py", "# ontomato-python:2\n# writes Order and Task\nprint('ok')\n"));
  private static final List<Map<String, Object>> SCHEMA = List.of(
      Map.of("className", "Order", "attrs", List.of(Map.of("name", "id", "enable", true, "primaryKey", true))),
      Map.of("className", "Task", "attrs", List.of(Map.of("name", "id", "enable", true, "primaryKey", true))));

  @AfterEach
  void cleanup() {
    RequestContextHolder.resetRequestAttributes();
  }

  @Test
  void explanationOmittingWrittenClassBlocksBothTrialAndLiveWithExplicitMessage() throws Exception {
    JdbcTemplate jdbc = mock(JdbcTemplate.class);
    DataSandboxService sandboxes = mock(DataSandboxService.class);
    QueryGrantService grants =
        new QueryGrantService(jdbc, SIGNING_KEY, new WorkbenchServiceAuthentication("internal"));
    ReflectionTestUtils.setField(grants, "contexts", sandboxes);
    when(jdbc.queryForObject(contains("id=? AND run_id=?"), eq(Integer.class),
        anyString(), anyString(), anyString(), anyLong())).thenReturn(1);

    WriteFunctionOperationService writeService = mock(WriteFunctionOperationService.class);
    WriteFunctionOperationController writeController = new WriteFunctionOperationController();
    ReflectionTestUtils.setField(writeController, "writeFunctionOperationService", writeService);
    ReflectionTestUtils.setField(writeController, "queryGrantService", grants);

    // Code explanation ONLY lists Order (omits Task), while parameter AND returnDef list Task.
    // Trial runs on the draft explanation; live runs on the publish-time frozen snapshot.
    Function trialFn = explainedWriteFunction(List.of("Order"));
    Parameter p = new Parameter();
    p.setName("taskId");
    p.setType(Parameter.TYPE_STRING);
    p.setClassNames(List.of("Task"));
    trialFn.setParameters(List.of(p));
    ReturnDef legacyReturn = new ReturnDef();
    legacyReturn.setClassNames(List.of("Order", "Task"));
    trialFn.setReturnDef(legacyReturn);

    Function liveFn = explainedWriteFunction(List.of("Order"));
    liveFn.setParameters(List.of(p));
    liveFn.setReturnDef(legacyReturn);
    liveFn.setFrozenWriteClasses(List.of("Order"));

    long deadline = System.currentTimeMillis() + 60_000L;
    ExecutionTarget trialTarget = ExecutionTarget.actionTrial("sb-1", List.of("Order", "Task"), deadline);
    when(sandboxes.requireActionTrial("sb-1", USER, DOMAIN)).thenReturn(trialTarget);

    UUID liveRun = UUID.randomUUID();
    UUID trialRun = UUID.randomUUID();
    String liveToken = issueActionToken(grants, liveFn, ExecutionTarget.LIVE, liveRun, deadline);
    String trialToken = issueActionToken(grants, trialFn, trialTarget, trialRun, deadline);

    // Order is listed in explanation -> allowed in both trial and live.
    assertTrue(attemptInsert(grants, writeController, liveToken, liveRun, "Order").getBooleanValue("success"));
    assertTrue(attemptInsert(grants, writeController, trialToken, trialRun, "Order").getBooleanValue("success"));

    // Task was omitted from explanation -> DENIED in BOTH trial and live with clear class name message.
    JSONObject liveDenied = attemptInsert(grants, writeController, liveToken, liveRun, "Task");
    JSONObject trialDenied = attemptInsert(grants, writeController, trialToken, trialRun, "Task");
    assertFalse(liveDenied.getBooleanValue("success"));
    assertFalse(trialDenied.getBooleanValue("success"));
    assertTrue(liveDenied.getString("message").contains("Task"), liveDenied.getString("message"));
    assertTrue(liveDenied.getString("message").contains("Code explanation did not list this write"),
        liveDenied.getString("message"));
    assertEquals(liveDenied.getString("message"), trialDenied.getString("message"));
    verify(writeService, never()).insert(eq("Task"), any(), any(), eq(DOMAIN));

    // Host-owned write-scope refusals must be persisted on query_runtime_grants.query_error for BOTH
    // live and trial so PythonExecuteServiceImpl + ErrorText.pythonError surfaces the guidance instead
    // of collapsing the failure into a bare "RuntimeError at query_runtime.py line 29".
    verify(jdbc).update(
        contains("UPDATE query_runtime_grants SET query_error=?"),
        eq(liveDenied.getString("message")),
        anyString(),
        eq(liveRun.toString()),
        eq(DOMAIN),
        anyLong());
    verify(jdbc).update(
        contains("UPDATE query_runtime_grants SET query_error=?"),
        eq(trialDenied.getString("message")),
        anyString(),
        eq(trialRun.toString()),
        eq(DOMAIN),
        anyLong());
    String surfaced = io.ontomato.dataengine.util.ErrorText.pythonError(
        "Traceback (most recent call last):\n  File \"/job/query_runtime.py\", line 29, in _call\nRuntimeError: secret\n",
        trialDenied.getString("message"),
        List.of("main.py", "query_runtime.py"));
    assertTrue(surfaced.contains("Code explanation did not list this write") && surfaced.contains("Task"), surfaced);
  }

  @Test
  void explanationFabricatingUnknownSchemaClassIsRejectedFailClosed() {
    JSONObject fabricated = JSONObject.of(
        "segs", JSONArray.of(JSONObject.of(
            "id", "s1", "file", "main.py", "kind", "CREATE_OBJECT", "title", "Create ghost object",
            "class", "GhostObject", "codeRange", JSONObject.of("start", 1, "end", 3))),
        "operations", JSONArray.of("Create ghost object"),
        "negativeEffect", "");

    OwnerRefusal refused = assertThrows(OwnerRefusal.class, () ->
        FunctionCodeExplanationValidator.validate(Function.OPERATION_WRITE, FILES, fabricated, null, SCHEMA));
    assertEquals("FUNCTION_EXPLANATION_WRITE_SCOPE_INVALID", refused.code());
    assertTrue(refused.getMessage().contains("GhostObject"));
  }

  @Test
  void publishFreezesWriteScopeAndSubsequentReExplainNeverExpandsRuntimeScope() throws Exception {
    ActionServiceImpl service = new ActionServiceImpl(mock(DomainCoauthorValidator.class));
    ActionDao actionDao = mock(ActionDao.class);
    FunctionDao functionDao = mock(FunctionDao.class);
    AdminService adminService = mock(AdminService.class);
    LangService langService = mock(LangService.class);
    OntologyAgentStore store = mock(OntologyAgentStore.class);
    JdbcTemplate jdbc = mock(JdbcTemplate.class);
    JSONRuleDao schemas = mock(JSONRuleDao.class);

    when(store.transaction(any())).thenAnswer(call -> call.<Supplier<?>>getArgument(0).get());
    when(schemas.query(DOMAIN)).thenReturn(Map.of("classDef", SCHEMA));
    when(adminService.getJSONRule(DOMAIN)).thenReturn(Map.of("classDef", SCHEMA));
    when(langService.get(anyString(), anyString())).thenAnswer(call -> call.getArgument(1));

    ActionTrialStore trials = new ActionTrialStore(jdbc, schemas, langService);
    ReflectionTestUtils.setField(service, "actionDao", actionDao);
    ReflectionTestUtils.setField(service, "functionDao", functionDao);
    ReflectionTestUtils.setField(service, "adminService", adminService);
    ReflectionTestUtils.setField(service, "productReferences", mock(CoreAssetProductReferences.class));
    ReflectionTestUtils.setField(service, "langService", langService);
    ReflectionTestUtils.setField(service, "store", store);
    ReflectionTestUtils.setField(service, "actionTrials", trials);
    ReflectionTestUtils.setField(service, "authorization", mock(ActionAuthorization.class));
    ReflectionTestUtils.setField(service, "scheduledReferences", mock(OntologyScheduleReferences.class));
    ReflectionTestUtils.setField(service, "explanations", mock(FunctionExplanations.class));

    Action stored = new Action();
    stored.setId("act-1");
    stored.setName("Approve order");
    stored.setOrigin(Action.ORIGIN_USER);
    stored.setStatus(Action.STATUS_PENDING_REVIEW);
    stored.setDomainId(DOMAIN);
    Function fn = explainedWriteFunction(List.of("Order"));
    fn.setId("fn-1");
    stored.setFunction(fn);

    when(actionDao.queryById("act-1")).thenReturn(new Object[] {stored, "fn-1"});
    when(functionDao.queryById("fn-1")).thenAnswer(call -> fn);
    when(actionDao.updateStatus(any())).thenAnswer(call -> call.getArgument(0));
    String digest = trials.digest(stored);
    when(jdbc.query(anyString(), any(RowMapper.class), eq(DOMAIN), eq(digest), eq("act-1")))
        .thenReturn(List.of(new ActionTrialStore.TrialSummary("t1", "PASSED", "{\"completed\":true}", null, 5L, Instant.EPOCH)));

    // 1. Publish freezes ["Order"] on Function.
    var results = service.setStatus(DOMAIN, "reviewer", List.of("act-1"), Action.STATUS_PUBLISHED, "en");
    assertNull(results.getFirst().refusal());
    assertEquals(Action.STATUS_PUBLISHED, stored.getStatus());
    assertEquals(List.of("Order"), fn.getFrozenWriteClasses());
    verify(functionDao).freezeWriteClasses("fn-1", DOMAIN, List.of("Order"));

    // 2. Simulate subsequent re-explanation producing ["Order", "Task"].
    fn.setCodeSegments(segmentsFor(List.of("Order", "Task")));
    // Runtime write scope MUST remain frozen at ["Order"].
    assertEquals(List.of("Order"), ABCProgramServiceImpl.writeClassScope(fn));

    // 3. Re-calling setStatus(PUBLISHED) MUST NOT overwrite frozenWriteClasses.
    service.setStatus(DOMAIN, "reviewer", List.of("act-1"), Action.STATUS_PUBLISHED, "en");
    assertEquals(List.of("Order"), fn.getFrozenWriteClasses());
    verify(functionDao, times(1)).freezeWriteClasses(eq("fn-1"), eq(DOMAIN), anyList());

    // 4. ActionController display flags writeScopeDrift = true while effectiveWriteClasses remains ["Order"].
    ActionController controller = new ActionController(
        mock(io.ontomato.dataengine.service.agent.AgentExecutionScope.class));
    ReflectionTestUtils.setField(controller, "objectMapper", new ObjectMapper());
    ReflectionTestUtils.setField(controller, "actionTrialStore", trials);
    ReflectionTestUtils.setField(controller, "langService", langService);
    when(langService.get("en", "Action.writeScopeDriftDetail"))
        .thenReturn("Latest explanation lists ({0}), which differs from the frozen publish scope ({1}).");
    ObjectNode displayed = ReflectionTestUtils.invokeMethod(
        controller, "withDisplay", stored, new java.util.HashMap<String, String>(), "en", null);
    assertNotNull(displayed);
    assertTrue(displayed.path("writeScopeDrift").asBoolean());
    assertTrue(displayed.path("writeScopeDriftDetail").asText().contains("Order, Task"));
    assertTrue(displayed.path("writeScopeDriftDetail").asText().contains("Order"));
    assertEquals(List.of("Order"),
        new ObjectMapper().convertValue(displayed.get("effectiveWriteClasses"), List.class));
    assertEquals(List.of("Order"),
        new ObjectMapper().convertValue(displayed.get("frozenWriteClasses"), List.class));
    assertEquals(List.of("Order", "Task"),
        new ObjectMapper().convertValue(displayed.get("explainedWriteClasses"), List.class));
  }

  @Test
  void publishedActionWithoutFrozenWriteClassesIsRefusedOnLiveExecutionInsteadOfFallingBack() throws Exception {
    ActionServiceImpl service = spy(new ActionServiceImpl(mock(DomainCoauthorValidator.class)));
    ActionAuthorization authorization = mock(ActionAuthorization.class);
    when(authorization.requireExecution(any(), any(), any(), any()))
        .thenReturn(io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup.Admission.ALL);
    ABCProgramService programs = mock(ABCProgramService.class);
    ReflectionTestUtils.setField(service, "authorization", authorization);
    ReflectionTestUtils.setField(service, "abcProgramService", programs);
    ReflectionTestUtils.setField(service, "langService", mock(LangService.class));

    Function unfrozen = explainedWriteFunction(List.of("Order"));
    unfrozen.setId("fn-unfrozen");
    Action published = new Action();
    published.setId("act-unfrozen");
    published.setDomainId(DOMAIN);
    published.setStatus(Action.STATUS_PUBLISHED);
    published.setFunction(unfrozen);
    doReturn(published).when(service).queryById("act-unfrozen");

    OwnerRefusal refused = assertThrows(OwnerRefusal.class, () -> service.execute(
        "act-unfrozen", new JSONObject(), "en",
        new QueryAccessService.GrantUser(USER, DOMAIN), new UserDataPermission(), 1));
    assertEquals("ACTION_NOT_EXECUTABLE", refused.code());
    assertTrue(refused.getMessage().contains("not frozen"), refused.getMessage());
    verifyNoInteractions(programs);
  }

  private static String issueActionToken(
      QueryGrantService grants, Function function, ExecutionTarget target, UUID run, long deadline) throws Exception {
    var tokens = new AtomicReference<String>();
    var python = mock(PythonExecuteService.class);
    when(python.executeFiles(anyString(), anyList(), anyInt(), anyString(), any(), any()))
        .thenAnswer(call -> {
          PythonAuthority authority = call.getArgument(4);
          tokens.set(grants.issueExecution(authority, authority.executionId(), deadline));
          return new PythonExecuteResult();
        });
    var abc = new ABCProgramServiceImpl();
    ReflectionTestUtils.setField(abc, "pythonExecuteService", python);
    var actionGrant = new ActionRuntimeGrant(DOMAIN, USER, "act-1", null, null);
    var permission = new UserDataPermission();
    permission.setFullData(true);
    abc.execute(run.toString(), function, USER, permission, target.sandboxId(), "en", 1, DOMAIN,
        new ABCProgramService.ExecutionContext(run, new JSONObject(), target, actionGrant));
    return tokens.get();
  }

  private static JSONObject attemptInsert(
      QueryGrantService grants, WriteFunctionOperationController controller, String token, UUID run, String className)
      throws Exception {
    JSONObject claims = grants.verifyRequest(token, run.toString(), "POST", "/writeFunctionOperation/insert");
    MockHttpServletRequest request = new MockHttpServletRequest("POST", "/writeFunctionOperation/insert");
    request.setAttribute(QueryGrantService.ATTRIBUTE, claims);
    RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(request));
    try {
      return controller.insert(JSONObject.of(
          "className", className, "objs", JSONArray.of(JSONObject.of("id", "1"))));
    } finally {
      RequestContextHolder.resetRequestAttributes();
    }
  }

  private static Function explainedWriteFunction(List<String> classes) {
    Function fn = new Function();
    fn.setDomainId(DOMAIN);
    fn.setOperation(Function.OPERATION_WRITE);
    fn.setFiles(FILES);
    fn.setCodeSegments(segmentsFor(classes));
    BusinessMeaning meaning = new BusinessMeaning();
    meaning.setOperations(List.of("Write objects"));
    meaning.setNegativeEffect("");
    fn.setBusinessMeaning(meaning);
    fn.setCodeHash(FunctionPackage.hash(FILES));
    fn.setExplanationVersion(Function.EXPLANATION_VERSION);
    return fn;
  }

  private static JSONArray segmentsFor(List<String> classes) {
    JSONArray segs = new JSONArray();
    for (int i = 0; i < classes.size(); i++) {
      segs.add(JSONObject.of("id", "s" + (i + 1), "file", "main.py", "kind", "UPDATE_OBJECT",
          "title", "Write " + classes.get(i), "class", classes.get(i),
          "codeRange", JSONObject.of("start", 1, "end", 3)));
    }
    return segs;
  }
}
