package io.ontomato.dataengine.controller;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.sys.impl.MemberAssignmentAuthority;
import io.ontomato.dataengine.service.sys.impl.MemberPlatformAccessQuery;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.service.WorkflowService;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class WorkflowExecutionEndpointsTest {
  private WorkflowService workflowService;
  private MemberSubjectDirectory subjects;
  private MemberPlatformAccessQuery platformAccess;
  private MemberAssignmentAuthority assignmentAuthority;
  private AuthorizationService authorization;
  private MockMvc mvc;

  @BeforeEach
  void setUp() {
    workflowService = mock(WorkflowService.class);
    subjects = mock(MemberSubjectDirectory.class);
    platformAccess = mock(MemberPlatformAccessQuery.class);
    assignmentAuthority = mock(MemberAssignmentAuthority.class);
    authorization = mock(AuthorizationService.class);

    var controller = new WorkflowController();
    ReflectionTestUtils.setField(controller, "workflowService", workflowService);
    ReflectionTestUtils.setField(controller, "subjects", subjects);
    ReflectionTestUtils.setField(controller, "platformAccess", platformAccess);
    ReflectionTestUtils.setField(controller, "assignmentAuthority", assignmentAuthority);
    ReflectionTestUtils.setField(controller, "authorization", authorization);

    mvc = MockMvcBuilders.standaloneSetup(controller)
        .setMessageConverters(new MappingJackson2HttpMessageConverter())
        .build();
  }

  @Test
  void candidatesReadsRoleFromFrozenActiveWorkflowAndDoesNotLeakRoleIds() throws Exception {
    User member = user("u-emp", "emp1", "d1");
    Workflow active = activeWorkflow("wf-1", "d1", 2, 2, "DEPT_LEADER");
    when(workflowService.queryActiveById("wf-1", "d1")).thenReturn(active);
    when(subjects.subjectsInDomain("d1")).thenReturn(List.of(
        new MemberSubjectDirectory.Subject("u-emp", "emp1", "Employee", Set.of("r-emp")),
        new MemberSubjectDirectory.Subject("u-lead", "leader1", "Dept Leader", Set.of("r-lead")),
        new MemberSubjectDirectory.Subject("u-admin", "admin1", "Domain Admin", Set.of("r-admin"))));
    when(platformAccess.rolesInDomain("d1")).thenReturn(List.of(
        new MemberPlatformAccessQuery.RoleAccess("r-lead", "dept_leader", List.of(), false, false),
        new MemberPlatformAccessQuery.RoleAccess("r-admin", "admin", List.of(), true, true)));

    try (var system = mockStatic(SystemUtils.class)) {
      system.when(SystemUtils::getCurUser).thenReturn(member);
      // Supplying arbitrary roleCodes in body must be ignored; only the frozen step's role applies.
      mvc.perform(post("/workflow/candidates")
              .contentType(MediaType.APPLICATION_JSON)
              .content("""
                  {"workflowId":"wf-1","version":2,"stepNo":2,"roleCodes":["admin"]}"""))
          .andExpect(status().isOk())
          .andExpect(jsonPath("$.success").value(true))
          .andExpect(jsonPath("$.data.roleCode").value("DEPT_LEADER"))
          .andExpect(jsonPath("$.data.degraded").value(false))
          .andExpect(jsonPath("$.data.candidates.length()").value(1))
          .andExpect(jsonPath("$.data.candidates[0].id").value("u-lead"))
          .andExpect(jsonPath("$.data.candidates[0].loginCode").value("leader1"))
          .andExpect(jsonPath("$.data.candidates[0].displayName").value("Dept Leader"))
          .andExpect(jsonPath("$.data.candidates[0].roleIds").doesNotExist());
    }
  }

  @Test
  void candidatesRejectsMissingCoordsWrongVersionAndOtherDomainWorkflow() throws Exception {
    User member = user("u-emp", "emp1", "d1");
    when(workflowService.queryActiveById("wf-1", "d1"))
        .thenReturn(activeWorkflow("wf-1", "d1", 2, 2, "DEPT_LEADER"));
    when(workflowService.queryActiveById("wf-other", "d1")).thenReturn(null);

    try (var system = mockStatic(SystemUtils.class)) {
      system.when(SystemUtils::getCurUser).thenReturn(member);
      mvc.perform(post("/workflow/candidates")
              .contentType(MediaType.APPLICATION_JSON)
              .content("""
                  {"roleCodes":["admin"]}"""))
          .andExpect(status().isBadRequest());

      mvc.perform(post("/workflow/candidates")
              .contentType(MediaType.APPLICATION_JSON)
              .content("""
                  {"workflowId":"wf-1","version":1,"stepNo":2}"""))
          .andExpect(status().isNotFound());

      mvc.perform(post("/workflow/candidates")
              .contentType(MediaType.APPLICATION_JSON)
              .content("""
                  {"workflowId":"wf-other","version":1,"stepNo":1}"""))
          .andExpect(status().isNotFound());
    }
    verifyNoInteractions(subjects, platformAccess);
  }

  @Test
  void canAssignAlwaysUsesCurrentUserAndRejectsImpersonation() throws Exception {
    User member = user("u-emp", "emp1", "d1");
    when(subjects.subjectsInDomain("d1")).thenReturn(List.of(
        new MemberSubjectDirectory.Subject("u-emp", "emp1", "Employee", Set.of()),
        new MemberSubjectDirectory.Subject("u-lead", "leader1", "Leader", Set.of())));
    when(assignmentAuthority.canAssign("d1", "u-emp", "u-lead"))
        .thenReturn(MemberAssignmentAuthority.Decision.ALLOW);

    try (var system = mockStatic(SystemUtils.class)) {
      system.when(SystemUtils::getCurUser).thenReturn(member);
      mvc.perform(post("/workflow/can-assign")
              .contentType(MediaType.APPLICATION_JSON)
              .content("""
                  {"from":"other-user","to":"leader1"}"""))
          .andExpect(status().isForbidden());

      mvc.perform(post("/workflow/can-assign")
              .contentType(MediaType.APPLICATION_JSON)
              .content("""
                  {"to":"leader1"}"""))
          .andExpect(status().isOk())
          .andExpect(jsonPath("$.success").value(true))
          .andExpect(jsonPath("$.data.allowed").value(true));
    }
    verify(assignmentAuthority).canAssign("d1", "u-emp", "u-lead");
  }

  @Test
  void canReassignEvaluatesLiveAdministratorRoleForCurrentUserOnly() throws Exception {
    User adminUser = user("u-admin", "admin1", "d1");
    User member = user("u-emp", "emp1", "d1");
    var adminCtx = new AuthorizationService.SubjectContext(
        new AuthorizationService.VerifiedIdentity("d1", "u-admin", AuthorizationService.CredentialLimit.UNRESTRICTED),
        new RoleResolution(Set.of("r-admin"), Set.of("r-admin"), List.of(), Set.of(), Map.of(), true),
        Map.of(), Set.of(), Set.of());
    var memberCtx = new AuthorizationService.SubjectContext(
        new AuthorizationService.VerifiedIdentity("d1", "u-emp", AuthorizationService.CredentialLimit.UNRESTRICTED),
        new RoleResolution(Set.of("r-emp"), Set.of("r-emp"), List.of(), Set.of(), Map.of(), false),
        Map.of(), Set.of(), Set.of());
    when(authorization.resolveSubject(any())).thenAnswer(inv -> {
      AuthorizationService.VerifiedIdentity id = inv.getArgument(0);
      return "u-admin".equals(id.userId()) ? adminCtx : memberCtx;
    });

    try (var system = mockStatic(SystemUtils.class)) {
      system.when(SystemUtils::getCurUser).thenReturn(adminUser);
      mvc.perform(post("/workflow/can-reassign").contentType(MediaType.APPLICATION_JSON).content("{}"))
          .andExpect(status().isOk())
          .andExpect(jsonPath("$.data.allowed").value(true));

      system.when(SystemUtils::getCurUser).thenReturn(member);
      mvc.perform(post("/workflow/can-reassign").contentType(MediaType.APPLICATION_JSON).content("{}"))
          .andExpect(status().isOk())
          .andExpect(jsonPath("$.data.allowed").value(false));
    }
  }

  private static User user(String id, String loginCode, String domainId) {
    return new User() {
      @Override public String getId() { return id; }
      @Override public String getLoginCode() { return loginCode; }
      @Override public String getUserName() { return loginCode; }
      @Override public boolean isEnable() { return true; }
      @Override public String getDomainId() { return domainId; }
    };
  }

  private static Workflow activeWorkflow(
      String id, String domainId, int version, int stepNo, String roleCode) {
    WorkflowStep step = new WorkflowStep();
    step.setStepNo(stepNo);
    step.setRoleCode(roleCode);
    Workflow workflow = new Workflow();
    workflow.setId(id);
    workflow.setDomainId(domainId);
    workflow.setStatus(Workflow.STATUS_ACTIVE);
    workflow.setVersion(version);
    workflow.setSteps(List.of(step));
    return workflow;
  }
}
