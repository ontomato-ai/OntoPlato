package io.ontomato.dataengine.controller;

import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import io.ontomato.dataengine.bean.workflow.StepActorPolicy;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.PraxisServiceAuthentication;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.service.WorkflowService;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.service.identity.UserCredentials;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class PraxisStepCredentialControllerTest {
  private WorkflowService workflowService;
  private MemberSubjectDirectory subjects;
  private AgentExecutionIdentity executionIdentity;
  private UserCredentials credentials;
  private MockMvc mvc;

  @BeforeEach
  void setUp() {
    workflowService = mock(WorkflowService.class);
    subjects = mock(MemberSubjectDirectory.class);
    executionIdentity = mock(AgentExecutionIdentity.class);
    credentials = mock(UserCredentials.class);
    var controller = new PraxisStepCredentialController(
        new PraxisServiceAuthentication("praxis-secret"),
        workflowService,
        subjects,
        executionIdentity,
        credentials);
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
    verifyNoInteractions(workflowService, subjects, executionIdentity, credentials);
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

    when(workflowService.queryActiveById("wf-1", "d1")).thenReturn(active);
    when(subjects.subjectsInDomain("d1"))
        .thenReturn(List.of(new MemberSubjectDirectory.Subject("u-alice", "alice-login", "Alice", Set.of())));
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
  }

  @Test
  void refusesWrongVersionMissingStepAndUndeclaredPrincipal() throws Exception {
    when(workflowService.queryActiveById("wf-1", "d1"))
        .thenReturn(activeWorkflow(2, StepActorPolicy.MODE_RULE, null));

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
    when(workflowService.queryActiveById("wf-1", "d1"))
        .thenReturn(activeWorkflow(2, StepActorPolicy.MODE_AGENT, "u-disabled"));
    when(subjects.subjectsInDomain("d1")).thenReturn(List.of());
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
  void issuesRunCredentialForEnabledMemberThroughServiceToken() throws Exception {
    User alice = new User() {
      @Override public String getId() { return "u-alice"; }
      @Override public String getLoginCode() { return "alice-login"; }
      @Override public String getUserName() { return "Alice"; }
      @Override public boolean isEnable() { return true; }
      @Override public String getDomainId() { return "d1"; }
    };
    when(subjects.subjectsInDomain("d1"))
        .thenReturn(List.of(new MemberSubjectDirectory.Subject("u-alice", "alice-login", "Alice", Set.of())));
    when(executionIdentity.requireTarget("d1", "u-alice")).thenReturn(alice);
    when(credentials.forOwner("d1", "u-alice")).thenReturn("internal-key-alice");

    mvc.perform(post(PraxisStepCredentialController.RUN_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","principal":"alice-login"}"""))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.executionUserId").value("u-alice"))
        .andExpect(jsonPath("$.loginCode").value("alice-login"))
        .andExpect(jsonPath("$.apiKey").value("internal-key-alice"));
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
