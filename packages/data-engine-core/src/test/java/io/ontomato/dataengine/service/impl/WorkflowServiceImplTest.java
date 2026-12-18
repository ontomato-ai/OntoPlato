package io.ontomato.dataengine.service.impl;

import io.ontomato.dataengine.service.authorization.DomainCoauthorValidator;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.workflow.RunContract;
import io.ontomato.dataengine.bean.workflow.StepActorPolicy;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.service.sys.impl.MemberWorkflowGrantSink;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.service.identity.UserCredentials;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.test.util.ReflectionTestUtils;

/**
 * Activation is the moment a process becomes able to convey authority, so these cases fix what may and
 * may not happen there: a step without a role or action must fail rather than grant nothing quietly, a
 * revision must get its own number, and deactivation must withdraw only its own version.
 */
class WorkflowServiceImplTest {

  private static final String DOMAIN = "d1";

  private WorkflowDao workflows;
  private ActionDao actions;
  private MemberWorkflowGrantSink grants;
  private AdminService admin;
  private WorkflowMetricGenerator metricGenerator;
  private MemberSubjectDirectory subjects;
  private AgentExecutionIdentity executionIdentity;
  private UserCredentials userCredentials;
  private WorkflowServiceImpl service;

  @BeforeEach
  void setUp() {
    workflows = mock(WorkflowDao.class);
    actions = mock(ActionDao.class);
    grants = mock(MemberWorkflowGrantSink.class);
    admin = mock(AdminService.class);
    metricGenerator = mock(WorkflowMetricGenerator.class);
    subjects = mock(MemberSubjectDirectory.class);
    executionIdentity = mock(AgentExecutionIdentity.class);
    userCredentials = mock(UserCredentials.class);
    when(subjects.subjectsInDomain(anyString())).thenReturn(List.of());
    service = new WorkflowServiceImpl(workflows, actions, grants, admin, metricGenerator,
        org.springframework.transaction.support.TransactionOperations.withoutTransaction(),
        mock(CapabilityDefinitions.class), subjects, executionIdentity, userCredentials, mock(DomainCoauthorValidator.class));
    Action local = new Action();
    local.setDomainId(DOMAIN);
    local.setStatus(Action.STATUS_PUBLISHED);
    when(actions.queryById(anyString())).thenReturn(new Object[] {local, null});
    when(metricGenerator.generate(any()))
        .thenReturn(new WorkflowMetricGenerator.Generated(List.of(), List.of()));
    when(admin.getJSONRule(DOMAIN))
        .thenReturn(classRule("workflow_instance", "id", "current_node", "status", "assignee_id"));
  }

  @ParameterizedTest
  @CsvSource({
      "service,actor", "service,itemOwner", "service,outcomeOwner",
      "agent,actor", "agent,itemOwner", "agent,outcomeOwner"
  })
  void activationRefusesUnsupportedBackgroundIdentities(String performer, String identity) {
    var draft = draftWithExecutionIdentity(performer, identity);
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(draft);

    var refused = assertThrows(IllegalArgumentException.class, () -> service.activate("w1", DOMAIN, "U1"));

    assertEquals("step 1: To write back as the approver, put the write-back action on the approval node. "
        + "Service and Agent nodes must use the requester, trigger executor, system, or a declared execution principal.",
        refused.getMessage());
    verify(workflows, never()).publishVersion(any());
  }

  @ParameterizedTest
  @CsvSource({
      "human,actor",
      "service,requester", "service,triggerExecutor", "service,system", "service,principal",
      "agent,requester", "agent,triggerExecutor", "agent,system", "agent,principal"
  })
  void activationAllowsSupportedExecutionIdentities(String performer, String identity) {
    Object configured = identity;
    if ("principal".equals(identity)) {
      configured = JSONObject.of("kind", "principal", "id", "u-executor");
      var member = mock(User.class);
      when(member.getId()).thenReturn("u-executor");
      when(executionIdentity.requireTarget(DOMAIN, "u-executor")).thenReturn(member);
    }
    var draft = draftWithExecutionIdentity(performer, configured);
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(draft);
    when(workflows.publishVersion(draft)).thenReturn(1);

    var activated = service.activate("w1", DOMAIN, "U1");

    assertEquals(Workflow.STATUS_ACTIVE, activated.getStatus());
    verify(workflows).publishVersion(draft);
  }

  private static Workflow draftWithExecutionIdentity(String performer, Object identity) {
    var definition = JSONObject.of("nodes", JSONArray.of(JSONObject.of(
        "id", "write-back", "name", "Write back", "capability", "action:approve",
        "performer", performer, "executionIdentity", identity,
        "authorization", JSONObject.of("roleCode", "LEADER", "scope", "all"))));
    var draft = workflow();
    draft.setDefinition(definition);
    draft.setSteps(ReflectionTestUtils.invokeMethod(WorkflowDao.class, "parseDefinitionSteps", definition));
    return draft;
  }

  @Test
  void activationFreezesANewVersionAndGrantsEveryStep() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"), step(2, "FINANCE", "pay"));
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);
    // The number comes from the DAO, which allocates it from the frozen revisions; the service must
    // grant exactly what was frozen rather than a number it computed itself.
    when(workflows.publishVersion(workflow)).thenReturn(1);

    Workflow activated = service.activate("w1", DOMAIN, "U1");

    assertEquals(Workflow.STATUS_ACTIVE, activated.getStatus());
    assertEquals(1, activated.getVersion());
    verify(workflows).publishVersion(workflow);
    verify(grants).grant(DOMAIN, "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 1, 1, GrantScope.ALL);
    verify(grants).grant(DOMAIN, "w1", "FINANCE", MemberCapabilityGrantLookup.ACTION, "pay", 1, 2, GrantScope.ALL);
    verify(workflows).appendEvent(workflow, Workflow.EVENT_ACTIVATED, "U1");
  }

  @Test
  void activationTreatsTimerAsControlCapabilityWithoutGrantingAnAction() {
    Workflow workflow = workflow(step(1, "SYSTEM", "wait:timer"));
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);
    when(workflows.publishVersion(workflow)).thenReturn(1);

    Workflow activated = service.activate("w1", DOMAIN, "U1");

    assertEquals(Workflow.STATUS_ACTIVE, activated.getStatus());
    verify(grants, never()).grant(anyString(), anyString(), anyString(), anyString(), anyString(),
        anyInt(), any(), any());
  }

  @Test
  void activationRefusesDraftAndUnusedActionsBeforeWritingGrants() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);
    Action action = new Action();
    action.setDomainId(DOMAIN);
    when(actions.queryById("approve")).thenReturn(new Object[] {action, null});

    for (String status : List.of(Action.STATUS_PENDING_REVIEW, Action.STATUS_UNUSED)) {
      action.setStatus(status);
      assertThrows(IllegalArgumentException.class, () -> service.activate("w1", DOMAIN, "U1"));
    }

    verify(workflows, never()).publishVersion(any());
    verifyNoInteractions(grants);
  }

  @Test
  void activationGrantsTheRevisionTheDaoFrozeNotOneDerivedFromTheStaleRow() {
    // The bug this guards: a draft edit leaves the row's version at 0 even though revision 1 is
    // published. Deriving "next" from the row would grant v1 again while the frozen v1 holds other
    // steps — the grants and the audited revision would describe different processes.
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    workflow.setVersion(0);
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);
    when(workflows.publishVersion(workflow)).thenReturn(2);

    Workflow activated = service.activate("w1", DOMAIN, "U1");

    assertEquals(2, activated.getVersion());
    verify(grants).grant(DOMAIN, "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 2, 1, GrantScope.ALL);
    verify(grants, never()).grant(anyString(), anyString(), anyString(), anyString(), anyString(), eq(1), any(), any());
  }

  @Test
  void deactivationWithdrawsOnlyItsOwnVersion() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    workflow.setVersion(2);
    workflow.setStatus(Workflow.STATUS_ACTIVE);
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);

    service.deactivate("w1", DOMAIN, "U1");

    assertEquals(Workflow.STATUS_INACTIVE, workflow.getStatus());
    verify(grants).revokeActivatedBy(DOMAIN, "w1", 2);
    verify(workflows).appendEvent(workflow, Workflow.EVENT_DEACTIVATED, "U1");
  }

  @Test
  void aStepWithoutARoleFailsActivationInsteadOfGrantingNothing() {
    Workflow workflow = workflow(step(1, null, "approve"));
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);

    var refused = assertThrows(IllegalArgumentException.class, () -> service.activate("w1", DOMAIN, "U1"));

    assertTrue(refused.getMessage().contains("names no role"), refused.getMessage());
    verify(grants, never()).grant(anyString(), anyString(), anyString(), anyString(), anyString(), anyInt(), any(), any());
  }

  @Test
  void aStepNamingAnUnknownActionFailsActivation() {
    Workflow workflow = workflow(step(1, "LEADER", "missing"));
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);
    when(actions.queryById("missing")).thenReturn(null);

    var refused = assertThrows(IllegalArgumentException.class, () -> service.activate("w1", DOMAIN, "U1"));

    assertTrue(refused.getMessage().contains("unknown action"), refused.getMessage());
  }

  @Test
  void aRuleActorPolicyRequiresMetricAndRevision() {
    WorkflowStep configured = step(1, "LEADER", "approve");
    StepActorPolicy policy = new StepActorPolicy();
    policy.setMode(StepActorPolicy.MODE_RULE);
    policy.setMetricViewId("metric-1");
    configured.setActorPolicy(policy);
    Workflow workflow = workflow(configured);
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);

    var refused = assertThrows(IllegalArgumentException.class, () -> service.activate("w1", DOMAIN, "U1"));

    assertTrue(refused.getMessage().contains("metricRevision"), refused.getMessage());
  }

  @Test
  void anAgentActorPolicyRequiresExecutionPrincipalAndPreparesItsCredentialOnActivate() {
    WorkflowStep missingPrincipal = step(1, "LEADER", "approve");
    StepActorPolicy agentPolicy = new StepActorPolicy();
    agentPolicy.setMode(StepActorPolicy.MODE_AGENT);
    agentPolicy.setAgentId("agent-1");
    missingPrincipal.setActorPolicy(agentPolicy);
    Workflow withoutPrincipal = workflow(missingPrincipal);
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(withoutPrincipal);

    var refused = assertThrows(IllegalArgumentException.class, () -> service.activate("w1", DOMAIN, "U1"));
    assertTrue(refused.getMessage().contains("executionPrincipalId"), refused.getMessage());

    agentPolicy.setExecutionPrincipalId("alice-login");
    User alice = testUser("u-alice", "alice-login", DOMAIN);
    when(subjects.subjectsInDomain(DOMAIN))
        .thenReturn(List.of(new MemberSubjectDirectory.Subject("u-alice", "alice-login", "Alice", java.util.Set.of())));
    when(executionIdentity.requireTarget(DOMAIN, "u-alice")).thenReturn(alice);
    when(workflows.publishVersion(withoutPrincipal)).thenReturn(1);

    service.activate("w1", DOMAIN, "U1");

    verify(executionIdentity).requireTarget(DOMAIN, "u-alice");
    verify(userCredentials).prepareForExecutionSetting(alice);
  }

  @Test
  void activationRefusesDisabledExecutionPrincipal() {
    WorkflowStep configured = step(1, "LEADER", "approve");
    StepActorPolicy rule = new StepActorPolicy();
    rule.setMode(StepActorPolicy.MODE_RULE);
    rule.setMetricViewId("metric-1");
    rule.setMetricRevision("1");
    rule.setExecutionPrincipalId("ghost");
    configured.setActorPolicy(rule);
    Workflow workflow = workflow(configured);
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);
    when(executionIdentity.requireTarget(DOMAIN, "ghost"))
        .thenThrow(new AgentHttpException(403, "EXECUTION_USER_INVALID", "disabled"));

    var refused = assertThrows(IllegalArgumentException.class, () -> service.activate("w1", DOMAIN, "U1"));
    assertTrue(refused.getMessage().contains("enabled domain member"), refused.getMessage());
    verify(userCredentials, never()).prepareForExecutionSetting(any());
  }

  private static User testUser(String id, String loginCode, String domainId) {
    return new User() {
      @Override public String getId() { return id; }
      @Override public String getLoginCode() { return loginCode; }
      @Override public String getUserName() { return loginCode; }
      @Override public boolean isEnable() { return true; }
      @Override public String getDomainId() { return domainId; }
    };
  }

  @Test
  void manualAndReservedAutomaticInvocationModesAreRecognized() {
    WorkflowStep manual = step(1, "LEADER", "approve");
    manual.setInvocationMode(WorkflowStep.INVOCATION_MANUAL);
    Workflow draft = workflow(manual);
    service.save(draft);
    verify(workflows).insertDraft(draft);

    WorkflowStep automatic = step(1, "LEADER", "approve");
    automatic.setInvocationMode(WorkflowStep.INVOCATION_AUTOMATIC);
    Workflow reserved = workflow(automatic);
    service.save(reserved);
    verify(workflows, times(2)).insertDraft(any());
  }

  @Test
  void savingCannotActivateDirectly() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    workflow.setStatus(Workflow.STATUS_ACTIVE);

    assertThrows(IllegalArgumentException.class, () -> service.save(workflow));
    verify(grants, never()).grant(anyString(), anyString(), anyString(), anyString(), anyString(), anyInt(), any(), any());
  }

  @Test
  void aWorkflowFromAnotherDomainIsNotVisible() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    when(workflows.queryById("w1")).thenReturn(workflow);
    assertEquals(null, service.queryById("w1", "other"));
  }

  @Test
  void anActiveWorkflowMustBeDeactivatedBeforeDeletion() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    workflow.setStatus(Workflow.STATUS_ACTIVE);
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);

    assertThrows(IllegalArgumentException.class, () -> service.delete("w1", DOMAIN));
    verify(workflows, never()).delete(anyString());
  }

  @Test
  void deletingADraftRemovesItsHistoryToo() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    workflow.setStatus(Workflow.STATUS_DRAFT);
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);

    service.delete("w1", DOMAIN);

    verify(grants).revokeWorkflow(DOMAIN, "w1");
    verify(workflows, times(1)).delete("w1");
    verify(workflows, times(1)).deleteVersionRows("w1");
  }

  // ---------- the declared run contract ----------

  @Test
  void aDeclaredRunContractIsAcceptedAndSuppliesTheClassName() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    workflow.setRunContract(contract("workflow_instance", "current_node", "status", List.of("待办")));

    service.save(workflow);

    // Both names describe the same object: the contract fills in the older field when it is unset.
    assertEquals("workflow_instance", workflow.getRunClassName());
    // The identity field may be left out; a reader may then rely on "id" without repeating fallbacks.
    assertEquals("id", workflow.getRunContract().getIdField());
    verify(workflows).insertDraft(workflow);
  }

  @Test
  void aWorkflowWithoutAContractStaysAllowed() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));

    service.save(workflow);

    // Not declaring a contract costs the generic read capabilities, not the ability to run the process.
    assertThrows(IllegalArgumentException.class, () -> {
      Workflow broken = workflow(step(1, "LEADER", "approve"));
      broken.setRunContract(contract("workflow_instance", "current_node", "status", List.of()));
      service.save(broken);
    });
    verify(workflows).insertDraft(workflow);
  }

  @Test
  void aContractNamingAnUnknownClassIsRefused() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    workflow.setRunContract(contract("no_such_class", "current_node", "status", List.of("待办")));

    IllegalArgumentException error = assertThrows(IllegalArgumentException.class, () -> service.save(workflow));

    assertTrue(error.getMessage().contains("does not exist in this domain"), error.getMessage());
    verify(workflows, never()).insertDraft(any());
  }

  @Test
  void aContractNamingAnAttributeTheClassLacksIsRefused() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    workflow.setRunContract(contract("workflow_instance", "current_stp", "status", List.of("待办")));

    IllegalArgumentException error = assertThrows(IllegalArgumentException.class, () -> service.save(workflow));

    // This is the failure a contract exists to catch: a typo that would otherwise match nothing at read time.
    assertTrue(error.getMessage().contains("current_stp"), error.getMessage());
    verify(workflows, never()).insertDraft(any());
  }

  @Test
  void aContractWithoutOpenStatusesIsRefused() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    workflow.setRunContract(contract("workflow_instance", "current_node", "status", List.of()));

    IllegalArgumentException error = assertThrows(IllegalArgumentException.class, () -> service.save(workflow));

    assertTrue(error.getMessage().contains("no open status values"), error.getMessage());
  }

  @Test
  void aContractWithOverlappingStateGroupsIsRefused() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    RunContract contract = contract("workflow_instance", "current_node", "status", List.of("待办"));
    contract.setStatusDone(List.of("待办"));
    workflow.setRunContract(contract);

    IllegalArgumentException error = assertThrows(IllegalArgumentException.class, () -> service.save(workflow));

    // A run that is both open and finished leaves every reader without an answer.
    assertTrue(error.getMessage().contains("more than one state group"), error.getMessage());
  }

  @Test
  void runClassNameAndTheContractMustNameTheSameClass() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    workflow.setRunClassName("other_class");
    workflow.setRunContract(contract("workflow_instance", "current_node", "status", List.of("待办")));

    IllegalArgumentException error = assertThrows(IllegalArgumentException.class, () -> service.save(workflow));

    assertTrue(error.getMessage().contains("name different classes"), error.getMessage());
  }

  @Test
  void activationRefusesAContractThatCannotBeRead() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    workflow.setRunContract(contract("workflow_instance", "current_stp", "status", List.of("待办")));
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);

    assertThrows(IllegalArgumentException.class, () -> service.activate("w1", DOMAIN, "U1"));

    // Nothing may be granted for a revision whose run contract was never verified.
    verify(grants, never()).grant(any(), any(), any(), any(), any(), anyInt(), any(), any());
    verify(workflows, never()).publishVersion(any());
  }

  // ---------- read capabilities generated at activation ----------

  @Test
  void activationGeneratesTheRevisionReadCapabilities() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);
    when(workflows.publishVersion(workflow)).thenReturn(1);

    service.activate("w1", DOMAIN, "U1");

    // Generated from the revision that just took effect, so the queries follow the steps in force.
    verify(metricGenerator).generate(workflow);
  }

  @Test
  void activationReportsWhatCouldNotBeGenerated() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);
    when(workflows.publishVersion(workflow)).thenReturn(1);
    when(metricGenerator.generate(any()))
        .thenReturn(new WorkflowMetricGenerator.Generated(
            List.of("我的待办"), List.of("运行契约未声明 assigneeField")));

    Workflow activated = service.activate("w1", DOMAIN, "U1");

    // The operator must be able to tell "no query" from "no pending items".
    assertEquals(List.of("运行契约未声明 assigneeField"), activated.getActivationNotes());
  }

  @Test
  void aGenerationFailureDoesNotRollBackAuthority() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);
    when(workflows.publishVersion(workflow)).thenReturn(1);
    when(metricGenerator.generate(any())).thenThrow(new IllegalStateException("boom"));

    Workflow activated = service.activate("w1", DOMAIN, "U1");

    // Authority is already in force; a convenience query failing must not take it back.
    assertEquals(Workflow.STATUS_ACTIVE, activated.getStatus());
    verify(grants, times(1)).grant(any(), any(), any(), any(), any(), anyInt(), any(), any());
    assertTrue(activated.getActivationNotes().get(0).contains("boom"), activated.getActivationNotes().toString());
  }

  @Test
  void aGenerationFailureWithoutMessageStillRecordsNonBlankActivationNote() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);
    when(workflows.publishVersion(workflow)).thenReturn(1);
    when(metricGenerator.generate(any())).thenThrow(new IllegalStateException());

    Workflow activated = service.activate("w1", DOMAIN, "U1");

    assertEquals(Workflow.STATUS_ACTIVE, activated.getStatus());
    assertEquals(1, activated.getActivationNotes().size());
    assertTrue(activated.getActivationNotes().get(0).contains("IllegalStateException"),
        activated.getActivationNotes().toString());
    assertTrue(!activated.getActivationNotes().get(0).contains("null"),
        activated.getActivationNotes().toString());
  }

  private static RunContract contract(
      String className, String stepField, String statusField, List<String> open) {
    RunContract contract = new RunContract();
    contract.setClassName(className);
    contract.setStepField(stepField);
    contract.setStatusField(statusField);
    contract.setStatusOpen(open);
    contract.setAssigneeField("assignee_id");
    return contract;
  }

  /** The shape {@code AdminService.getJSONRule} returns: a classDef list of maps with attrs. */
  private static Map<String, Object> classRule(String className, String... attributes) {
    List<Map<String, Object>> attrs = new ArrayList<>();
    for (String attribute : attributes) attrs.add(Map.of("name", attribute));
    Map<String, Object> definition = new LinkedHashMap<>();
    definition.put("className", className);
    definition.put("attrs", attrs);
    Map<String, Object> rule = new LinkedHashMap<>();
    rule.put("classDef", List.of(definition));
    return rule;
  }

  private static Workflow workflow(WorkflowStep... steps) {
    Workflow workflow = new Workflow();
    workflow.setId("w1");
    workflow.setName("标准报销流程");
    workflow.setDomainId(DOMAIN);
    workflow.setStatus(Workflow.STATUS_DRAFT);
    workflow.setSteps(List.of(steps));
    return workflow;
  }

  private static WorkflowStep step(int no, String roleCode, String actionId) {
    WorkflowStep step = new WorkflowStep();
    step.setStepNo(no);
    step.setName("step " + no);
    step.setRoleCode(roleCode);
    step.setActionId(actionId);
    step.setActionType(WorkflowStep.ACTION_TYPE_APPROVE);
    step.setScope(GrantScope.Kind.all);
    return step;
  }

  @Test
  void activationRefusesAContractThatUsesOneFieldForStepAndStatus() {
    Workflow workflow = workflow(step(1, "LEADER", "approve"));
    workflow.setRunContract(contract("workflow_instance", "status", "status", List.of("待办")));
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);
    when(admin.getJSONRule(DOMAIN)).thenReturn(classRule("workflow_instance", "id", "status"));

    var error = assertThrows(IllegalArgumentException.class, () -> service.activate("w1", DOMAIN, "U1"));

    assertTrue(error.getMessage().contains("different attributes"), error.getMessage());
    verify(workflows, never()).publishVersion(any());
  }

  @Test
  void scopedStepsNeedMatchingTargetsAndMaterializeTheContractFieldWhenActivated() {
    var step = step(1, "LEADER", "approve");
    step.setScope(GrantScope.Kind.self_organization);
    var workflow = workflow(step);
    var contract = contract("Report", "stage", "status", List.of("open"));
    contract.setAssigneeField(null);
    contract.setOrgField("department");
    workflow.setRunContract(contract);
    when(admin.getJSONRule(DOMAIN)).thenReturn(classRule("Report", "id", "stage", "status", "department"));
    assertThrows(IllegalArgumentException.class, () -> service.save(workflow));
    var action = new Action();
    action.setDomainId(DOMAIN);
    action.setStatus(Action.STATUS_PUBLISHED);
    action.setTarget(new io.ontomato.dataengine.bean.action.ActionTarget("Report", "document"));
    when(actions.queryById("approve")).thenReturn(new Object[]{action, "f"});
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);
    when(workflows.publishVersion(workflow)).thenReturn(1);
    service.activate("w1", DOMAIN, "reviewer");
    verify(grants).grant(DOMAIN, "w1", "LEADER", MemberCapabilityGrantLookup.ACTION, "approve", 1, 1,
        new GrantScope(GrantScope.Kind.self_organization, "Report", "department"));
  }

  @Test
  void saveAndActivateRefuseBindingActionsWithFileParameters() {
    var fileParam = new io.ontomato.dataengine.bean.function.Parameter();
    fileParam.setName("doc");
    fileParam.setType(io.ontomato.dataengine.bean.function.Parameter.TYPE_FILE);
    var function = new io.ontomato.dataengine.bean.function.Function();
    function.setId("f-file");
    function.setParameters(List.of(fileParam));

    var action = new Action();
    action.setId("upload-action");
    action.setDomainId(DOMAIN);
    action.setStatus(Action.STATUS_PUBLISHED);
    action.setFunction(function);
    when(actions.queryById("upload-action")).thenReturn(new Object[]{action, "f-file"});

    Workflow workflow = workflow(step(1, "LEADER", "upload-action"));
    when(workflows.queryByIdForUpdate("w1", DOMAIN)).thenReturn(workflow);

    var saveError = assertThrows(IllegalArgumentException.class, () -> service.save(workflow));
    assertTrue(saveError.getMessage().contains("TYPE_FILE"), saveError.getMessage());

    var activateError = assertThrows(IllegalArgumentException.class, () -> service.activate("w1", DOMAIN, "U1"));
    assertTrue(activateError.getMessage().contains("TYPE_FILE"), activateError.getMessage());
    verify(workflows, never()).publishVersion(any());
    verifyNoInteractions(grants);

    // Also verify FunctionDao lookup when Action row does not have its Function pre-hydrated.
    var unhydrated = new Action();
    unhydrated.setId("upload-action-2");
    unhydrated.setDomainId(DOMAIN);
    unhydrated.setStatus(Action.STATUS_PUBLISHED);
    var functionDao = mock(io.ontomato.dataengine.dao.FunctionDao.class);
    when(functionDao.queryById("f-file")).thenReturn(function);
    org.springframework.test.util.ReflectionTestUtils.setField(service, "functionDao", functionDao);
    when(actions.queryById("upload-action-2")).thenReturn(new Object[]{unhydrated, "f-file"});

    Workflow workflow2 = workflow(step(1, "LEADER", "upload-action-2"));
    var lookupError = assertThrows(IllegalArgumentException.class, () -> service.save(workflow2));
    assertTrue(lookupError.getMessage().contains("TYPE_FILE"), lookupError.getMessage());
  }
}
