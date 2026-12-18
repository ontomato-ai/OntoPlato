package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.action.BusinessMeaning;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.ReturnDef;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.service.FunctionCodeExplanationService;
import io.ontomato.dataengine.service.FunctionExplanationStatus;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.QueryAccessService.GrantUser;
import io.ontomato.dataengine.service.SessionRegistryService;
import io.ontomato.dataengine.service.agent.AgentRuntimeClient;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.agent.OntologyAgentStore.Owner;
import io.ontomato.dataengine.service.agent.OntologyGenerationService;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.scheduling.OntologyScheduleReferences;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

/**
 * Verifies same-domain, same-codeHash explanation reuse across Action save, Function save,
 * missingOnly re-explain jobs, and enforces domain/operation isolation plus fresh computation
 * on explicit re-explain.
 */
class SameDomainExplanationReuseTest {
  private static final String DOMAIN_A = "domain-a";
  private static final String DOMAIN_B = "domain-b";
  private static final List<FunctionFile> FILES = List.of(
      new FunctionFile(FunctionPackage.ENTRY_PATH, "# ontomato-python:2\nprint('ok')\n"));
  private static final String HASH = FunctionPackage.hash(FILES);
  private static final List<Map<String, Object>> SCHEMA = List.of(Map.of(
      "className", "Employee",
      "attrs", List.of(Map.of("name", "salary", "enable", true))));

  private static JSONArray segments() {
    return JSONArray.of(JSONObject.of(
        "id", "seg-1",
        "kind", "UPDATE_OBJECT",
        "class", "Employee",
        "title", "Update employee",
        "file", FunctionPackage.ENTRY_PATH,
        "codeRange", JSONObject.of("start", 1, "end", 2)));
  }

  private static BusinessMeaning meaning() {
    var m = new BusinessMeaning();
    m.setOperations(List.of("Update employee record"));
    m.setNegativeEffect("Modifies stored rows");
    return m;
  }

  private static Function readyFunction(String domain, String operation) {
    var fn = new Function();
    fn.setId("existing-fn");
    fn.setDomainId(domain);
    fn.setOperation(operation);
    fn.setFiles(FILES);
    fn.setCodeSegments(segments());
    fn.setBusinessMeaning(meaning());
    fn.setCodeHash(HASH);
    fn.setExplanationVersion(Function.EXPLANATION_VERSION);
    if (Function.OPERATION_READ.equals(operation)) {
      var cols = JSONArray.of(JSONObject.of(
          "key", "avg",
          "transform", "Average salary",
          "sources", JSONArray.of(JSONObject.of("className", "Employee", "attrName", "salary", "use", "aggregate"))));
      var returns = new ReturnDef();
      returns.setSourceAnalysis(FunctionPackage.toSourceAnalysis(cols, null, SCHEMA));
      fn.setReturnDef(returns);
    }
    return fn;
  }

  @Test
  void explanationServiceReusesWithinSameDomainAndOperationReturnsDeepCopyAndValidatesReadSchema() {
    var dao = mock(FunctionDao.class);
    var schemas = mock(JSONRuleDao.class);
    when(schemas.query(DOMAIN_A)).thenReturn(Map.of("classDef", SCHEMA));
    var service = new FunctionCodeExplanationServiceImpl(
        mock(OntologyGenerationService.class), mock(AgentRuntimeClient.class), schemas, mock(LangService.class));
    ReflectionTestUtils.setField(service, "functionDao", dao);

    Function storedWrite = readyFunction(DOMAIN_A, Function.OPERATION_WRITE);
    when(dao.findReadyExplanationByCodeHash(DOMAIN_A, Function.OPERATION_WRITE, HASH, Function.EXPLANATION_VERSION))
        .thenReturn(storedWrite);

    // Same domain & operation: reuses and returns deep copy.
    var reusedWrite = service.findReusableExplanation(DOMAIN_A, Function.OPERATION_WRITE, FILES, null);
    assertNotNull(reusedWrite);
    assertEquals(HASH, reusedWrite.codeHash());
    assertEquals(Function.EXPLANATION_VERSION, reusedWrite.explanationVersion());
    assertEquals(List.of("Update employee record"), reusedWrite.businessMeaning().getOperations());
    reusedWrite.codeSegments().getJSONObject(0).put("title", "MUTATED");
    assertEquals("Update employee", storedWrite.getCodeSegments().getJSONObject(0).getString("title"));

    // Different domain: never reuses.
    assertNull(service.findReusableExplanation(DOMAIN_B, Function.OPERATION_WRITE, FILES, null));

    // Read function: re-validates against current domain schema & applies caller columnLabels.
    Function storedRead = readyFunction(DOMAIN_A, Function.OPERATION_READ);
    when(dao.findReadyExplanationByCodeHash(DOMAIN_A, Function.OPERATION_READ, HASH, Function.EXPLANATION_VERSION))
        .thenReturn(storedRead);
    var reusedRead = service.findReusableExplanation(DOMAIN_A, Function.OPERATION_READ, FILES,
        JSONObject.of("avg", "Average Salary"));
    assertNotNull(reusedRead);
    assertNotNull(reusedRead.sourceAnalysis());
    assertEquals("Average Salary", FunctionPackage.extractLabels(reusedRead.sourceAnalysis()).getString("avg"));

    // If the referenced schema class was removed in the domain, both read and write reuse return null.
    when(schemas.query(DOMAIN_A)).thenReturn(Map.of("classDef", List.of()));
    assertNull(service.findReusableExplanation(DOMAIN_A, Function.OPERATION_READ, FILES, null));
    assertNull(service.findReusableExplanation(DOMAIN_A, Function.OPERATION_WRITE, FILES, null));
  }

  @Test
  void actionSaveSynchronouslyReusesSameDomainExplanationWithoutCallingLlm() throws Exception {
    var actionDao = mock(ActionDao.class);
    var store = mock(OntologyAgentStore.class);
    when(store.transaction(any())).thenAnswer(call -> call.<Supplier<?>>getArgument(0).get());
    when(actionDao.saveDraft(any(), anyString())).thenAnswer(call -> call.getArgument(0));
    var explanations = mock(FunctionCodeExplanationService.class);
    when(explanations.findReusableExplanation(DOMAIN_A, Function.OPERATION_WRITE, FILES, null))
        .thenReturn(new FunctionCodeExplanationService.ExplainedFunction(
            null, segments(), meaning(), null, HASH, Function.EXPLANATION_VERSION));

    var service = new ActionServiceImpl(mock(DomainCoauthorValidator.class));
    ReflectionTestUtils.setField(service, "store", store);
    ReflectionTestUtils.setField(service, "authorization", mock(ActionAuthorization.class));
    ReflectionTestUtils.setField(service, "actionDao", actionDao);
    ReflectionTestUtils.setField(service, "scheduledReferences", mock(OntologyScheduleReferences.class));
    ReflectionTestUtils.setField(service, "langService", mock(LangService.class));
    ReflectionTestUtils.setField(service, "explanationService", explanations);
    ReflectionTestUtils.setField(service, "explanations", mock(FunctionExplanations.class));

    var fn = new Function();
    fn.setOperation(Function.OPERATION_WRITE);
    fn.setDomainId(DOMAIN_A);
    fn.setFiles(FILES);
    var copy = new Action();
    copy.setDomainId(DOMAIN_A);
    copy.setStatus(Action.STATUS_PENDING_REVIEW);
    copy.setFunction(fn);

    Action saved = service.save(copy, null, new Owner("admin", DOMAIN_A), "en");

    assertTrue(FunctionPackage.isExplanationReady(saved.getFunction()));
    assertEquals(HASH, saved.getCodeHash());
    assertEquals(Function.EXPLANATION_VERSION, saved.getExplanationVersion());
    assertEquals(List.of("Update employee record"), saved.getBusinessMeaning().getOperations());
    verify(explanations, never()).explainFunction(any(), anyString());
  }

  @Test
  void reExplainJobReusesOnlyWhenMissingOnlyAndForcesLlmWhenExplicit() throws Exception {
    var store = mock(OntologyAgentStore.class);
    when(store.rows(startsWith("SELECT job_id FROM function_reexplain_jobs WHERE job_id=?"), any()))
        .thenReturn(List.of(new JSONObject()));
    when(store.update(startsWith("UPDATE function_reexplain_jobs SET updated_at=now(), state="), any(), any()))
        .thenReturn(1);
    when(store.transaction(any())).thenAnswer(call -> call.<Supplier<?>>getArgument(0).get());

    var dao = mock(FunctionDao.class);
    var explanations = mock(FunctionCodeExplanationService.class);
    var capabilities = mock(CapabilityDefinitions.class);
    var fn = new Function();
    fn.setId("fn-copy");
    fn.setName("fn-copy");
    fn.setDomainId(DOMAIN_A);
    fn.setOperation(Function.OPERATION_WRITE);
    fn.setFiles(FILES);
    when(dao.queryById("fn-copy")).thenReturn(fn);
    when(dao.updateExplanation(eq("fn-copy"), eq(DOMAIN_A), any(), any(), any(), any(), eq(HASH), eq(Function.EXPLANATION_VERSION)))
        .thenReturn(1);
    var reused = new FunctionCodeExplanationService.ExplainedFunction(
        null, segments(), meaning(), null, HASH, Function.EXPLANATION_VERSION);
    when(explanations.findReusableExplanation(eq(DOMAIN_A), eq(Function.OPERATION_WRITE), eq(FILES), isNull()))
        .thenReturn(reused);
    when(explanations.explainFunction(fn, "en")).thenReturn(reused);

    var jobs = new FunctionReExplainJobServiceImpl(
        store, mock(SessionRegistryService.class), dao, explanations, capabilities, mock(AuditLogDao.class));
    ReflectionTestUtils.setField(jobs, "explanationStatus", new FunctionExplanationStatus());
    try {
      var missingDone = new CompletableFuture<JSONObject>();
      when(store.update(startsWith("UPDATE function_reexplain_jobs SET state="), any(), any())).thenAnswer(call -> {
        JSONObject state = JSONObject.parseObject(call.getArgument(1, String.class));
        if (!"running".equals(state.getString("status"))) missingDone.complete(state);
        return 1;
      });
      jobs.start(List.of("fn-copy"), true, new GrantUser("author", DOMAIN_A), "en");
      assertEquals("completed", missingDone.get(5, TimeUnit.SECONDS).getString("status"));
      verify(explanations).findReusableExplanation(DOMAIN_A, Function.OPERATION_WRITE, FILES, null);
      verify(explanations, never()).explainFunction(any(), anyString());

      var forcedDone = new CompletableFuture<JSONObject>();
      when(store.update(startsWith("UPDATE function_reexplain_jobs SET state="), any(), any())).thenAnswer(call -> {
        JSONObject state = JSONObject.parseObject(call.getArgument(1, String.class));
        if (!"running".equals(state.getString("status"))) forcedDone.complete(state);
        return 1;
      });
      jobs.start(List.of("fn-copy"), false, new GrantUser("author", DOMAIN_A), "en");
      assertEquals("completed", forcedDone.get(5, TimeUnit.SECONDS).getString("status"));
      verify(explanations, times(1)).explainFunction(fn, "en");
    } finally {
      jobs.stop();
    }
  }
}
