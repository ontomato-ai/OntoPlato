package io.ontomato.dataengine.service.sys.panel;

import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.describe;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.field;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.fieldError;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.jsonField;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.nonBlank;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.option;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.optionList;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.panelOption;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.recordQuery;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.ref;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.textControl;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.textField;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.validationMessage;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.sys.CSysDataPermission;
import io.ontomato.dataengine.dao.sys.CSysPost;
import io.ontomato.dataengine.dao.sys.CSysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysDataPermission;
import io.ontomato.dataengine.dao.sys.SysDataPermissionDao;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrantDao;
import io.ontomato.dataengine.service.PanelFormFields;
import io.ontomato.dataengine.service.sys.impl.MemberPermissionPolicyDirectory;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationWildcards;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.ObjectPermissionService;
import io.ontomato.dataengine.service.authorization.ObjectPermissionVocabulary;
import io.ontomato.dataengine.service.authorization.PolicyTypeLabels;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.bean.SysPostInfo;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.BooleanSupplier;
import java.util.function.Supplier;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** Panel owner for {@code platform:PermissionPolicy} (backed by {@code sys_post}). */
@Service
@RequiredArgsConstructor
public class PermissionPolicyGovernancePanelSvc {
    private static final String POLICY_TYPE = "platform:PermissionPolicy";
    private static final String ROLE_TYPE = "platform:Role";

    private static final Set<String> BASIC_FIELDS = Set.of("postName", "postType", "postDesc");
    private static final Set<String> BASIC_POINTERS = Set.of("/postName", "/postType", "/postDesc");
    private static final String MANAGEMENT_OPERATION_POINTER = "/" + PermissionPolicyObjectForm.MANAGEMENT_OPERATIONS_FIELD;
    private static final Pattern DATA_FIELD_POINTER = Pattern.compile(
            "/dataPermissions(?:/[^/]+(?:/(?:fieldPermissions|rowPermission))?)?");
    private static final Pattern ACTION_GRANT_POINTER = Pattern.compile(
            "/actionGrants(?:/\\d+(?:/(?:actionId|scopeKind|className|field))?)?");
    private static final Pattern MATRIX_GRANT_POINTER = Pattern.compile(
            "/(?:panelGrants|projectionGrants|componentGrants|applicationGrants|metricGrants|readFunctionGrants"
                    + "|agentGrants|actionEditGrants|workflowGrants|writeFunctionGrants|triggerGrants)(?:/[^/]+)?");
    private static final JSONObject TYPE_SCHEMA = JSONObject.of("type", "integer",
            "enum", JSONArray.of(PolicyTypes.MANAGEMENT, PolicyTypes.BUSINESS_DATA, PolicyTypes.OBJECT));

    private final PostSvc postSvc;
    private final PermissionPolicyDataForm dataForm;
    private final PermissionPolicyObjectForm objectForm;
    private final AuthorizationService authorizationService;
    private final AuthorizationPolicies authorizationPolicies;
    private final JdbcAuthorizationStore authorizationStore;
    private final DomainMemberPolicy domainMemberPolicy;
    private final SysPostDao postDao;
    private final SysRoleDao roleDao;
    private final SysRolePostRltDao rolePostDao;
    private final SysDataPermissionDao dataPermissionDao;
    private final WorkflowStepGrantDao workflowStepGrantDao;
    private final ActionDao actionDao;
    private final MemberPermissionPolicyDirectory policyDirectory;
    private final ObjectPermissionService objectPermissionService;

    public JSONObject options(String domainId, GovernancePanelCopy copy) {
        List<SysPost> policies = domainPolicies(domainId);
        Set<String> reserved = reservedPolicyIdsFor(domainId, policies.stream().map(SysPost::getId).toList());
        JSONArray opts = new JSONArray();
        for (SysPost post : policies) {
            opts.add(panelOption(post.getId(), post.getId(),
                    DomainMemberPolicy.displayName(reserved.contains(post.getId()), post.getPostName(), copy),
                    optionDescription(post, copy), null));
        }
        return optionList(opts, opts.size());
    }

    public JSONObject objectPolicyOptions(String domainId, GovernancePanelCopy copy) {
        String objectTypeLabel = typeLabel(PolicyTypes.OBJECT, copy);
        JSONArray opts = new JSONArray();
        for (AuthorizationPolicies.ObjectPolicyCandidate candidate : authorizationPolicies.objectPolicyCandidates(domainId)) {
            opts.add(panelOption(candidate.id(), candidate.id(), candidate.name(), objectTypeLabel, null));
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
        Map<String, SysPost> byId = postDao.getByIds(ids).stream()
                .filter(p -> Objects.equals(domainId, p.getDomainId()))
                .collect(Collectors.toMap(SysPost::getId, p -> p));
        Set<String> reserved = reservedPolicyIdsFor(domainId, byId.keySet());
        JSONArray opts = new JSONArray();
        for (String id : ids) {
            SysPost post = byId.get(id);
            if (post != null) {
                opts.add(panelOption(post.getId(), post.getId(),
                        DomainMemberPolicy.displayName(reserved.contains(post.getId()), post.getPostName(), copy),
                        optionDescription(post, copy), null));
            }
        }
        return optionList(opts, opts.size());
    }

    public long count(String domainId) {
        return policyDirectory.countInDomain(domainId);
    }

    public record QueryWithDeleteReasons(JSONObject value, Map<String, String> deleteReasons) {}

    private record QueryPage(JSONObject value, Set<String> pageIds, Map<String, Long> childCounts) {}

    public JSONObject query(String domainId, String search, int pageNum, int pageSize, GovernancePanelCopy copy) {
        return queryPage(domainId, search, pageNum, pageSize, copy).value();
    }

    public QueryWithDeleteReasons queryWithDeleteReasons(String domainId, String search, int pageNum, int pageSize,
            GovernancePanelCopy copy) {
        QueryPage result = queryPage(domainId, search, pageNum, pageSize, copy);
        Set<String> reservedPolicies = reservedPolicies(domainId, result.pageIds());
        Map<String, String> reasons = new LinkedHashMap<>();
        for (String id : result.pageIds()) {
            reasons.put(id, deleteReason(reservedPolicies.contains(id), () -> result.childCounts().containsKey(id), copy));
        }
        return new QueryWithDeleteReasons(result.value(), reasons);
    }

    private QueryPage queryPage(String domainId, String search, int pageNum, int pageSize, GovernancePanelCopy copy) {
        int safePage = Math.max(1, pageNum);
        int safeSize = Math.max(1, Math.min(100, pageSize));
        Page<SysPostInfo> page = postSvc.getPostPage(safePage, safeSize, nonBlank(search), domainId);
        List<SysPost> allPolicies = domainPolicies(domainId);
        Map<String, SysPost> byId = allPolicies.stream().collect(Collectors.toMap(SysPost::getId, p -> p));
        Map<String, Long> childCounts = allPolicies.stream()
                .filter(p -> p.getParentId() != null && !SystemUtils.ROOT_PARENT_ID.equals(p.getParentId()))
                .collect(Collectors.groupingBy(SysPost::getParentId, Collectors.counting()));
        Set<String> pageIds = page.getData().stream().map(SysPost::getId).collect(Collectors.toCollection(LinkedHashSet::new));
        Map<String, Long> roleCounts = pageIds.isEmpty() ? Map.of() : rolePostDao
                .queryList(CSysRolePostRlt.builder().postIds(pageIds).build()).stream()
                .collect(Collectors.groupingBy(SysRolePostRlt::getPostId, Collectors.counting()));

        var counts = permissionCounts(domainId, pageIds);
        Set<String> reservedIds = reservedPolicyIdsFor(domainId, allPolicies.stream().map(SysPost::getId).toList());
        Map<String, String> labels = fieldLabels(copy);
        JSONArray rows = new JSONArray();
        for (SysPostInfo post : page.getData()) {
            SysPost parent = byId.get(post.getParentId());
            rows.add(toRecord(
                    post,
                    parent,
                    parent != null && reservedIds.contains(parent.getId()),
                    roleCounts.getOrDefault(post.getId(), 0L).intValue(),
                    childCounts.getOrDefault(post.getId(), 0L).intValue(),
                    reservedIds.contains(post.getId()),
                    null,
                    null,
                    counts, labels, copy));
        }
        return new QueryPage(recordQuery(rows, page.getTotalRows()), pageIds, childCounts);
    }

    public JSONObject record(String domainId, String policyId, GovernancePanelCopy copy) {
        SysPost post = requirePolicy(domainId, policyId, copy);
        SysPost parent = post.getParentId() != null && !SystemUtils.ROOT_PARENT_ID.equals(post.getParentId())
                ? postDao.getById(post.getParentId()) : null;
        if (parent != null && !Objects.equals(domainId, parent.getDomainId())) parent = null;

        Set<String> roleIds = policyRoleIds(domainId, policyId);
        Map<String, SysRole> rolesById = roleIds.isEmpty() ? Map.of() : roleDao.getByIds(roleIds).stream()
                .filter(role -> Objects.equals(domainId, role.getDomainId()))
                .collect(Collectors.toMap(SysRole::getId, r -> r));
        JSONArray sharedRoles = new JSONArray();
        for (String roleId : roleIds) {
            SysRole role = rolesById.get(roleId);
            sharedRoles.add(ref(ROLE_TYPE, role.getId(), DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName(), copy)));
        }

        JSONArray workflowStepGrants = policyType(post) == PolicyTypes.OBJECT
                ? workflowStepGrantViews(domainId, roleIds, rolesById, copy)
                : new JSONArray();

        int childCount = postDao.queryList(CSysPost.builder().domainIdEqual(domainId).parentIdEqual(policyId).build()).size();
        boolean isDefault = isReservedPolicy(domainId, policyId);
        boolean parentReserved = parent != null && isReservedPolicy(domainId, parent.getId());
        return toRecord(
                post, parent, parentReserved, sharedRoles.size(), childCount, isDefault,
                sharedRoles, workflowStepGrants, permissionCounts(domainId, Set.of(policyId)),
                fieldLabels(copy), copy);
    }

    private Set<String> policyRoleIds(String domainId, String policyId) {
        return authorizationStore.policyRoleIds(domainId, policyId);
    }

    private Map<String, SysRole> policyRolesById(String domainId, Set<String> roleIds) {
        return roleIds.isEmpty() ? Map.of() : roleDao.getByIds(roleIds).stream()
                .filter(role -> Objects.equals(domainId, role.getDomainId()))
                .collect(Collectors.toMap(SysRole::getId, r -> r));
    }

    private record PermissionCounts(
            Map<String, Long> managementOperations,
            Map<String, Long> objectGrants,
            Map<String, Long> dataRules,
            Set<String> allManagement,
            Map<String, List<AuthorizationWildcards.GrantSummary>> wildcards) {}

    private PermissionCounts permissionCounts(String domainId, Set<String> ids) {
        if (ids.isEmpty()) return new PermissionCounts(Map.of(), Map.of(), Map.of(), Set.of(), Map.of());
        return new PermissionCounts(
                authorizationStore.countManagementOperationsByPolicy(domainId, ids),
                authorizationStore.countObjectGrantsByPolicy(domainId, ids),
                dataPermissionDao.queryList(CSysDataPermission.builder().postIds(ids).build()).stream()
                        .collect(Collectors.groupingBy(SysDataPermission::getPostId, Collectors.counting())),
                authorizationStore.domainManagementOperations(domainId).entrySet().stream()
                        .filter(entry -> ids.contains(entry.getKey()) && entry.getValue().contains(AuthorizationWildcards.ALL))
                        .map(Map.Entry::getKey).collect(Collectors.toSet()),
                authorizationStore.policyObjectGrants(domainId, ids).entrySet().stream()
                        .collect(Collectors.toMap(Map.Entry::getKey, entry -> AuthorizationWildcards.summarize(entry.getValue()))));
    }

    public JSONObject form(User actor, String policyId, JSONObject draft, GovernancePanelCopy copy) {
        return form(actor, policyId, draft, null, copy);
    }

    public JSONObject form(User actor, String policyId, JSONObject draft, JSONObject workbenchCatalog, GovernancePanelCopy copy) {
        return form(actor.getDomainId(), () -> subjectContext(actor), policyId, draft, () -> workbenchCatalog, copy);
    }

    public JSONObject form(SubjectContext subject, String policyId, JSONObject draft, JSONObject workbenchCatalog, GovernancePanelCopy copy) {
        return form(subject.identity().domainId(), () -> subject, policyId, draft, () -> workbenchCatalog, copy);
    }

    JSONObject formWithCatalog(SubjectContext subject, String policyId, JSONObject draft,
            Supplier<JSONObject> workbenchCatalog, GovernancePanelCopy copy) {
        return form(subject.identity().domainId(), () -> subject, policyId, draft, workbenchCatalog, copy);
    }

    private JSONObject form(String domainId, Supplier<SubjectContext> subject, String policyId, JSONObject draft,
            Supplier<JSONObject> workbenchCatalog, GovernancePanelCopy copy) {
        SysPost existing = nonBlank(policyId) == null ? null : requirePolicy(domainId, policyId, copy);
        boolean isDefault = existing != null && isReservedPolicy(domainId, existing.getId());
        JSONObject values = basicValues(existing, isDefault, copy);

        JSONArray fields = JSONArray.of(
                textField("/postName", copy.get("policy.field.postName"), false, 100, null, true, isDefault,
                        isDefault ? copy.get("policy.readonly.domainMemberName") : null, null, null),
                field("/postType", copy.get("policy.field.postType"),
                        JSONObject.of("kind", "select", "options", JSONArray.of(
                                option(PolicyTypes.MANAGEMENT, copy.get("policy.type.management")),
                                option(PolicyTypes.OBJECT, copy.get("policy.type.object")),
                                option(PolicyTypes.BUSINESS_DATA, copy.get("policy.type.businessData"))),
                                "multiple", false, "presentation", "radio"),
                        TYPE_SCHEMA, true, existing != null,
                        existing == null ? null : copy.get("policy.readonly.postTypeImmutable"),
                        null, null, 1, null, false),
                textField("/postDesc", copy.get("policy.field.postDesc"), true, 500, 3, false, false, null, null, null));

        if (draft != null) {
            for (String key : BASIC_FIELDS) {
                if (draft.containsKey(key)) values.put(key, draft.get(key));
            }
        }
        int type = existing == null ? values.getIntValue("postType") : policyType(existing);
        if (type == PolicyTypes.MANAGEMENT) {
            SubjectContext ctx = subject.get();
            objectForm.describeManagementOperations(authorizationPolicies.managementOperationCatalog(copy),
                    existing == null ? Set.of() : authorizationPolicies.listManagementOperations(ctx, policyId), draft, copy, fields, values);
        } else if (existing != null && policyType(existing) == PolicyTypes.OBJECT) {
            SubjectContext ctx = subject.get();
            List<ObjectGrant> savedGrants = authorizationPolicies.listObjectGrants(ctx, policyId);
            Map<Verb, String> restrictions = authorizationPolicies.objectGrantRestrictions(ctx, policyId);
            objectForm.describeObjectGrants(ctx, savedGrants, restrictions, draft, workbenchCatalog.get(), copy, fields, values);
        } else if (type == PolicyTypes.BUSINESS_DATA) {
            boolean savedFullData = existing != null && PolicyTypes.isFullData(type, existing.getFullData());
            boolean fullData = draft != null && draft.get("fullData") instanceof Boolean value ? value : savedFullData;
            dataForm.describe(domainId, savedFullData ? null : policyId, fullData,
                    draft == null ? null : draft.getJSONObject("dataPermissions"),
                    copy, fields, values);
        }
        if (existing != null) {
            Set<String> roleIds = policyRoleIds(domainId, existing.getId());
            values.put("usageRoleCount", roleIds.size());
            values.put("usageUserCount", countAffectedUsers(domainId, roleIds));
            JSONArray usageRoles = new JSONArray();
            Map<String, SysRole> rolesById = policyRolesById(domainId, roleIds);
            for (String roleId : roleIds) {
                SysRole role = rolesById.get(roleId);
                usageRoles.add(JSONObject.of("id", role.getId(), "name", DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName(), copy)));
            }
            values.put("usageRoles", usageRoles);
        }

        List<ObjectNode> errors = new ArrayList<>();
        if (draft != null) {
            validateBasic(existing, isDefault, values, errors, copy);
        }

        JSONObject properties = new JSONObject();
        for (Object entry : fields) {
            JSONObject field = (JSONObject) entry;
            properties.put(field.getString("path").substring(1), field.getJSONObject("valueSchema"));
        }
        return describe(fields, null, values, errors, "/panel/governance/policies/save",
                JSONObject.of("type", "object", "properties", properties, "required", JSONArray.of("postName", "postType")));
    }

    public JSONObject usage(User actor, String policyId, GovernancePanelCopy copy) {
        String domainId = actor.getDomainId();
        SysPost existing = requirePolicy(domainId, policyId, copy);
        Set<String> roleIds = policyRoleIds(domainId, existing.getId());
        int userCount = countAffectedUsers(domainId, roleIds);
        JSONArray roles = new JSONArray();
        Map<String, SysRole> rolesById = policyRolesById(domainId, roleIds);
        for (String roleId : roleIds) {
            SysRole role = rolesById.get(roleId);
            roles.add(JSONObject.of("id", role.getId(), "name", DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName(), copy)));
        }
        return JSONObject.of(
                "roleCount", roleIds.size(),
                "userCount", userCount,
                "roles", roles,
                "kindLabels", PermissionPolicyGrantVocabulary.kindLabels(copy),
                "verbLabels", PermissionPolicyGrantVocabulary.verbLabels(copy));
    }

    private int countAffectedUsers(String domainId, Set<String> roleIds) {
        if (roleIds.isEmpty()) return 0;
        return objectPermissionService.countPolicyAffectedUsers(domainId, roleIds);
    }

    public JSONObject objectGrantCandidates(
            User actor,
            String policyId,
            String fieldName,
            JSONObject draft,
            String keyword,
            JSONObject workbenchCatalog,
            GovernancePanelCopy copy) {
        return objectGrantCandidates(actor.getDomainId(), () -> subjectContext(actor), policyId, fieldName,
                draft, keyword, workbenchCatalog, copy);
    }

    public JSONObject objectGrantCandidates(
            SubjectContext subject, String policyId, String fieldName, JSONObject draft, String keyword,
            JSONObject workbenchCatalog, GovernancePanelCopy copy) {
        return objectGrantCandidates(subject.identity().domainId(), () -> subject, policyId, fieldName,
                draft, keyword, workbenchCatalog, copy);
    }

    private JSONObject objectGrantCandidates(
            String domainId, Supplier<SubjectContext> subject, String policyId, String fieldName, JSONObject draft,
            String keyword, JSONObject workbenchCatalog, GovernancePanelCopy copy) {
        SysPost existing = requirePolicy(domainId, policyId, copy);
        if (policyType(existing) != PolicyTypes.OBJECT) {
            throw new GovernancePanelRefusal("POLICY_NOT_OBJECT_TYPE", copy.get("policy.error.notObjectType"));
        }
        SubjectContext ctx = subject.get();
        List<ObjectGrant> savedGrants = authorizationPolicies.listObjectGrants(ctx, policyId);
        Map<Verb, String> restrictions = authorizationPolicies.objectGrantRestrictions(ctx, policyId);
        JSONArray candidates = objectForm.objectGrantCandidates(
                ctx, fieldName, savedGrants, restrictions, draft, workbenchCatalog, copy);
        boolean allKinds = fieldName == null || fieldName.isBlank() || "all".equals(fieldName);
        String needle = keyword == null ? "" : keyword.trim().toLowerCase(Locale.ROOT);
        JSONArray options = new JSONArray();
        for (int i = 0; i < candidates.size(); i++) {
            JSONObject item = candidates.getJSONObject(i);
            String id = item.getString("id");
            String label = item.getString("label");
            String description = item.getString("description");
            String kindLabel = item.getString("kindLabel");
            if (!needle.isEmpty()
                    && !id.toLowerCase(Locale.ROOT).contains(needle)
                    && !label.toLowerCase(Locale.ROOT).contains(needle)
                    && (description == null || !description.toLowerCase(Locale.ROOT).contains(needle))
                    && (kindLabel == null || !kindLabel.toLowerCase(Locale.ROOT).contains(needle))) continue;
            String optionDescription = allKinds && nonBlank(kindLabel) != null
                    ? (nonBlank(description) != null ? kindLabel + " · " + description : kindLabel)
                    : description;
            options.add(panelOption(id, id, label, optionDescription, null));
        }
        return optionList(options, options.size());
    }

    public JSONObject dataClassCandidates(
            String domainId, String policyId, JSONObject values, String keyword, GovernancePanelCopy copy) {
        SysPost existing = requirePolicy(domainId, policyId, copy);
        if (policyType(existing) != PolicyTypes.BUSINESS_DATA) {
            throw new GovernancePanelRefusal("POLICY_NOT_DATA_TYPE", copy.get("policy.error.notDataType"));
        }
        boolean savedFullData = PolicyTypes.isFullData(policyType(existing), existing.getFullData());
        if (values != null && Boolean.TRUE.equals(values.get("fullData"))
                || savedFullData && (values == null || !Boolean.FALSE.equals(values.get("fullData")))) {
            return JSONObject.of("options", new JSONArray(), "total", 0);
        }
        JSONArray options = dataForm.dataClassCandidates(
                domainId, savedFullData ? null : policyId, values == null ? null : values.getJSONObject("dataPermissions"), keyword, copy);
        return JSONObject.of("options", options, "total", options.size());
    }

    @Transactional
    public JSONObject save(User actor, JSONObject request, GovernancePanelCopy copy) {
        String domainId = actor.getDomainId();
        String id = nonBlank(request.getString("id"));
        SysPost existing = id == null ? null : requirePolicy(domainId, id, copy);
        boolean isDefault = existing != null && isReservedPolicy(domainId, existing.getId());
        List<ObjectNode> errors = new ArrayList<>();
        JSONObject patch = submittedValues(request, existing, errors, copy);
        JSONObject basic = basicValues(existing, isDefault, copy);
        for (String key : BASIC_FIELDS) {
            if (patch.containsKey(key)) basic.put(key, patch.get(key));
        }
        boolean saveBasic = existing == null || patch.containsKey("fullData") || BASIC_FIELDS.stream().anyMatch(patch::containsKey);
        boolean oldFullData = existing != null && PolicyTypes.isFullData(policyType(existing), existing.getFullData());
        boolean fullData = booleanField(patch, "fullData", oldFullData, errors, copy);
        if (saveBasic) {
            validateBasic(existing, isDefault, basic, errors, copy);
        }

        AuthorizationService.SubjectContext ctx = null;
        List<String> managementOperations = null;
        PermissionPolicyObjectForm.ObjectGrantChanges objectGrantChanges = null;
        List<PermissionPolicyDataForm.RuleChange> rules = List.of();

        if (patch.containsKey(PermissionPolicyObjectForm.MANAGEMENT_OPERATIONS_FIELD)
                || patch.containsKey("allManagementOperations")) {
            ctx = subjectContext(actor);
            boolean all = booleanField(patch, "allManagementOperations", false, errors, copy);
            managementOperations = all ? List.of(AuthorizationWildcards.ALL) : objectForm.parseManagementOperations(
                    patch.getOrDefault(PermissionPolicyObjectForm.MANAGEMENT_OPERATIONS_FIELD, List.of()), errors, copy);
            if (Boolean.FALSE.equals(patch.get("allManagementOperations"))
                    && managementOperations.contains(AuthorizationWildcards.ALL)) {
                errors.add(fieldError(MANAGEMENT_OPERATION_POINTER, "invalid_option", copy.get("policy.error.invalidField")));
            }
        }

        boolean hasObjectGrantChanges = PermissionPolicyObjectForm.OBJECT_GRANT_FIELDS.stream().anyMatch(patch::containsKey)
                || request.get("entryCompanionChanges") != null;
        if (hasObjectGrantChanges) {
            ctx = ctx == null ? subjectContext(actor) : ctx;
            List<ObjectGrant> currentGrants = authorizationPolicies.listObjectGrants(ctx, id);
            Map<Verb, String> restrictions = authorizationPolicies.objectGrantRestrictions(ctx, id);
            objectGrantChanges = objectForm.diffObjectGrantChanges(
                    domainId, id, currentGrants, restrictions, patch, partialMatrixFields(request),
                    request.get("entryCompanionChanges"), errors, copy);
        }

        if (patch.containsKey("dataPermissions")) {
            if (!fullData) {
                rules = dataForm.changes(domainId, oldFullData ? null : id, patch.get("dataPermissions"), errors, copy);
            } else if (!patch.containsKey("fullData")) {
                errors.add(fieldError("/dataPermissions", "invalid_option", copy.get("policy.readonly.fullData")));
            }
        }
        if (!errors.isEmpty()) throw invalidForm(errors, copy);

        if (saveBasic) {
            SysPost post = new SysPost();
            post.setId(id);
            post.setDomainId(domainId);
            post.setPostName(isDefault ? existing.getPostName() : basic.getString("postName").trim());
            post.setPostDesc(Objects.toString(basic.get("postDesc"), ""));
            post.setPostType(basic.getInteger("postType"));
            post.setFullData(fullData ? 1 : 0);
            // The page carries no parent or sort control: both keep what the row already stores (root and 0 when new).
            post.setParentId(existing == null ? SystemUtils.ROOT_PARENT_ID : parentId(existing));
            post.setSort(existing == null || existing.getSort() == null ? 0 : existing.getSort());
            id = postSvc.saveOrUpdate(post, copy.tag());
        }
        if (managementOperations != null) {
            authorizationPolicies.replaceManagementOperations(ctx, id, managementOperations);
        }
        if (objectGrantChanges != null && !objectGrantChanges.isEmpty()) {
            try {
                authorizationPolicies.applyObjectGrantChanges(ctx, id, objectGrantChanges.toRemove(), objectGrantChanges.toAdd());
            } catch (AuthorizationPolicies.InvalidGrantTarget error) {
                var target = error.target();
                String path = PermissionPolicyGrantVocabulary.inTab(PermissionPolicyGrantVocabulary.Tab.OBJECT).stream()
                        .filter(grant -> grant.kind() == target.kind()).findFirst()
                        .map(grant -> "/" + grant.field())
                        .orElse("/entryIds");
                throw invalidForm(List.of(fieldError(path, "target_unavailable",
                        copy.format("policy.error.targetMissing", Map.of("kind", target.kind().name(), "id", target.id())))), copy);
            }
        }
        dataForm.save(domainId, id, rules, copy);
        return JSONObject.of("id", id);
    }

    private JSONObject submittedValues(JSONObject request, SysPost existing, List<ObjectNode> errors, GovernancePanelCopy copy) {
        List<String> pointers = new ArrayList<>();
        if (!request.containsKey("submittedFields")) {
            for (String key : request.keySet()) {
                if (!"id".equals(key) && !"entryCompanionChanges".equals(key)) {
                    pointers.add("/" + PanelFormFields.pointer(key));
                }
            }
        } else if (request.get("submittedFields") instanceof List<?> submitted) {
            for (Object pointer : submitted) {
                if (pointer instanceof String path && path.matches("(?:/(?:[^~/]|~[01])+)+")) {
                    pointers.add(path);
                } else {
                    errors.add(fieldError("/submittedFields", "invalid_option", copy.get("policy.error.invalidField")));
                }
            }
        } else {
            errors.add(fieldError("/submittedFields", "invalid_option", copy.get("policy.error.invalidField")));
        }
        List<String> allowed = new ArrayList<>();
        Integer requestedType = existing != null ? Integer.valueOf(policyType(existing))
                : request.get("postType") instanceof Integer type ? type : null;
        for (String pointer : pointers) {
            boolean appliesToPolicy = requestedType != null && switch (requestedType) {
                case PolicyTypes.MANAGEMENT -> MANAGEMENT_OPERATION_POINTER.equals(pointer) || "/allManagementOperations".equals(pointer);
                case PolicyTypes.OBJECT -> existing != null && (PermissionPolicyObjectForm.OBJECT_GRANT_POINTERS.contains(pointer)
                        || MATRIX_GRANT_POINTER.matcher(pointer).matches()
                        || ACTION_GRANT_POINTER.matcher(pointer).matches());
                default -> "/fullData".equals(pointer) || DATA_FIELD_POINTER.matcher(pointer).matches();
            };
            if (BASIC_POINTERS.contains(pointer) || appliesToPolicy) {
                allowed.add(pointer);
            } else if (existing != null && belongsToOtherType(existing, pointer)) {
                errors.add(fieldError(pointer, "invalid_value",
                        copy.format("policy.error.otherType", Map.of("type", typeLabel(policyType(existing), copy)))));
            } else {
                errors.add(fieldError(pointer, "invalid_option", copy.get("policy.error.invalidField")));
            }
        }
        // Apply broad paths before leaf paths when a caller submits both.
        allowed.sort(Comparator.comparingInt(String::length));
        return PanelFormFields.withSubmitted(new JSONObject(), request, allowed);
    }

    private static Set<String> partialMatrixFields(JSONObject request) {
        if (!(request.get("submittedFields") instanceof List<?> paths)) return Set.of();
        var complete = new LinkedHashSet<String>();
        var partial = new LinkedHashSet<String>();
        for (Object raw : paths) {
            if (!(raw instanceof String path) || !MATRIX_GRANT_POINTER.matcher(path).matches()) continue;
            int slash = path.indexOf('/', 1);
            if (slash < 0) complete.add(path.substring(1));
            else partial.add(path.substring(1, slash));
        }
        partial.removeAll(complete);
        return partial;
    }

    private static boolean booleanField(JSONObject patch, String key, boolean saved, List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        if (!patch.containsKey(key)) return saved;
        if (patch.get(key) instanceof Boolean submitted) return submitted;
        errors.add(fieldError("/" + key, "invalid_value", copy.get("policy.error.invalidField")));
        return saved;
    }

    private static JSONObject basicValues(SysPost existing, boolean isDefault, GovernancePanelCopy copy) {
        return existing == null
                ? JSONObject.of("postName", "", "postType", PolicyTypes.MANAGEMENT, "postDesc", "")
                : JSONObject.of(
                        "postName", Objects.toString(DomainMemberPolicy.displayName(isDefault, existing.getPostName(), copy), ""),
                        "postType", policyType(existing),
                        "postDesc", Objects.toString(existing.getPostDesc(), ""));
    }

    private void validateBasic(
            SysPost existing,
            boolean isDefault,
            JSONObject values,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        Object rawName = values.get("postName");
        if (!(rawName instanceof String name) || name.isBlank()) {
            errors.add(fieldError("/postName", "required", copy.get("policy.error.nameRequired")));
        } else if (isDefault
                && !Objects.equals(name.trim(), DomainMemberPolicy.domainWideDisplayName(copy))
                && !Objects.equals(name.trim(), existing.getPostName())) {
            errors.add(fieldError("/postName", "invalid_option", copy.get("policy.readonly.domainMemberName")));
        } else if (name.length() > 100) {
            errors.add(fieldError("/postName", "value_too_long", PanelFormFields.valueTooLongMessage(copy.tag(), 100)));
        }

        Object desc = values.get("postDesc");
        if (desc != null && (!(desc instanceof String text) || text.length() > 500)) {
            errors.add(fieldError("/postDesc", "value_too_long", PanelFormFields.valueTooLongMessage(copy.tag(), 500)));
        }

        Object type = values.get("postType");
        if (!(type instanceof Integer selectedType) || !postSvc.isKnownPolicyType(selectedType)) {
            errors.add(fieldError("/postType", "invalid_option", copy.get("policy.error.typeInvalid")));
        } else if (existing != null && !Objects.equals(policyType(existing), type)) {
            errors.add(fieldError("/postType", "invalid_option", copy.get("policy.readonly.postTypeImmutable")));
        }

    }

    /** A field that carries another policy type's content: the owner refuses it instead of dropping it. */
    private static boolean belongsToOtherType(SysPost existing, String pointer) {
        boolean managementField = MANAGEMENT_OPERATION_POINTER.equals(pointer) || "/allManagementOperations".equals(pointer);
        boolean objectField = PermissionPolicyObjectForm.OBJECT_GRANT_POINTERS.contains(pointer)
                || pointer.equals("/" + PermissionPolicyObjectForm.ENTRIES_FIELD)
                || MATRIX_GRANT_POINTER.matcher(pointer).matches()
                || ACTION_GRANT_POINTER.matcher(pointer).matches();
        boolean dataField = "/fullData".equals(pointer) || DATA_FIELD_POINTER.matcher(pointer).matches();
        return switch (policyType(existing)) {
            case PolicyTypes.MANAGEMENT -> objectField || dataField;
            case PolicyTypes.OBJECT -> managementField || dataField;
            default -> managementField || objectField;
        };
    }

    private static int policyType(SysPost post) {
        return post.getPostType() == null ? PolicyTypes.MANAGEMENT : post.getPostType();
    }

    private static String parentId(SysPost post) {
        return post == null || post.getParentId() == null ? SystemUtils.ROOT_PARENT_ID : post.getParentId();
    }

    static GovernancePanelRefusal invalidForm(List<ObjectNode> errors, GovernancePanelCopy copy) {
        return new GovernancePanelRefusal("POLICY_INVALID_INPUT",
                validationMessage(errors, copy.get("policy.error.invalidForm")), errors);
    }

    static JSONObject formField(String path, String label, JSONObject control, JSONObject schema, boolean required) {
        return PanelFormFields.field(path, label, control, schema, required, false, null, null, false);
    }

    private AuthorizationService.SubjectContext subjectContext(User actor) {
        return authorizationService.resolveSubject(new AuthorizationService.VerifiedIdentity(
                actor.getDomainId(), actor.getId(), AuthorizationService.CredentialLimit.UNRESTRICTED));
    }

    private String defaultObjectPolicyId(String domainId) {
        if (domainMemberPolicy == null) return null;
        try {
            return domainMemberPolicy.require(domainId).policyId();
        } catch (RuntimeException ignored) {
            return null;
        }
    }

    private JSONArray workflowStepGrantViews(
            String domainId,
            Set<String> roleIds,
            Map<String, SysRole> rolesById,
            GovernancePanelCopy copy) {
        if (roleIds.isEmpty() || workflowStepGrantDao == null) return new JSONArray();
        List<WorkflowStepGrantDao.Entry> entries = workflowStepGrantDao.inDomain(domainId).stream()
                .filter(entry -> entry.inForce() && roleIds.contains(entry.grant().roleId()))
                .toList();
        if (entries.isEmpty()) return new JSONArray();

        Map<String, String> actionNames = new HashMap<>();
        if (actionDao != null) {
            for (Object[] row : actionDao.queryList(null, null, null, domainId)) {
                if (row != null && row.length > 0 && row[0] instanceof Action action && action.getId() != null) {
                    actionNames.put(action.getId(), nonBlank(action.getName()) != null ? action.getName() : action.getId());
                }
            }
        }

        JSONArray result = new JSONArray();
        for (WorkflowStepGrantDao.Entry entry : entries) {
            var grant = entry.grant();
            SysRole role = rolesById.get(grant.roleId());
            JSONObject item = new JSONObject();
            item.put("workflowId", grant.workflowId());
            item.put("activeVersion", grant.activeVersion());
            item.put("stepNo", grant.stepNo());
            item.put("roleId", grant.roleId());
            item.put("roleName", DomainMemberPolicy.displayName(DomainMemberPolicy.isReservedRole(role), role.getRoleName(), copy));
            item.put("actionId", grant.actionId());
            item.put("actionName", actionNames.getOrDefault(grant.actionId(), grant.actionId()));
            item.put("scopeKind", grant.scope() == null ? "all" : grant.scope().kind().name());
            item.put("scopeLabel", grant.scope() == null
                    ? ObjectPermissionVocabulary.scopeKindLabel(io.ontomato.dataengine.bean.workflow.GrantScope.Kind.all, copy)
                    : ObjectPermissionVocabulary.scopeLabel(grant.scope(), copy));
            item.put("sourceLabel", copy.get("policy.workflowStep.source"));
            result.add(item);
        }
        return result;
    }

    private boolean isReservedPolicy(String domainId, String policyId) {
        if (domainMemberPolicy == null || policyId == null) return false;
        if (domainMemberPolicy.isReservedPolicy(domainId, policyId)) return true;
        return Objects.equals(defaultObjectPolicyId(domainId), policyId);
    }

    private Set<String> reservedPolicyIdsFor(String domainId, Collection<String> ids) {
        Set<String> result = new LinkedHashSet<>();
        if (domainMemberPolicy != null) {
            Set<String> domainReserved = domainMemberPolicy.reservedPolicyIds(domainId);
            if (domainReserved != null) result.addAll(domainReserved);
        }
        String defaultId = defaultObjectPolicyId(domainId);
        if (defaultId != null) result.add(defaultId);
        return result;
    }

    private Set<String> reservedPolicies(String domainId, Collection<String> ids) {
        return domainMemberPolicy == null || ids.isEmpty() ? Set.of() : domainMemberPolicy.reservedPolicyIds(domainId, ids);
    }

    private static String deleteReason(boolean reserved, BooleanSupplier hasChildren, GovernancePanelCopy copy) {
        if (reserved) return copy.get("policy.unavailable.domainMemberDefault");
        if (hasChildren.getAsBoolean()) return copy.get("policy.unavailable.hasChildren");
        return null;
    }

    public JSONObject deleteRefusal(String domainId, String policyId, GovernancePanelCopy copy) {
        requirePolicy(domainId, policyId, copy);
        boolean reserved = domainMemberPolicy != null && domainMemberPolicy.isReservedPolicy(domainId, policyId);
        return JSONObject.of("reason", deleteReason(reserved,
                () -> !postDao.queryList(1, 1, CSysPost.builder().domainIdEqual(domainId).parentIdEqual(policyId).build()).isEmpty(),
                copy));
    }

    public JSONObject delete(String domainId, String policyId, GovernancePanelCopy copy) {
        requirePolicy(domainId, policyId, copy);
        if (domainMemberPolicy != null && domainMemberPolicy.isReservedPolicy(domainId, policyId)) {
            throw new GovernancePanelRefusal("POLICY_DOMAIN_MEMBER_DEFAULT", copy.get("policy.unavailable.domainMemberDefault"));
        }
        if (!postDao.queryList(1, 1, CSysPost.builder().domainIdEqual(domainId).parentIdEqual(policyId).build()).isEmpty()) {
            throw new GovernancePanelRefusal("POLICY_HAS_CHILDREN", copy.get("policy.unavailable.hasChildren"));
        }
        postSvc.deleteById(policyId, domainId);
        return JSONObject.of("id", policyId);
    }

    private JSONObject toRecord(
            SysPost post,
            SysPost parent,
            boolean parentReserved,
            int roleCount,
            int childCount,
            boolean isDomainMemberDefault,
            JSONArray sharedRoles,
            JSONArray workflowStepGrants,
            PermissionCounts counts,
            Map<String, String> labels,
            GovernancePanelCopy copy) {
        String displayName = Objects.toString(DomainMemberPolicy.displayName(isDomainMemberDefault, post.getPostName(), copy), "");
        JSONObject fields = new JSONObject();
        fields.put("postId", post.getId());
        fields.put("postName", displayName);
        fields.put("postDesc", Objects.toString(post.getPostDesc(), ""));
        int resolvedPostType = policyType(post);
        fields.put("postType", resolvedPostType);
        fields.put("postTypeLabel", typeLabel(resolvedPostType, copy));
        fields.put("applicablePermissionScopes", List.of(switch (resolvedPostType) {
            case PolicyTypes.BUSINESS_DATA -> "data";
            case PolicyTypes.OBJECT -> "object";
            default -> "management";
        }));
        fields.put("isDomainMemberDefault", isDomainMemberDefault);
        if (isDomainMemberDefault) {
            fields.put("defaultPolicyBadge", copy.get("policy.badge.domainMemberDefault"));
        }
        fields.put("parentId", post.getParentId() == null ? SystemUtils.ROOT_PARENT_ID : post.getParentId());
        if (parent != null) {
            fields.put("parent", ref(POLICY_TYPE, parent.getId(),
                    DomainMemberPolicy.displayName(parentReserved, parent.getPostName(), copy)));
        }
        fields.put("sort", post.getSort() == null ? 0 : post.getSort());
        boolean fullData = PolicyTypes.isFullData(resolvedPostType, post.getFullData());
        fields.put("roleCount", roleCount);
        fields.put("childCount", childCount);
        if (sharedRoles != null) {
            fields.put("sharedRoles", sharedRoles);
        }
        if (workflowStepGrants != null) {
            fields.put("workflowStepGrants", jsonField(workflowStepGrants));
        }
        boolean allManagement = counts.allManagement().contains(post.getId());
        long mgmtCount = allManagement ? authorizationPolicies.managementOperationCount()
                : counts.managementOperations().getOrDefault(post.getId(), 0L);
        long objCount = counts.objectGrants().getOrDefault(post.getId(), 0L);
        long dataRuleCount = fullData ? 0L : counts.dataRules().getOrDefault(post.getId(), 0L);
        List<AuthorizationWildcards.GrantSummary> wildcards = counts.wildcards().getOrDefault(post.getId(), List.of());
        JSONObject summary = JSONObject.of(
                "managementOperationCount", mgmtCount,
                "objectGrantCount", objCount,
                "dataRuleCount", dataRuleCount,
                "fullData", fullData,
                "allManagementOperations", allManagement,
                "wildcardObjectGrants", wildcards);
        fields.put("managementOperationCount", mgmtCount);
        fields.put("objectGrantCount", objCount);
        fields.put("dataRuleCount", dataRuleCount);
        fields.put("fullData", fullData);
        fields.put("allManagementOperations", allManagement);
        fields.put("wildcardObjectGrants", jsonField(wildcards));
        fields.put("permissionSummary", jsonField(summary));

        Map<String, String> tones = new LinkedHashMap<>();
        tones.put("postTypeLabel", PolicyTypeLabels.tone(resolvedPostType));
        if (isDomainMemberDefault) {
            tones.put("defaultPolicyBadge", "success");
        }

        return GovernancePanelFormHelper.record(post.getId(), POLICY_TYPE, displayName, post.getPostDesc(), fields, labels, tones, null);
    }

    private Map<String, String> fieldLabels(GovernancePanelCopy copy) {
        Map<String, String> labels = new LinkedHashMap<>();
        labels.put("postName", copy.get("policy.field.postName"));
        labels.put("postDesc", copy.get("policy.field.postDesc"));
        labels.put("postTypeLabel", copy.get("policy.field.postType"));
        labels.put("parent", copy.get("policy.field.parentId"));
        labels.put("sort", copy.get("policy.field.sort"));
        labels.put("roleCount", copy.get("policy.field.roleCount"));
        labels.put("childCount", copy.get("policy.field.childCount"));
        labels.put("managementOperationCount", copy.get("policy.field.managementOperations"));
        labels.put("objectGrantCount", copy.get("policy.field.objectGrantCount"));
        labels.put("dataRuleCount", copy.get("policy.field.dataRuleCount"));
        return labels;
    }

    private String typeLabel(Integer postType, GovernancePanelCopy copy) {
        return PolicyTypeLabels.label(PolicyTypeLabels.type(postType), copy);
    }

    private String optionDescription(SysPost post, GovernancePanelCopy copy) {
        return policyOptionDescription(policyType(post), post.getFullData(), copy);
    }

    static String policyOptionDescription(Integer postType, Integer fullData, GovernancePanelCopy copy) {
        int resolvedType = PolicyTypeLabels.type(postType);
        String label = PolicyTypeLabels.label(resolvedType, copy);
        return PolicyTypes.isFullData(resolvedType, fullData)
                ? label + " · " + copy.get("policy.fullData.summary")
                : label;
    }

    private SysPost requirePolicy(String domainId, String policyId, GovernancePanelCopy copy) {
        SysPost post = nonBlank(policyId) == null ? null : postDao.getById(policyId);
        if (post == null || !Objects.equals(domainId, post.getDomainId())) {
            throw new GovernancePanelRefusal("POLICY_NOT_FOUND", copy.get("policy.error.notFound"));
        }
        return post;
    }

    private List<SysPost> domainPolicies(String domainId) {
        return postDao.queryList(CSysPost.builder().domainIdEqual(domainId).build()).stream()
                .sorted(Comparator.comparing(SysPost::getPostName, Comparator.nullsLast(String::compareToIgnoreCase)))
                .toList();
    }
}
