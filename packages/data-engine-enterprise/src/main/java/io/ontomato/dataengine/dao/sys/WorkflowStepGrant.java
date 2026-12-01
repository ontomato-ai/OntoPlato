package io.ontomato.dataengine.dao.sys;

import io.ontomato.dataengine.bean.workflow.GrantScope;

/** The action and scope are an execution projection of the frozen workflow step. */
public record WorkflowStepGrant(
        String domainId, String workflowId, int activeVersion, int stepNo, String roleId,
        String actionId, GrantScope scope) {}
