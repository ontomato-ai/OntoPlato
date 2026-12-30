package io.ontomato.dataengine.controller;

import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.not;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.bean.workflow.StepActorPolicy;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.PraxisServiceAuthentication;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.schedules.TaskDefinition;
import io.ontomato.dataengine.schedules.TaskStore;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.service.identity.PraxisCallerRegistrations;
import io.ontomato.dataengine.service.identity.PraxisCallerRegistrations.Coordinate;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.identity.UserCredentials;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class PraxisStepCredentialControllerTest {
  private static final UUID RUN = UUID.fromString("2859ffcd-981b-4d0a-b9dd-f0fd44846a6a");
  private WorkflowDao workflows;
  private SaTokenIdentityService identity;
  private PraxisCallerRegistrations registrations;
  private TaskStore triggers;
  private MemberSubjectDirectory subjects;
  private AgentExecutionIdentity executionIdentity;
  private UserCredentials credentials;
  private MockMvc mvc;

  @BeforeEach
  void setUp() {
    workflows = mock(WorkflowDao.class);
    identity = mock(SaTokenIdentityService.class);
    registrations = mock(PraxisCallerRegistrations.class);
    triggers = mock(TaskStore.class);
    subjects = mock(MemberSubjectDirectory.class);
    executionIdentity = mock(AgentExecutionIdentity.class);
    credentials = mock(UserCredentials.class);
    var controller = new PraxisStepCredentialController(
        new PraxisServiceAuthentication("praxis-secret"),
        workflows,
        subjects,
        executionIdentity,
        credentials,
        identity,
        registrations,
        triggers);
    mvc = MockMvcBuilders.standaloneSetup(controller)
        .setMessageConverters(new MappingJackson2HttpMessageConverter())
        .build();
  }

  @Test
  void refusesMissingOrWrongServiceToken() throws Exception {
    mvc.perform(post(PraxisStepCredentialController.PATH)
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":1,"stepNo":2}"""))
        .andExpect(status().isForbidden());
    mvc.perform(post(PraxisStepCredentialController.PATH)
            .header(PraxisServiceAuthentication.HEADER, "wrong")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":1,"stepNo":2}"""))
        .andExpect(status().isForbidden());
    verifyNoInteractions(workflows, subjects, executionIdentity, credentials);
  }

  @Test
  void resolvesDeclaredPrincipalFromActiveFrozenWorkflowAndReturnsMemberKey() throws Exception {
    Workflow active = activeWorkflow(2, StepActorPolicy.MODE_AGENT, "alice-login");
    User alice = new User() {
      @Override public String getId() { return "u-alice"; }
      @Override public String getLoginCode() { return "alice-login"; }
      @Override public String getUserName() { return "Alice"; }
      @Override public boolean isEnable() { return true; }
      @Override public String getDomainId() { return "d1"; }
    };

    when(workflows.queryPublishedSteps("wf-1", "d1", 2)).thenReturn(active.getSteps());
    when(subjects.activeMemberByReference("d1", "alice-login"))
        .thenReturn(Optional.of(new MemberSubjectDirectory.MemberIdentity("u-alice", "alice-login", "Alice")));
    when(executionIdentity.requireTarget("d1", "u-alice")).thenReturn(alice);
    when(credentials.forOwner("d1", "u-alice")).thenReturn("internal-key-alice");

    mvc.perform(post(PraxisStepCredentialController.PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"stepNo":2}"""))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.executionUserId").value("u-alice"))
        .andExpect(jsonPath("$.loginCode").value("alice-login"))
        .andExpect(jsonPath("$.apiKey").value("internal-key-alice"));
    verify(subjects, never()).subjectsInDomain("d1");
  }

  @Test
  void refusesWrongVersionMissingStepAndUndeclaredPrincipal() throws Exception {
    when(workflows.queryPublishedSteps("wf-1", "d1", 2))
        .thenReturn(activeWorkflow(2, StepActorPolicy.MODE_RULE, null).getSteps());

    mvc.perform(post(PraxisStepCredentialController.PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":1,"stepNo":2}"""))
        .andExpect(status().isNotFound());

    mvc.perform(post(PraxisStepCredentialController.PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"stepNo":9}"""))
        .andExpect(status().isNotFound());

    mvc.perform(post(PraxisStepCredentialController.PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"stepNo":2}"""))
        .andExpect(status().isConflict());
    verifyNoInteractions(credentials);
  }

  @Test
  void refusesDisabledMember() throws Exception {
    when(workflows.queryPublishedSteps("wf-1", "d1", 2))
        .thenReturn(activeWorkflow(2, StepActorPolicy.MODE_AGENT, "u-disabled").getSteps());
    when(subjects.activeMemberByReference("d1", "u-disabled")).thenReturn(Optional.empty());
    when(executionIdentity.requireTarget("d1", "u-disabled"))
        .thenThrow(new AgentHttpException(403, "EXECUTION_USER_INVALID", "disabled"));

    mvc.perform(post(PraxisStepCredentialController.PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"stepNo":2}"""))
        .andExpect(status().isForbidden());
    verifyNoInteractions(credentials);
  }

  @Test
  void refusesRunRequestsThatNameAnExecutionMember() throws Exception {
    mvc.perform(post(PraxisStepCredentialController.RUN_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","runId":"%s","purpose":"requester","principal":"unsolicited"}""".formatted(RUN)))
        .andExpect(status().isBadRequest());
    verifyNoInteractions(registrations, credentials);
  }

  @Test
  void serviceTokenAloneCannotRegisterACaller() throws Exception {
    mvc.perform(post(PraxisStepCredentialController.REGISTRATION_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"runId":"%s"}""".formatted(RUN)))
        .andExpect(status().isUnauthorized());
    verifyNoInteractions(registrations);
  }

  @Test
  void issuesOnlyAfterLookingUpAndRecheckingTheRegisteredMember() throws Exception {
    User member = mock(User.class);
    when(member.getId()).thenReturn("member-id");
    when(member.getLoginCode()).thenReturn("member-login");
    when(registrations.requireOwner("d1", new Coordinate(RUN, null, null))).thenReturn("member-id");
    when(executionIdentity.requireTarget("d1", "member-id")).thenReturn(member);
    when(credentials.forOwner("d1", "member-id")).thenReturn("internal-key");

    mvc.perform(post(PraxisStepCredentialController.RUN_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","runId":"%s","purpose":"requester"}""".formatted(RUN)))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.executionUserId").value("member-id"))
        .andExpect(jsonPath("$.apiKey").value("internal-key"));
  }

  @Test
  void usesTheTriggerDispatchExecutorWithoutReadingTheRegistration() throws Exception {
    var dispatch = mock(TaskStore.Run.class);
    var snapshot = mock(TaskStore.Snapshot.class);
    var executor = mock(User.class);
    when(triggers.praxisRun("d1", RUN, false)).thenReturn(java.util.Optional.of(dispatch));
    when(dispatch.snapshot()).thenReturn(snapshot);
    when(snapshot.executorId()).thenReturn("dispatch-executor");
    when(executionIdentity.requireTarget("d1", "dispatch-executor")).thenReturn(executor);
    when(executor.getId()).thenReturn("dispatch-executor");
    when(credentials.forOwner("d1", "dispatch-executor")).thenReturn("executor-key");

    mvc.perform(post(PraxisStepCredentialController.RUN_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","runId":"%s","purpose":"system"}""".formatted(RUN)))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.executionUserId").value("dispatch-executor"));
    verifyNoInteractions(registrations);
  }

  @Test
  void signsOnlyForTheAdmittedMailboxExecutor() throws Exception {
    recordMailboxDispatch("schedule-executor");
    var executor = mock(User.class);
    when(executionIdentity.requireTarget("d1", "schedule-executor")).thenReturn(executor);
    when(executor.getId()).thenReturn("schedule-executor");
    when(credentials.forOwner("d1", "schedule-executor")).thenReturn("mailbox-key");

    mvc.perform(post(PraxisStepCredentialController.RUN_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","mailboxItemId":"%s"}""".formatted(RUN)))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.executionUserId").value("schedule-executor"))
        .andExpect(jsonPath("$.apiKey").value("mailbox-key"));
    verifyNoInteractions(registrations);
  }

  @Test
  void refusesAMailboxActivationNamingAnotherMember() throws Exception {
    recordMailboxDispatch("another-member");

    mvc.perform(post(PraxisStepCredentialController.RUN_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","mailboxItemId":"%s"}""".formatted(RUN)))
        .andExpect(status().isForbidden())
        .andExpect(content().string(not(containsString("apiKey"))));
    verifyNoInteractions(registrations, executionIdentity, credentials);
  }

  private void recordMailboxDispatch(String executeAs) throws Exception {
    var activation = new ObjectMapper().readTree("""
        {"activation":{"kind":"agentMailbox","id":"agent","executeAs":"%s","onBehalfOf":"schedule-executor"}}
        """.formatted(executeAs));
    var definition = new TaskDefinition("Mailbox", null, activation, null, null,
        "UTC", null, null, "agentMailbox", "agent");
    var dispatch = mock(TaskStore.Run.class);
    var snapshot = mock(TaskStore.Snapshot.class);
    when(triggers.praxisRun("d1", RUN, true)).thenReturn(java.util.Optional.of(dispatch));
    when(dispatch.snapshot()).thenReturn(snapshot);
    when(snapshot.definition()).thenReturn(definition);
    when(snapshot.executorId()).thenReturn("schedule-executor");
  }

  private static Workflow activeWorkflow(int version, String mode, String principalId) {
    var policy = new StepActorPolicy();
    policy.setMode(mode);
    policy.setExecutionPrincipalId(principalId);
    var step = new WorkflowStep();
    step.setStepNo(2);
    step.setRoleCode("DEPT_LEADER");
    step.setActorPolicy(policy);
    var workflow = new Workflow();
    workflow.setId("wf-1");
    workflow.setDomainId("d1");
    workflow.setStatus(Workflow.STATUS_ACTIVE);
    workflow.setVersion(version);
    workflow.setSteps(List.of(step));
    return workflow;
  }
}
