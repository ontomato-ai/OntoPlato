package io.ontomato.dataengine.service.sys.panel;

import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.applyDraftOrSubmitted;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.changedIds;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.describe;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.field;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.fieldError;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.nonBlank;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.option;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.optionList;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.panelOption;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.putText;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.record;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.recordQuery;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.ref;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.selectControl;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.stringList;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.textControl;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.textField;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.validationMessage;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.dao.sys.CSysDomainMembership;
import io.ontomato.dataengine.dao.sys.CSysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.CSysDataPermission;
import io.ontomato.dataengine.dao.sys.CSysPost;
import io.ontomato.dataengine.dao.sys.CSysRole;
import io.ontomato.dataengine.dao.sys.CSysRolePostRlt;
import io.ontomato.dataengine.dao.sys.CSysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrantDao;
import io.ontomato.dataengine.dao.sys.SysDataPermission;
import io.ontomato.dataengine.dao.sys.SysDataPermissionDao;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRltDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrantDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.OntologyModelService;
import io.ontomato.dataengine.service.PanelFormFields;
import io.ontomato.dataengine.service.authorization.AuthorizationWildcards;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.ObjectPermissionService;
import io.ontomato.dataengine.service.authorization.ObjectPermissionVocabulary;
import io.ontomato.dataengine.service.authorization.PolicyTypeLabels;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyAttribution;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.SubjectAttribution;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.RowPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.BooleanSupplier;
import java.util.stream.Collectors;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

/** Panel owner for {@code platform:Role}. */
@Service
@RequiredArgsConstructor
public class RoleGovernancePanelSvc {
    private static final String ROLE_TYPE = "platform:Role";
    private static final String USER_TYPE = "platform:User";
    private static final String POLICY_TYPE = "platform:PermissionPolicy";
    private static final String WORKFLOW_TYPE = "platform:Workflow";

    static final String CATEGORY_ENTRY = "entry";
    static final String CATEGORY_SYSTEM_INTERFACE = "systemInterface";
    static final String CATEGORY_OBJECT = "object";
    static final String CATEGORY_BUSINESS_DATA = "businessData";
    static final String CATEGORY_WORKFLOW_STEP = "workflowStep";
    static final List<String> ACCESS_CATEGORIES = List.of(
            CATEGORY_ENTRY, CATEGORY_SYSTEM_INTERFACE, CATEGORY_OBJECT,
            CATEGORY_BUSINESS_DATA, CATEGORY_WORKFLOW_STEP);

    private final RoleSvc roleSvc;
    private final SysRoleDao roleDao;
    private final SysRoleUserRltDao roleUserDao;
    private final SysRolePostRltDao rolePostDao;
    private final SysOrgRoleGrantDao orgRoleGrantDao;
    private final SysDomainMembershipDao membershipDao;
    private final SysUserDao userDao;
    private final SysPostDao postDao;
    private final TransactionTemplate transactions;
    private final AuthorizationPolicies authorizationPolicies;
    private final WorkflowStepGrantDao workflowStepGrantDao;
    private final WorkflowDao workflowDao;
    private final JdbcAuthorizationStore authorizationStore;
    private final SysDataPermissionDao dataPermissionDao;
    private final PermissionPolicyObjectForm objectForm;
    private final AdminService adminService;
    private final ObjectPermissionService objectPermissionService;

    public JSONObject options(String domainId, GovernancePanelCopy copy) {
        List<SysRole> roles = domainRoles(domainId);
        JSONArray opts = new JSONArray();
        for (SysRole role : roles) {
            boolean reserved = DomainMemberPolicy.isReservedRole(role);
            opts.add(panelOption(role.getId(), role.getId(),
                    DomainMemberPolicy.displayName(reserved, role.getRoleName(), copy),
                    nonBlank(DomainMemberPolicy.roleDescription(reserved, role.getRoleDesc(), copy)), null));
        }
        return optionList(opts, opts.size());
    }

    public JSONObject resolve(String domainId, Collection<?> values, GovernancePanelCopy copy) {
        Set<String> ids = new LinkedHashSet<>();
        if (values != null) {
            for (Object value : values) {
                if (value instanceof String s && !s.isBlank()) ids.add(s.trim());
            }
        }
        if (ids.isEmpty()) return optionList(new JSONArray(), 0);
        Map<String, SysRole> byId = roleDao.getByIds(ids).stream()
                .filter(role -> Objects.equals(domainId, role.getDomainId()))
                .collect(Collectors.toMap(SysRole::getId, r -> r));
        JSONArray opts = new JSONArray();
        for (String id : ids) {
            SysRole role = byId.get(id);
            if (role != null) {
                boolean reserved = DomainMemberPolicy.isReservedRole(role);
                opts.add(panelOption(role.getId(), role.getId(),
                        DomainMemberPolicy.displayName(reserved, role.getRoleName(), copy),
                        nonBlank(DomainMemberPolicy.roleDescription(reserved, role.getRoleDesc(), copy)), null));
            }
        }
        return optionList(opts, opts.size());
    }

    public long count(String domainId) {
        return roleDao.countInDomain(domainId);
    }

    public record QueryWithDeleteReasons(JSONObject value, Map<String, String> deleteReasons) {}

    private record QueryPage(JSONObject value, List<SysRole> data, Map<String, Long> userCounts) {}

    public JSONObject query(String domainId, String search, int pageNum, int pageSize, GovernancePanelCopy copy) {
        return queryPage(domainId, search, pageNum, pageSize, copy).value();
    }

    public QueryWithDeleteReasons queryWithDeleteReasons(String domainId, String search, int pageNum, int pageSize,
            GovernancePanelCopy copy) {
        QueryPage result = queryPage(domainId, search, pageNum, pageSize, copy);
        Set<String> roleIds = result.data().stream().map(SysRole::getId).collect(Collectors.toCollection(LinkedHashSet::new));
        Set<String> grantedRoles = orgGrantedRoles(domainId, roleIds);
        Map<String, String> reasons = new LinkedHashMap<>();
        for (SysRole role : result.data()) {
            String id = role.getId();
            reasons.put(id, deleteReason(role, () -> result.userCounts().containsKey(id), () -> grantedRoles.contains(id), copy));
        }
        return new QueryWithDeleteReasons(result.value(), reasons);
    }

    private QueryPage queryPage(String domainId, String search, int pageNum, int pageSize, GovernancePanelCopy copy) {
        int safePage = Math.max(1, pageNum);
        int safeSize = Math.max(1, Math.min(100, pageSize));
        Page<SysRole> page = roleSvc.getRolePage(safePage, safeSize, nonBlank(search), domainId);
        List<SysRole> data = page.getData();
        Set<String> roleIds = data.stream().map(SysRole::getId).collect(Collectors.toCollection(LinkedHashSet::new));

        Map<String, Long> userCounts = roleIds.isEmpty() ? Map.of() : roleUserDao
                .queryList(CSysRoleUserRlt.builder().roleIds(roleIds).build()).stream()
                .collect(Collectors.groupingBy(SysRoleUserRlt::getRoleId, Collectors.counting()));
        Integer activeMemberCount = data.stream().anyMatch(DomainMemberPolicy::isReservedRole)
                ? domainUsers(domainId).size() : null;
        Map<String, Long> policyCounts = roleIds.isEmpty() ? Map.of() : rolePostDao
                .queryList(CSysRolePostRlt.builder().roleIds(roleIds).build()).stream()
                .collect(Collectors.groupingBy(SysRolePostRlt::getRoleId, Collectors.counting()));

        Map<String, String> labels = fieldLabels(copy, false);
        JSONArray rows = new JSONArray();
        for (SysRole role : data) {
            int count = DomainMemberPolicy.isReservedRole(role) && activeMemberCount != null
                    ? activeMemberCount
                    : userCounts.getOrDefault(role.getId(), 0L).intValue();
            rows.add(toRecord(
                    role,
                    count,
                    policyCounts.getOrDefault(role.getId(), 0L).intValue(),
                    null, null, null, labels, copy));
        }
        return new QueryPage(recordQuery(rows, page.getTotalRows()), data, userCounts);
    }

    public JSONObject record(String domainId, String roleId, GovernancePanelCopy copy) {
        SysRole role = requireRole(domainId, roleId, copy);
        List<SysRoleUserRlt> userRlts = roleSvc.getRoleUsers(roleId, domainId);
        Set<String> userIds = userRlts.stream().map(SysRoleUserRlt::getUserId).collect(Collectors.toCollection(LinkedHashSet::new));
        Map<String, SysUser> usersById = userIds.isEmpty() ? Map.of() : userDao.getByIds(userIds).stream()
                .collect(Collectors.toMap(SysUser::getId, u -> u));
        JSONArray memberRefs = new JSONArray();
        for (String uid : userIds) {
            SysUser user = usersById.get(uid);
            if (user != null) {
                String label = nonBlank(user.getUserName()) != null ? user.getUserName() : user.getLoginCode();
                memberRefs.add(ref(USER_TYPE, user.getId(), label));
            }
        }

        List<SysRolePostRlt> postRlts = roleSvc.getRolePosts(roleId, domainId);
        Set<String> postIds = postRlts.stream().map(SysRolePostRlt::getPostId).collect(Collectors.toCollection(LinkedHashSet::new));
        Map<String, SysPost> postsById = postIds.isEmpty() ? Map.of() : postDao.getByIds(postIds).stream()
                .filter(p -> Objects.equals(domainId, p.getDomainId()))
                .collect(Collectors.toMap(SysPost::getId, p -> p));
        Set<String> reservedPolicyIds = reservedPolicyIds(domainId);
        JSONArray policyRefs = new JSONArray();
        for (String pid : postIds) {
            SysPost post = postsById.get(pid);
            if (post != null) {
                policyRefs.add(ref(POLICY_TYPE, post.getId(),
                        DomainMemberPolicy.displayName(reservedPolicyIds.contains(post.getId()), post.getPostName(), copy)));
            }
        }

        int orgGrantCount = orgRoleGrantDao.queryList(CSysOrgRoleGrant.builder()
                .domainIdEqual(domainId).roleIdEqual(roleId).build()).size();

        return toRecord(
                role,
                memberRefs.size(),
                policyRefs.size(),
                memberRefs,
                policyRefs,
                orgGrantCount,
                fieldLabels(copy, true),
                copy);
    }

    /** Members currently assigned to the role; the reserved domain-member role contains every active domain member. */
    public JSONArray members(String domainId, String roleId, GovernancePanelCopy copy) {
        SysRole role = requireRole(domainId, roleId, copy);
        List<SysUser> members;
        if (DomainMemberPolicy.isReservedRole(role)) {
            members = domainUsers(domainId);
        } else {
            Set<String> ids = roleSvc.getRoleUsers(roleId, domainId).stream()
                    .map(SysRoleUserRlt::getUserId)
                    .collect(Collectors.toCollection(LinkedHashSet::new));
            Map<String, SysUser> byId = ids.isEmpty() ? Map.of() : userDao.getByIds(ids).stream()
                    .collect(Collectors.toMap(SysUser::getId, user -> user));
            members = ids.stream().map(byId::get).toList();
        }
        Set<String> userIds = members.stream().map(SysUser::getId).collect(Collectors.toCollection(LinkedHashSet::new));
        Map<String, List<SysRole>> rolesByUser = userIds.isEmpty() ? Map.of() : roleSvc.getUserRoles(userIds, domainId);
        Map<String, String> labels = new LinkedHashMap<>();
        labels.put("loginCode", copy.get("user.field.loginCode"));
        labels.put("userName", copy.get("user.field.userName"));
        labels.put("otherRoles", copy.get("role.field.otherRoles"));
        JSONArray rows = new JSONArray();
        for (SysUser user : members) {
            JSONArray otherRoles = new JSONArray();
            for (SysRole assigned : rolesByUser.getOrDefault(user.getId(), List.of())) {
                if (!Objects.equals(assigned.getId(), roleId)) {
                    otherRoles.add(ref(ROLE_TYPE, assigned.getId(), DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(assigned), assigned.getRoleName(), copy)));
                }
            }
            String label = nonBlank(user.getUserName()) == null ? user.getLoginCode() : user.getUserName();
            JSONObject fields = new JSONObject();
            putText(fields, "loginCode", user.getLoginCode());
            fields.put("userName", ref(USER_TYPE, user.getId(), label));
            fields.put("otherRoles", otherRoles);
            rows.add(GovernancePanelFormHelper.record(user.getId(), USER_TYPE, label, user.getLoginCode(), fields, labels, null, null));
        }
        return rows;
    }

    /** Permission policies assigned to the role, with an owner-computed grant summary and the other roles using each policy. */
    public JSONArray policies(String domainId, String roleId, GovernancePanelCopy copy) {
        requireRole(domainId, roleId, copy);
        Set<String> policyIds = roleSvc.getRolePosts(roleId, domainId).stream()
                .map(SysRolePostRlt::getPostId)
                .collect(Collectors.toCollection(LinkedHashSet::new));
        if (policyIds.isEmpty()) return new JSONArray();
        Map<String, SysPost> policiesById = postDao.getByIds(policyIds).stream()
                .filter(post -> Objects.equals(domainId, post.getDomainId()))
                .collect(Collectors.toMap(SysPost::getId, post -> post));
        List<SysRolePostRlt> allLinks = rolePostDao.queryList(CSysRolePostRlt.builder().postIds(policyIds).build());
        Set<String> otherRoleIds = allLinks.stream().map(SysRolePostRlt::getRoleId)
                .filter(id -> !Objects.equals(id, roleId)).collect(Collectors.toCollection(LinkedHashSet::new));
        Map<String, SysRole> rolesById = otherRoleIds.isEmpty() ? Map.of() : roleDao.getByIds(otherRoleIds).stream()
                .filter(role -> Objects.equals(domainId, role.getDomainId()))
                .collect(Collectors.toMap(SysRole::getId, role -> role));
        Map<String, Long> dataRules = dataPermissionDao.queryList(CSysDataPermission.builder().postIds(policyIds).build()).stream()
                .collect(Collectors.groupingBy(SysDataPermission::getPostId, Collectors.counting()));
        Map<String, Long> managementOperations = authorizationStore.countManagementOperationsByPolicy(domainId, policyIds);
        Map<String, String> labels = new LinkedHashMap<>();
        labels.put("policyName", copy.get("policy.field.postName"));
        labels.put("policyType", copy.get("policy.field.postType"));
        labels.put("grantSummary", copy.get("role.field.grantSummary"));
        labels.put("otherRoles", copy.get("role.field.otherRolesUsing"));
        Set<String> reservedPolicyIds = reservedPolicyIds(domainId);
        JSONArray rows = new JSONArray();
        for (String policyId : policyIds) {
            SysPost policy = policiesById.get(policyId);
            String policyName = DomainMemberPolicy.displayName(reservedPolicyIds.contains(policyId), policy.getPostName(), copy);
            int type = PolicyTypeLabels.type(policy.getPostType());
            JSONArray otherRoles = new JSONArray();
            for (SysRolePostRlt link : allLinks) {
                String otherRoleId = link.getRoleId();
                if (!Objects.equals(policyId, link.getPostId()) || !rolesById.containsKey(otherRoleId)) continue;
                SysRole other = rolesById.get(otherRoleId);
                otherRoles.add(ref(ROLE_TYPE, other.getId(), DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(other), other.getRoleName(), copy)));
            }
            JSONObject fields = new JSONObject();
            fields.put("policyName", ref(POLICY_TYPE, policyId, policyName));
            putText(fields, "policyType", PolicyTypeLabels.label(type, copy));
            fields.put("grantSummary", grantSummary(
                    domainId, policy, type,
                    managementOperations.getOrDefault(policyId, 0L),
                    dataRules.getOrDefault(policyId, 0L),
                    copy));
            fields.put("otherRoles", otherRoles);
            fields.put("otherRoleCount", otherRoles.size());
            rows.add(GovernancePanelFormHelper.record(policyId, POLICY_TYPE, policyName, null,
                    fields, labels, Map.of("policyType", PolicyTypeLabels.tone(type)), null));
        }
        return rows;
    }

    /** Domain members not yet assigned to this role, for the picker dialog. */
    public JSONArray memberCandidates(String domainId, String roleId, GovernancePanelCopy copy) {
        SysRole role = requireRole(domainId, roleId, copy);
        if (DomainMemberPolicy.isReservedRole(role)) return new JSONArray();
        Set<String> assigned = roleSvc.getRoleUsers(roleId, domainId).stream()
                .map(SysRoleUserRlt::getUserId).collect(Collectors.toSet());
        Map<String, String> labels = new LinkedHashMap<>();
        labels.put("userName", copy.get("user.field.userName"));
        labels.put("loginCode", copy.get("user.field.loginCode"));
        JSONArray rows = new JSONArray();
        for (SysUser user : domainUsers(domainId)) {
            if (assigned.contains(user.getId())) continue;
            String label = nonBlank(user.getUserName()) == null ? user.getLoginCode() : user.getUserName();
            JSONObject fields = new JSONObject();
            putText(fields, "userName", label);
            putText(fields, "loginCode", user.getLoginCode());
            rows.add(GovernancePanelFormHelper.record(user.getId(), USER_TYPE, label, user.getLoginCode(), fields, labels, null, null));
        }
        return rows;
    }

    /** Permission policies in the domain not yet assigned to this role, for the picker dialog. */
    public JSONArray policyCandidates(String domainId, String roleId, GovernancePanelCopy copy) {
        SysRole role = requireRole(domainId, roleId, copy);
        if (DomainMemberPolicy.isReservedRole(role)) return new JSONArray();
        Set<String> assigned = roleSvc.getRolePosts(roleId, domainId).stream()
                .map(SysRolePostRlt::getPostId).collect(Collectors.toSet());
        List<SysPost> candidates = domainPolicies(domainId).stream()
                .filter(policy -> !assigned.contains(policy.getId()))
                .toList();
        if (candidates.isEmpty()) return new JSONArray();
        Set<String> candidateIds = candidates.stream().map(SysPost::getId).collect(Collectors.toCollection(LinkedHashSet::new));
        Map<String, Long> dataRules = dataPermissionDao.queryList(CSysDataPermission.builder().postIds(candidateIds).build()).stream()
                .collect(Collectors.groupingBy(SysDataPermission::getPostId, Collectors.counting()));
        Map<String, Long> managementOperations = authorizationStore.countManagementOperationsByPolicy(domainId, candidateIds);
        Map<String, String> labels = new LinkedHashMap<>();
        labels.put("policyName", copy.get("policy.field.postName"));
        labels.put("policyType", copy.get("policy.field.postType"));
        labels.put("grantSummary", copy.get("role.field.grantSummary"));
        Set<String> reservedPolicyIds = reservedPolicyIds(domainId);
        JSONArray rows = new JSONArray();
        for (SysPost policy : candidates) {
            String policyName = DomainMemberPolicy.displayName(reservedPolicyIds.contains(policy.getId()), policy.getPostName(), copy);
            int type = PolicyTypeLabels.type(policy.getPostType());
            String typeLabel = PolicyTypeLabels.label(type, copy);
            JSONObject fields = new JSONObject();
            putText(fields, "policyName", policyName);
            putText(fields, "policyType", typeLabel);
            String summary = grantSummary(
                    domainId, policy, type,
                    managementOperations.getOrDefault(policy.getId(), 0L),
                    dataRules.getOrDefault(policy.getId(), 0L),
                    copy);
            fields.put("grantSummary", summary);
            rows.add(GovernancePanelFormHelper.record(
                    policy.getId(), POLICY_TYPE, policyName, typeLabel + " · " + summary,
                    fields, labels, Map.of("policyType", PolicyTypeLabels.tone(type)), null));
        }
        return rows;
    }

    public JSONObject assignRefusal(String domainId, String roleId, GovernancePanelCopy copy) {
        SysRole role = requireRole(domainId, roleId, copy);
        return JSONObject.of("reason",
                DomainMemberPolicy.isReservedRole(role) ? copy.get("role.readonly.domainMemberManaged") : null);
    }

    public JSONObject addMembers(String domainId, String roleId, Collection<String> userIds, GovernancePanelCopy copy) {
        return changeMembers(domainId, roleId, userIds, true, copy);
    }

    public JSONObject removeMembers(String domainId, String roleId, Collection<String> userIds, GovernancePanelCopy copy) {
        return changeMembers(domainId, roleId, userIds, false, copy);
    }

    public JSONObject addPolicies(String domainId, String roleId, Collection<String> policyIds, GovernancePanelCopy copy) {
        return changePolicies(domainId, roleId, policyIds, true, copy);
    }

    public JSONObject removePolicies(String domainId, String roleId, Collection<String> policyIds, GovernancePanelCopy copy) {
        return changePolicies(domainId, roleId, policyIds, false, copy);
    }

    private JSONObject changeMembers(String domainId, String roleId, Collection<String> userIds, boolean adding, GovernancePanelCopy copy) {
        SysRole role = requireRole(domainId, roleId, copy);
        requireAssignableRole(role, copy);
        Set<String> ids = new LinkedHashSet<>(userIds);
        Set<String> valid = domainUsers(domainId).stream().map(SysUser::getId).collect(Collectors.toSet());
        if (ids.isEmpty() || !valid.containsAll(ids)) {
            throw new GovernancePanelRefusal("ROLE_USER_INVALID", copy.get("role.error.userInvalid"));
        }
        transactions.executeWithoutResult(status -> {
            Set<String> next = roleSvc.getRoleUsers(roleId, domainId).stream().map(SysRoleUserRlt::getUserId)
                    .collect(Collectors.toCollection(LinkedHashSet::new));
            if (adding) next.addAll(ids); else ids.forEach(next::remove);
            roleSvc.replaceRoleUserRlt(roleId, next, domainId);
        });
        return JSONObject.of("id", roleId);
    }

    private JSONObject changePolicies(String domainId, String roleId, Collection<String> policyIds, boolean adding, GovernancePanelCopy copy) {
        SysRole role = requireRole(domainId, roleId, copy);
        requireAssignableRole(role, copy);
        Set<String> ids = new LinkedHashSet<>(policyIds);
        Set<String> valid = domainPolicies(domainId).stream().map(SysPost::getId).collect(Collectors.toSet());
        if (ids.isEmpty() || !valid.containsAll(ids)) {
            throw new GovernancePanelRefusal("ROLE_POLICY_INVALID", copy.get("role.error.policyInvalid"));
        }
        transactions.executeWithoutResult(status -> {
            Set<String> next = roleSvc.getRolePosts(roleId, domainId).stream().map(SysRolePostRlt::getPostId)
                    .collect(Collectors.toCollection(LinkedHashSet::new));
            if (adding) next.addAll(ids); else ids.forEach(next::remove);
            roleSvc.replaceRolePostRlt(roleId, next, domainId);
        });
        return JSONObject.of("id", roleId);
    }

    private static void requireAssignableRole(SysRole role, GovernancePanelCopy copy) {
        if (DomainMemberPolicy.isReservedRole(role)) {
            throw new GovernancePanelRefusal("ROLE_DOMAIN_MEMBER_PROTECTED", copy.get("role.readonly.domainMemberManaged"));
        }
    }

    private String grantSummary(
            String domainId,
            SysPost policy,
            int type,
            long managementOperationCount,
            long dataRuleCount,
            GovernancePanelCopy copy) {
        if (type == io.ontomato.dataengine.service.authorization.PolicyTypes.MANAGEMENT) {
            return authorizationStore.managementOperations(domainId, Set.of(policy.getId())).contains(AuthorizationWildcards.ALL)
                    ? copy.get("policy.wildcard.management")
                    : copy.format("role.policySummary.management", Map.of("count", managementOperationCount));
        }
        if (type == io.ontomato.dataengine.service.authorization.PolicyTypes.BUSINESS_DATA) {
            if (PolicyTypes.isFullData(type, policy.getFullData())) {
                return copy.get("policy.fullData.summary");
            }
            return copy.format("role.policySummary.data", Map.of("count", dataRuleCount));
        }
        var grants = authorizationStore.policyObjectGrants(domainId, policy.getId());
        long entries = grants.stream()
                .filter(grant -> grant.target().kind() == AuthorizationTypes.Kind.ENTRY).count();
        long objects = grants.size() - entries;
        var summary = copy.format("role.policySummary.object", Map.of("entries", entries, "objects", objects));
        return AuthorizationWildcards.summarize(grants).isEmpty() ? summary : summary + " · " + copy.get("policy.wildcard.source");
    }

    /**
     * The permission policies this role uses, one row per policy: its name and its type.
     *
     * <p>Read-only on purpose: policies are edited where they are owned, so this page only reports what
     * holding the role brings.</p>
     */
    public JSONArray contributionPolicies(String domainId, String roleId, GovernancePanelCopy copy) {
        requireRole(domainId, roleId, copy);
        Set<String> policyIds = roleSvc.getRolePosts(roleId, domainId).stream()
                .map(SysRolePostRlt::getPostId)
                .filter(Objects::nonNull)
                .collect(Collectors.toCollection(LinkedHashSet::new));
        if (policyIds.isEmpty()) return new JSONArray();
        Map<String, SysPost> policiesById = postDao.getByIds(policyIds).stream()
                .filter(post -> Objects.equals(domainId, post.getDomainId()))
                .collect(Collectors.toMap(SysPost::getId, post -> post));
        Map<String, String> labels = new LinkedHashMap<>();
        labels.put("policyName", copy.get("policy.field.postName"));
        labels.put("policyType", copy.get("policy.field.postType"));
        labels.put("grantSummary", copy.get("role.field.grantSummary"));
        Set<String> reservedPolicyIds = reservedPolicyIds(domainId);
        JSONArray rows = new JSONArray();
        for (String policyId : policyIds) {
            SysPost policy = policiesById.get(policyId);
            if (policy == null) continue;
            String policyName = DomainMemberPolicy.displayName(reservedPolicyIds.contains(policy.getId()), policy.getPostName(), copy);
            int policyType = PolicyTypeLabels.type(policy.getPostType());
            String fullDataSummary = PolicyTypes.isFullData(policyType, policy.getFullData())
                    ? copy.get("policy.fullData.summary")
                    : null;
            JSONObject fields = new JSONObject();
            putText(fields, "policyName", policyName);
            putText(fields, "policyType", PolicyTypeLabels.label(policyType, copy));
            if (fullDataSummary != null) {
                putText(fields, "grantSummary", fullDataSummary);
            }
            rows.add(GovernancePanelFormHelper.record(
                    policy.getId(), POLICY_TYPE, policyName, fullDataSummary,
                    fields, labels, Map.of("policyType", PolicyTypeLabels.tone(policyType)), null));
        }
        return rows;
    }

    /**
     * The workflow steps published to this role: the workflow, the step, and the scope that step grants.
     *
     * <p>The steps stay in the workflow definition — publishing freezes them into step grants, and this
     * read reports the ones still in force, so a reader sees which process hands the role work.</p>
     */
    public JSONArray contributionWorkflowSteps(String domainId, String roleId, GovernancePanelCopy copy) {
        requireRole(domainId, roleId, copy);
        Map<String, String> labels = new LinkedHashMap<>();
        labels.put("workflowName", copy.get("policy.kind.workflow"));
        labels.put("scope", copy.get("policy.action.colScope"));
        JSONArray rows = new JSONArray();
        for (WorkflowStepGrant grant : workflowStepGrants(domainId, Set.of(roleId), copy)) {
            JSONObject fields = new JSONObject();
            putText(fields, "workflowName", grant.workflowName());
            putText(fields, "step", grant.stepLabel());
            putText(fields, "scope", grant.scopeLabel());
            rows.add(GovernancePanelFormHelper.record(grant.workflowId() + ":" + grant.stepNo(), WORKFLOW_TYPE,
                    grant.workflowName(), null, fields, labels, null, null));
        }
        return rows;
    }

    /**
     * The workflow steps published to these roles, one per role and step, in force in the active version.
     *
     * <p>The steps stay in the workflow definition — publishing freezes them into step grants, and this read reports
     * the ones still in force, so a reader sees which process hands work, and to which role.</p>
     */
    public record WorkflowStepGrant(String roleId, String workflowId, int stepNo, String workflowName,
                                    String stepLabel, String scopeLabel) {}

    public List<WorkflowStepGrant> workflowStepGrants(String domainId, Set<String> roleIds, GovernancePanelCopy copy) {
        List<WorkflowStepGrantDao.Entry> entries = workflowStepGrantDao.inDomain(domainId).stream()
                .filter(entry -> entry.inForce() && roleIds.contains(entry.grant().roleId()))
                .toList();
        if (entries.isEmpty()) return List.of();
        Map<String, Workflow> workflowsById = new HashMap<>();
        for (WorkflowStepGrantDao.Entry entry : entries) {
            workflowsById.computeIfAbsent(entry.grant().workflowId(), id -> workflowDao.queryActiveById(id, domainId));
        }
        return entries.stream()
                .sorted(Comparator
                        .comparing((WorkflowStepGrantDao.Entry entry) ->
                                workflowsById.get(entry.grant().workflowId()).getName(),
                                Comparator.nullsLast(String::compareToIgnoreCase))
                        .thenComparingInt(entry -> entry.grant().stepNo()))
                .map(entry -> {
                    var grant = entry.grant();
                    Workflow workflow = workflowsById.get(grant.workflowId());
                    String stepName = (workflow.getSteps() == null ? List.<WorkflowStep>of() : workflow.getSteps())
                            .stream()
                            .filter(step -> Objects.equals(step.getStepNo(), grant.stepNo()))
                            .map(WorkflowStep::getName)
                            .filter(Objects::nonNull)
                            .findFirst()
                            .orElse(null);
                    return new WorkflowStepGrant(grant.roleId(), grant.workflowId(), grant.stepNo(), workflow.getName(),
                            stepName == null ? String.valueOf(grant.stepNo()) : grant.stepNo() + ". " + stepName,
                            ObjectPermissionVocabulary.scopeLabel(grant.scope(), copy));
                })
                .toList();
    }

    // -------------------------------------------------------------------------
    // Shared effective-access summary across the five governance categories
    // (consumed by both Role "Permission summary" and Member "Effective permissions")
    // -------------------------------------------------------------------------

    record AccessRow(String key, String category, String object, String permission, String permissionDetail,
                     String scope, String scopeDetail, List<AccessSource> sources) {}

    record AccessSource(String roleId, String roleName, String policyId, String policyName, String plainLabel,
                        String wildcardKey) {
        AccessSource(String roleId, String roleName, String policyId, String policyName) {
            this(roleId, roleName, policyId, policyName, null, null);
        }

        AccessSource wildcard(String key) {
            return new AccessSource(roleId, roleName, policyId, policyName, plainLabel, key);
        }

        static AccessSource plain(String label) {
            return new AccessSource(null, null, null, null, label, null);
        }
    }

    record DataClass(String name, String label, List<String> filters, String rowSummary,
                     String columnSummary, List<String> columnDetails, List<String> grantedLabels,
                     boolean metadataMissing) {}

    /** Effective permissions brought by this role (including the reserved domain-member role). */
    public JSONArray effectiveAccess(
            SubjectContext viewer, String roleId, String category, JSONObject workbenchCatalog, GovernancePanelCopy copy) {
        String domainId = viewer.identity().domainId();
        SysRole role = requireRole(domainId, roleId, copy);
        Map<String, SysRole> rolesById = Map.of(role.getId(), role);
        return summarizeAccess(viewer, rolesById, roleAttribution(domainId, role),
                roleDataPermission(domainId, Set.of(role.getId())), category, workbenchCatalog, null, null, copy);
    }

    /** Category row counts for this role's permission summary dropdown (including the reserved domain-member role). */
    public JSONObject effectiveAccessCounts(String domainId, String roleId, GovernancePanelCopy copy) {
        SysRole role = requireRole(domainId, roleId, copy);
        Map<String, SysRole> rolesById = Map.of(role.getId(), role);
        return summarizeAccessCounts(role.getId(), ROLE_TYPE, DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName(), copy), domainId, rolesById,
                roleAttribution(domainId, role), roleDataPermission(domainId, Set.of(role.getId())),
                null, null, null, copy);
    }

    JSONArray summarizeAccess(
            SubjectContext viewer,
            Map<String, SysRole> rolesById,
            SubjectAttribution attribution,
            UserDataPermission dataPermission,
            String category,
            JSONObject workbenchCatalog,
            String memberUserId,
            String memberLoginCode,
            GovernancePanelCopy copy) {
        String domainId = viewer.identity().domainId();
        String filter = nonBlank(category);
        if (filter != null && !ACCESS_CATEGORIES.contains(filter)) {
            throw new GovernancePanelRefusal("INVALID_CATEGORY", copy.get("effectiveAccess.error.invalidCategory"));
        }
        Map<String, SysPost> policiesById = policiesById(domainId, attribution);
        Set<String> reservedPolicyIds = reservedPolicyIds(domainId);
        List<AccessRow> rows = new ArrayList<>();
        if (filter == null || CATEGORY_ENTRY.equals(filter)) {
            rows.addAll(entryRows(attribution, rolesById, policiesById, reservedPolicyIds, domainId, memberUserId, copy));
        }
        if (filter == null || CATEGORY_SYSTEM_INTERFACE.equals(filter)) {
            rows.addAll(systemInterfaceRows(attribution, rolesById, policiesById, reservedPolicyIds, copy));
        }
        JSONObject objectCatalog = "".equals(category) || Objects.equals(category, filter) ? workbenchCatalog : null;
        if (filter == null || CATEGORY_OBJECT.equals(filter)) {
            rows.addAll(objectRows(attribution, rolesById, policiesById, reservedPolicyIds, viewer, objectCatalog,
                    memberUserId, memberLoginCode, copy));
        }
        if (filter == null || CATEGORY_BUSINESS_DATA.equals(filter)) {
            rows.addAll(businessDataRows(dataPermission, rolesById.values(), domainId, copy));
        }
        if (filter == null || CATEGORY_WORKFLOW_STEP.equals(filter)) {
            rows.addAll(workflowStepRows(rolesById, domainId, copy));
        }
        JSONArray records = new JSONArray();
        rows.forEach(row -> records.add(toAccessRecord(row, copy)));
        return records;
    }

    JSONObject summarizeAccessCounts(
            String primaryKey,
            String className,
            String label,
            String domainId,
            Map<String, SysRole> rolesById,
            SubjectAttribution attribution,
            UserDataPermission dataPermission,
            String memberUserId,
            String memberLoginCode,
            JSONObject workbenchCatalog,
            GovernancePanelCopy copy) {
        long entryCount = countEntryGrants(domainId, attribution, memberUserId);
        long systemInterfaceCount = countSystemInterfaces(attribution);
        long objectCount = countObjectTargets(domainId, attribution, memberUserId, memberLoginCode, workbenchCatalog, copy);
        long businessDataCount = dataPermission.isFullData() ? 1L : dataClassNames(dataPermission).size();
        long workflowStepCount = rolesById.isEmpty() ? 0L : workflowStepGrants(domainId, rolesById.keySet(), copy).size();
        long totalCount = entryCount + systemInterfaceCount + objectCount + businessDataCount + workflowStepCount;

        List<AuthorizationWildcards.GrantSummary> wildcardObjectGrants = AuthorizationWildcards.summarize(
                attribution.policies().stream().flatMap(policy -> policy.objectGrants().stream()).toList());
        boolean allManagement = hasManagementWildcard(attribution);
        JSONObject outputs = JSONObject.of(
                "entryCount", entryCount,
                "systemInterfaceCount", systemInterfaceCount,
                "objectCount", objectCount,
                "businessDataCount", businessDataCount,
                "workflowStepCount", workflowStepCount,
                "totalCount", totalCount,
                "allManagementOperations", allManagement,
                "wildcardObjectGrantCount", (long) wildcardObjectGrants.size());
        JSONObject fields = JSONObject.of(
                "totalCount", totalCount,
                "allManagementOperations", allManagement,
                "wildcardObjectGrants", GovernancePanelFormHelper.jsonField(wildcardObjectGrants));
        JSONObject record = GovernancePanelFormHelper.record(
                primaryKey, className, label, null, fields, null, null, null);
        record.put("outputs", outputs);
        return record;
    }

    private SubjectAttribution roleAttribution(String domainId, SysRole role) {
        List<PolicyRef> refs = authorizationStore.policies(domainId, Set.of(role.getId()));
        Map<String, List<String>> roleIdsByPolicy = new LinkedHashMap<>();
        Set<String> managementPolicies = new LinkedHashSet<>();
        Set<String> objectPolicies = new LinkedHashSet<>();
        for (PolicyRef ref : refs) {
            roleIdsByPolicy.computeIfAbsent(ref.policyId(), ignored -> new ArrayList<>()).add(ref.roleId());
            if (ref.kind() == PolicyKind.MANAGEMENT) managementPolicies.add(ref.policyId());
            else if (ref.kind() == PolicyKind.OBJECT) objectPolicies.add(ref.policyId());
        }
        List<PolicyAttribution> policies = new ArrayList<>();
        for (String policyId : managementPolicies.stream().sorted().toList()) {
            policies.add(new PolicyAttribution(policyId, List.copyOf(roleIdsByPolicy.get(policyId)),
                    authorizationStore.managementOperations(domainId, Set.of(policyId)), List.of()));
        }
        for (String policyId : objectPolicies.stream().sorted().toList()) {
            policies.add(new PolicyAttribution(policyId, List.copyOf(roleIdsByPolicy.get(policyId)),
                    Set.of(), authorizationStore.effectivePolicyObjectGrants(domainId, policyId)));
        }
        return new SubjectAttribution(Objects.equals(1, role.getRoleType()), policies);
    }

    private UserDataPermission roleDataPermission(String domainId, Set<String> roleIds) {
        UserDataPermission result = new UserDataPermission();
        List<SysPost> policies = businessDataPolicies(domainId, roleIds);
        if (policies.isEmpty()) return result;
        if (policies.stream().anyMatch(post -> PolicyTypes.isFullData(post.getPostType(), post.getFullData()))) {
            result.getFullRowPermissions().add("*");
            result.setFullData(true);
        }
        Set<String> policyIds = policies.stream()
                .filter(post -> !PolicyTypes.isFullData(post.getPostType(), post.getFullData()))
                .map(SysPost::getId)
                .collect(Collectors.toCollection(LinkedHashSet::new));
        if (policyIds.isEmpty()) return result;
        Map<String, JSONObject> definitions = classDefinitions(domainId);
        List<SysDataPermission> permissions = dataPermissionDao.queryList(
                CSysDataPermission.builder().postIds(policyIds).build()).stream()
                .filter(permission -> definitions.isEmpty() || definitions.containsKey(permission.getClassName()))
                .toList();
        Map<String, Set<String>> rowPostsByClass = new HashMap<>();
        for (SysDataPermission permission : permissions) {
            if (!Objects.equals(1, permission.getDataType())) continue;
            if (permission.getPermission() == null || permission.getPermission().isBlank()) continue;
            result.getRowPermissions().add(new RowPermission(
                    permission.getPostId(), permission.getClassName(), permission.getPermission()));
            rowPostsByClass.computeIfAbsent(permission.getClassName(), ignored -> new HashSet<>())
                    .add(permission.getPostId());
        }
        Map<String, FieldPermission> fields = new HashMap<>();
        for (SysDataPermission permission : permissions) {
            if (Objects.equals(1, permission.getDataType())) continue;
            FieldPermission one = new FieldPermission(permission.getClassName());
            one.mergePermission(permission.getPermission());
            if (one.isEmpty()) continue;
            if (!rowPostsByClass.getOrDefault(permission.getClassName(), Set.of()).contains(permission.getPostId())) {
                result.getFullRowPermissions().add(permission.getClassName());
            }
            FieldPermission merged = fields.computeIfAbsent(permission.getClassName(), FieldPermission::new);
            merged.getVisibleFields().addAll(one.getVisibleFields());
            merged.getGroupableColumns().addAll(one.getGroupableColumns());
        }
        fields.values().forEach(result::addFieldPermission);
        return result;
    }

    private Map<String, SysPost> policiesById(String domainId, SubjectAttribution attribution) {
        Set<String> policyIds = attribution.policies().stream().map(PolicyAttribution::policyId)
                .collect(Collectors.toCollection(LinkedHashSet::new));
        if (policyIds.isEmpty()) return Map.of();
        Map<String, SysPost> policies = new LinkedHashMap<>();
        postDao.getByIds(policyIds).stream()
                .filter(policy -> Objects.equals(domainId, policy.getDomainId()))
                .forEach(policy -> policies.put(policy.getId(), policy));
        return policies;
    }

    private static List<AccessSource> sourcesOf(PolicyAttribution policy, Map<String, SysRole> rolesById,
            Map<String, SysPost> policiesById, Set<String> reservedPolicyIds, GovernancePanelCopy copy) {
        SysPost stored = policiesById.get(policy.policyId());
        String policyName = stored == null ? policy.policyId()
                : DomainMemberPolicy.displayName(reservedPolicyIds.contains(policy.policyId()), stored.getPostName(), copy);
        List<AccessSource> result = new ArrayList<>();
        for (String roleId : policy.roleIds()) {
            SysRole role = rolesById.get(roleId);
            if (role != null && DomainMemberPolicy.isReservedRole(role)) {
                result.add(AccessSource.plain(DomainMemberPolicy.domainWideDisplayName(copy)));
            } else {
                String roleName = role == null ? roleId : Objects.toString(DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName(), copy), roleId);
                result.add(new AccessSource(roleId, roleName, policy.policyId(), policyName));
            }
        }
        return result;
    }

    private static List<AccessSource> distinctSources(List<AccessSource> sources) {
        Map<String, AccessSource> byKey = new LinkedHashMap<>();
        for (AccessSource source : sources) {
            String key = source.plainLabel() != null
                    ? "plain|" + source.plainLabel()
                    : source.roleId() + "|" + source.policyId();
            byKey.putIfAbsent(key + ":" + Objects.toString(source.wildcardKey(), ""), source);
        }
        return byKey.values().stream()
                .sorted(Comparator
                        .comparing((AccessSource s) -> s.plainLabel() != null ? 0 : 1)
                        .thenComparing(s -> Objects.toString(s.plainLabel() != null ? s.plainLabel() : s.roleName(), ""),
                                String.CASE_INSENSITIVE_ORDER)
                        .thenComparing(s -> Objects.toString(s.policyName(), ""), String.CASE_INSENSITIVE_ORDER))
                .toList();
    }

    private static JSONObject toAccessRecord(AccessRow row, GovernancePanelCopy copy) {
        Map<String, String> labels = new LinkedHashMap<>();
        labels.put("category", copy.get("effectiveAccess.field.category"));
        labels.put("object", copy.get("effectiveAccess.field.object"));
        labels.put("permission", copy.get("effectiveAccess.field.permission"));
        labels.put("scope", copy.get("effectiveAccess.field.scope"));
        labels.put("sources", copy.get("effectiveAccess.field.sources"));

        JSONObject fields = new JSONObject();
        putText(fields, "category", copy.get("effectiveAccess.category." + row.category()));
        putText(fields, "object", row.object());
        putText(fields, "permission", row.permission());
        putText(fields, "permissionDetail", row.permissionDetail());
        putText(fields, "scope", row.scope());
        putText(fields, "scopeDetail", row.scopeDetail());

        JSONArray sources = new JSONArray();
        for (AccessSource source : row.sources()) {
            if (source.plainLabel() != null) {
                sources.add(source.plainLabel());
            } else {
                if (source.roleId() != null) {
                    sources.add(ref(ROLE_TYPE, source.roleId(), source.roleName()));
                }
                if (source.policyId() != null) {
                    sources.add(ref(POLICY_TYPE, source.policyId(), "→ " + source.policyName()));
                }
            }
        }
        fields.put("sources", sources);
        fields.put("wildcardSources", GovernancePanelFormHelper.jsonField(
                row.sources().stream().filter(source -> source.wildcardKey() != null)
                        .map(source -> JSONObject.of("policyId", source.policyId(), "roleId", source.roleId(),
                                "targetKey", source.wildcardKey(), "label", copy.get("policy.wildcard.source")))
                        .toList()));
        return GovernancePanelFormHelper.record(row.key(), null, row.object(), null, fields, labels, null, null);
    }

    List<String> effectiveEntryIds(String domainId, String memberUserId, Collection<AuthorizationTypes.ObjectGrant> grants) {
        var entryGrants = grants.stream().filter(grant -> grant.target().kind() == Kind.ENTRY).toList();
        Set<String> entryIds = new LinkedHashSet<>();
        if (entryGrants.stream().anyMatch(grant -> AuthorizationWildcards.isWildcardKey(Kind.ENTRY, grant.target().id()))) {
            if (memberUserId != null && objectPermissionService != null) {
                entryIds.addAll(objectPermissionService.openableMemberEntries(domainId, memberUserId));
            } else {
                for (var item : objectForm.entryCatalog(domainId, GovernancePanelCopy.of("en"))) {
                    var target = new AuthorizationTypes.ObjectTarget(domainId, Kind.ENTRY, item.id());
                    if (entryGrants.stream().anyMatch(grant -> AuthorizationWildcards.matches(target, grant))) entryIds.add(item.id());
                }
            }
        } else {
            for (var grant : entryGrants) entryIds.add(grant.target().id());
            if (memberUserId != null && objectPermissionService != null) {
                entryIds.addAll(objectPermissionService.authoredJavaEntries(domainId, memberUserId));
            }
        }
        return entryIds.stream().sorted().toList();
    }

    private long countEntryGrants(String domainId, SubjectAttribution attribution, String memberUserId) {
        List<AuthorizationTypes.ObjectGrant> allGrants = attribution.policies().stream()
                .flatMap(policy -> policy.objectGrants().stream())
                .toList();
        return effectiveEntryIds(domainId, memberUserId, allGrants).size();
    }

    private long countSystemInterfaces(SubjectAttribution attribution) {
        if (attribution.administrator() || hasManagementWildcard(attribution)) return authorizationPolicies.managementOperationCount();
        return attribution.policies().stream().flatMap(policy -> policy.managementOperations().stream()).distinct().count();
    }

    private static boolean hasManagementWildcard(SubjectAttribution attribution) {
        return attribution.policies().stream().anyMatch(policy ->
                policy.managementOperations().contains(AuthorizationWildcards.ALL));
    }

    private long countObjectTargets(String domainId, SubjectAttribution attribution,
            String memberUserId, String memberLoginCode, JSONObject workbenchCatalog, GovernancePanelCopy copy) {
        Set<Kind> objectKinds = PermissionPolicyGrantVocabulary.inTab(PermissionPolicyGrantVocabulary.Tab.OBJECT).stream()
                .map(PermissionPolicyGrantVocabulary.KindGrant::kind).collect(Collectors.toSet());
        SubjectContext memberSubject = memberUserId != null && objectPermissionService != null
                ? objectPermissionService.resolveMemberSubject(domainId, memberUserId) : null;
        Set<String> targets = new LinkedHashSet<>();
        for (PolicyAttribution policy : attribution.policies()) {
            for (var grant : policy.objectGrants()) {
                Kind kind = grant.target().kind();
                if (!objectKinds.contains(kind)) continue;
                if (!ObjectPermissionVocabulary.validGrantVerb(kind, grant.verb())) continue;
                if (memberSubject != null && kind == Kind.ACTION && grant.verb() == Verb.EXECUTE
                        && !objectPermissionService.isActionScopeApplicable(memberSubject, grant.target(), policy.policyId(), grant.scope())) {
                    continue;
                }
                targets.add(kind.name() + ":" + grant.target().id());
            }
        }
        if (memberUserId != null) {
            if (objectPermissionService != null) {
                for (var authored : objectPermissionService.authoredJavaObjects(domainId, memberUserId, copy)) {
                    targets.add(authored.kind().name() + ":" + authored.id());
                }
            }
            for (var wbItem : workbenchSpecialItems(workbenchCatalog, memberUserId, memberLoginCode)) {
                targets.add(wbItem.kind().name() + ":" + wbItem.id());
            }
        }
        return targets.size();
    }

    private List<AccessRow> systemInterfaceRows(SubjectAttribution attribution, Map<String, SysRole> rolesById,
            Map<String, SysPost> policiesById, Set<String> reservedPolicyIds, GovernancePanelCopy copy) {
        Map<String, List<AccessSource>> sourcesByOperation = new LinkedHashMap<>();
        List<AccessSource> administrator = attribution.administrator()
                ? List.of(administratorSource(rolesById)) : List.of();
        for (PolicyAttribution policy : attribution.policies()) {
            List<AccessSource> sources = sourcesOf(policy, rolesById, policiesById, reservedPolicyIds, copy);
            for (String id : policy.managementOperations()) {
                sourcesByOperation.computeIfAbsent(id, key -> new ArrayList<>()).addAll(sources);
            }
        }
        var wildcardSources = sourcesByOperation.getOrDefault(AuthorizationWildcards.ALL, List.of()).stream()
                .map(source -> source.wildcard(AuthorizationWildcards.ALL)).toList();
        return authorizationPolicies.managementOperationCatalog(copy).groups().stream()
                .flatMap(group -> group.operations().stream().flatMap(operation -> {
                    var sources = new ArrayList<>(administrator);
                    sources.addAll(wildcardSources);
                    sources.addAll(sourcesByOperation.getOrDefault(operation.id(), List.of()));
                    if (sources.isEmpty()) return java.util.stream.Stream.empty();
                    return java.util.stream.Stream.of(new AccessRow(
                            CATEGORY_SYSTEM_INTERFACE + ":" + operation.id(), CATEGORY_SYSTEM_INTERFACE,
                            operation.label(), operation.accessLabel(), group.label(), "", "", distinctSources(sources)));
                })).toList();
    }

    private static AccessSource administratorSource(Map<String, SysRole> rolesById) {
        SysRole administrator = rolesById.values().stream()
                .filter(role -> Objects.equals(1, role.getRoleType())).findFirst().orElseThrow();
        return new AccessSource(administrator.getId(), administrator.getRoleName(), null, null);
    }

    private List<AccessRow> entryRows(SubjectAttribution attribution, Map<String, SysRole> rolesById,
            Map<String, SysPost> policiesById, Set<String> reservedPolicyIds, String domainId, String memberUserId,
            GovernancePanelCopy copy) {
        Map<String, List<AccessSource>> sourcesByEntry = new LinkedHashMap<>();
        Map<String, PermissionPolicyObjectForm.EntryItem> catalog = new LinkedHashMap<>();
        objectForm.entryCatalog(domainId, copy).forEach(item -> catalog.put(item.id(), item));
        var effective = effectiveEntryIds(domainId, memberUserId, attribution.policies().stream()
                .flatMap(policy -> policy.objectGrants().stream()).toList());
        for (String id : effective) {
            var target = new AuthorizationTypes.ObjectTarget(domainId, Kind.ENTRY, id);
            for (var policy : attribution.policies()) {
                for (var grant : policy.objectGrants()) {
                    if (!AuthorizationWildcards.matches(target, grant)) continue;
                    var sources = sourcesOf(policy, rolesById, policiesById, reservedPolicyIds, copy);
                    if (AuthorizationWildcards.isWildcardKey(Kind.ENTRY, grant.target().id())) {
                        sources = sources.stream().map(source -> source.wildcard(grant.target().id())).toList();
                    }
                    sourcesByEntry.computeIfAbsent(id, key -> new ArrayList<>()).addAll(sources);
                }
            }
        }
        if (memberUserId != null && objectPermissionService != null) {
            for (String id : objectPermissionService.authoredJavaEntries(domainId, memberUserId)) {
                if (effective.contains(id)) sourcesByEntry.computeIfAbsent(id, key -> new ArrayList<>())
                        .add(AccessSource.plain(copy.get("objectPerm.author")));
            }
        }
        return sourcesByEntry.entrySet().stream()
                .map(entry -> {
                    PermissionPolicyObjectForm.EntryItem listed = catalog.get(entry.getKey());
                    String object = listed == null ? entry.getKey()
                            : listed.label() + " " + listed.path();
                    String application = listed == null ? "" : listed.applicationLabel();
                    return new AccessRow(
                            CATEGORY_ENTRY + ":" + entry.getKey(),
                            CATEGORY_ENTRY, object, ObjectPermissionVocabulary.verbLabel(Verb.ENTER, copy), "", application, "",
                            distinctSources(entry.getValue()));
                })
                .sorted(Comparator.comparing(AccessRow::object, String.CASE_INSENSITIVE_ORDER))
                .toList();
    }

    private record WorkbenchSpecialItem(Kind kind, String id, String label, boolean authored) {}

    private static List<WorkbenchSpecialItem> workbenchSpecialItems(
            JSONObject workbenchCatalog, String memberUserId, String memberLoginCode) {
        if (workbenchCatalog == null || memberUserId == null) return List.of();
        Map<String, Kind> keys = new LinkedHashMap<>();
        keys.put("panels", Kind.PANEL);
        keys.put("projections", Kind.PROJECTION);
        keys.put("components", Kind.COMPONENT);
        keys.put("agents", Kind.AGENT);
        var items = new ArrayList<WorkbenchSpecialItem>();
        for (var entry : keys.entrySet()) {
            JSONArray array = workbenchCatalog.getJSONArray(entry.getKey());
            if (array == null) continue;
            for (Object raw : array) {
                if (!(raw instanceof Map<?, ?> map)) continue;
                String id = map.get("id") instanceof String s ? nonBlank(s) : null;
                if (id == null) continue;
                String ownerId = map.get("ownerId") instanceof String s ? nonBlank(s) : null;
                boolean authored = ownerId != null
                        && (memberUserId.equals(ownerId) || (memberLoginCode != null && memberLoginCode.equals(ownerId)));
                if (!authored) continue;
                String label = map.get("label") instanceof String s && nonBlank(s) != null ? s.trim() : id;
                items.add(new WorkbenchSpecialItem(entry.getValue(), id, label, authored));
            }
        }
        return items;
    }

    private List<AccessRow> objectRows(SubjectAttribution attribution, Map<String, SysRole> rolesById,
            Map<String, SysPost> policiesById, Set<String> reservedPolicyIds, SubjectContext viewer, JSONObject workbenchCatalog,
            String memberUserId, String memberLoginCode, GovernancePanelCopy copy) {
        Set<Kind> objectKinds = PermissionPolicyGrantVocabulary.inTab(PermissionPolicyGrantVocabulary.Tab.OBJECT).stream()
                .map(PermissionPolicyGrantVocabulary.KindGrant::kind).collect(Collectors.toSet());
        Map<String, Kind> kindByTarget = new LinkedHashMap<>();
        Map<String, String> nameByTarget = new LinkedHashMap<>();
        Map<String, Set<Verb>> verbsByTarget = new LinkedHashMap<>();
        Map<String, Set<String>> scopesByTarget = new LinkedHashMap<>();
        Map<String, List<AccessSource>> sourcesByTarget = new LinkedHashMap<>();
        Set<String> authoredTargets = new LinkedHashSet<>();

        SubjectContext memberSubject = memberUserId != null && objectPermissionService != null
                ? objectPermissionService.resolveMemberSubject(viewer.identity().domainId(), memberUserId) : null;

        for (PolicyAttribution policy : attribution.policies()) {
            List<AccessSource> policySources = sourcesOf(policy, rolesById, policiesById, reservedPolicyIds, copy);
            for (var grant : policy.objectGrants()) {
                Kind kind = grant.target().kind();
                if (!objectKinds.contains(kind)) continue;
                if (!ObjectPermissionVocabulary.validGrantVerb(kind, grant.verb())) continue;
                if (memberSubject != null && kind == Kind.ACTION && grant.verb() == Verb.EXECUTE
                        && !objectPermissionService.isActionScopeApplicable(memberSubject, grant.target(), policy.policyId(), grant.scope())) {
                    continue;
                }
                String targetKey = kind.name() + ":" + grant.target().id();
                kindByTarget.put(targetKey, kind);
                verbsByTarget.computeIfAbsent(targetKey, key -> new LinkedHashSet<>()).add(grant.verb());
                if (grant.scope() != null) {
                    scopesByTarget.computeIfAbsent(targetKey, key -> new LinkedHashSet<>())
                            .add(ObjectPermissionVocabulary.scopeLabel(grant.scope(), copy));
                }
                var sources = AuthorizationWildcards.isGlobalWildcard(grant.target().id())
                        ? policySources.stream().map(source -> source.wildcard(grant.target().id())).toList()
                        : policySources;
                sourcesByTarget.computeIfAbsent(targetKey, key -> new ArrayList<>()).addAll(sources);
            }
        }

        if (memberUserId != null) {
            if (objectPermissionService != null) {
                for (var authored : objectPermissionService.authoredJavaObjects(viewer.identity().domainId(), memberUserId, copy)) {
                    String targetKey = authored.kind().name() + ":" + authored.id();
                    kindByTarget.put(targetKey, authored.kind());
                    nameByTarget.putIfAbsent(targetKey, authored.name());
                    authoredTargets.add(targetKey);
                    verbsByTarget.computeIfAbsent(targetKey, key -> new LinkedHashSet<>()).add(Verb.EDIT);
                    sourcesByTarget.computeIfAbsent(targetKey, key -> new ArrayList<>())
                            .add(AccessSource.plain(copy.get("objectPerm.author")));
                }
            }
            for (var wbItem : workbenchSpecialItems(workbenchCatalog, memberUserId, memberLoginCode)) {
                String targetKey = wbItem.kind().name() + ":" + wbItem.id();
                kindByTarget.put(targetKey, wbItem.kind());
                nameByTarget.putIfAbsent(targetKey, wbItem.label());
                if (wbItem.authored()) {
                    authoredTargets.add(targetKey);
                    verbsByTarget.computeIfAbsent(targetKey, key -> new LinkedHashSet<>()).add(Verb.EDIT);
                    sourcesByTarget.computeIfAbsent(targetKey, key -> new ArrayList<>())
                            .add(AccessSource.plain(copy.get("objectPerm.author")));
                }
            }
        }

        List<AccessRow> rows = new ArrayList<>();
        verbsByTarget.forEach((targetKey, verbs) -> {
            Kind kind = kindByTarget.get(targetKey);
            String id = targetKey.substring(kind.name().length() + 1);
            String kindLabel = ObjectPermissionVocabulary.kindLabel(kind, copy);
            String resolvedName = nameByTarget.containsKey(targetKey)
                    ? nameByTarget.get(targetKey) : objectForm.objectName(viewer, kind, id, workbenchCatalog, copy);
            String object = kindLabel + " · " + resolvedName;
            String permission = kind == Kind.ACTION && authoredTargets.contains(targetKey) && !verbs.contains(Verb.EXECUTE)
                    ? ObjectPermissionVocabulary.authorLevelLabel(Kind.ACTION, copy)
                    : ObjectPermissionVocabulary.grantLevelLabel(kind, verbs, List.of(), copy);
            String scope = String.join(" · ",
                    new LinkedHashSet<>(scopesByTarget.getOrDefault(targetKey, Set.of())));
            rows.add(new AccessRow(CATEGORY_OBJECT + ":" + targetKey, CATEGORY_OBJECT, object, permission, "", scope, "",
                    distinctSources(sourcesByTarget.get(targetKey))));
        });
        rows.sort(Comparator.comparing(AccessRow::object, String.CASE_INSENSITIVE_ORDER)
                .thenComparing(AccessRow::permission, String.CASE_INSENSITIVE_ORDER));
        return rows;
    }

    private List<AccessRow> businessDataRows(
            UserDataPermission permission, Collection<SysRole> roles, String domainId, GovernancePanelCopy copy) {
        List<AccessRow> rows = new ArrayList<>();
        if (permission.isFullData()) {
            rows.add(new AccessRow(CATEGORY_BUSINESS_DATA + ":*", CATEGORY_BUSINESS_DATA,
                    copy.get("user.effective.allClasses"),
                    copy.get("user.effective.allRows"), "",
                    copy.get("user.effective.allColumns"), "",
                    distinctSources(businessDataAllSources(roles, domainId, copy))));
            return rows;
        }
        Set<String> classNames = dataClassNames(permission);
        if (classNames.isEmpty()) return List.of();
        Map<String, List<AccessSource>> sourcesByClass = businessDataSources(roles, domainId);
        Map<String, JSONObject> definitions = classDefinitions(domainId);
        for (String name : classNames) {
            DataClass data = dataClass(name, permission, definitions.get(name), copy);
            String rulePreview = data.filters().isEmpty() ? "" : String.join(" · ", data.filters());
            String fieldPreview = data.grantedLabels().isEmpty() ? "" : String.join(" · ", data.grantedLabels());
            rows.add(new AccessRow(CATEGORY_BUSINESS_DATA + ":" + name, CATEGORY_BUSINESS_DATA,
                    data.label(), data.rowSummary(), rulePreview, data.columnSummary(), fieldPreview,
                    distinctSources(sourcesByClass.getOrDefault(name, List.of()))));
        }
        rows.sort(Comparator.comparing(AccessRow::object, String.CASE_INSENSITIVE_ORDER));
        return rows;
    }

    private Map<String, List<AccessSource>> businessDataSources(Collection<SysRole> roles, String domainId) {
        Set<String> roleIds = roles.stream().map(SysRole::getId).collect(Collectors.toCollection(LinkedHashSet::new));
        Set<String> policyIds = businessDataPolicies(domainId, roleIds).stream()
                .map(SysPost::getId).collect(Collectors.toCollection(LinkedHashSet::new));
        Map<String, Set<String>> classesByPolicy = dataClassesByPolicy(policyIds);
        Map<String, List<AccessSource>> sourcesByClass = new LinkedHashMap<>();
        for (SysRole role : roles) {
            for (SysPost policy : businessDataPolicies(domainId, Set.of(role.getId()))) {
                for (String className : classesByPolicy.getOrDefault(policy.getId(), Set.of())) {
                    sourcesByClass.computeIfAbsent(className, key -> new ArrayList<>())
                            .add(new AccessSource(role.getId(), role.getRoleName(), policy.getId(), policy.getPostName()));
                }
            }
        }
        return sourcesByClass;
    }

    private List<AccessSource> businessDataAllSources(Collection<SysRole> roles, String domainId, GovernancePanelCopy copy) {
        List<AccessSource> sources = new ArrayList<>();
        for (SysRole role : roles) {
            String roleName = DomainMemberPolicy.displayName(
                    DomainMemberPolicy.isReservedRole(role), role.getRoleName(), copy);
            for (SysPost policy : businessDataPolicies(domainId, Set.of(role.getId()))) {
                if (PolicyTypes.isFullData(policy.getPostType(), policy.getFullData())) {
                    sources.add(new AccessSource(role.getId(), roleName, policy.getId(), policy.getPostName()));
                }
            }
        }
        return sources;
    }

    private List<SysPost> businessDataPolicies(String domainId, Set<String> roleIds) {
        if (roleIds.isEmpty()) return List.of();
        Set<String> policyIds = new LinkedHashSet<>();
        for (String roleId : roleIds) {
            roleSvc.getRolePosts(roleId, domainId).stream()
                    .filter(relation -> Objects.equals(PolicyTypes.BUSINESS_DATA, relation.getPostType()))
                    .map(SysRolePostRlt::getPostId)
                    .filter(Objects::nonNull)
                    .forEach(policyIds::add);
        }
        if (policyIds.isEmpty()) return List.of();
        return postDao.getByIds(policyIds).stream()
                .filter(policy -> Objects.equals(domainId, policy.getDomainId()))
                .filter(policy -> Objects.equals(PolicyTypes.BUSINESS_DATA, policy.getPostType()))
                .toList();
    }

    private Map<String, Set<String>> dataClassesByPolicy(Set<String> policyIds) {
        if (policyIds.isEmpty()) return Map.of();
        Map<String, Set<String>> classesByPolicy = new LinkedHashMap<>();
        for (SysDataPermission permission : dataPermissionDao.queryList(
                CSysDataPermission.builder().postIds(new LinkedHashSet<>(policyIds)).build())) {
            classesByPolicy.computeIfAbsent(permission.getPostId(), key -> new LinkedHashSet<>())
                    .add(permission.getClassName());
        }
        return classesByPolicy;
    }

    private List<AccessRow> workflowStepRows(Map<String, SysRole> rolesById, String domainId, GovernancePanelCopy copy) {
        if (rolesById.isEmpty()) return List.of();
        return workflowStepGrants(domainId, new LinkedHashSet<>(rolesById.keySet()), copy).stream()
                .map(grant -> {
                    SysRole role = rolesById.get(grant.roleId());
                    String roleName = role == null ? grant.roleId() : Objects.toString(DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName(), copy), grant.roleId());
                    return new AccessRow(
                            CATEGORY_WORKFLOW_STEP + ":" + grant.workflowId() + ":" + grant.stepNo() + ":" + grant.roleId(),
                            CATEGORY_WORKFLOW_STEP, grant.workflowName(), grant.stepLabel(), "",
                            grant.scopeLabel(), "",
                            List.of(new AccessSource(grant.roleId(), roleName, null, null)));
                })
                .toList();
    }

    static Set<String> dataClassNames(UserDataPermission permission) {
        var classNames = new LinkedHashSet<>(permission.getFullRowPermissions().stream().sorted().toList());
        permission.getRowPermissions().forEach(row -> classNames.add(row.getClassName()));
        permission.getFieldPermissions().forEach(field -> classNames.add(field.getClassName()));
        return classNames;
    }

    Map<String, JSONObject> classDefinitions(String domainId) {
        Map<String, Object> model = adminService.getJSONRule(domainId);
        var schema = model == null ? null : new JSONObject(model).getJSONArray("classDef");
        Map<String, JSONObject> definitions = new LinkedHashMap<>();
        if (schema == null) return definitions;
        for (int i = 0; i < schema.size(); i++) {
            JSONObject definition = schema.getJSONObject(i);
            definitions.put(definition.getString("className"), definition);
        }
        return definitions;
    }

    static DataClass dataClass(
            String name, UserDataPermission permission, JSONObject definition, GovernancePanelCopy copy) {
        boolean allClasses = "*".equals(name);
        String label = allClasses ? copy.get("user.effective.allClasses")
                : OntologyModelService.objectTypeLabel(name, definition == null ? null : definition.getString("showName"));
        List<String> filters = permission.getRowPermissionByClassName(name).stream()
                .map(RowPermission::getCustomMqlFragment).toList();
        List<FieldPermission> fieldGrants = permission.getFieldPermissions().stream()
                .filter(field -> name.equals(field.getClassName())).toList();
        var visible = new LinkedHashSet<String>();
        var groupOnly = new LinkedHashSet<String>();
        for (FieldPermission field : fieldGrants) {
            visible.addAll(field.getVisibleFields());
            groupOnly.addAll(field.getGroupableColumns());
        }

        var columns = new LinkedHashMap<String, String>();
        if (definition != null) {
            JSONArray attrs = definition.getJSONArray("attrs");
            for (int i = 0; i < attrs.size(); i++) {
                JSONObject attr = attrs.getJSONObject(i);
                String attrName = attr.getString("name");
                columns.put(attrName, Objects.toString(attr.getString("showName"), attrName));
                JSONArray indicators = attr.getJSONArray("indicators");
                if (indicators == null) continue;
                for (int j = 0; j < indicators.size(); j++) {
                    JSONObject indicator = indicators.getJSONObject(j);
                    String key = attrName + "." + indicator.getString("name");
                    columns.put(key, Objects.toString(indicator.getString("desc"), key));
                }
            }
        }
        visible.stream().sorted().forEach(key -> columns.putIfAbsent(key, key));
        groupOnly.stream().sorted().forEach(key -> columns.putIfAbsent(key, key));
        List<String> details = new ArrayList<>();
        List<String> grantedLabels = new ArrayList<>();
        columns.forEach((key, columnLabel) -> {
            String column = key.equals(columnLabel) ? key : columnLabel + " (" + key + ")";
            if (visible.contains(key)) {
                details.add(column + " · 1 — " + copy.get("user.effective.visible"));
                grantedLabels.add(columnLabel);
            }
            if (groupOnly.contains(key)) {
                details.add(column + " · 2 — " + copy.get("user.effective.groupOnly"));
                grantedLabels.add(columnLabel + " (" + copy.get("user.effective.groupOnly") + ")");
            }
            if (!visible.contains(key) && !groupOnly.contains(key)) {
                details.add(column + " · 0 — " + copy.get("user.effective.noAccess"));
            }
        });

        Set<String> fullRows = permission.getFullRowPermissions();
        String rowScope = fullRows.contains("*") || fullRows.contains(name)
                ? copy.get("user.effective.allRows")
                : filters.isEmpty() ? copy.get("user.effective.noAccess")
                : copy.format("user.effective.rowRules", Map.of("n", filters.size()));
        String columnScope = visible.isEmpty() && groupOnly.isEmpty() ? copy.get("user.effective.noAccess")
                : copy.format("user.effective.columnCounts", Map.of("visible", visible.size(), "group", groupOnly.size()));
        return new DataClass(name, label, filters, rowScope, columnScope, details, grantedLabels,
                definition == null && !allClasses);
    }

    public JSONObject form(String domainId, String roleId, JSONObject draft, GovernancePanelCopy copy) {
        boolean creating = roleId == null || roleId.isBlank();
        SysRole existing = creating ? null : requireRole(domainId, roleId, copy);
        boolean isAdminRole = existing != null && Objects.equals(1, existing.getRoleType());
        boolean isDomainMemberRole = existing != null && DomainMemberPolicy.isReservedRole(existing);

        JSONObject baseValues = creating ? defaultCreateValues() : existingFormValues(domainId, existing, copy);
        JSONObject values = draft == null ? baseValues : applyDraftOrSubmitted(baseValues, draft, null);

        List<SysUser> domainUsers = domainUsers(domainId);
        JSONArray userOptions = new JSONArray();
        for (SysUser user : domainUsers) {
            String label = nonBlank(user.getUserName()) != null ? user.getUserName() : user.getLoginCode();
            userOptions.add(option(user.getId(), label, nonBlank(user.getLoginCode()), null));
        }

        List<SysPost> domainPolicies = domainPolicies(domainId);
        Set<String> reservedPolicyIds = reservedPolicyIds(domainId);
        JSONArray policyOptions = new JSONArray();
        for (SysPost post : domainPolicies) {
            policyOptions.add(option(post.getId(),
                    DomainMemberPolicy.displayName(reservedPolicyIds.contains(post.getId()), post.getPostName(), copy),
                    PermissionPolicyGovernancePanelSvc.policyOptionDescription(post.getPostType(), post.getFullData(), copy),
                    null));
        }

        String memberReadonlyReason = isDomainMemberRole ? copy.get("role.readonly.domainMemberManaged") : null;
        JSONArray fields = new JSONArray();
        fields.add(textField(
                "/roleName", copy.get("role.field.roleName"), false, 50, null,
                true, isAdminRole || isDomainMemberRole,
                isDomainMemberRole ? memberReadonlyReason : (isAdminRole ? copy.get("role.readonly.builtinName") : null),
                null, null));
        fields.add(textField(
                "/roleDesc", copy.get("role.field.roleDesc"), true, 200, 3,
                false, isDomainMemberRole, memberReadonlyReason,
                null, null));
        fields.add(field(
                "/userIds", copy.get("role.field.userIds"), selectControl(userOptions, true),
                PanelFormFields.arraySchema(PanelFormFields.schema("string")), false, isDomainMemberRole, memberReadonlyReason,
                null, isAdminRole ? copy.get("role.warning.builtinAdminUsers") : null,
                null, null, false));
        fields.add(field(
                "/postIds", copy.get("role.field.postIds"), selectControl(policyOptions, true),
                PanelFormFields.arraySchema(PanelFormFields.schema("string")), false, isDomainMemberRole, memberReadonlyReason,
                null, null, null, null, false));

        JSONObject bodyProperties = JSONObject.of(
                "roleName", PanelFormFields.stringSchema(50),
                "roleDesc", PanelFormFields.stringSchema(200),
                "userIds", PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                "postIds", PanelFormFields.arraySchema(PanelFormFields.schema("string")));

        if (isAdminRole) {
            JSONArray fixedOperationOptions = new JSONArray();
            List<String> fixedOperationIds = new ArrayList<>();
            for (var group : authorizationPolicies.managementOperationCatalog(copy).groups()) {
                for (var operation : group.operations()) {
                    fixedOperationIds.add(operation.id());
                    fixedOperationOptions.add(option(operation.id(), operation.label(), operation.accessLabel(), null));
                }
            }
            JSONObject fixedControl = JSONObject.of(
                    "kind", "select",
                    "options", fixedOperationOptions,
                    "multiple", true,
                    "presentation", "checklist");
            fields.add(field(
                    "/fixedManagementOperations",
                    copy.get("role.field.fixedManagementOperations"),
                    fixedControl,
                    PanelFormFields.arraySchema(PanelFormFields.schema("string")),
                    false, true, copy.get("role.readonly.adminFixedManagement"),
                    copy.format("role.adminFixedManagement.help", Map.of("count", fixedOperationIds.size())),
                    null, null, null, false));
            values.put("fixedManagementOperations", fixedOperationIds);
            bodyProperties.put("fixedManagementOperations", PanelFormFields.arraySchema(PanelFormFields.schema("string")));
        }

        List<ObjectNode> errors = draft == null
                ? List.of()
                : validateForm(domainId, existing, values, domainUsers, domainPolicies, copy);

        JSONObject bodySchema = JSONObject.of(
                "type", "object",
                "properties", bodyProperties,
                "required", JSONArray.of("roleName"));

        return describe(
                fields, null, values, errors,
                "/panel/governance/roles/save",
                bodySchema);
    }

    public JSONObject save(String domainId, JSONObject request, GovernancePanelCopy copy) {
        String id = nonBlank(request.getString("id"));
        boolean creating = id == null;
        SysRole existing = creating ? null : requireRole(domainId, id, copy);
        if (existing != null && DomainMemberPolicy.isReservedRole(existing)) {
            throw new GovernancePanelRefusal("ROLE_DOMAIN_MEMBER_PROTECTED", copy.get("role.readonly.domainMemberManaged"));
        }
        List<String> submittedFields = stringList(request.get("submittedFields"));
        JSONObject baseValues = creating ? defaultCreateValues() : existingFormValues(domainId, existing, copy);
        JSONObject merged = applyDraftOrSubmitted(baseValues, request, submittedFields.isEmpty() ? null : submittedFields);

        List<SysUser> domainUsers = domainUsers(domainId);
        List<SysPost> domainPolicies = domainPolicies(domainId);
        List<ObjectNode> errors = validateForm(domainId, existing, merged, domainUsers, domainPolicies, copy);
        if (!errors.isEmpty()) {
            throw new GovernancePanelRefusal(
                    "ROLE_INVALID_INPUT",
                    validationMessage(errors, copy.get("role.error.invalidForm")),
                    errors);
        }

        String roleName = merged.getString("roleName").trim();
        if (existing != null && Objects.equals(1, existing.getRoleType()) && !Objects.equals(existing.getRoleName(), roleName)) {
            throw new GovernancePanelRefusal(
                    "ROLE_BUILTIN_NAME_PROTECTED",
                    copy.get("role.readonly.builtinName"),
                    List.of(fieldError("/roleName", "invalid_option", copy.get("role.readonly.builtinName"))));
        }

        String roleDesc = Objects.toString(merged.getString("roleDesc"), "");
        Set<String> userIds = new LinkedHashSet<>(stringList(merged.get("userIds")));
        Set<String> postIds = new LinkedHashSet<>(stringList(merged.get("postIds")));

        String savedId = transactions.execute(status -> {
            SysRole role = new SysRole();
            role.setId(creating ? null : existing.getId());
            role.setDomainId(domainId);
            role.setRoleName(roleName);
            role.setRoleDesc(roleDesc);
            if (!creating) role.setRoleType(existing.getRoleType());
            String roleId = roleSvc.saveOrUpdate(role);
            roleSvc.replaceRoleUserRlt(roleId, userIds, domainId);
            roleSvc.replaceRolePostRlt(roleId, postIds, domainId);
            return roleId;
        });
        // The members and policies the role gained or lost: their records (roles, role counts) change with the save.
        return JSONObject.of("id", savedId,
                "changedUserIds", changedIds(stringList(baseValues.get("userIds")), userIds),
                "changedPolicyIds", changedIds(stringList(baseValues.get("postIds")), postIds));
    }

    private Set<String> orgGrantedRoles(String domainId, Collection<String> roleIds) {
        if (roleIds.isEmpty()) return Set.of();
        return orgRoleGrantDao.queryList(CSysOrgRoleGrant.builder().domainIdEqual(domainId).roleIds(roleIds).build())
                .stream().map(SysOrgRoleGrant::getRoleId).collect(Collectors.toSet());
    }

    private static String deleteReason(SysRole role, BooleanSupplier boundToUsers, BooleanSupplier usedByOrgGrants,
            GovernancePanelCopy copy) {
        if (Objects.equals(1, role.getRoleType())) return copy.get("role.unavailable.builtinDelete");
        if (DomainMemberPolicy.isReservedRole(role)) return copy.get("role.unavailable.domainMemberDelete");
        if (boundToUsers.getAsBoolean()) return copy.get("role.unavailable.boundToUsers");
        if (usedByOrgGrants.getAsBoolean()) return copy.get("role.unavailable.usedByOrgGrants");
        return null;
    }

    public JSONObject deleteRefusal(String domainId, String roleId, GovernancePanelCopy copy) {
        SysRole role = requireRole(domainId, roleId, copy);
        return JSONObject.of("reason", deleteReason(role,
                () -> !roleUserDao.queryList(1, 1, CSysRoleUserRlt.builder().roleIdEqual(roleId).build()).isEmpty(),
                () -> !orgRoleGrantDao.queryList(1, 1, CSysOrgRoleGrant.builder()
                        .domainIdEqual(domainId).roleIdEqual(roleId).build()).isEmpty(),
                copy));
    }

    public JSONObject delete(String domainId, String roleId, GovernancePanelCopy copy) {
        SysRole role = requireRole(domainId, roleId, copy);
        if (Objects.equals(1, role.getRoleType())) {
            throw new GovernancePanelRefusal("ROLE_BUILTIN_ADMIN_PROTECTED", copy.get("role.unavailable.builtinDelete"));
        }
        if (DomainMemberPolicy.isReservedRole(role)) {
            throw new GovernancePanelRefusal("ROLE_DOMAIN_MEMBER_PROTECTED", copy.get("role.unavailable.domainMemberDelete"));
        }
        if (!roleUserDao.queryList(1, 1, CSysRoleUserRlt.builder().roleIdEqual(roleId).build()).isEmpty()) {
            throw new GovernancePanelRefusal("ROLE_BOUND_TO_USERS", copy.get("role.unavailable.boundToUsers"));
        }
        if (!orgRoleGrantDao.queryList(1, 1, CSysOrgRoleGrant.builder()
                .domainIdEqual(domainId).roleIdEqual(roleId).build()).isEmpty()) {
            throw new GovernancePanelRefusal("ROLE_USED_BY_ORG_GRANTS", copy.get("role.unavailable.usedByOrgGrants"));
        }
        roleSvc.deleteById(roleId, domainId);
        return JSONObject.of("id", roleId);
    }

    private JSONObject toRecord(
            SysRole role,
            int memberCount,
            int policyCount,
            JSONArray memberRefs,
            JSONArray policyRefs,
            Integer orgGrantCount,
            Map<String, String> labels,
            GovernancePanelCopy copy) {
        boolean isAdmin = Objects.equals(1, role.getRoleType());
        boolean isDomainMember = DomainMemberPolicy.isReservedRole(role);
        String roleName = DomainMemberPolicy.displayName(isDomainMember, role.getRoleName(), copy);
        String roleDesc = DomainMemberPolicy.roleDescription(isDomainMember, role.getRoleDesc(), copy);
        JSONObject fields = new JSONObject();
        putText(fields, "roleId", role.getId());
        putText(fields, "roleName", roleName);
        putText(fields, "roleDesc", roleDesc);
        fields.put("roleType", isAdmin ? copy.get("role.type.admin")
                : (isDomainMember ? copy.get("role.type.domainMember") : copy.get("role.type.regular")));
        fields.put("isAdmin", isAdmin);
        fields.put("isDomainMember", isDomainMember);
        fields.put("roleSummary", copy.format("role.record.summary", Map.of("members", memberCount, "policies", policyCount)));
        if (isDomainMember) {
            fields.put("domainMemberNotice", copy.get("role.readonly.domainMemberManaged"));
        }
        if (isAdmin && authorizationPolicies != null) {
            fields.put("fixedManagementOperationCount", authorizationPolicies.managementOperationCount());
            fields.put("fixedManagementSource", copy.get("role.readonly.adminFixedManagement"));
        }
        fields.put("memberCount", memberCount);
        fields.put("policyCount", policyCount);
        if (memberRefs != null) fields.put("members", memberRefs);
        if (policyRefs != null) fields.put("policies", policyRefs);
        if (orgGrantCount != null) fields.put("orgGrantCount", orgGrantCount);

        Map<String, String> tones = new LinkedHashMap<>();
        tones.put("roleType", isAdmin ? "info" : (isDomainMember ? "warning" : "default"));

        return GovernancePanelFormHelper.record(role.getId(), ROLE_TYPE, roleName, roleDesc, fields, labels, tones, null);
    }

    private Map<String, String> fieldLabels(GovernancePanelCopy copy, boolean detail) {
        Map<String, String> labels = new LinkedHashMap<>();
        labels.put("roleId", copy.get("role.field.roleId"));
        labels.put("roleName", copy.get("role.field.roleName"));
        labels.put("roleDesc", copy.get("role.field.roleDesc"));
        labels.put("roleType", copy.get("role.field.roleType"));
        labels.put("isAdmin", copy.get("role.field.isAdmin"));
        labels.put("memberCount", copy.get("role.field.memberCount"));
        labels.put("policyCount", copy.get("role.field.policyCount"));
        if (detail) {
            labels.put("members", copy.get("role.field.userIds"));
            labels.put("policies", copy.get("role.field.postIds"));
            labels.put("orgGrantCount", copy.get("role.field.orgGrantCount"));
        }
        return labels;
    }

    private JSONObject defaultCreateValues() {
        return JSONObject.of("roleName", "", "roleDesc", "", "userIds", List.of(), "postIds", List.of());
    }

    private JSONObject existingFormValues(String domainId, SysRole role, GovernancePanelCopy copy) {
        List<String> userIds = roleSvc.getRoleUsers(role.getId(), domainId).stream()
                .map(SysRoleUserRlt::getUserId).filter(Objects::nonNull).distinct().toList();
        List<String> postIds = roleSvc.getRolePosts(role.getId(), domainId).stream()
                .map(SysRolePostRlt::getPostId).filter(Objects::nonNull).distinct().toList();
        boolean reserved = DomainMemberPolicy.isReservedRole(role);
        return JSONObject.of(
                "roleName", Objects.toString(DomainMemberPolicy.displayName(reserved, role.getRoleName(), copy), ""),
                "roleDesc", Objects.toString(DomainMemberPolicy.roleDescription(reserved, role.getRoleDesc(), copy), ""),
                "userIds", userIds,
                "postIds", postIds);
    }

    private Set<String> reservedPolicyIds(String domainId) {
        if (authorizationStore == null) return Set.of();
        Set<String> result = new LinkedHashSet<>();
        try {
            Set<String> ids = authorizationStore.reservedPolicyIds(domainId);
            if (ids != null) result.addAll(ids);
        } catch (RuntimeException ignored) {
            // Mocked authorization stores may only stub domainPolicy(domainId).
        }
        try {
            var policy = authorizationStore.domainPolicy(domainId);
            if (policy != null && policy.policyId() != null) result.add(policy.policyId());
        } catch (RuntimeException ignored) {
            // Ignore when the domain has no reserved policy in unit tests.
        }
        return result;
    }

    private List<ObjectNode> validateForm(
            String domainId,
            SysRole existing,
            JSONObject values,
            List<SysUser> domainUsers,
            List<SysPost> domainPolicies,
            GovernancePanelCopy copy) {
        List<ObjectNode> errors = new ArrayList<>();
        String roleName = nonBlank(values.getString("roleName"));
        if (roleName == null) {
            errors.add(fieldError("/roleName", "required", copy.get("role.error.nameRequired")));
        } else if (roleName.length() > 50) {
            errors.add(fieldError("/roleName", "value_too_long", copy.get("role.error.nameTooLong")));
        } else if (roleSvc.hasRoleNameConflict(domainId, existing == null ? null : existing.getId(), roleName)) {
            errors.add(fieldError("/roleName", "already_exists", copy.get("role.error.nameExists")));
        }
        String roleDesc = values.getString("roleDesc");
        if (roleDesc != null && roleDesc.length() > 200) {
            errors.add(fieldError("/roleDesc", "value_too_long", copy.get("role.error.descTooLong")));
        }
        Set<String> validUserIds = domainUsers.stream().map(SysUser::getId).collect(Collectors.toSet());
        if (!validUserIds.containsAll(stringList(values.get("userIds")))) {
            errors.add(fieldError("/userIds", "invalid_option", copy.get("role.error.userInvalid")));
        }
        Set<String> validPolicyIds = domainPolicies.stream().map(SysPost::getId).collect(Collectors.toSet());
        if (!validPolicyIds.containsAll(stringList(values.get("postIds")))) {
            errors.add(fieldError("/postIds", "invalid_option", copy.get("role.error.policyInvalid")));
        }
        return errors;
    }

    private SysRole requireRole(String domainId, String roleId, GovernancePanelCopy copy) {
        SysRole role = nonBlank(roleId) == null ? null : roleDao.getById(roleId);
        if (role == null || !Objects.equals(domainId, role.getDomainId())) {
            throw new GovernancePanelRefusal("ROLE_NOT_FOUND", copy.get("role.error.notFound"));
        }
        return role;
    }

    private List<SysRole> domainRoles(String domainId) {
        return roleDao.queryList(CSysRole.builder().domainIdEqual(domainId).build()).stream()
                .filter(role -> !DomainMemberPolicy.isReservedRole(role))
                .sorted(Comparator.comparing(SysRole::getRoleName, Comparator.nullsLast(String::compareToIgnoreCase)))
                .toList();
    }

    private List<SysUser> domainUsers(String domainId) {
        Set<String> ids = membershipDao.queryList(CSysDomainMembership.builder().domainIdEqual(domainId).build())
                .stream().map(SysDomainMembership::getUserId).collect(Collectors.toCollection(LinkedHashSet::new));
        if (ids.isEmpty()) return List.of();
        return userDao.getByIds(ids).stream()
                .filter(u -> Objects.equals(1, u.getActive()) && Objects.equals(1, u.getEnable()))
                .sorted(Comparator.comparing(SysUser::getLoginCode, Comparator.nullsLast(String::compareToIgnoreCase)))
                .toList();
    }

    private List<SysPost> domainPolicies(String domainId) {
        return postDao.queryList(CSysPost.builder().domainIdEqual(domainId).build()).stream()
                .sorted(Comparator.comparing(SysPost::getSort, Comparator.nullsLast(Integer::compareTo))
                        .thenComparing(SysPost::getPostName, Comparator.nullsLast(String::compareToIgnoreCase)))
                .toList();
    }
}
