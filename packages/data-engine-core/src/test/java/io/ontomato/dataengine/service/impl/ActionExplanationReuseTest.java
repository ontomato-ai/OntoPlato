package io.ontomato.dataengine.service.impl;

import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.FunctionReExplainJobService;
import io.ontomato.dataengine.service.QueryAccessService.GrantUser;
import io.ontomato.dataengine.service.scheduling.OntologyScheduleReferences;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.agent.OntologyAgentStore.Owner;
import io.ontomato.dataengine.service.agent.OntologyGenerationService;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.function.Consumer;
import java.util.function.Supplier;
import java.util.List;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.mockito.MockedStatic;
import org.springframework.test.util.ReflectionTestUtils;

/**
 * A save that names an explanation accepted for an unsaved draft reuses it only for exactly that code and the current
 * explanation version; the platform's authoring path relies on this instead of explaining the same code twice.
 */
class ActionExplanationReuseTest {
  private static final String CODE = "# ontomato-python:2\nprint('ok')";
  private final ActionDao actions = mock(ActionDao.class);
  private final OntologyGenerationService generation = mock(OntologyGenerationService.class);
  private final ThreadLocal<Boolean> inTransaction = ThreadLocal.withInitial(() -> false);
  private final ActionServiceImpl service = new ActionServiceImpl(mock(DomainCoauthorValidator.class));
  private final Owner owner = new Owner("user-a", "domain-a");
  private final JSONArray segments = JSONArray.of(JSONObject.of("id", "s1"));
  private final FunctionExplanations explanations = mock(FunctionExplanations.class);

  @BeforeEach
  void setup() {
    OntologyAgentStore store = mock(OntologyAgentStore.class);
    when(store.transaction(any())).thenAnswer(call -> {
      inTransaction.set(true);
      try {
        return call.<Supplier<?>>getArgument(0).get();
      } finally {
        inTransaction.remove();
      }
    });
    ReflectionTestUtils.setField(service, "store", store);
    ReflectionTestUtils.setField(service, "authorization", mock(ActionAuthorization.class));
    ReflectionTestUtils.setField(service, "actionDao", actions);
    ReflectionTestUtils.setField(service, "generationService", generation);
    ReflectionTestUtils.setField(service, "scheduledReferences", mock(OntologyScheduleReferences.class));
    ReflectionTestUtils.setField(service, "langService", mock(LangService.class));
    ReflectionTestUtils.setField(service, "explanations", explanations);
  }

  private static String hash(String code) {
    return FunctionPackage.hash(List.of(new FunctionFile(FunctionPackage.ENTRY_PATH, code)));
  }

  private Action draft() {
    var function = new Function();
    function.setOperation(Function.OPERATION_WRITE);
    function.setDomainId("domain-a");
    function.setFiles(List.of(new FunctionFile(FunctionPackage.ENTRY_PATH, CODE)));
    var action = new Action();
    action.setDomainId("domain-a");
    action.setStatus(Action.STATUS_PENDING_REVIEW);
    action.setFunction(function);
    return action;
  }

  private JSONObject evidence(String sourceDigest, int explanationVersion) {
    return JSONObject.of(
        "sourceDigest", sourceDigest,
        "explanationVersion", explanationVersion,
        "acceptedResultRef", "run-1",
        "acceptedResult", JSONObject.of(
            "operation", Function.OPERATION_WRITE,
            "codeSegments", segments,
            "businessMeaning", JSONObject.of("operations", List.of("Approve the expense"), "negativeEffect", "")));
  }

  @Test
  void reusesTheExplanationAcceptedForThisCode() throws Exception {
    when(generation.explanationEvidence("run-1", owner))
        .thenReturn(evidence(hash(CODE), Function.EXPLANATION_VERSION));
    when(actions.saveDraft(any(), anyString())).thenAnswer(call -> call.getArgument(0));

    Action saved = service.save(draft(), "run-1", owner, "en");

    assertEquals(Action.STATUS_PENDING_REVIEW, saved.getStatus());
    assertEquals(segments, saved.getCodeSegments());
    assertEquals(List.of("Approve the expense"), saved.getBusinessMeaning().getOperations());
    assertEquals(hash(CODE), saved.getCodeHash());
    assertEquals(Function.EXPLANATION_VERSION, saved.getExplanationVersion());
    verify(generation, never()).generate(anyString(), anyString(), anyString(), anyString(), anyString(), anyString());
  }

  @Test
  void aPartialDraftExplanationKeepsTheExistingExplanationForTheSameActionCode() throws Exception {
    Action previous = draft();
    previous.setId("a1");
    previous.getFunction().setId("f1");
    previous.setCodeSegments(segments);
    previous.setCodeHash(hash(CODE));
    previous.setExplanationVersion(Function.EXPLANATION_VERSION);
    var functions = mock(FunctionDao.class);
    ReflectionTestUtils.setField(service, "functionDao", functions);
    when(actions.queryById("a1")).thenReturn(new Object[] {previous, "f1"});
    when(functions.queryById("f1")).thenReturn(previous.getFunction());
    when(actions.saveDraft(any(), anyString())).thenAnswer(call -> call.getArgument(0));
    JSONObject partial = evidence(hash(CODE), Function.EXPLANATION_VERSION);
    partial.getJSONObject("acceptedResult").remove("codeSegments");
    when(generation.explanationEvidence("run-1", owner)).thenReturn(partial);
    var submitted = draft();
    submitted.setId("a1");
    submitted.getFunction().setId("f1");

    Action saved = service.save(submitted, "run-1", owner, "en");

    assertEquals(segments, saved.getCodeSegments());
    assertEquals(hash(CODE), saved.getCodeHash());
    assertEquals(previous.getBusinessMeaning(), saved.getBusinessMeaning());
  }

  @Test
  void saveClearsTheOldExplanationAndSchedulesTheExplanationOfTheSavedFunction() throws Exception {
    Action previous = draft();
    previous.setId("a1");
    previous.getFunction().setId("f1");
    previous.setCodeSegments(segments);
    previous.setCodeHash(hash(CODE));
    previous.setExplanationVersion(Function.EXPLANATION_VERSION);
    var functions = mock(FunctionDao.class);
    ReflectionTestUtils.setField(service, "functionDao", functions);
    when(actions.queryById("a1")).thenReturn(new Object[] {previous, "f1"});
    when(functions.queryById("f1")).thenReturn(previous.getFunction());
    when(actions.saveDraft(any(), anyString())).thenAnswer(call -> call.getArgument(0));
    Action edited = draft();
    edited.setId("a1");
    edited.getFunction().setId("f1");
    edited.getFunction().setFiles(List.of(new FunctionFile(FunctionPackage.ENTRY_PATH, "# ontomato-python:2\nprint('edited')")));
    edited.setCodeSegments(segments);

    Action saved = service.save(edited, null, owner, "en");

    assertTrue(saved.isAdopted());
    assertNull(saved.getCodeSegments());
    assertNull(saved.getCodeHash());
    verify(explanations).schedule(saved.getFunction(), "en");
    verifyNoInteractions(generation);
  }

  @Test
  void refusesAnExplanationAcceptedForOtherCode() {
    when(generation.explanationEvidence("run-1", owner))
        .thenReturn(evidence(hash("# ontomato-python:2\nprint('other')"), Function.EXPLANATION_VERSION));

    assertThrows(OwnerFieldRefusal.class, () -> service.save(draft(), "run-1", owner, "en"));
    verify(actions, never()).saveDraft(any(), anyString());
  }

  @Test
  void refusesAnExplanationOfAnOlderVersion() {
    when(generation.explanationEvidence("run-1", owner))
        .thenReturn(evidence(hash(CODE), Function.EXPLANATION_VERSION - 1));

    assertThrows(OwnerFieldRefusal.class, () -> service.save(draft(), "run-1", owner, "en"));
    verify(actions, never()).saveDraft(any(), anyString());
  }

  @Test
  void savePopulatesEmbeddedFunctionCreatedByAndPreservesExistingAuthor() throws Exception {
    Action previous = draft();
    previous.setId("a1");
    previous.setCreatedBy("original-author");
    previous.getFunction().setId("f1");
    previous.getFunction().setCreatedBy("original-author");
    var functions = mock(FunctionDao.class);
    ReflectionTestUtils.setField(service, "functionDao", functions);
    when(actions.saveDraft(any(), anyString())).thenAnswer(call -> call.getArgument(0));
    when(actions.queryById("a1")).thenReturn(new Object[] {previous, "f1"});
    when(functions.queryById("f1")).thenReturn(previous.getFunction());

    Action created = service.save(draft(), null, owner, "en");
    assertEquals("user-a", created.getCreatedBy());
    assertEquals("user-a", created.getFunction().getCreatedBy());

    Action edited = draft();
    edited.setId("a1");
    edited.getFunction().setId("f1");
    Action updated = service.save(edited, null, new Owner("coauthor", "domain-a"), "en");
    assertEquals("original-author", updated.getCreatedBy());
    assertEquals("original-author", updated.getFunction().getCreatedBy());
  }

  @Test
  @SuppressWarnings("unchecked")
  void reExplainActionsDelegatesWithActionEditAuthorization() throws Exception {
    Action existing = draft();
    existing.setId("a1");
    existing.setCreatedBy("user-a");
    existing.getFunction().setId("f1");
    var functions = mock(FunctionDao.class);
    var jobs = mock(FunctionReExplainJobService.class);
    var auth = (ActionAuthorization) ReflectionTestUtils.getField(service, "authorization");
    ReflectionTestUtils.setField(service, "functionDao", functions);
    ReflectionTestUtils.setField(service, "reExplainJobService", jobs);
    when(actions.queryById("a1")).thenReturn(new Object[] {existing, "f1"});
    when(functions.queryById("f1")).thenReturn(existing.getFunction());
    when(jobs.startAuthorized(eq(List.of("f1")), eq(false), any(), eq("en"), any()))
        .thenReturn(JSONObject.of("jobId", "job-1", "status", "running"));

    var user = new GrantUser("user-a", "domain-a");
    try (MockedStatic<SystemUtils> system = mockStatic(SystemUtils.class)) {
      system.when(SystemUtils::getCurUser).thenReturn(user);
      JSONObject started = service.reExplainActions(List.of("a1"), false, "en");
      assertEquals("job-1", started.getString("jobId"));
      ArgumentCaptor<Consumer<Function>> authorizer = ArgumentCaptor.forClass(Consumer.class);
      verify(jobs).startAuthorized(eq(List.of("f1")), eq(false), eq(user), eq("en"), authorizer.capture());
      authorizer.getValue().accept(existing.getFunction());
      verify(auth, times(2)).requireEdit(any(), argThat(item -> "a1".equals(item.getId())));
    }
  }
}
