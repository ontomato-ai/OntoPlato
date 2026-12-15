package io.ontomato.dataengine.service.authorization;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSON;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup.Admission;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import java.util.Map;
import org.junit.jupiter.api.Test;

class WorkflowStartAuthorizationTest {

  @Test
  void admitsByStartNodeStepGrantNotNodeOrderAndLocalizesRefusal() {
    var grants = mock(MemberCapabilityGrantLookup.class);
    var permissions = mock(UserPermissionSvc.class);
    var auth = new WorkflowStartAuthorization(grants, permissions);

    // startNode is node 2 (stepNo 2), not node 1.
    var definition = JSON.parseObject("""
        {
          "schema": "ontomato.workflow.v2",
          "startNode": "entry",
          "nodes": [
            {
              "id": "approve",
              "name": "Approve",
              "performer": "human",
              "capability": "action:a2",
              "authorization": { "roleCode": "approver", "scope": "all" }
            },
            {
              "id": "entry",
              "name": "Submit",
              "performer": "service",
              "capability": "action:a1",
              "authorization": { "roleCode": "submitter", "scope": "all" }
            }
          ],
          "transitions": [
            { "from": "entry", "to": "approve", "outcome": "completed", "priority": 0, "isDefault": true }
          ]
        }
        """);
    var wf = new Workflow();
    wf.setId("wf-order");
    wf.setName("Expense Claim");
    wf.setDomainId("d1");
    wf.setStatus(Workflow.STATUS_ACTIVE);
    wf.setVersion(3);
    wf.setCreatedBy("u-author");
    wf.setDefinition(definition);
    wf.setSteps(WorkflowDao.parseDefinitionSteps(definition));

    when(grants.stepAdmissions("u-member", "d1", "wf-order", 3)).thenReturn(Map.of(2, Admission.ALL));
    when(grants.stepAdmissions("u-author", "d1", "wf-order", 3)).thenReturn(Map.of(1, Admission.ALL));

    assertTrue(auth.decide("u-member", wf, "en").allowed());
    var refusedZh = auth.decide("u-author", wf, "zh-CN");
    assertFalse(refusedZh.allowed());
    assertEquals(WorkflowStartAuthorization.FORBIDDEN_CODE, refusedZh.code());
    assertTrue(refusedZh.reason().contains("Expense Claim"));
    assertTrue(refusedZh.reason().contains("submitter"));

    var refusedEn = auth.decide("u-author", wf, "en");
    assertFalse(refusedEn.allowed());
    assertTrue(refusedEn.reason().contains("Expense Claim"));
    assertTrue(refusedEn.reason().contains("submitter"));
  }

  @Test
  void skipsLeadingTimerNodeToFirstAuthorizingStep() {
    var grants = mock(MemberCapabilityGrantLookup.class);
    var permissions = mock(UserPermissionSvc.class);
    var auth = new WorkflowStartAuthorization(grants, permissions);

    var definition = JSON.parseObject("""
        {
          "schema": "ontomato.workflow.v2",
          "startNode": "delay",
          "nodes": [
            {
              "id": "delay",
              "name": "Wait",
              "performer": "service",
              "capability": "wait:timer",
              "wait": { "durationSeconds": 60 }
            },
            {
              "id": "run",
              "name": "Run",
              "performer": "service",
              "capability": "action:a1",
              "authorization": { "roleCode": "domain_member", "scope": "all" }
            }
          ],
          "transitions": [
            { "from": "delay", "to": "run", "outcome": "approved", "priority": 0, "isDefault": true }
          ]
        }
        """);
    var wf = new Workflow();
    wf.setId("wf-wait");
    wf.setName("Delayed Job");
    wf.setDomainId("d1");
    wf.setStatus(Workflow.STATUS_ACTIVE);
    wf.setVersion(1);
    wf.setDefinition(definition);
    wf.setSteps(WorkflowDao.parseDefinitionSteps(definition));

    when(grants.stepAdmissions("u-member", "d1", "wf-wait", 1)).thenReturn(Map.of(2, Admission.ALL));
    when(grants.stepAdmissions("u-denied", "d1", "wf-wait", 1)).thenReturn(Map.of());

    assertTrue(auth.allows("u-member", wf));
    var refused = auth.decide("u-denied", wf, "zh-CN");
    assertFalse(refused.allowed());
    assertTrue(refused.reason().contains("本域全员"));
  }

  @Test
  void ignoresRejectedWaitBranchChecksAllParallelEntriesRejectsInvalidStartAndCatchesMemberRefusal() {
    var grants = mock(MemberCapabilityGrantLookup.class);
    var permissions = mock(UserPermissionSvc.class);
    var auth = new WorkflowStartAuthorization(grants, permissions);

    var definition = JSON.parseObject("""
        {
          "schema": "ontomato.workflow.v2",
          "startNode": "delay",
          "nodes": [
            { "id": "delay", "name": "Wait", "performer": "service", "capability": "wait:timer", "wait": { "durationSeconds": 10 } },
            { "id": "dead", "name": "Dead", "performer": "service", "capability": "action:dead", "authorization": { "roleCode": "dead_role", "scope": "all" } },
            { "id": "branchA", "name": "Branch A", "performer": "service", "capability": "action:a", "authorization": { "roleCode": "role_a", "scope": "all" } },
            { "id": "branchB", "name": "Branch B", "performer": "service", "capability": "action:b", "authorization": { "roleCode": "role_b", "scope": "all" } }
          ],
          "transitions": [
            { "from": "delay", "to": "dead", "outcome": "rejected", "priority": 0, "isDefault": false },
            { "from": "delay", "to": "branchA", "outcome": "approved", "priority": 0, "isDefault": false },
            { "from": "delay", "to": "branchB", "outcome": "completed", "priority": 0, "isDefault": false }
          ]
        }
        """);
    var wf = new Workflow();
    wf.setId("wf-parallel");
    wf.setName("Parallel Wait");
    wf.setDomainId("d1");
    wf.setStatus(Workflow.STATUS_ACTIVE);
    wf.setVersion(1);
    wf.setDefinition(definition);
    wf.setSteps(WorkflowDao.parseDefinitionSteps(definition));

    when(grants.stepAdmissions("u-both", "d1", "wf-parallel", 1)).thenReturn(Map.of(3, Admission.ALL, 4, Admission.ALL));
    when(grants.stepAdmissions("u-only-a", "d1", "wf-parallel", 1)).thenReturn(Map.of(3, Admission.ALL));
    when(grants.stepAdmissions("u-disabled", "d1", "wf-parallel", 1)).thenThrow(GovernanceRefusals.memberNotInDomain());

    assertTrue(auth.allows("u-both", wf));
    var partialRefused = auth.decide("u-only-a", wf, "en");
    assertFalse(partialRefused.allowed());
    assertTrue(partialRefused.reason().contains("role_b"));

    var disabledRefused = auth.decide("u-disabled", wf, "en");
    assertFalse(disabledRefused.allowed());
    assertEquals(WorkflowStartAuthorization.FORBIDDEN_CODE, disabledRefused.code());

    // Invalid explicit startNode must deny instead of falling back to min stepNo.
    var brokenDef = JSON.parseObject("""
        {
          "schema": "ontomato.workflow.v2",
          "startNode": "nonexistent",
          "nodes": [
            { "id": "step1", "name": "S1", "performer": "service", "capability": "action:a", "authorization": { "roleCode": "role_a", "scope": "all" } }
          ],
          "transitions": []
        }
        """);
    var broken = new Workflow();
    broken.setId("wf-broken");
    broken.setName("Broken");
    broken.setDomainId("d1");
    broken.setStatus(Workflow.STATUS_ACTIVE);
    broken.setVersion(1);
    broken.setDefinition(brokenDef);
    broken.setSteps(WorkflowDao.parseDefinitionSteps(brokenDef));
    when(grants.stepAdmissions("u-both", "d1", "wf-broken", 1)).thenReturn(Map.of(1, Admission.ALL));
    assertFalse(auth.allows("u-both", broken));
  }
}
