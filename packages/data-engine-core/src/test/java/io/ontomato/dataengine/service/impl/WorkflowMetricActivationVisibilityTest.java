package io.ontomato.dataengine.service.impl;

import static io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.workflow.RunContract;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.controller.MetricViewController;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.SubjectValueResolver;
import io.ontomato.dataengine.service.agent.AgentExecutionScope;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.identity.UserCredentials;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectAttributeLookup;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.service.sys.impl.MemberWorkflowGrantSink;
import io.ontomato.dataengine.util.SpringBeanUtil;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.context.support.GenericApplicationContext;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionOperations;

/**
 * End-to-end activation-to-listing contract across workflow publication, object authorization grants,
 * and {@code /metricView/queryList} visibility in a fresh domain.
 */
class WorkflowMetricActivationVisibilityTest {
  private static final String DOMAIN = "fresh-domain";
  private static final String DOMAIN_ROLE = "domain-member-role";
  private static final String DOMAIN_POLICY = "domain-member-policy";
  private static final String ADMIN_USER = "admin-user";
  private static final String MEMBER_USER = "operator-user";

  private final Map<String, MetricView> storedMetrics = new LinkedHashMap<>();
  private final Map<String, Function> storedFunctions = new LinkedHashMap<>();
  private final Set<ObjectGrant> objectGrants = new LinkedHashSet<>();
  private final AtomicReference<RuntimeException> embeddingFailure = new AtomicReference<>();
  private final AtomicReference<User> currentUser = new AtomicReference<>();

  private WorkflowDao workflowDao;
  private WorkflowServiceImpl workflowService;
  private JdbcAuthorizationStore authStore;
  private MockMvc mvc;

  @BeforeEach
  void setUp() {
    storedMetrics.clear();
    storedFunctions.clear();
    objectGrants.clear();
    embeddingFailure.set(null);

    workflowDao = mock(WorkflowDao.class);
    ActionDao actionDao = mock(ActionDao.class);
    Action publishedAction = new Action();
    publishedAction.setDomainId(DOMAIN);
    publishedAction.setStatus(Action.STATUS_PUBLISHED);
    when(actionDao.queryById(anyString())).thenReturn(new Object[] {publishedAction, null});

    AdminService adminService = mock(AdminService.class);
    when(adminService.getJSONRule(DOMAIN)).thenReturn(classRule());

    // Real authorization stack backed by in-memory object_policy_grant rows.
    AuthorizationSubjects authSubjects = mock(AuthorizationSubjects.class);
    when(authSubjects.resolveRoles(eq(DOMAIN), anyString())).thenAnswer(call -> {
      String userId = call.getArgument(1);
      boolean admin = ADMIN_USER.equals(userId);
      Set<String> roles = admin ? Set.of("admin-role", DOMAIN_ROLE) : Set.of("member-role", DOMAIN_ROLE);
      return new RoleResolution(roles, roles, List.of(), Set.of(), Map.of(), admin);
    });

    authStore = mock(JdbcAuthorizationStore.class);
    when(authStore.domainPolicy(DOMAIN)).thenReturn(new PolicyRef(DOMAIN_ROLE, DOMAIN_POLICY, PolicyKind.OBJECT));
    when(authStore.policies(eq(DOMAIN), anySet())).thenAnswer(call -> {
      Set<String> roles = call.getArgument(1);
      List<PolicyRef> refs = new ArrayList<>();
      if (roles.contains(DOMAIN_ROLE)) {
        refs.add(new PolicyRef(DOMAIN_ROLE, DOMAIN_POLICY, PolicyKind.OBJECT));
      }
      return refs;
    });
    doAnswer(call -> {
      objectGrants.add(call.getArgument(0));
      return null;
    }).when(authStore).grantObject(any());
    when(authStore.objectGrantsForVerbs(any(), anySet(), anySet())).thenAnswer(call -> {
      ObjectTarget target = call.getArgument(0);
      Set<Verb> verbs = call.getArgument(1);
      Set<String> policyIds = call.getArgument(2);
      return objectGrants.stream()
          .filter(grant -> policyIds.contains(grant.policyId())
              && grant.target().equals(target)
              && verbs.contains(grant.verb()))
          .toList();
    });

    ManagementOperations operations = new ManagementOperations(List.of());
    AuthorizationService authorization = new AuthorizationService(
        authSubjects, authStore, operations, mock(MemberCapabilityGrantLookup.class), mock(UserPermissionSvc.class));

    SaTokenIdentityService identityService = mock(SaTokenIdentityService.class);
    when(identityService.getCurrentUser()).thenAnswer(call -> currentUser.get());
    GenericApplicationContext context = new GenericApplicationContext();
    context.registerBean(SaTokenIdentityService.class, () -> identityService);
    context.refresh();
    new SpringBeanUtil().setApplicationContext(context);

    CapabilityDefinitions definitions = new CapabilityDefinitions(authorization, identityService);
    MetricViewDao metricViewDao = mock(MetricViewDao.class);
    FunctionDao functionDao = mock(FunctionDao.class);
    AuthorizationPolicies policies = new AuthorizationPolicies(
        authStore, operations, authorization, actionDao, adminService);

    when(functionDao.save(any(), anyString())).thenAnswer(call -> {
      Function fn = call.getArgument(0);
      if (fn.getId() == null) fn.setId(UUID.randomUUID().toString());
      storedFunctions.put(fn.getId(), copy(fn, Function.class));
      return fn;
    });
    when(functionDao.queryById(anyString())).thenAnswer(call -> {
      Function fn = storedFunctions.get(call.getArgument(0));
      return fn == null ? null : copy(fn, Function.class);
    });
    when(functionDao.queryByIds(anySet())).thenAnswer(call -> {
      Map<String, Function> found = new HashMap<>();
      for (String id : call.<Set<String>>getArgument(0)) {
        Function fn = storedFunctions.get(id);
        if (fn != null) found.put(id, copy(fn, Function.class));
      }
      return found;
    });
    when(metricViewDao.save(any())).thenAnswer(call -> {
      RuntimeException failure = embeddingFailure.get();
      if (failure != null) throw failure;
      MetricView m = call.getArgument(0);
      if (m.getId() == null) m.setId(UUID.randomUUID().toString());
      storedMetrics.put(m.getId(), copy(m, MetricView.class));
      return m;
    });
    when(metricViewDao.queryById(anyString(), anyString())).thenAnswer(call -> {
      MetricView m = storedMetrics.get(call.getArgument(0));
      return m == null || !Objects.equals(m.getDomainId(), call.getArgument(1))
          ? null : new Object[] {copy(m, MetricView.class), m.getFunction().getId()};
    });
    when(metricViewDao.queryList(any(), any(), any(), any())).thenAnswer(call -> {
      String status = call.getArgument(0);
      String functionId = call.getArgument(1);
      String domainId = call.getArgument(3);
      return storedMetrics.values().stream()
          .filter(m -> Objects.equals(m.getDomainId(), domainId))
          .filter(m -> status == null || Objects.equals(m.getStatus(), status))
          .filter(m -> functionId == null || Objects.equals(m.getFunction().getId(), functionId))
          .map(m -> new Object[] {copy(m, MetricView.class), m.getFunction().getId()})
          .toList();
    });

    MetricViewServiceImpl metricViewService = new MetricViewServiceImpl();
    PlatformTransactionManager txManager = mock(PlatformTransactionManager.class);
    when(txManager.getTransaction(any())).thenAnswer(call -> new SimpleTransactionStatus());
    LangService langService = mock(LangService.class);
    when(langService.get(anyString(), anyString())).thenAnswer(call -> call.getArgument(1));
    ReflectionTestUtils.setField(metricViewService, "transactionManager", txManager);
    ReflectionTestUtils.setField(metricViewService, "metricViewDao", metricViewDao);
    ReflectionTestUtils.setField(metricViewService, "functionDao", functionDao);
    ReflectionTestUtils.setField(metricViewService, "definitions", definitions);
    ReflectionTestUtils.setField(metricViewService, "firstPublication", policies);
    ReflectionTestUtils.setField(metricViewService, "adminService", adminService);
    ReflectionTestUtils.setField(metricViewService, "langService", langService);
    ReflectionTestUtils.setField(metricViewService, "subjectValues",
        new SubjectValueResolver(mock(MemberSubjectAttributeLookup.class)));

    WorkflowMetricGenerator generator = new WorkflowMetricGenerator(metricViewService, adminService);
    MemberSubjectDirectory subjectDirectory = mock(MemberSubjectDirectory.class);
    when(subjectDirectory.subjectsInDomain(anyString())).thenReturn(List.of());
    when(subjectDirectory.displayNamesInDomain(anyString(), anySet()))
        .thenReturn(new HashMap<>(Map.of("wf-author", "Workflow Author")));

    workflowService = new WorkflowServiceImpl(
        workflowDao, actionDao, mock(MemberWorkflowGrantSink.class), adminService, generator,
        TransactionOperations.withoutTransaction(), definitions, subjectDirectory,
        mock(AgentExecutionIdentity.class), mock(UserCredentials.class), mock(DomainCoauthorValidator.class));

    MetricViewController controller = new MetricViewController(mock(AgentExecutionScope.class));
    ReflectionTestUtils.setField(controller, "identityService", identityService);
    ReflectionTestUtils.setField(controller, "metricViewService", metricViewService);
    ReflectionTestUtils.setField(controller, "definitions", definitions);
    ReflectionTestUtils.setField(controller, "subjectDirectory", subjectDirectory);
    ReflectionTestUtils.setField(controller, "langService", langService);
    ReflectionTestUtils.setField(controller, "objectMapper", new ObjectMapper());

    mvc = MockMvcBuilders.standaloneSetup(controller)
        .setMessageConverters(new MappingJackson2HttpMessageConverter())
        .build();
    switchUser(ADMIN_USER);
  }

  @Test
  void activatingWithEmbeddingGeneratesVisiblePendingAndDetailMetricsForAllDomainMembers() throws Exception {
    Workflow workflow = workflow("wf-1", "wf-author");
    AtomicInteger version = new AtomicInteger(0);
    when(workflowDao.queryByIdForUpdate("wf-1", DOMAIN)).thenReturn(workflow);
    when(workflowDao.publishVersion(workflow)).thenAnswer(call -> version.incrementAndGet());

    Workflow activatedV1 = workflowService.activate("wf-1", DOMAIN, ADMIN_USER);
    assertNull(activatedV1.getActivationNotes());

    // Admin (not the workflow author) and regular domain member both see pending and detail MetricViews.
    for (String viewer : List.of(ADMIN_USER, MEMBER_USER)) {
      switchUser(viewer);
      JSONArray listed = queryPublishedMetrics();
      assertEquals(2, listed.size(), "Expected both workflow metrics to be visible for " + viewer);
      assertWorkflowMetricPresent(listed, "wf-1", 1, "pending");
      assertWorkflowMetricPresent(listed, "wf-1", 1, "detail");
    }

    // Re-activating refreshes the same two metrics to version 2 without duplicating them.
    Workflow activatedV2 = workflowService.activate("wf-1", DOMAIN, ADMIN_USER);
    assertNull(activatedV2.getActivationNotes());
    switchUser(ADMIN_USER);
    JSONArray listedV2 = queryPublishedMetrics();
    assertEquals(2, listedV2.size());
    assertWorkflowMetricPresent(listedV2, "wf-1", 2, "pending");
    assertWorkflowMetricPresent(listedV2, "wf-1", 2, "detail");
  }

  @Test
  void activatingWithoutEmbeddingReportsExplicitActivationNotesAndPublishesNoMetrics() throws Exception {
    Workflow workflow = workflow("wf-2", "wf-author");
    when(workflowDao.queryByIdForUpdate("wf-2", DOMAIN)).thenReturn(workflow);
    when(workflowDao.publishVersion(workflow)).thenReturn(1);
    embeddingFailure.set(new AgentHttpException(422, "MODEL_NOT_CONFIGURED",
        "The selected embedding model is not configured"));

    Workflow activated = workflowService.activate("wf-2", DOMAIN, ADMIN_USER);

    assertNotNull(activated.getActivationNotes());
    assertEquals(2, activated.getActivationNotes().size());
    assertTrue(activated.getActivationNotes().stream()
        .allMatch(note -> note.contains("The selected embedding model is not configured")),
        activated.getActivationNotes().toString());
    assertTrue(queryPublishedMetrics().isEmpty());
  }

  @Test
  void domainGrantFailureIsSurfacedInActivationNotesInsteadOfSilentEmptySuccess() throws Exception {
    Workflow workflow = workflow("wf-3", "wf-author");
    when(workflowDao.queryByIdForUpdate("wf-3", DOMAIN)).thenReturn(workflow);
    when(workflowDao.publishVersion(workflow)).thenReturn(1);
    doThrow(new IllegalStateException("Missing domain member policy"))
        .when(authStore).grantObject(any());

    Workflow activated = workflowService.activate("wf-3", DOMAIN, ADMIN_USER);

    assertNotNull(activated.getActivationNotes());
    assertEquals(2, activated.getActivationNotes().size());
    assertTrue(activated.getActivationNotes().stream()
        .allMatch(note -> note.contains("Missing domain member policy")),
        activated.getActivationNotes().toString());
  }

  private JSONArray queryPublishedMetrics() throws Exception {
    String raw = mvc.perform(post("/metricView/queryList")
            .header(ControllerConst.LANG_HEADER_KEY, "en")
            .contentType(MediaType.APPLICATION_JSON)
            .content("{\"status\":\"PUBLISHED\"}"))
        .andExpect(status().isOk())
        .andReturn().getResponse().getContentAsString();
    JSONObject envelope = JSON.parseObject(raw);
    assertTrue(envelope.getBooleanValue("success"), raw);
    return envelope.getJSONArray("data");
  }

  private static void assertWorkflowMetricPresent(JSONArray items, String workflowId, int version, String purpose) {
    boolean matched = items.stream()
        .map(JSONObject::from)
        .anyMatch(item -> {
          JSONObject source = item.getJSONObject("workflowSource");
          return source != null
              && workflowId.equals(source.getString("workflowId"))
              && version == source.getIntValue("version")
              && purpose.equals(source.getString("purpose"));
        });
    assertTrue(matched, "Missing workflow metric purpose=" + purpose + " v" + version + " in " + items);
  }

  private void switchUser(String userId) {
    User user = mock(User.class);
    when(user.getId()).thenReturn(userId);
    when(user.getDomainId()).thenReturn(DOMAIN);
    currentUser.set(user);
  }

  private static Workflow workflow(String id, String createdBy) {
    WorkflowStep step = new WorkflowStep();
    step.setStepNo(1);
    step.setName("approval");
    step.setRoleCode("APPROVER");
    step.setActionId("approve-action");
    step.setActionType(WorkflowStep.ACTION_TYPE_APPROVE);
    step.setScope(GrantScope.Kind.all);

    RunContract contract = new RunContract();
    contract.setClassName("expense_request");
    contract.setStepField("current_node");
    contract.setStatusField("status");
    contract.setStatusOpen(List.of("pending_approval"));
    contract.setStatusDone(List.of("approved"));
    contract.setAssigneeField("assignee_id");

    Workflow workflow = new Workflow();
    workflow.setId(id);
    workflow.setName("Two Step Approval");
    workflow.setDomainId(DOMAIN);
    workflow.setCreatedBy(createdBy);
    workflow.setStatus(Workflow.STATUS_DRAFT);
    workflow.setSteps(List.of(step));
    workflow.setRunContract(contract);
    return workflow;
  }

  private static Map<String, Object> classRule() {
    List<Map<String, Object>> attrs = List.of(
        Map.of("name", "id", "showName", "ID"),
        Map.of("name", "current_node", "showName", "Node"),
        Map.of("name", "status", "showName", "Status"),
        Map.of("name", "assignee_id", "showName", "Assignee"));
    return Map.of("classDef", List.of(Map.of("className", "expense_request", "attrs", attrs)));
  }

  private static <T> T copy(T value, Class<T> type) {
    return JSON.parseObject(JSON.toJSONString(value, Feature.WriteMapNullValue), type);
  }
}
