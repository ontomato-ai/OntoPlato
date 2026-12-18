package io.ontomato.dataengine.service.agent;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.service.DataSandboxService;
import io.ontomato.dataengine.service.agent.OntologyAgentStore.Owner;
import java.util.List;
import java.util.Map;
import java.util.function.Supplier;
import org.junit.jupiter.api.Test;

class GenerationSandboxScopeTest {
  private final Owner owner = new Owner("admin", "xingongV2");
  private final OntologyAgentStore store = mock(OntologyAgentStore.class);
  private final JSONRuleDao rules = mock(JSONRuleDao.class);
  private final DataSandboxService sandbox = mock(DataSandboxService.class);
  private final GenerationOperations operations =
      new GenerationOperations(store, rules, sandbox, null, null, null, null, null, null);

  @Test
  void onlyExplicitlyRequestedClassesGetTablesAtGateOpen() {
    stubDomainRule();
    List<String> authorized = List.of("workflow_run", "student", "unrelated");
    var classes = operations.sandboxClasses(owner.domainId(), List.of("/workflow_run"), authorized);

    operations.openSandbox("run", owner, 100L, classes);

    verify(sandbox).open(owner.domainId(), owner.userId(), "run", 100L, List.of("workflow_run"));
    assertEquals(403, assertThrows(AgentHttpException.class, () ->
        operations.sandboxClasses(owner.domainId(), List.of("unrelated"), List.of("workflow_run"))).status());
  }

  @Test
  void anEmptyGateWaitsForTheTargetAndSampleDeclarations() throws Exception {
    stubDomainRule();
    String runId = java.util.UUID.randomUUID().toString();
    when(store.transaction(any())).thenAnswer(call -> call.<Supplier<?>>getArgument(0).get());
    when(sandbox.open(owner.domainId(), owner.userId(), runId, 100L, List.of("student", "workflow_run")))
        .thenReturn("sb-1");
    when(sandbox.validateSample(any(), eq(Map.of()), eq(owner.domainId()))).thenAnswer(call -> call.getArgument(0));
    var row = JSONObject.of("kind", "action");
    var access = new io.ontomato.dataengine.service.QueryAccessService.Access(
        new io.ontomato.dataengine.service.QueryAccessService.GrantUser(owner.userId(), owner.domainId()),
        null, null, null, 100L, List.of());
    var window = new GenerationOperations.Window(runId, owner, "action", () -> row, access,
        () -> {}, null);
    var input = JSONObject.of("classNames", List.of("workflow_run"),
        "objDatas", JSONArray.of(JSONObject.of("className", "student", "rows", new JSONArray())),
        "relDatas", new JSONArray());

    operations.storeSamples(window, operations.authorSamples(owner.domainId(), input, List.of()));

    verify(sandbox).open(owner.domainId(), owner.userId(), runId, 100L, List.of("student", "workflow_run"));
    verify(store).update(eq("UPDATE ontology_generations SET sandbox_id=? WHERE run_id=?"), eq("sb-1"), eq(java.util.UUID.fromString(runId)));
    verify(sandbox).replaceClasses(eq("sb-1"), eq(List.of("student", "workflow_run")), any(), eq(owner.domainId()));
  }

  @Test
  void generationQueryRejectsArrayConditionsPropertiesEvenWithRowPermissions() throws Exception {
    when(rules.query(owner.domainId())).thenReturn(Map.of("classDef", List.of(
        Map.of("className", "student", "attrs", List.of(
            Map.of("name", "id", "type", "varchar", "primaryKey", true),
            Map.of("name", "status", "type", "varchar"))))));
    var writes = mock(io.ontomato.dataengine.service.WriteFunctionOperationService.class);
    var ops = new GenerationOperations(store, rules, sandbox, writes, null, null, null, null, null);
    when(store.transaction(any())).thenAnswer(call -> call.<Supplier<?>>getArgument(0).get());
    var permission = new io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission();
    permission.addRowPermission("role", "student",
        "{\"operator\":\"logic\",\"and\":[{\"field\":\"status\",\"operator\":\"=\",\"value\":\"active\"}]}");
    var row = JSONObject.of("kind", "action", "sandbox_id", "sb-1");
    var access = new io.ontomato.dataengine.service.QueryAccessService.Access(
        new io.ontomato.dataengine.service.QueryAccessService.GrantUser(owner.userId(), owner.domainId()),
        permission, null, null, 100L, List.of("student"));
    var window = new GenerationOperations.Window(java.util.UUID.randomUUID().toString(), owner, "action",
        () -> row, access, () -> {}, null);
    // Bind via Jackson to simulate Spring MVC @RequestBody.
    var body = new com.fasterxml.jackson.databind.ObjectMapper().readValue("""
        {"dsl":{"answer":{"steps":[{"graph":{"patterns":[{"objects":[{"idx":0,"variable":"s","class":"student",
          "conditions":{"properties":[{"field":"status","operator":"=","value":"graduated"}]}}]}]},
          "output":{"to_user":true,"fields":[{"variable":"s","field":"id","as":"id"}]}}]}}}""", JSONObject.class);

    var error = assertThrows(io.ontomato.dataengine.dataAdapter.DslContractViolationException.class,
        () -> ops.query(window, body));
    assertTrue(error.getMessage().contains("conditions.properties"), error.getMessage());
    verifyNoInteractions(writes);
  }

  @Test
  void actionTestIssuesFreshTenMinuteParentGrantWhenAccessHasNoExpiryAndCapsByCredentialExpiry() throws Exception {
    stubDomainRule();
    var python = mock(io.ontomato.dataengine.service.PythonExecuteService.class);
    var grants = mock(io.ontomato.dataengine.service.QueryGrantService.class);
    var ops = new GenerationOperations(store, rules, sandbox, null, python, grants, null, null, null);
    when(store.transaction(any())).thenAnswer(call -> call.<Supplier<?>>getArgument(0).get());
    when(grants.issueAuthoringParent(any(), anyString(), anyLong())).thenReturn("oq.parent-token");
    var execResult = new io.ontomato.dataengine.bean.PythonExecuteResult();
    execResult.setResult("{\"ok\":true}");
    when(python.executeFiles(anyString(), any(), anyInt(), anyString(), any(), any())).thenReturn(execResult);

    String runId = java.util.UUID.randomUUID().toString();
    var row = JSONObject.of("kind", "action", "sandbox_id", "sb-1");
    var body = JSONObject.of(
        "files", JSONArray.of(JSONObject.of("path", "main.py", "content", "# ontomato-python:2\nprint('ok')\n")));

    // 1. Null credential expiry -> fresh 10-minute parent grant counted from test start.
    var unboundedAccess = new io.ontomato.dataengine.service.QueryAccessService.Access(
        new io.ontomato.dataengine.service.QueryAccessService.GrantUser(owner.userId(), owner.domainId()),
        null, null, null, null, List.of());
    var unboundedWindow = new GenerationOperations.Window(runId, owner, "action", () -> row, unboundedAccess, () -> {}, "scope-1");
    long before = System.currentTimeMillis();
    ops.test(unboundedWindow, body);
    verify(grants).issueAuthoringParent(any(), eq(runId),
        longThat(deadline -> deadline >= before + GenerationOperations.TEST_TIMEOUT_MS - 1_000
            && deadline <= before + GenerationOperations.TEST_TIMEOUT_MS + 10_000));
    verify(python).executeFiles(eq(runId), any(), eq(10), eq("en"),
        argThat(auth -> auth.parentGrant() != null
            && auth.parentGrant().expiresAt() >= before + GenerationOperations.TEST_TIMEOUT_MS - 1_000
            && auth.parentGrant().expiresAt() <= before + GenerationOperations.TEST_TIMEOUT_MS + 10_000),
        any());

    // 2. Finite credential expiry shorter than 10 minutes -> capped at credential expiry.
    long shortCredentialExpiry = System.currentTimeMillis() + 120_000L;
    var cappedAccess = new io.ontomato.dataengine.service.QueryAccessService.Access(
        new io.ontomato.dataengine.service.QueryAccessService.GrantUser(owner.userId(), owner.domainId()),
        null, null, null, shortCredentialExpiry, List.of());
    var cappedWindow = new GenerationOperations.Window(runId, owner, "action", () -> row, cappedAccess, () -> {}, "scope-1");
    ops.test(cappedWindow, body);
    verify(grants).issueAuthoringParent(any(), eq(runId), eq(shortCredentialExpiry));
    verify(python).executeFiles(eq(runId), any(), eq(10), eq("en"),
        argThat(auth -> auth.parentGrant() != null && auth.parentGrant().expiresAt() == shortCredentialExpiry),
        any());
  }

  @Test
  void requireWriteAccessPreservesActionAuthorizationParams() {
    var actionAuthorization = mock(io.ontomato.dataengine.service.authorization.ActionAuthorization.class);
    var ops = new GenerationOperations(store, rules, sandbox, null, null, null, null, null, null);
    org.springframework.test.util.ReflectionTestUtils.setField(ops, "actionAuthorization", actionAuthorization);
    Map<String, Object> saveParams = Map.of(
        "operation", "actions.save",
        "operationLabel", Map.of("zh-CN", "动作保存", "en", "Save action"));
    doThrow(new io.ontomato.dataengine.service.authorization.ActionAuthorization.Denied(
        "OPERATION_FORBIDDEN", "Save action permission is required", saveParams))
        .when(actionAuthorization).requireSave(any());

    var denied = assertThrows(AgentHttpException.class, () -> ops.requireWriteAccess(owner));
    assertEquals(403, denied.status());
    assertEquals("OPERATION_FORBIDDEN", denied.code());
    assertEquals(saveParams, denied.params());
  }

  private void stubDomainRule() {
    when(rules.query(owner.domainId())).thenReturn(Map.of("classDef", List.of(
        Map.of("className", "workflow_run"), Map.of("className", "student"), Map.of("className", "unrelated"))));
  }

}
