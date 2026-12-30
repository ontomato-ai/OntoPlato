package io.ontomato.dataengine.controller;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSON;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.service.PraxisServiceAuthentication;
import io.ontomato.dataengine.service.WorkflowService;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.ObjectPermissionService;
import io.ontomato.dataengine.service.authorization.WorkflowStartAuthorization;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class PraxisWorkflowControllerTest {
  private WorkflowService workflowService;
  private MemberSubjectDirectory subjects;
  private SysRoleDao roleDao;
  private ObjectPermissionService objectPermissions;
  private WorkflowStartAuthorization workflowStart;
  private MockMvc mvc;

  @BeforeEach
  void setUp() {
    workflowService = mock(WorkflowService.class);
    subjects = mock(MemberSubjectDirectory.class);
    roleDao = mock(SysRoleDao.class);
    objectPermissions = mock(ObjectPermissionService.class);
    workflowStart = mock(WorkflowStartAuthorization.class);
    var controller = new PraxisWorkflowController(
        new PraxisServiceAuthentication("praxis-secret"),
        workflowService,
        subjects,
        roleDao,
        objectPermissions,
        workflowStart);
    mvc = MockMvcBuilders.standaloneSetup(controller)
        .setMessageConverters(new MappingJackson2HttpMessageConverter())
        .build();
  }

  @Test
  void requiresServiceTokenAndRejectsUnknownFields() throws Exception {
    mvc.perform(post(PraxisWorkflowController.STEP_CANDIDATES_PATH)
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"stepNo":2}"""))
        .andExpect(status().isForbidden());
    mvc.perform(post(PraxisWorkflowController.STEP_CANDIDATES_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"stepNo":2,"roleCode":"admin"}"""))
        .andExpect(status().isBadRequest());
    mvc.perform(post(PraxisWorkflowController.CAN_START_PATH)
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"userId":"u1"}"""))
        .andExpect(status().isForbidden());
    verifyNoInteractions(workflowService, subjects, roleDao, objectPermissions, workflowStart);
  }

  @Test
  void resolvesPrincipalRoleDomainMemberAndAnyCandidatesThroughOneEndpoint() throws Exception {
    Workflow active = activeV2Workflow();
    when(workflowService.queryActiveById("wf-1", "d1")).thenReturn(active);
    when(subjects.activeMemberIdentitiesInDomain("d1")).thenReturn(List.of(
        new MemberSubjectDirectory.MemberIdentity("u-emp", "emp1", "Employee One"),
        new MemberSubjectDirectory.MemberIdentity("u-lead", "leader1", "Dept Leader"),
        new MemberSubjectDirectory.MemberIdentity("u-owner", "owner1", "Feedback Owner")));
    when(roleDao.queryList(any())).thenReturn(List.of(
        role("r-member", "d1", DomainMemberPolicy.ROLE_NAME, DomainMemberPolicy.ROLE_TYPE),
        role("r-lead", "d1", "dept_leader", 0)));
    when(objectPermissions.effectiveUsersByRole("d1", Set.of("r-member")))
        .thenReturn(Map.of("r-member", Set.of("u-emp", "u-lead", "u-owner")));
    when(objectPermissions.effectiveUsersByRole("d1", Set.of("r-lead")))
        .thenReturn(Map.of("r-lead", Set.of("u-lead")));

    // Step 1: eligible kind=role with domain_member matches all members via raw roleName.
    mvc.perform(post(PraxisWorkflowController.STEP_CANDIDATES_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"nodeId":"submit"}"""))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.eligibleKind").value("role"))
        .andExpect(jsonPath("$.roleCode").value("domain_member"))
        .andExpect(jsonPath("$.degraded").value(false))
        .andExpect(jsonPath("$.candidates.length()").value(3))
        .andExpect(jsonPath("$.candidates[0].roleIds").doesNotExist());

    // Step 2: eligible kind=principal resolves the frozen principal without caller directory permissions.
    mvc.perform(post(PraxisWorkflowController.STEP_CANDIDATES_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"stepNo":2}"""))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.eligibleKind").value("principal"))
        .andExpect(jsonPath("$.principal").value("owner1"))
        .andExpect(jsonPath("$.candidates.length()").value(1))
        .andExpect(jsonPath("$.candidates[0].id").value("u-owner"))
        .andExpect(jsonPath("$.candidates[0].loginCode").value("owner1"));

    // Step 3: eligible kind=role matches business role case-insensitively.
    mvc.perform(post(PraxisWorkflowController.STEP_CANDIDATES_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"stepNo":3}"""))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.eligibleKind").value("role"))
        .andExpect(jsonPath("$.roleCode").value("DEPT_LEADER"))
        .andExpect(jsonPath("$.candidates.length()").value(1))
        .andExpect(jsonPath("$.candidates[0].id").value("u-lead"));

    // Step 4: eligible kind=any returns all active domain members.
    mvc.perform(post(PraxisWorkflowController.STEP_CANDIDATES_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"nodeId":"close"}"""))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.eligibleKind").value("any"))
        .andExpect(jsonPath("$.candidates.length()").value(3));
  }

  @Test
  void canStartDelegatesToSingleWorkflowStartAuthorizationAndReturnsLocalizedReason() throws Exception {
    Workflow active = activeV2Workflow();
    when(workflowService.queryActiveById("wf-1", "d1")).thenReturn(active);
    when(workflowStart.decide("u-emp", active, "zh-CN")).thenReturn(WorkflowStartAuthorization.Decision.ALLOWED);
    when(workflowStart.decide("u-out", active, "zh-CN")).thenReturn(
        WorkflowStartAuthorization.Decision.denied(
            WorkflowStartAuthorization.FORBIDDEN_CODE,
            "你没有发起流程「Feedback」的权限，需要起始步骤角色「dept_leader」。"));

    mvc.perform(post(PraxisWorkflowController.CAN_START_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .header("Accept-Language", "zh-CN")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"userId":"u-emp"}"""))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.allowed").value(true));

    mvc.perform(post(PraxisWorkflowController.CAN_START_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .header("Accept-Language", "zh-CN")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"userId":"u-out"}"""))
        .andExpect(status().isForbidden())
        .andExpect(jsonPath("$.allowed").value(false))
        .andExpect(jsonPath("$.error.code").value("WORKFLOW_START_FORBIDDEN"))
        .andExpect(jsonPath("$.error.message").value("你没有发起流程「Feedback」的权限，需要起始步骤角色「dept_leader」。"));

    // OwnerRefusal (e.g. disabled/non-member) maps to HTTP 403 rather than HTTP 200.
    when(workflowStart.decide("u-disabled", active, "zh-CN")).thenThrow(GovernanceRefusals.memberNotInDomain());
    mvc.perform(post(PraxisWorkflowController.CAN_START_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .header("Accept-Language", "zh-CN")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"userId":"u-disabled"}"""))
        .andExpect(status().isForbidden())
        .andExpect(jsonPath("$.allowed").value(false));
  }

  @Test
  void principalPrefersExactIdAndRoleDoesNotMergeCaseDistinctRoles() throws Exception {
    var def = JSON.parseObject("""
        {
          "schema": "ontomato.workflow.v2",
          "startNode": "pick",
          "nodes": [
            {
              "id": "pick",
              "name": "Pick",
              "performer": "human",
              "capability": "action:a1",
              "actor": { "eligible": { "kind": "principal", "id": "owner1" } },
              "authorization": { "roleCode": "domain_member", "scope": "all" }
            },
            {
              "id": "exact-role",
              "name": "Exact Role",
              "performer": "human",
              "capability": "action:a2",
              "actor": { "eligible": { "kind": "role", "roleCode": "Finance" } },
              "authorization": { "roleCode": "Finance", "scope": "all" }
            },
            {
              "id": "ambiguous-role",
              "name": "Ambiguous Role",
              "performer": "human",
              "capability": "action:a3",
              "actor": { "eligible": { "kind": "role", "roleCode": "finance" } },
              "authorization": { "roleCode": "finance", "scope": "all" }
            }
          ],
          "transitions": []
        }
        """);
    var wf = new Workflow();
    wf.setId("wf-disambig");
    wf.setName("Disambiguate");
    wf.setDomainId("d1");
    wf.setStatus(Workflow.STATUS_ACTIVE);
    wf.setVersion(1);
    wf.setDefinition(def);
    wf.setSteps(WorkflowDao.parseDefinitionSteps(def));
    when(workflowService.queryActiveById("wf-disambig", "d1")).thenReturn(wf);
    when(subjects.activeMemberIdentitiesInDomain("d1")).thenReturn(List.of(
        new MemberSubjectDirectory.MemberIdentity("u-other", "owner1", "Login Collision"),
        new MemberSubjectDirectory.MemberIdentity("owner1", "real_owner", "Exact Id User")));
    when(roleDao.queryList(any())).thenReturn(List.of(
        role("r-fin-title", "d1", "Finance", 0),
        role("r-fin-upper", "d1", "FINANCE", 0)));
    when(objectPermissions.effectiveUsersByRole("d1", Set.of("r-fin-title")))
        .thenReturn(Map.of("r-fin-title", Set.of("owner1")));

    // Exact id "owner1" wins over another member whose loginCode happens to be "owner1".
    mvc.perform(post(PraxisWorkflowController.STEP_CANDIDATES_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-disambig","version":1,"nodeId":"pick"}"""))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.candidates.length()").value(1))
        .andExpect(jsonPath("$.candidates[0].id").value("owner1"))
        .andExpect(jsonPath("$.candidates[0].loginCode").value("real_owner"));

    // Exact role "Finance" matches only r-fin-title, never merging FINANCE.
    mvc.perform(post(PraxisWorkflowController.STEP_CANDIDATES_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-disambig","version":1,"nodeId":"exact-role"}"""))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.candidates.length()").value(1))
        .andExpect(jsonPath("$.candidates[0].id").value("owner1"));

    // Lowercase "finance" is ambiguous across distinct Finance and FINANCE roles -> returns none.
    mvc.perform(post(PraxisWorkflowController.STEP_CANDIDATES_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-disambig","version":1,"nodeId":"ambiguous-role"}"""))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.candidates.length()").value(0));
  }

  @Test
  void emptyDirectoryDegradesWithoutResolvingRoles() throws Exception {
    when(workflowService.queryActiveById("wf-1", "d1")).thenReturn(activeV2Workflow());
    when(subjects.activeMemberIdentitiesInDomain("d1")).thenReturn(List.of());

    mvc.perform(post(PraxisWorkflowController.STEP_CANDIDATES_PATH)
            .header(PraxisServiceAuthentication.HEADER, "praxis-secret")
            .contentType(MediaType.APPLICATION_JSON)
            .content("""
                {"domainId":"d1","workflowId":"wf-1","version":2,"nodeId":"submit"}"""))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.degraded").value(true))
        .andExpect(jsonPath("$.candidates.length()").value(0));

    verifyNoInteractions(roleDao, objectPermissions);
  }

  private static Workflow activeV2Workflow() {
    var def = JSON.parseObject("""
        {
          "schema": "ontomato.workflow.v2",
          "startNode": "submit",
          "nodes": [
            {
              "id": "submit",
              "name": "Submit",
              "performer": "human",
              "capability": "action:a1",
              "actor": { "eligible": { "kind": "role", "roleCode": "domain_member" } },
              "authorization": { "roleCode": "domain_member", "scope": "all" }
            },
            {
              "id": "triage",
              "name": "Triage",
              "performer": "human",
              "capability": "action:a2",
              "actor": { "eligible": { "kind": "principal", "id": "owner1" } },
              "authorization": { "roleCode": "domain_member", "scope": "all" }
            },
            {
              "id": "approve",
              "name": "Approve",
              "performer": "human",
              "capability": "action:a3",
              "actor": { "eligible": { "kind": "role", "roleCode": "DEPT_LEADER" } },
              "authorization": { "roleCode": "DEPT_LEADER", "scope": "all" }
            },
            {
              "id": "close",
              "name": "Close",
              "performer": "human",
              "capability": "action:a4",
              "actor": { "eligible": { "kind": "any" } },
              "authorization": { "roleCode": "domain_member", "scope": "all" }
            }
          ],
          "transitions": []
        }
        """);
    var wf = new Workflow();
    wf.setId("wf-1");
    wf.setName("Feedback");
    wf.setDomainId("d1");
    wf.setStatus(Workflow.STATUS_ACTIVE);
    wf.setVersion(2);
    wf.setDefinition(def);
    wf.setSteps(WorkflowDao.parseDefinitionSteps(def));
    return wf;
  }

  private static SysRole role(String id, String domainId, String roleName, int roleType) {
    var role = new SysRole();
    role.setId(id);
    role.setDomainId(domainId);
    role.setRoleName(roleName);
    role.setRoleType(roleType);
    return role;
  }
}
