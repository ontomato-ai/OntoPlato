package io.ontomato.dataengine.service.sys.impl;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.stream.Collectors;

import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrant;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrantDao;
import io.ontomato.dataengine.service.CapabilityGrantLookup;
import io.ontomato.dataengine.service.OrganizationScope;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import org.springframework.stereotype.Component;

@Component
public class MemberCapabilityGrantLookup implements CapabilityGrantLookup {
    private record RoleScope(String roleId, GrantScope scope) {}

    private final UserPermissionSvc permissions;
    private final WorkflowStepGrantDao stepGrants;
    private final OrganizationSvc organizations;

    public MemberCapabilityGrantLookup(UserPermissionSvc permissions, WorkflowStepGrantDao stepGrants,
            OrganizationSvc organizations) {
        this.permissions = permissions;
        this.stepGrants = stepGrants;
        this.organizations = organizations;
    }

    @Override
    public Map<Integer, Admission> stepAdmissions(String userId, String domainId, String workflowId, int version) {
        var rows = stepGrants.forActiveVersion(domainId, workflowId, version);
        if (rows.isEmpty()) return Map.of();
        var roleIds = permissions.getEffectiveRoleIds(userId, domainId);
        var byStep = rows.stream().map(WorkflowStepGrantDao.Entry::grant)
                .filter(grant -> roleIds.contains(grant.roleId()))
                .collect(Collectors.groupingBy(WorkflowStepGrant::stepNo,
                        Collectors.mapping(grant -> new RoleScope(grant.roleId(), grant.scope()), Collectors.toList())));
        var steps = new HashMap<Integer, Admission>();
        byStep.forEach((number, grants) -> steps.put(number, admissionFor(userId, domainId, grants)));
        return steps;
    }

    private Admission admissionFor(String userId, String domainId, List<RoleScope> effective) {
        var matches = new ArrayList<Match>();
        for (var grant : effective) {
            GrantScope scope = grant.scope();
            if (scope.kind() == GrantScope.Kind.all) return Admission.ALL;
            List<String> values = switch (scope.kind()) {
                case initiated_by_self, assigned_to_self -> List.of(userId);
                case self_organization, self_subtree, self_descendants -> organizations.codesFromRoots(
                        permissions.getRoleOrganizationRoots(userId, domainId, grant.roleId()),
                        OrganizationScope.valueOf(scope.kind().name().toUpperCase(Locale.ROOT)), domainId);
                default -> throw new IllegalStateException("Unexpected scope: " + scope.kind());
            };
            if (!values.isEmpty()) matches.add(new Match(scope.className(), scope.field(), values));
        }
        return new Admission(false, List.copyOf(matches));
    }
}
