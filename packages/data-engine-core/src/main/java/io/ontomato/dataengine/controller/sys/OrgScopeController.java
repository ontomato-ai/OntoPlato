package io.ontomato.dataengine.controller.sys;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.sys.SysOrgMembership;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantQuery;
import io.ontomato.dataengine.service.sys.impl.MemberPlatformAccessQuery;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.service.sys.bean.OrganizationSnapshot;
import io.ontomato.dataengine.util.SystemUtils;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

/**
 * Read-only view of the caller's own organization subtree: the units below the caller's
 * memberships, the subjects in those units with their effective roles, and what those roles can
 * actually run. It exists so an operator can decide whether an absent capability can be assembled
 * into a temporary workflow, without gaining the domain administrator's organization APIs.
 */
@Slf4j
@RestController
@io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned
@RequestMapping("/org-scope")
@RequiredArgsConstructor
public class OrgScopeController {

    private final OrganizationSvc organizationSvc;
    private final MemberSubjectDirectory subjects;
    private final RoleSvc roleSvc;
    private final MemberCapabilityGrantQuery grants;
    private final MemberPlatformAccessQuery platformAccess;
    private final ActionDao actionDao;

    @PostMapping("/graph")
    public R<JSONObject> graph() {
        User user = SystemUtils.getCurUser();
        String domainId = user.getDomainId();
        OrganizationSnapshot snapshot = organizationSvc.getSnapshot(domainId);

        Map<String, List<String>> children = new HashMap<>();
        for (SysOrgUnit unit : snapshot.units()) {
            String parent = unit.getParentId();
            if (parent != null && !parent.isBlank())
                children.computeIfAbsent(parent, ignored -> new ArrayList<>()).add(unit.getId());
        }
        Set<String> roots = snapshot.memberships().stream()
                .filter(m -> user.getId().equals(m.getUserId()))
                .map(SysOrgMembership::getOrgId)
                .collect(Collectors.toCollection(LinkedHashSet::new));
        Set<String> scope = new LinkedHashSet<>(roots);
        Deque<String> queue = new ArrayDeque<>(roots);
        while (!queue.isEmpty())
            for (String child : children.getOrDefault(queue.poll(), List.of()))
                if (scope.add(child)) queue.add(child);

        JSONArray units = new JSONArray();
        for (SysOrgUnit unit : snapshot.units()) {
            if (!scope.contains(unit.getId())) continue;
            JSONObject item = new JSONObject();
            item.put("id", unit.getId());
            item.put("code", unit.getCode());
            item.put("name", unit.getName());
            item.put("parentId", unit.getParentId());
            item.put("root", roots.contains(unit.getId()));
            units.add(item);
        }

        Map<String, Set<String>> unitsByUser = new LinkedHashMap<>();
        for (SysOrgMembership membership : snapshot.memberships()) {
            if (!scope.contains(membership.getOrgId())) continue;
            unitsByUser.computeIfAbsent(membership.getUserId(), ignored -> new LinkedHashSet<>())
                    .add(membership.getOrgId());
        }
        Map<String, MemberSubjectDirectory.Subject> subjectById = subjects.subjectsInDomain(domainId).stream()
                .collect(Collectors.toMap(MemberSubjectDirectory.Subject::id, value -> value, (left, right) -> left));
        Map<String, SysRole> roleById = new LinkedHashMap<>();
        Page<SysRole> allRoles = roleSvc.getRolePage(1, 10_000, null, domainId);
        if (allRoles != null && allRoles.getData() != null)
            for (SysRole role : allRoles.getData()) roleById.put(role.getId(), role);
        Map<String, List<SysRole>> rolesByUser = roleSvc.getUserRoles(unitsByUser.keySet(), domainId);

        JSONArray members = new JSONArray();
        Set<String> roleIds = new LinkedHashSet<>();
        for (String memberId : unitsByUser.keySet()) {
            MemberSubjectDirectory.Subject subject = subjectById.get(memberId);
            List<SysRole> direct = rolesByUser.getOrDefault(memberId, List.of());
            Set<String> effective = subject == null || subject.roleIds() == null
                    ? direct.stream().map(SysRole::getId).collect(Collectors.toCollection(LinkedHashSet::new))
                    : new LinkedHashSet<>(subject.roleIds());
            JSONArray memberRoleIds = new JSONArray();
            JSONArray memberRoleNames = new JSONArray();
            for (String roleId : effective) {
                roleIds.add(roleId);
                memberRoleIds.add(roleId);
                SysRole role = roleById.get(roleId);
                memberRoleNames.add(role == null ? null : DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName()));
            }
            JSONObject item = new JSONObject();
            item.put("id", memberId);
            item.put("loginCode", subject == null ? null : subject.loginCode());
            item.put("displayName", subject == null ? null : subject.displayName());
            item.put("unitIds", JSONArray.from(unitsByUser.get(memberId)));
            item.put("roleIds", memberRoleIds);
            item.put("roleNames", memberRoleNames);
            members.add(item);
        }

        Map<String, MemberPlatformAccessQuery.RoleAccess> accessByRole = platformAccess.rolesInDomain(domainId).stream()
                .filter(role -> roleIds.contains(role.roleId()))
                .collect(Collectors.toMap(MemberPlatformAccessQuery.RoleAccess::roleId, value -> value, (left, right) -> left));
        Map<String, List<MemberCapabilityGrantQuery.Grant>> grantsByRole = grants.grantsInDomain(domainId).stream()
                .filter(grant -> grant.inForce() && roleIds.contains(grant.roleId()))
                .collect(Collectors.groupingBy(MemberCapabilityGrantQuery.Grant::roleId, LinkedHashMap::new, Collectors.toList()));
        Map<String, JSONObject> actionCache = new HashMap<>();

        JSONArray roles = new JSONArray();
        for (String roleId : roleIds) {
            MemberPlatformAccessQuery.RoleAccess access = accessByRole.get(roleId);
            JSONObject item = new JSONObject();
            item.put("roleId", roleId);
            item.put("roleCode", access == null ? null : access.roleCode());
            SysRole role = roleById.get(roleId);
            item.put("roleName", role == null ? null : DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName()));
            item.put("roleType", roleById.containsKey(roleId) ? roleById.get(roleId).getRoleType() : null);
            item.put("managementRole", access != null && access.managementRole());
            item.put("managementOperations", access == null ? new JSONArray() : JSONArray.from(access.managementOperations()));
            item.put("canCreateWorkflow", access != null && access.canCreateWorkflow());
            JSONArray capabilities = new JSONArray();
            for (MemberCapabilityGrantQuery.Grant grant : grantsByRole.getOrDefault(roleId, List.of())) {
                JSONObject capability = new JSONObject();
                capability.put("kind", grant.capabilityKind());
                capability.put("id", grant.capabilityId());
                capability.put("workflowId", grant.workflowId());
                capability.put("stepNo", grant.stepNo());
                capability.put("scope", grant.scope());
                capability.putAll(actionInfo(grant.capabilityId(), actionCache));
                capabilities.add(capability);
            }
            item.put("capabilities", capabilities);
            roles.add(item);
        }

        JSONObject data = new JSONObject();
        JSONObject current = new JSONObject();
        current.put("id", user.getId());
        current.put("loginCode", user.getLoginCode());
        data.put("user", current);
        data.put("caseClass", "workflow_case");
        data.put("caseApi", "/runs/:id/case");
        data.put("roots", JSONArray.from(roots));
        data.put("units", units);
        data.put("members", members);
        data.put("roles", roles);
        return R.ok(data);
    }

    /** Action names and object classes, so a role's capability is readable without an admin lookup. */
    private JSONObject actionInfo(String id, Map<String, JSONObject> cache) {
        return cache.computeIfAbsent(id, key -> {
            JSONObject info = new JSONObject();
            info.put("id", key);
            try {
                Object[] row = actionDao.queryById(key);
                if (row != null && row.length > 0 && row[0] instanceof Action action) {
                    info.put("name", action.getName());
                    if (action.getFunction() != null && action.getFunction().getReturnDef() != null)
                        info.put("classNames", action.getFunction().getReturnDef().getClassNames());
                }
            } catch (Exception error) {
                log.warn("org-scope action lookup failed: {}", key, error);
            }
            return info;
        });
    }
}
