package io.ontomato.dataengine.service;

import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.VectorResource;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.controller.VectorResourceController;
import io.ontomato.dataengine.controller.WriteFunctionOperationController;
import io.ontomato.dataengine.dao.KnowledgeDao;
import io.ontomato.dataengine.service.impl.ABCProgramServiceImpl;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import org.springframework.web.server.ResponseStatusException;

/**
 * Pins the core trial/live authorization parity invariant:
 * the same write Function executed with the same caller permission produces identical read and write
 * allow/deny verdicts in sandbox trial and live execution; the only difference is data source
 * (sandbox vs live DB).
 */
class ActionAuthorizationParityTest {
  private static final String DOMAIN = "domain-1";
  private static final String USER_ID = "operator-1";
  private static final String SANDBOX = "sb-parity";
  private static final String SIGNING_KEY = "parity-signing-key";

  private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
  private final DataSandboxService sandboxes = mock(DataSandboxService.class);
  private final QueryGrantService grants =
      new QueryGrantService(jdbc, SIGNING_KEY, new WorkbenchServiceAuthentication("internal"));
  private final SaTokenIdentityService identity = mock(SaTokenIdentityService.class);
  private final UserPermissionSvc permissions = mock(UserPermissionSvc.class);
  private final AdminService admin = mock(AdminService.class);
  private final DslService dsl = mock(DslService.class);
  private final WriteFunctionOperationService writeService = mock(WriteFunctionOperationService.class);
  private final VectorResourceService vectorService = mock(VectorResourceService.class);
  private final QueryAccessService queryAccess = new QueryAccessService(identity, permissions, grants);
  private final OntologyQueryService ontology =
      new OntologyQueryService(admin, dsl, mock(MetricViewService.class), mock(KnowledgeDao.class));
  private final WriteFunctionOperationController writeController = new WriteFunctionOperationController();
  private final VectorResourceController vectorController = new VectorResourceController();

  private long deadline;
  private UserDataPermission callerPermission;

  @BeforeEach
  void setup() throws Exception {
    deadline = System.currentTimeMillis() + 60_000L;
    ReflectionTestUtils.setField(grants, "contexts", sandboxes);
    ReflectionTestUtils.setField(ontology, "grants", grants);
    ReflectionTestUtils.setField(ontology, "writes", writeService);
    ReflectionTestUtils.setField(ontology, "executedQueries", new ExecutedQueryTracker());
    ReflectionTestUtils.setField(writeController, "writeFunctionOperationService", writeService);
    ReflectionTestUtils.setField(writeController, "queryGrantService", grants);
    ReflectionTestUtils.setField(vectorController, "writes", writeService);
    ReflectionTestUtils.setField(vectorController, "vectorResourceService", vectorService);
    ReflectionTestUtils.setField(vectorController, "queryGrantService", grants);

    when(jdbc.queryForObject(contains("id=? AND run_id=?"), eq(Integer.class),
        anyString(), anyString(), anyString(), anyLong())).thenReturn(1);
    when(admin.getJSONRule(DOMAIN)).thenReturn(Map.of(
        "classDef", List.of(
            classDef("DispatchInput"),
            classDef("Task"),
            classDef("Secret")),
        "relationship_rule", Map.of()));
    when(dsl.executeInternal(any(), any(), any()))
        .thenReturn(Map.of("data", List.of(Map.of("answer", List.of()))));
    when(writeService.query(any(), anyString(), eq(DOMAIN), any()))
        .thenReturn(Map.of("data", List.of(Map.of("answer", List.of()))));
    when(vectorService.saveAndAttach(any(), any(), any(), eq(DOMAIN)))
        .thenAnswer(inv -> inv.getArgument(0));
    when(writeService.appendVectorAndReturn(anyString(), anyString(), anyString(), anyString(), any(), any(), any(), anyString(), eq(DOMAIN)))
        .thenReturn(new VectorResource());

    // Caller may read DispatchInput and Task, but NOT Secret.
    callerPermission = new UserDataPermission();
    callerPermission.setFullData(false);
    var dispatchPerm = new FieldPermission("DispatchInput");
    dispatchPerm.getVisibleFields().add("id");
    var taskPerm = new FieldPermission("Task");
    taskPerm.getVisibleFields().add("id");
    callerPermission.addFieldPermission(dispatchPerm);
    callerPermission.addFieldPermission(taskPerm);
    when(permissions.getDataPermission(USER_ID, DOMAIN)).thenReturn(callerPermission);
  }

  @AfterEach
  void cleanup() {
    RequestContextHolder.resetRequestAttributes();
  }

  @Test
  void sameFunctionGetsIdenticalReadAndWriteDecisionsInTrialAndLive() throws Exception {
    Function draftDispatchAction = writeFunction(List.of("DispatchInput"));
    Function publishedDispatchAction = writeFunction(List.of("DispatchInput"));
    publishedDispatchAction.setFrozenWriteClasses(List.of("DispatchInput"));
    ExecutionTarget trialTarget = ExecutionTarget.actionTrial(
        SANDBOX, List.of("DispatchInput", "Task"), deadline);
    when(sandboxes.requireActionTrial(SANDBOX, USER_ID, DOMAIN)).thenReturn(trialTarget);

    var liveRun = UUID.randomUUID();
    var trialRun = UUID.randomUUID();
    String liveToken = issueActionToken(publishedDispatchAction, ExecutionTarget.LIVE, liveRun);
    String trialToken = issueActionToken(draftDispatchAction, trialTarget, trialRun);

    // 1. Read Task (in user's permission, NOT in action writeClassScope): ALLOWED in BOTH trial and live.
    assertTrue(canRead(liveToken, liveRun, "Task"), "live must allow reading caller-permitted class outside writeScope");
    assertTrue(canRead(trialToken, trialRun, "Task"), "trial must allow reading caller-permitted sample class outside writeScope");

    // 2. Read DispatchInput (in user's permission and writeClassScope): ALLOWED in BOTH.
    assertTrue(canRead(liveToken, liveRun, "DispatchInput"));
    assertTrue(canRead(trialToken, trialRun, "DispatchInput"));

    // 3. Read Secret (outside user's permission): DENIED in BOTH.
    assertFalse(canRead(liveToken, liveRun, "Secret"));
    assertFalse(canRead(trialToken, trialRun, "Secret"));

    // 4. Write DispatchInput (in writeClassScope): ALLOWED in BOTH.
    assertTrue(canWriteObject(liveToken, liveRun, "DispatchInput"));
    assertTrue(canWriteObject(trialToken, trialRun, "DispatchInput"));

    // 5. Write Task (outside writeClassScope, even though Task is in trial sample): DENIED in BOTH.
    assertFalse(canWriteObject(liveToken, liveRun, "Task"), "live must deny writes outside writeScope");
    assertFalse(canWriteObject(trialToken, trialRun, "Task"), "trial must deny writes outside writeScope even when present in sample");

    // 6. Vector attach/detach on DispatchInput (in writeClassScope): ALLOWED in BOTH trial and live.
    assertTrue(canAttachVector(liveToken, liveRun, "DispatchInput"));
    assertTrue(canAttachVector(trialToken, trialRun, "DispatchInput"));
    assertTrue(canDetachVector(liveToken, liveRun, "DispatchInput"));
    assertTrue(canDetachVector(trialToken, trialRun, "DispatchInput"));

    // 7. Vector attach/detach on Task (outside writeClassScope): DENIED in BOTH trial and live,
    // and the host-owned write-scope refusal is recorded on query_runtime_grants.query_error.
    clearInvocations(jdbc);
    assertFalse(canAttachVector(liveToken, liveRun, "Task"));
    assertFalse(canAttachVector(trialToken, trialRun, "Task"));
    assertFalse(canDetachVector(liveToken, liveRun, "Task"));
    assertFalse(canDetachVector(trialToken, trialRun, "Task"));
    verify(jdbc, times(2)).update(
        contains("UPDATE query_runtime_grants SET query_error=?"),
        contains("Task"),
        anyString(),
        eq(liveRun.toString()),
        eq(DOMAIN),
        anyLong());
    verify(jdbc, times(2)).update(
        contains("UPDATE query_runtime_grants SET query_error=?"),
        contains("Task"),
        anyString(),
        eq(trialRun.toString()),
        eq(DOMAIN),
        anyLong());
  }

  @Test
  void emptyWriteScopeAllowsAuthorizedReadsAndDeniesEveryWriteInBothTrialAndLive() throws Exception {
    Function readOnlyAction = writeFunction(List.of());
    ExecutionTarget trialTarget = ExecutionTarget.actionTrial(SANDBOX, List.of("Task"), deadline);
    when(sandboxes.requireActionTrial(SANDBOX, USER_ID, DOMAIN)).thenReturn(trialTarget);

    var liveRun = UUID.randomUUID();
    var trialRun = UUID.randomUUID();
    String liveToken = issueActionToken(readOnlyAction, ExecutionTarget.LIVE, liveRun);
    String trialToken = issueActionToken(readOnlyAction, trialTarget, trialRun);

    assertTrue(canRead(liveToken, liveRun, "Task"));
    assertTrue(canRead(trialToken, trialRun, "Task"));
    assertFalse(canRead(liveToken, liveRun, "Secret"));
    assertFalse(canRead(trialToken, trialRun, "Secret"));

    assertFalse(canWriteObject(liveToken, liveRun, "Task"));
    assertFalse(canWriteObject(trialToken, trialRun, "Task"));
    assertFalse(canAttachVector(liveToken, liveRun, "Task"));
    assertFalse(canAttachVector(trialToken, trialRun, "Task"));
  }

  @Test
  void emptySampleTrialKeepsExplicitRestrictedModeAndRejectsAllDataCalls() throws Exception {
    Function readOnlyAction = writeFunction(List.of());
    ExecutionTarget emptyTrial = ExecutionTarget.actionTrial(SANDBOX, List.of(), deadline);
    when(sandboxes.requireActionTrial(SANDBOX, USER_ID, DOMAIN)).thenReturn(emptyTrial);

    var run = UUID.randomUUID();
    String token = issueActionToken(readOnlyAction, emptyTrial, run);
    var claims = grants.verify(token, run.toString());
    assertEquals(QueryGrantService.SCOPE_RESTRICTED, claims.getString("classScopeMode"));
    assertTrue(claims.getList("classNames", String.class).isEmpty());
    assertFalse(canRead(token, run, "Task"));
    assertFalse(canWriteObject(token, run, "Task"));
  }

  @Test
  void rejectsV4TokensAndInvalidCallerScopeCombinations() throws Exception {
    String v4 = signRaw(JSONObject.of(
        "version", 4, "iss", "ontology", "aud", "ontology-query", "runId", "run-1",
        "userId", USER_ID, "domainId", DOMAIN, "jti", "j1", "expiresAt", deadline,
        "purpose", "action-execution", "operations", List.of("DATA_QUERY"),
        "classNames", List.of("Task"), "ancestors", List.of()));
    assertEquals(HttpStatus.UNAUTHORIZED,
        assertThrows(ResponseStatusException.class, () -> grants.verify(v4, "run-1")).getStatusCode());

    // V5 token claiming caller scope while carrying a sandbox trial context must be rejected.
    String contradictory = signRaw(JSONObject.of(
        "version", 5, "iss", "ontology", "aud", "ontology-query", "runId", "run-2",
        "userId", USER_ID, "domainId", DOMAIN, "jti", "j2", "expiresAt", deadline,
        "purpose", "action-execution", "operations", List.of("DATA_QUERY"),
        "classScopeMode", QueryGrantService.SCOPE_CALLER, "classNames", List.of(),
        "writeClassNames", List.of("Task"), "contextId", SANDBOX, "sandboxId", SANDBOX,
        "executionKind", "action-trial", "target", "sandbox", "ancestors", List.of()));
    assertEquals(HttpStatus.UNAUTHORIZED,
        assertThrows(ResponseStatusException.class, () -> grants.verify(contradictory, "run-2")).getStatusCode());
  }

  private String issueActionToken(Function function, ExecutionTarget target, UUID run) throws Exception {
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
    var actionGrant = new ActionRuntimeGrant(DOMAIN, USER_ID, "act-1", null, null);
    abc.execute(run.toString(), function, USER_ID, callerPermission, target.sandboxId(), "en", 1, DOMAIN,
        new ABCProgramService.ExecutionContext(run, new JSONObject(), target, actionGrant));
    return tokens.get();
  }

  private boolean canRead(String token, UUID run, String className) {
    try {
      JSONObject claims = grants.verifyRequest(token, run.toString(), "POST", "/ontology/query/execute-dsl");
      MockHttpServletRequest request = new MockHttpServletRequest("POST", "/ontology/query/execute-dsl");
      request.addHeader("tk", token);
      request.setAttribute(QueryGrantService.ATTRIBUTE, claims);
      var access = queryAccess.access(request);
      ontology.execute(dslQuery(className), access);
      return true;
    } catch (ResponseStatusException denied) {
      assertTrue(denied.getStatusCode().value() == 403 || denied.getStatusCode().value() == 404,
          "Unexpected status: " + denied.getStatusCode());
      return false;
    }
  }

  private boolean canWriteObject(String token, UUID run, String className) throws Exception {
    try {
      JSONObject claims = grants.verifyRequest(token, run.toString(), "POST", "/writeFunctionOperation/insert");
      MockHttpServletRequest request = new MockHttpServletRequest("POST", "/writeFunctionOperation/insert");
      request.setAttribute(QueryGrantService.ATTRIBUTE, claims);
      RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(request));
      JSONObject result = writeController.insert(JSONObject.of(
          "className", className, "objs", JSONArray.of(JSONObject.of("id", "1"))));
      return result.getBooleanValue("success");
    } catch (ResponseStatusException denied) {
      assertEquals(HttpStatus.FORBIDDEN, denied.getStatusCode());
      return false;
    } finally {
      RequestContextHolder.resetRequestAttributes();
    }
  }

  private boolean canAttachVector(String token, UUID run, String className) throws Exception {
    try {
      JSONObject claims = grants.verifyRequest(token, run.toString(), "POST", "/vectorResource/upload");
      MockHttpServletRequest request = new MockHttpServletRequest("POST", "/vectorResource/upload");
      request.setAttribute(QueryGrantService.ATTRIBUTE, claims);
      JSONObject result = vectorController.upload(null, "note", className, "files", "obj-1", null, null, null, request);
      return result.getBooleanValue("success");
    } catch (ResponseStatusException denied) {
      assertEquals(HttpStatus.FORBIDDEN, denied.getStatusCode());
      return false;
    }
  }

  private boolean canDetachVector(String token, UUID run, String className) throws Exception {
    try {
      JSONObject claims = grants.verifyRequest(token, run.toString(), "POST", "/vectorResource/delete");
      MockHttpServletRequest request = new MockHttpServletRequest("POST", "/vectorResource/delete");
      request.setAttribute(QueryGrantService.ATTRIBUTE, claims);
      JSONObject result = vectorController.delete(JSONObject.of(
          "className", className, "attrName", "files", "objectId", "obj-1", "path", "/files/a.txt"), request);
      return result.getBooleanValue("success");
    } catch (ResponseStatusException denied) {
      assertEquals(HttpStatus.FORBIDDEN, denied.getStatusCode());
      return false;
    }
  }

  private static Function writeFunction(List<String> writeClasses) {
    var fn = new Function();
    fn.setDomainId(DOMAIN);
    fn.setOperation(Function.OPERATION_WRITE);
    var files = List.of(new FunctionFile("main.py", "# ontomato-python:2\nprint('ok')"));
    fn.setFiles(files);
    JSONArray segments = new JSONArray();
    if (writeClasses.isEmpty()) {
      segments.add(JSONObject.of("id", "s1", "file", "main.py", "kind", "COMPUTE",
          "title", "Compute only", "codeRange", JSONObject.of("start", 1, "end", 2)));
    } else {
      for (int i = 0; i < writeClasses.size(); i++) {
        segments.add(JSONObject.of("id", "s" + (i + 1), "file", "main.py", "kind", "UPDATE_OBJECT",
            "title", "Write " + writeClasses.get(i), "class", writeClasses.get(i),
            "codeRange", JSONObject.of("start", 1, "end", 2)));
      }
    }
    fn.setCodeSegments(segments);
    fn.setCodeHash(FunctionPackage.hash(files));
    fn.setExplanationVersion(Function.EXPLANATION_VERSION);
    return fn;
  }

  private static Map<String, Object> classDef(String name) {
    return Map.of("className", name, "attrs", List.of(
        Map.of("name", "id", "type", "varchar", "enable", true, "primaryKey", true)));
  }

  private static JSONObject dslQuery(String className) {
    return JSON.parseObject("""
        {"problem":"read","answer":{"steps":[{"graph":{"patterns":[{"objects":[{"class":"%s","idx":0,"variable":"o"}]}]},
        "output":{"to_user":true,"fields":[{"variable":"o","field":"id","as":"id"}]}}]}}
        """.formatted(className));
  }

  private static String signRaw(JSONObject claims) throws Exception {
    var encoder = Base64.getUrlEncoder().withoutPadding();
    String payload = encoder.encodeToString(JSON.toJSONBytes(claims));
    Mac mac = Mac.getInstance("HmacSHA256");
    mac.init(new SecretKeySpec(SIGNING_KEY.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
    return "oq." + payload + "." + encoder.encodeToString(mac.doFinal(payload.getBytes(StandardCharsets.UTF_8)));
  }
}
