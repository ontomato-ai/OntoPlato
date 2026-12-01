package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrant;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrantDao;
import io.ontomato.dataengine.service.WorkflowGrantSink;
import org.springframework.stereotype.Component;

@Component
public class MemberWorkflowGrantSink implements WorkflowGrantSink {
    private final SysRoleDao roleDao;
    private final WorkflowStepGrantDao stepGrants;

    public MemberWorkflowGrantSink(SysRoleDao roleDao, WorkflowStepGrantDao stepGrants) {
        this.roleDao = roleDao;
        this.stepGrants = stepGrants;
    }

    @Override
    public void grant(String domainId, String workflowId, String roleCode, String capabilityKind,
            String capabilityId, int workflowVersion, Integer stepNo, GrantScope scope) {
        if (roleCode == null || roleCode.isBlank()) {
            throw new IllegalArgumentException("A workflow step must name a role");
        }
        SysRole role = roleDao.queryList(CSysRole.builder().domainIdEqual(domainId).roleNameEqual(roleCode).build())
                .stream().filter(candidate -> domainId.equals(candidate.getDomainId())).findFirst()
                .orElseThrow(() -> new IllegalArgumentException(
                        "The workflow names a role that does not exist in this domain: " + roleCode));

        stepGrants.insert(new WorkflowStepGrant(domainId, workflowId, workflowVersion, stepNo,
                role.getId(), capabilityId, scope));
    }

    @Override
    public void revokeActivatedBy(String domainId, String workflowId, int workflowVersion) {
        stepGrants.revokeVersion(domainId, workflowId, workflowVersion);
    }

    @Override
    public void revokeWorkflow(String domainId, String workflowId) {
        stepGrants.revokeWorkflow(domainId, workflowId);
    }
}
