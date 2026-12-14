package io.ontomato.dataengine.controller.sys;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Management;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.authorization.PolicyEntryRoots;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.service.sys.panel.OrganizationGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.PermissionAttributeGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.PermissionPolicyGovernancePanelSvc;
import io.ontomato.dataengine.service.sys.panel.RoleGovernancePanelSvc;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

@Configuration(proxyBeanMethods = false)
class GovernancePanelReads {
    private static final String ROLE = "platform:Role";
    private static final String PERMISSION_ATTRIBUTE = PermissionAttributeGovernancePanelSvc.TYPE;
    private static final String POLICY = "platform:PermissionPolicy";
    private static final String ORG_UNIT = "platform:OrgUnit";
    private static final String ORG_MEMBERSHIP = "platform:OrgMembership";
    private static final String ORG_POSITION = "platform:OrgPosition";
    private static final String ORG_GRANT = "platform:OrgGrant";
    private static final String DELETE_PERMISSION_ATTRIBUTE = "permissionAttributes.delete";
    private static final String DELETE_PERMISSION_POLICY = "permissionPolicies.delete";
    private static final String REMOVE_ORG_MEMBERSHIP = "orgMemberships.remove";
    private static final String DELETE_ORG_POSITION = "orgPositions.delete";

    private final AuthorizationService authorization;
    private final RoleGovernancePanelSvc roles;
    private final OrganizationGovernancePanelSvc organization;
    private final PermissionPolicyGovernancePanelSvc policies;
    private final PolicyEntryRoots entryRoots;
    private final PermissionAttributeGovernancePanelSvc attributes;

    GovernancePanelReads(AuthorizationService authorization, RoleGovernancePanelSvc roles,
            OrganizationGovernancePanelSvc organization, PermissionPolicyGovernancePanelSvc policies,
            PolicyEntryRoots entryRoots, PermissionAttributeGovernancePanelSvc attributes) {
        this.attributes = attributes;
        this.authorization = authorization;
        this.roles = roles;
        this.organization = organization;
        this.policies = policies;
        this.entryRoots = entryRoots;
    }

    @Bean
    WorkbenchPanelRead permissionAttributePanelQuery() {
        return readSubjectRowOperations(PERMISSION_ATTRIBUTE, "query", UserController.Operations.ATTRIBUTES_READ,
                (subject, copy, p, rowOperations) -> {
                    var page = (Map<?, ?>) p.getOrDefault("page", Map.of());
                    var value = attributes.query(subject.identity().domainId(), (String) p.get("search"),
                            GovernancePanelController.positiveInt((Integer) page.get("number"), 1),
                            GovernancePanelController.clampPageSize((Integer) page.get("size"), 20), copy);
                    if (rowOperations.isEmpty()) return value;
                    if (!rowOperations.stream().allMatch(DELETE_PERMISSION_ATTRIBUTE::equals))
                        throw new OwnerRefusal("PANEL_OPERATION_READ_UNAVAILABLE",
                                "The user attribute list does not carry the requested row operation");
                    var rows = value.getJSONArray("rows");
                    if (rows == null || rows.isEmpty()) return new WorkbenchPanelRead.RowOperationsResult(value, Map.of());
                    String reason = defineAccessReason(subject, copy);
                    var byPrimaryKey = new LinkedHashMap<String, Map<String, WorkbenchPanelRead.RowOperationAvailability>>();
                    for (int i = 0; i < rows.size(); i++) {
                        String key = rows.getJSONObject(i).getString("primaryKey");
                        byPrimaryKey.put(key, Map.of(DELETE_PERMISSION_ATTRIBUTE,
                                new WorkbenchPanelRead.RowOperationAvailability(reason)));
                    }
                    return new WorkbenchPanelRead.RowOperationsResult(value, Map.of(PERMISSION_ATTRIBUTE, byPrimaryKey));
                });
    }

    @Bean
    WorkbenchPanelRead permissionAttributePanelRecord() {
        return attribute("record", (subject, copy, p) -> attributes.record(subject.identity().domainId(), primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead permissionAttributePanelForm() {
        return attribute("form", (subject, copy, p) -> attributes.form(
                subject.identity().domainId(), subject.identity().userId(), primaryKey(p), draft(p), copy));
    }

    @Bean
    WorkbenchPanelRead permissionAttributePanelCreateForm() {
        return attribute("createForm", (subject, copy, p) -> attributes.createForm(
                subject.identity().domainId(), subject.identity().userId(), draft(p), copy));
    }

    /**
     * Whether the reader may define derived attributes: both the management operation and the owner's own rule (a
     * domain administrator or a member with full data access). Not gated by the read operation, since it only answers
     * about the reader themself.
     */
    @Bean
    WorkbenchPanelRead permissionAttributeDefineAccess() {
        return new WorkbenchPanelRead(PERMISSION_ATTRIBUTE, "defineAccess", (subject, parameters) -> {
            var keys = WorkbenchPanelRead.optionalAvailabilityPrimaryKeys(parameters);
            String reason = defineAccessReason(subject,
                    GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag()));
            return keys == null ? Collections.singletonList(reason) : Collections.nCopies(keys.size(), reason);
        });
    }

    private String defineAccessReason(SubjectContext subject, GovernancePanelCopy copy) {
        var decision = authorization.decide(subject, new Management(UserController.Operations.ATTRIBUTES_DEFINE));
        if (!decision.allowed()) return decision.reason();
        return attributes.defineRefusal(subject.identity().domainId(), subject.identity().userId(), copy);
    }

    @Bean
    WorkbenchPanelRead rolePanelQuery() {
        return rowOperationsRole("query", (domain, copy, p, rowOperations) -> {
            var page = (Map<?, ?>) p.getOrDefault("page", Map.of());
            int pageNumber = GovernancePanelController.positiveInt((Integer) page.get("number"), 1);
            int pageSize = GovernancePanelController.clampPageSize((Integer) page.get("size"), 20);
            String search = (String) p.get("search");
            if (rowOperations.isEmpty()) return roles.query(domain, search, pageNumber, pageSize, copy);
            if (!rowOperations.stream().allMatch(RoleController.Operations.DELETE::equals))
                throw new OwnerRefusal("PANEL_OPERATION_READ_UNAVAILABLE", "The role list does not carry the requested row operation");
            var result = roles.queryWithDeleteReasons(domain, search, pageNumber, pageSize, copy);
            return new WorkbenchPanelRead.RowOperationsResult(result.value(),
                    deleteConclusions(ROLE, RoleController.Operations.DELETE, result.deleteReasons()));
        });
    }

    private static Map<String, Map<String, Map<String, WorkbenchPanelRead.RowOperationAvailability>>> deleteConclusions(
            String objectType, String operation, Map<String, String> reasons) {
        if (reasons.isEmpty()) return Map.of();
        var byPrimaryKey = new LinkedHashMap<String, Map<String, WorkbenchPanelRead.RowOperationAvailability>>();
        reasons.forEach((primaryKey, reason) -> byPrimaryKey.put(primaryKey, Map.of(operation,
                new WorkbenchPanelRead.RowOperationAvailability(reason))));
        return Map.of(objectType, byPrimaryKey);
    }


    @Bean
    WorkbenchPanelRead rolePanelOptions() {
        return role("options", (domain, copy, p) -> roles.options(domain, copy));
    }

    @Bean
    WorkbenchPanelRead rolePanelResolve() {
        return role("resolve", (domain, copy, p) -> roles.resolve(domain, (List<?>) p.get("values"), copy));
    }

    @Bean
    WorkbenchPanelRead rolePanelRecord() {
        return role("record", (domain, copy, p) -> roles.record(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead rolePanelForm() {
        return role("form", (domain, copy, p) -> roles.form(domain, primaryKey(p), draft(p), copy));
    }

    @Bean
    WorkbenchPanelRead rolePanelCreateForm() {
        return role("createForm", (domain, copy, p) -> roles.form(domain, null, draft(p), copy));
    }

    @Bean
    WorkbenchPanelRead rolePanelMembers() {
        return role("members", (domain, copy, p) -> roles.members(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead rolePanelPolicies() {
        return role("policies", (domain, copy, p) -> roles.policies(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead rolePanelMemberCandidates() {
        return role("memberCandidates", (domain, copy, p) -> roles.memberCandidates(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead rolePanelPolicyCandidates() {
        return role("policyCandidates", (domain, copy, p) -> roles.policyCandidates(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead rolePanelAssignRefusal() {
        return role("assignRefusal", (domain, copy, p) ->
                refusalList(p, key -> roles.assignRefusal(domain, key, copy).getString("reason")));
    }

    @Bean
    WorkbenchPanelRead rolePanelDeleteRefusal() {
        return role("deleteRefusal", (domain, copy, p) ->
                refusalList(p, key -> roles.deleteRefusal(domain, key, copy).getString("reason")));
    }

    @Bean
    WorkbenchPanelRead rolePanelEffectiveAccess() {
        return readSubject(ROLE, "effectiveAccess", RoleController.Operations.READ, (viewer, copy, p) -> roles.effectiveAccess(
                viewer, primaryKey(p), (String) p.get("category"), jsonObject(p, "workbenchCatalog"), copy));
    }

    @Bean
    WorkbenchPanelRead rolePanelEffectiveAccessCounts() {
        return role("effectiveAccessCounts", (domain, copy, p) -> roles.effectiveAccessCounts(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead rolePanelContributionPolicies() {
        return role("contributionPolicies", (domain, copy, p) -> roles.contributionPolicies(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead rolePanelContributionWorkflowSteps() {
        return role("contributionWorkflowSteps", (domain, copy, p) -> roles.contributionWorkflowSteps(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead policyPanelQuery() {
        return rowOperationsPolicy("query", (subject, copy, p, rowOperations) -> {
            var page = (Map<?, ?>) p.getOrDefault("page", Map.of());
            String domain = subject.identity().domainId();
            int pageNumber = GovernancePanelController.positiveInt((Integer) page.get("number"), 1);
            int pageSize = GovernancePanelController.clampPageSize((Integer) page.get("size"), 20);
            String search = (String) p.get("search");
            if (rowOperations.isEmpty()) return policies.query(domain, search, pageNumber, pageSize, copy);
            if (!rowOperations.stream().allMatch(DELETE_PERMISSION_POLICY::equals))
                throw new OwnerRefusal("PANEL_OPERATION_READ_UNAVAILABLE", "The permission policy list does not carry the requested row operation");
            var result = policies.queryWithDeleteReasons(domain, search, pageNumber, pageSize, copy);
            return new WorkbenchPanelRead.RowOperationsResult(result.value(),
                    deleteConclusions(POLICY, DELETE_PERMISSION_POLICY, result.deleteReasons()));
        });
    }

    @Bean
    WorkbenchPanelRead policyPanelRecord() {
        return policy("record", (subject, copy, p) -> policies.record(subject.identity().domainId(), primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead policyPanelForm() {
        return policy("form", (subject, copy, p) -> {
            var policyId = primaryKey(p);
            var form = policies.form(subject, policyId, draft(p), jsonObject(p, "workbenchCatalog"), copy);
            var postType = form.getJSONObject("values").get("postType");
            var domainId = subject.identity().domainId();
            if (domainId != null && !domainId.isEmpty()
                    && postType instanceof Number type && type.doubleValue() == PolicyTypes.OBJECT) {
                return Map.of("form", form,
                        "entryRoots", entryRoots.read(subject, policyId, Set.of(), LocaleContextHolder.getLocale()));
            }
            return Map.of("form", form);
        });
    }

    @Bean
    WorkbenchPanelRead policyPanelObjectGrantCandidates() {
        return policy("objectGrantCandidates", (subject, copy, p) -> policies.objectGrantCandidates(subject,
                primaryKey(p), (String) p.get("field"), draft(p), (String) p.get("keyword"),
                jsonObject(p, "workbenchCatalog"), copy));
    }

    @Bean
    WorkbenchPanelRead policyPanelDataClassCandidates() {
        return policy("dataClassCandidates", (subject, copy, p) -> policies.dataClassCandidates(subject.identity().domainId(),
                primaryKey(p), draft(p), (String) p.get("keyword"), copy));
    }

    @Bean
    WorkbenchPanelRead policyPanelCreateForm() {
        return policy("createForm", (subject, copy, p) -> policies.form(subject, null, draft(p), null, copy));
    }

    @Bean
    WorkbenchPanelRead policyPanelOptions() {
        return policy("options", (subject, copy, p) -> policies.options(subject.identity().domainId(), copy));
    }

    @Bean
    WorkbenchPanelRead policyPanelObjectPolicyOptions() {
        return policy("objectPolicyOptions", (subject, copy, p) -> policies.objectPolicyOptions(subject.identity().domainId(), copy));
    }

    @Bean
    WorkbenchPanelRead policyPanelResolve() {
        return policy("resolve", (subject, copy, p) -> policies.resolve(subject.identity().domainId(), (List<?>) p.get("values"), copy));
    }

    @Bean
    WorkbenchPanelRead policyPanelDeleteRefusal() {
        return policy("deleteRefusal", (subject, copy, p) ->
                refusalList(p, key -> policies.deleteRefusal(subject.identity().domainId(), key, copy).getString("reason")));
    }

    @Bean
    WorkbenchPanelRead orgUnitPanelList() {
        return org(ORG_UNIT, "list", (domain, copy, p) -> organization.listUnits(domain, copy));
    }

    @Bean
    WorkbenchPanelRead orgUnitPanelOptions() {
        return org(ORG_UNIT, "options", (domain, copy, p) -> organization.unitOptions(domain, copy));
    }

    @Bean
    WorkbenchPanelRead orgUnitPanelResolve() {
        return org(ORG_UNIT, "resolve", (domain, copy, p) ->
                organization.resolveUnits(domain, GovernancePanelController.stringList(p.get("values")), copy));
    }

    @Bean
    WorkbenchPanelRead orgUnitPanelRecord() {
        return org(ORG_UNIT, "record", (domain, copy, p) -> organization.unitRecord(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead orgUnitPanelForm() {
        return org(ORG_UNIT, "form", (domain, copy, p) -> organization.unitForm(domain, primaryKey(p), draft(p), copy));
    }

    @Bean
    WorkbenchPanelRead orgUnitPanelCreateForm() {
        return org(ORG_UNIT, "createForm", (domain, copy, p) ->
                organization.unitCreateForm(domain, (String) p.get("parentId"), draft(p), copy));
    }

    @Bean
    WorkbenchPanelRead orgUnitPanelDeleteRefusal() {
        return org(ORG_UNIT, "deleteRefusal", (domain, copy, p) ->
                refusalList(p, key -> organization.unitDeleteRefusal(domain, key, copy).getString("reason")));
    }

    @Bean
    WorkbenchPanelRead orgUnitPanelMembers() {
        return readSubjectRowOperations(ORG_UNIT, "members", OrganizationController.Operations.READ,
                (subject, copy, p, rowOperations) -> {
                    String domain = subject.identity().domainId();
                    if (rowOperations.isEmpty()) return organization.unitMembers(domain, primaryKey(p), copy);
                    if (!rowOperations.stream().allMatch(REMOVE_ORG_MEMBERSHIP::equals))
                        throw new OwnerRefusal("PANEL_OPERATION_READ_UNAVAILABLE",
                                "The organization member list does not carry the requested row operation");
                    var result = organization.unitMembersWithRemoveReasons(domain, primaryKey(p), copy);
                    return new WorkbenchPanelRead.RowOperationsResult(result.value(),
                            deleteConclusions(ORG_MEMBERSHIP, REMOVE_ORG_MEMBERSHIP, result.removeReasons()));
                });
    }

    @Bean
    WorkbenchPanelRead orgUnitPanelMemberCandidates() {
        return org(ORG_UNIT, "memberCandidates", (domain, copy, p) ->
                organization.unitMemberCandidates(domain, primaryKey(p), (String) p.get("keyword"), copy));
    }

    @Bean
    WorkbenchPanelRead orgUnitPanelPositions() {
        return readSubjectRowOperations(ORG_UNIT, "positions", OrganizationController.Operations.READ,
                (subject, copy, p, rowOperations) -> {
                    String domain = subject.identity().domainId();
                    if (rowOperations.isEmpty()) return organization.unitPositions(domain, primaryKey(p), copy);
                    if (!rowOperations.stream().allMatch(DELETE_ORG_POSITION::equals))
                        throw new OwnerRefusal("PANEL_OPERATION_READ_UNAVAILABLE",
                                "The organization position list does not carry the requested row operation");
                    var result = organization.unitPositionsWithDeleteReasons(domain, primaryKey(p), copy);
                    return new WorkbenchPanelRead.RowOperationsResult(result.value(),
                            deleteConclusions(ORG_POSITION, DELETE_ORG_POSITION, result.deleteReasons()));
                });
    }

    @Bean
    WorkbenchPanelRead orgUnitPanelGrants() {
        return org(ORG_UNIT, "grants", (domain, copy, p) -> organization.unitGrants(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead orgUnitPanelInheritedGrants() {
        return org(ORG_UNIT, "inheritedGrants", (domain, copy, p) -> organization.unitInheritedGrants(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead orgMembershipPanelRecord() {
        return org(ORG_MEMBERSHIP, "record", (domain, copy, p) -> organization.membershipRecord(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead orgMembershipPanelDeleteRefusal() {
        return org(ORG_MEMBERSHIP, "deleteRefusal", (domain, copy, p) ->
                refusalList(p, key -> organization.inspectMembershipRemove(domain, key, copy).getString("reason")));
    }

    @Bean
    WorkbenchPanelRead orgPositionPanelRecord() {
        return org(ORG_POSITION, "record", (domain, copy, p) -> organization.positionRecord(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead orgPositionPanelDeleteRefusal() {
        return org(ORG_POSITION, "deleteRefusal", (domain, copy, p) ->
                refusalList(p, key -> organization.inspectPositionDelete(domain, key, copy).getString("reason")));
    }

    @Bean
    WorkbenchPanelRead orgPositionPanelForm() {
        return org(ORG_POSITION, "form", (domain, copy, p) -> organization.positionForm(domain, primaryKey(p), draft(p), copy));
    }

    @Bean
    WorkbenchPanelRead orgPositionPanelCreateForm() {
        return org(ORG_POSITION, "createForm", (domain, copy, p) ->
                organization.positionCreateForm(domain, (String) p.get("orgId"), draft(p), copy));
    }

    @Bean
    WorkbenchPanelRead orgGrantPanelRecord() {
        return org(ORG_GRANT, "record", (domain, copy, p) -> organization.grantRecord(domain, primaryKey(p), copy));
    }

    @Bean
    WorkbenchPanelRead orgGrantPanelForm() {
        return org(ORG_GRANT, "form", (domain, copy, p) -> organization.grantForm(domain, primaryKey(p), draft(p), copy));
    }

    private WorkbenchPanelRead attribute(String name, SubjectRead owner) {
        return readSubject(PERMISSION_ATTRIBUTE, name, UserController.Operations.ATTRIBUTES_READ, owner);
    }

    private WorkbenchPanelRead role(String name, OwnerRead owner) {
        return read(ROLE, name, RoleController.Operations.READ, owner);
    }

    private WorkbenchPanelRead rowOperationsRole(String name, OwnerRowOperationsRead owner) {
        return readSubjectRowOperations(ROLE, name, RoleController.Operations.READ,
                (subject, copy, parameters, rowOperations) -> owner.read(subject.identity().domainId(), copy, parameters, rowOperations));
    }

    private WorkbenchPanelRead org(String type, String name, OwnerRead owner) {
        return read(type, name, OrganizationController.Operations.READ, owner);
    }

    private WorkbenchPanelRead policy(String name, SubjectRead owner) {
        return readSubject(POLICY, name, AuthorizationPolicies.READ, owner);
    }

    private WorkbenchPanelRead rowOperationsPolicy(String name, SubjectRowOperationsRead owner) {
        return readSubjectRowOperations(POLICY, name, AuthorizationPolicies.READ, owner);
    }

    private WorkbenchPanelRead read(String type, String name, String operation, OwnerRead owner) {
        return readSubject(type, name, operation, (subject, copy, p) -> owner.read(subject.identity().domainId(), copy, p));
    }

    private WorkbenchPanelRead readSubject(String type, String name, String operation, SubjectRead owner) {
        return new WorkbenchPanelRead(type, name, (subject, parameters) ->
                governed(subject, operation, copy -> owner.read(subject, copy, parameters)));
    }

    private WorkbenchPanelRead readSubjectRowOperations(String type, String name, String operation, SubjectRowOperationsRead owner) {
        return new WorkbenchPanelRead(type, name, (WorkbenchPanelRead.RowOperationsHandler) (subject, parameters, rowOperations) ->
                governed(subject, operation, copy -> owner.read(subject, copy, parameters, rowOperations)));
    }

    private <T> T governed(SubjectContext subject, String operation, Function<GovernancePanelCopy, T> read) {
        var decision = authorization.decide(subject, new Management(operation));
        if (!decision.allowed()) throw new ResponseStatusException(HttpStatus.FORBIDDEN, decision.reason());
        return read.apply(GovernancePanelCopy.of(LocaleContextHolder.getLocale().toLanguageTag()));
    }

    private static List<String> refusalList(Map<String, Object> parameters, Function<String, String> reasonFor) {
        var keys = WorkbenchPanelRead.availabilityPrimaryKeys(parameters);
        var reasons = new ArrayList<String>(keys.size());
        for (String key : keys) {
            try {
                reasons.add(reasonFor.apply(key));
            } catch (OwnerRefusal refusal) {
                if (refusal.code() != null && refusal.code().endsWith("_NOT_FOUND")) {
                    reasons.add(refusal.getMessage());
                } else {
                    throw refusal;
                }
            }
        }
        return reasons;
    }

    private static String primaryKey(Map<String, Object> parameters) {
        return (String) parameters.get("primaryKey");
    }

    private static JSONObject draft(Map<String, Object> parameters) {
        return jsonObject(parameters, "values");
    }

    static JSONObject jsonObject(Map<String, Object> parameters, String name) {
        @SuppressWarnings("unchecked")
        var values = (Map<String, Object>) parameters.get(name);
        return values == null ? null : new JSONObject(values);
    }

    private interface OwnerRead {
        Object read(String domain, GovernancePanelCopy copy, Map<String, Object> parameters);
    }

    private interface OwnerRowOperationsRead {
        Object read(String domain, GovernancePanelCopy copy, Map<String, Object> parameters, List<String> rowOperations);
    }

    private interface SubjectRead {
        Object read(SubjectContext subject, GovernancePanelCopy copy, Map<String, Object> parameters);
    }

    private interface SubjectRowOperationsRead {
        Object read(SubjectContext subject, GovernancePanelCopy copy, Map<String, Object> parameters, List<String> rowOperations);
    }
}
